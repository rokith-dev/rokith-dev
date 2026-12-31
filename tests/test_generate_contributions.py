from __future__ import annotations

import contextlib
import importlib.util
import io
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate_contributions.py"
SPEC = importlib.util.spec_from_file_location("generate_contributions", SCRIPT)
contributions = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = contributions
SPEC.loader.exec_module(contributions)


class GenerateContributionsTests(unittest.TestCase):
    def test_grid_is_sunday_first_and_future_days_are_empty(self) -> None:
        today = date(2024, 3, 1)
        grid_start = contributions.grid_start_date(today)
        self.assertEqual(grid_start.weekday(), 6)
        first_activity = grid_start + timedelta(days=14)
        future_activity = today + timedelta(days=1)

        cells = contributions.build_grid(
            {
                first_activity: contributions.ContributionDay(2, "SECOND_QUARTILE"),
                future_activity: contributions.ContributionDay(4, "FOURTH_QUARTILE"),
            },
            grid_start,
            today,
        )

        self.assertEqual(len(cells), 53 * 7)
        first_cell = next(cell for cell in cells if cell.day == first_activity)
        self.assertEqual(
            (first_cell.column, first_cell.row, first_cell.day),
            (2, 0, first_activity),
        )
        future_cell = next(cell for cell in cells if cell.day == future_activity)
        self.assertEqual((future_cell.count, future_cell.level), (0, "NONE"))
        self.assertEqual(cells[0].day.weekday(), 6)

    def test_graphql_calendar_retrieves_complete_53_week_window_in_chunks(self) -> None:
        now = datetime(2026, 12, 31, 12, 30, tzinfo=timezone.utc)
        grid_start = contributions.grid_start_date(now.date())

        def calendar_response(_query: str, variables: dict) -> dict:
            start = datetime.fromisoformat(variables["from"].replace("Z", "+00:00")).date()
            end = datetime.fromisoformat(variables["to"].replace("Z", "+00:00")).date()
            days = []
            day = start
            while day <= end:
                active = day == now.date()
                days.append(
                    {
                        "date": day.isoformat(),
                        "contributionCount": 3 if active else 0,
                        "contributionLevel": "FIRST_QUARTILE" if active else "NONE",
                    }
                )
                day += timedelta(days=1)
            return {
                "user": {
                    "contributionsCollection": {
                        "hasAnyRestrictedContributions": False,
                        "contributionCalendar": {"weeks": [{"contributionDays": days}]},
                    }
                }
            }

        with (
            patch.object(
                contributions.github_core,
                "account_created_date",
                return_value=grid_start - timedelta(days=365),
            ),
            patch.object(
                contributions.github_core,
                "graphql_request",
                side_effect=calendar_response,
            ) as request,
        ):
            result_start, today, daily = contributions.fetch_contributions(now)

        self.assertEqual(result_start, grid_start)
        self.assertEqual(today, now.date())
        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(daily), (today - grid_start).days + 1)
        self.assertEqual(daily[today], contributions.ContributionDay(3, "FIRST_QUARTILE"))

    def test_restricted_contribution_data_requires_read_user_token(self) -> None:
        now = datetime(2026, 1, 5, tzinfo=timezone.utc)
        with (
            patch.object(
                contributions.github_core,
                "account_created_date",
                return_value=now.date(),
            ),
            patch.object(
                contributions.github_core,
                "graphql_request",
                return_value={
                    "user": {
                        "contributionsCollection": {
                            "hasAnyRestrictedContributions": True,
                            "contributionCalendar": {"weeks": []},
                        }
                    }
                },
            ),
            patch.dict("os.environ", {"GH_CORE_TOKEN": ""}),
        ):
            with self.assertRaisesRegex(contributions.ContributionsError, "read:user"):
                contributions.fetch_contributions(now)

    def test_preview_svg_is_valid_and_does_not_contain_sample_activity(self) -> None:
        today = date(2026, 6, 1)
        svg = contributions.generate_svg(
            None,
            today,
            contributions.grid_start_date(today),
        )
        root = contributions.validate_svg(svg)
        base_grid, activity_grid, _ = contributions._grid_groups(root)

        self.assertEqual(root.get("width"), "860")
        self.assertEqual(root.get("height"), "150")
        self.assertEqual(
            {cell.get("fill") for cell in list(base_grid)},
            {contributions.PALETTE[0]},
        )
        self.assertEqual(list(activity_grid), [])
        self.assertTrue(
            any(
                "PREVIEW / LIVE DATA UNAVAILABLE" in "".join(node.itertext())
                for node in root.iter(f"{{{contributions.SVG_NS}}}text")
            )
        )

    def test_live_svg_maps_real_intensity_and_keeps_reference_animation(self) -> None:
        today = date(2026, 6, 1)
        grid_start = contributions.grid_start_date(today)
        active_day = grid_start + timedelta(days=16)
        svg = contributions.generate_svg(
            {active_day: contributions.ContributionDay(7, "THIRD_QUARTILE")},
            today,
            grid_start,
        )
        root = contributions.validate_svg(svg)
        base_grid, activity_grid, snake = contributions._grid_groups(root)
        active_cell = next(
            cell
            for cell in list(base_grid)
            if cell.get("x") == "64.75" and cell.get("y") == "72.00"
        )

        self.assertEqual(active_cell.get("fill"), contributions.PALETTE[0])
        self.assertEqual(len(list(activity_grid)), 1)
        overlay = list(activity_grid)[0]
        self.assertEqual(overlay.get("fill"), "#737373")
        overlay_anim = overlay.find(f"{{{contributions.SVG_NS}}}animate")
        self.assertIsNotNone(overlay_anim)
        self.assertEqual(overlay_anim.get("values"), "1;1;0;0")
        self.assertEqual(overlay_anim.get("repeatCount"), "indefinite")
        key_times = [
            float(value)
            for value in (overlay_anim.get("keyTimes") or "").split(";")
        ]
        hit_fraction = contributions.build_snake_animation({(2, 2)})[3][(2, 2)]
        self.assertEqual(key_times[1], round(hit_fraction, 6))
        self.assertGreater(key_times[2], key_times[1])
        snake_path = next(
            node
            for node in snake.iter(f"{{{contributions.SVG_NS}}}path")
            if node.find(f"{{{contributions.SVG_NS}}}animate") is not None
        )
        snake_anim = snake_path.find(f"{{{contributions.SVG_NS}}}animate")
        head_motion = snake.find(f".//{{{contributions.SVG_NS}}}animateMotion")
        self.assertIsNotNone(snake_anim)
        self.assertIsNotNone(head_motion)
        self.assertEqual(overlay_anim.get("dur"), snake_anim.get("dur"))
        self.assertEqual(head_motion.get("dur"), snake_anim.get("dur"))
        self.assertEqual(head_motion.get("rotate"), "auto")
        self.assertEqual(head_motion.get("path"), snake_path.get("d"))
        self.assertEqual(snake_path.get("pathLength"), "1000")
        norm_dash = float(snake_path.get("stroke-dasharray", "0").split()[0])
        norm_from = float(snake_anim.get("from", "0"))
        norm_to = float(snake_anim.get("to", "0"))
        self.assertAlmostEqual(norm_from, norm_dash, places=4)
        self.assertAlmostEqual(norm_from - norm_to, 1000.0, places=3)
        self.assertIn(b"repeatCount=\"indefinite\"", svg)

    def test_snake_path_is_orthogonal_in_bounds_and_covers_all_occupied_cells(self) -> None:
        occupied = {(2, 0), (2, 5), (10, 3), (25, 6), (40, 1), (52, 4)}
        waypoints, first_visit = contributions.plan_snake_waypoints(occupied)

        self.assertEqual(set(first_visit), occupied)
        for col, row in waypoints:
            self.assertGreaterEqual(col, 0)
            self.assertLess(col, contributions.GRID_COLUMNS)
            self.assertGreaterEqual(row, 0)
            self.assertLess(row, contributions.GRID_ROWS)
        for (c1, r1), (c2, r2) in zip(waypoints, waypoints[1:]):
            self.assertEqual(abs(c1 - c2) + abs(r1 - r2), 1)
        self.assertEqual(waypoints[-1][0], contributions.GRID_COLUMNS - 1)
        hit_fractions = contributions.build_snake_animation(occupied)[3]
        self.assertEqual(set(hit_fractions), occupied)
        self.assertEqual(
            sorted(hit_fractions, key=hit_fractions.get),
            sorted(occupied, key=first_visit.get),
        )

    def test_snake_exit_avoids_180_degree_reversal(self) -> None:
        occupied = {(52, 4), (51, 4)}
        waypoints, first_visit = contributions.plan_snake_waypoints(occupied)
        self.assertEqual(set(first_visit), occupied)
        for p0, p1, p2 in zip(waypoints, waypoints[1:], waypoints[2:]):
            self.assertNotEqual(p0, p2)

    def test_snake_body_length_stays_within_five_to_seven_cells(self) -> None:
        occupied = {(5, 0), (15, 0), (15, 6), (51, 4), (52, 4)}
        path_d, total_length, _, _ = contributions.build_snake_animation(occupied)
        self.assertGreater(total_length, 0.0)
        self.assertTrue(path_d.startswith("M "))
        cells_long = contributions.SNAKE_BODY_LENGTH / contributions.GRID_STEP_X
        self.assertGreaterEqual(cells_long, 5.0)
        self.assertLessEqual(cells_long, 7.0)

    def test_consumption_timing_stays_hidden_until_loop_reset(self) -> None:
        occupied = {(5, 0), (15, 0), (15, 6)}
        _, total_length, duration, hit_fractions = contributions.build_snake_animation(occupied)
        self.assertGreater(total_length, 0.0)
        self.assertTrue(duration.endswith("s"))
        self.assertLess(hit_fractions[(5, 0)], hit_fractions[(15, 0)])
        self.assertLess(hit_fractions[(15, 0)], hit_fractions[(15, 6)])

        for cell in occupied:
            times = [
                float(value)
                for value in contributions._overlay_key_times(hit_fractions[cell]).split(";")
            ]
            self.assertEqual(len(times), 4)
            self.assertEqual(times[0], 0.0)
            self.assertEqual(times[-1], 1.0)
            self.assertTrue(all(times[i] < times[i + 1] for i in range(3)))
            self.assertEqual(times[1], round(hit_fractions[cell], 6))

    def test_empty_contribution_calendar_generates_valid_svg(self) -> None:
        today = date(2026, 6, 1)
        svg = contributions.generate_svg(
            {},
            today,
            contributions.grid_start_date(today),
        )
        root = contributions.validate_svg(svg)
        base_grid, activity_grid, _ = contributions._grid_groups(root)
        self.assertEqual(
            {cell.get("fill") for cell in list(base_grid)},
            {contributions.PALETTE[0]},
        )
        self.assertEqual(list(activity_grid), [])

    def test_readme_adds_snake_immediately_after_core_inside_container(self) -> None:
        readme = (
            '<div align="center"><img src="assets/github-core.svg" width="100%"/>'
            "\n</div>\n"
        )
        updated = contributions.update_readme(readme)
        contributions.validate_readme(updated)

        self.assertRegex(
            updated,
            re.compile(
                r'<img src="assets/github-core\.svg" width="100%"/>'
                r'<img src="assets/contributions\.svg"'
            ),
        )
        self.assertIn("</div>", updated)

    def test_failed_live_update_preserves_existing_svg_and_readme(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "contributions.svg"
            readme = Path(temporary) / "README.md"
            output.write_bytes(b"last-good-svg")
            readme.write_text("last-good-readme", encoding="utf-8")
            with (
                patch.object(contributions, "OUTPUT", output),
                patch.object(contributions, "README", readme),
                patch.object(
                    contributions,
                    "fetch_contributions",
                    side_effect=contributions.ContributionsError("rate limit"),
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                result = contributions.main(["--require-live"])

            self.assertEqual(result, 1)
            self.assertEqual(output.read_bytes(), b"last-good-svg")
            self.assertEqual(readme.read_text(encoding="utf-8"), "last-good-readme")


if __name__ == "__main__":
    unittest.main()
