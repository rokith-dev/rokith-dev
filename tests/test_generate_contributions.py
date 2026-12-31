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

        self.assertEqual(active_cell.get("fill"), "#737373")
        self.assertEqual(len(list(activity_grid)), 1)
        self.assertEqual(list(activity_grid)[0].get("fill"), "#737373")
        self.assertTrue(
            any(
                node.tag == f"{{{contributions.SVG_NS}}}animateMotion"
                for node in snake.iter()
            )
        )
        self.assertIn(b"stroke-dasharray=\"84.0 5823.9\"", svg)
        self.assertIn(b"repeatCount=\"indefinite\"", svg)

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
