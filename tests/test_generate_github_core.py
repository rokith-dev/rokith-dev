from __future__ import annotations

import contextlib
import importlib.util
import io
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate_github_core.py"
SPEC = importlib.util.spec_from_file_location("generate_github_core", SCRIPT)
core = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(core)


class GenerateGitHubCoreTests(unittest.TestCase):
    def test_streaks_cross_leap_day_and_ignore_zero_days(self) -> None:
        start = date(2024, 2, 27)
        today = date(2024, 3, 3)
        daily = {
            date(2024, 2, 27): 0,
            date(2024, 2, 28): 1,
            date(2024, 2, 29): 3,
            date(2024, 3, 1): 1,
            date(2024, 3, 2): 0,
            date(2024, 3, 3): 2,
        }

        result = core.calculate_statistics(daily, start, today)

        self.assertEqual(result["total_contributions"], 7)
        self.assertEqual(result["longest_streak"], 3)
        self.assertEqual(result["longest_start"], date(2024, 2, 28))
        self.assertEqual(result["longest_end"], date(2024, 3, 1))
        self.assertEqual(result["current_streak"], 1)
        self.assertEqual(result["current_start"], today)
        self.assertEqual(result["current_end"], today)

    def test_current_streak_remains_active_during_an_empty_utc_today(self) -> None:
        start = date(2025, 6, 8)
        today = date(2025, 6, 10)
        daily = {
            date(2025, 6, 8): 1,
            date(2025, 6, 9): 1,
            date(2025, 6, 10): 0,
        }

        result = core.calculate_statistics(daily, start, today)

        self.assertEqual(result["current_streak"], 2)
        self.assertEqual(result["current_start"], date(2025, 6, 8))
        self.assertEqual(result["current_end"], date(2025, 6, 9))

    def test_zero_contributions_have_no_streak_ranges(self) -> None:
        start = date(2024, 2, 28)
        today = date(2024, 3, 1)
        daily = {
            date(2024, 2, 28): 0,
            date(2024, 2, 29): 0,
            date(2024, 3, 1): 0,
        }

        result = core.calculate_statistics(daily, start, today)

        self.assertEqual(result["total_contributions"], 0)
        self.assertEqual(result["current_streak"], 0)
        self.assertIsNone(result["current_start"])
        self.assertEqual(result["longest_streak"], 0)
        self.assertIsNone(result["longest_start"])

    def test_statistics_reject_incomplete_calendar(self) -> None:
        with self.assertRaises(core.CoreError):
            core.calculate_statistics(
                {date(2025, 1, 1): 1},
                date(2025, 1, 1),
                date(2025, 1, 2),
            )

    def test_language_percentages_use_all_source_bytes_and_original_colors(self) -> None:
        result = core.calculate_language_distribution(
            {"Python": 60, "Java": 25, "JavaScript": 10, "HTML": 5},
            {
                "Python": "#3572A5",
                "Java": "#B07219",
                "JavaScript": "#F1E05A",
                "HTML": "#E34C26",
            },
        )

        self.assertEqual(
            [(item["name"], item["percentage"]) for item in result],
            [("Python", 60), ("Java", 25), ("JavaScript", 10), ("HTML", 5)],
        )
        self.assertEqual(sum(item["percentage"] for item in result), 100)
        self.assertEqual(result[0]["color"], "#3572A5")

    def test_top_five_percentages_leave_unlisted_language_share(self) -> None:
        result = core.calculate_language_distribution(
            {
                "Python": 48,
                "Java": 30,
                "JavaScript": 10,
                "HTML": 5,
                "CSS": 4,
                "Rust": 2,
                "Go": 1,
            },
            {},
        )

        self.assertEqual(len(result), 5)
        self.assertEqual(sum(item["percentage"] for item in result), 97)
        self.assertTrue(all(item["color"] == "#737373" for item in result))
        self.assertTrue(all(item["total_bytes"] == 100 for item in result))

    def test_empty_language_data_is_handled_without_sample_values(self) -> None:
        self.assertEqual(core.calculate_language_distribution({}, {}), [])

    def test_language_repository_pagination_excludes_profile_private_and_forks(self) -> None:
        def language(name: str, size: int, color: str) -> dict:
            return {"size": size, "node": {"name": name, "color": color}}

        def repository(name: str, *, private: bool = False, fork: bool = False, edges: list | None = None) -> dict:
            return {
                "nameWithOwner": f"rokith-dev/{name}",
                "isPrivate": private,
                "isFork": fork,
                "languages": {"edges": edges or []},
            }

        pages = [
            {
                "user": {
                    "repositories": {
                        "nodes": [
                            repository(
                                "rokith-dev",
                                edges=[language("Python", 9_000, "#3572A5")],
                            ),
                            repository(
                                "one",
                                edges=[language("Python", 50, "#3572A5")],
                            ),
                            repository(
                                "private",
                                private=True,
                                edges=[language("Secret", 900, "#111111")],
                            ),
                        ],
                        "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"},
                    }
                }
            },
            {
                "user": {
                    "repositories": {
                        "nodes": [
                            repository(
                                "fork",
                                fork=True,
                                edges=[language("ForkLang", 500, "#222222")],
                            ),
                            repository(
                                "two",
                                edges=[language("Python", 50, "#3572A5")],
                            ),
                        ],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    }
                }
            },
        ]
        with patch.object(core, "graphql_request", side_effect=pages) as request:
            result = core.fetch_language_distribution()

        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[1].args[1]["after"], "cursor-1")
        self.assertEqual([(item["name"], item["bytes"]) for item in result], [("Python", 100)])
        self.assertEqual(result[0]["percentage"], 100)

    def test_svg_generation_uses_reference_geometry_and_dynamic_values(self) -> None:
        statistics = {
            "total_contributions": 321,
            "current_streak": 2,
            "current_start": date(2026, 12, 30),
            "current_end": date(2026, 12, 31),
            "longest_streak": 4,
            "longest_start": date(2026, 7, 1),
            "longest_end": date(2026, 7, 4),
            "account_created": date(2020, 4, 2),
            "today": date(2026, 12, 31),
        }
        languages = core.calculate_language_distribution(
            {"Python": 80, "JavaScript": 20},
            {"Python": "#3572A5", "JavaScript": "#F1E05A"},
        )

        svg = core.generate_svg(statistics, languages)
        root = ET.fromstring(svg)
        text = [node.text for node in root.iter(f"{{{core.SVG_NS}}}text")]

        self.assertEqual(root.get("height"), "424")
        self.assertEqual(root.get("viewBox"), "0 8 860 424")
        self.assertIn("321", text)
        self.assertIn("4 Days", text)
        self.assertIn("2 Days", text)
        self.assertIn("Python", [node.text for node in root.iter(f"{{{core.SVG_NS}}}tspan")])
        self.assertNotIn("246", text)
        self.assertNotIn("6 Days", text)
        self.assertEqual(
            sum(1 for node in root.iter() if node.get("class") == "signal-pulse"),
            9,
        )
        self.assertTrue(
            any(
                node.get("fill") == "#000000"
                and node.get("width") == "860"
                and node.get("height") == "432"
                for node in root.findall(f"./{{{core.SVG_NS}}}rect")
            )
        )
        styles = "\n".join(
            node.text or ""
            for node in root.iter(f"{{{core.SVG_NS}}}style")
        )
        self.assertIn("prefers-reduced-motion", styles)
        self.assertNotIn("foreignObject", svg.decode("utf-8"))
        core.validate_svg(svg)

    def test_unavailable_preview_has_explicit_labels_and_preserves_design(self) -> None:
        root = ET.fromstring(core.generate_svg(None, None))
        text = ["".join(node.itertext()).strip() for node in root.iter(f"{{{core.SVG_NS}}}text")]

        self.assertEqual(root.get("width"), "860")
        self.assertEqual(root.get("height"), "424")
        self.assertEqual(root.get("viewBox"), "0 8 860 424")
        self.assertEqual(root.get("aria-label"), "GitHub Core preview; live data unavailable")
        self.assertIn("N/A", text)
        self.assertEqual(text.count("Live data unavailable"), 3)
        self.assertIn("Live language data unavailable", text)
        self.assertEqual(
            sum(1 for node in root.iter() if node.get("class") == "signal-pulse"),
            9,
        )
        self.assertTrue(
            any(
                node.get("fill") == "#000000"
                and node.get("width") == "860"
                and node.get("height") == "432"
                for node in root.findall(f"./{{{core.SVG_NS}}}rect")
            )
        )
        metadata = root.find(
            f"./{{{core.SVG_NS}}}metadata[@id='github-core-data-status']"
        )
        self.assertIsNotNone(metadata)
        self.assertEqual(metadata.text, "preview-unavailable")
        core.validate_svg(ET.tostring(root, encoding="utf-8"))

    def test_language_bar_shows_top_five_share_of_all_bytes(self) -> None:
        statistics = {
            "total_contributions": 1,
            "current_streak": 0,
            "current_start": None,
            "current_end": None,
            "longest_streak": 1,
            "longest_start": date(2026, 12, 30),
            "longest_end": date(2026, 12, 30),
            "account_created": date(2026, 12, 30),
            "today": date(2026, 12, 31),
        }
        languages = core.calculate_language_distribution(
            {
                "Python": 48,
                "Java": 30,
                "JavaScript": 10,
                "HTML": 5,
                "CSS": 4,
                "Rust": 2,
                "Go": 1,
            },
            {},
        )

        root = ET.fromstring(core.generate_svg(statistics, languages))
        bar = next(
            node
            for node in root.iter(f"{{{core.SVG_NS}}}g")
            if node.get("clip-path") == "url(#lang-bar-clip)"
        )
        colored_width = sum(
            float(node.get("width", "0"))
            for node in list(bar)[1:]
        )

        self.assertAlmostEqual(colored_width, 796 * 0.97, places=2)
        self.assertEqual(len(languages), 5)

    def test_long_language_names_are_truncated_without_svg_overflow(self) -> None:
        statistics = {
            "total_contributions": 1,
            "current_streak": 1,
            "current_start": date(2026, 12, 31),
            "current_end": date(2026, 12, 31),
            "longest_streak": 1,
            "longest_start": date(2026, 12, 31),
            "longest_end": date(2026, 12, 31),
            "account_created": date(2026, 12, 31),
            "today": date(2026, 12, 31),
        }
        languages = core.calculate_language_distribution(
            {"ExtremelyLongProgrammingLanguageName": 99, "Python": 1},
            {"ExtremelyLongProgrammingLanguageName": "#123456", "Python": "#3572A5"},
        )

        root = ET.fromstring(core.generate_svg(statistics, languages))
        legend = [
            "".join(node.itertext())
            for node in root.iter(f"{{{core.SVG_NS}}}text")
            if node.get("y") == "403"
        ]

        self.assertIn("ExtremelyLongPr…99%", legend)
        core.validate_svg(ET.tostring(root, encoding="utf-8"))

    def test_readme_integration_is_immediately_after_projects_and_idempotent(self) -> None:
        source = (
            '<div align="center"><img src="assets/projects/header.svg"/>\n'
            f"{core.PROJECTS_END}\n</div>\n"
        )

        once = core.update_readme(source)
        twice = core.update_readme(once)
        core.validate_readme(twice)

        self.assertEqual(once, twice)
        self.assertEqual(twice.count('src="assets/github-core.svg"'), 1)
        self.assertLess(twice.index(core.PROJECTS_END), twice.index("assets/github-core.svg"))
        marker_end = twice.index(core.PROJECTS_END) + len(core.PROJECTS_END)
        self.assertTrue(twice.startswith('<img src="assets/github-core.svg"', marker_end))

    def test_missing_authentication_is_reported_without_network_access(self) -> None:
        with patch.dict(
            "os.environ",
            {"GITHUB_TOKEN": "", "GH_CORE_TOKEN": ""},
            clear=True,
        ):
            with patch.object(core, "urlopen") as urlopen:
                with self.assertRaisesRegex(core.CoreError, "GITHUB_TOKEN"):
                    core.graphql_request("query { viewer { login } }", {})
        urlopen.assert_not_called()

    def test_restricted_contributions_require_read_user_token(self) -> None:
        day = date(2026, 1, 1)
        api_response = {
            "user": {
                "contributionsCollection": {
                    "hasAnyRestrictedContributions": True,
                    "contributionCalendar": {
                        "weeks": [
                            {
                                "contributionDays": [
                                    {"date": "2026-01-01", "contributionCount": 1}
                                ]
                            }
                        ]
                    },
                }
            }
        }
        with (
            patch.dict(
                "os.environ",
                {"GITHUB_TOKEN": "built-in-token", "GH_CORE_TOKEN": ""},
            ),
            patch.object(core, "account_created_date", return_value=day),
            patch.object(core, "graphql_request", return_value=api_response),
        ):
            with self.assertRaisesRegex(core.CoreError, "read:user"):
                core.fetch_contribution_calendar(
                    datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
                )

    def test_generation_failure_preserves_existing_output_and_readme(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "assets" / "github-core.svg"
            readme = root / "README.md"
            output.parent.mkdir()
            output.write_bytes(b"last known good SVG")
            original_readme = (
                f"<div>\n{core.PROJECTS_END}\n</div>\n".encode("utf-8")
            )
            readme.write_bytes(original_readme)

            with (
                patch.object(core, "OUTPUT", output),
                patch.object(core, "README", readme),
                patch.object(
                    core,
                    "fetch_contribution_calendar",
                    side_effect=core.CoreError("simulated API failure"),
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                result = core.main([])

            self.assertEqual(result, 1)
            self.assertEqual(output.read_bytes(), b"last known good SVG")
            self.assertEqual(readme.read_bytes(), original_readme)

    def test_main_writes_unavailable_preview_when_live_data_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "assets" / "github-core.svg"
            readme = root / "README.md"
            output.parent.mkdir()
            readme.write_text(
                f"<div>\n{core.PROJECTS_END}\n</div>\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()

            with (
                patch.object(core, "OUTPUT", output),
                patch.object(core, "README", readme),
                patch.object(
                    core,
                    "fetch_live_data",
                    side_effect=core.CoreError("GitHub GraphQL requires authentication."),
                ),
                contextlib.redirect_stdout(stdout),
            ):
                result = core.main([])

            self.assertEqual(result, 0)
            self.assertIn("unavailable-data preview", stdout.getvalue())
            svg = output.read_bytes()
            self.assertGreater(len(svg), 0)
            core.validate_svg(svg)
            self.assertIn(b"Live data unavailable", svg)
            self.assertIn(b"assets/github-core.svg", readme.read_bytes())

    def test_require_live_mode_does_not_create_preview_or_change_readme(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "assets" / "github-core.svg"
            readme = root / "README.md"
            output.parent.mkdir()
            original_readme = f"<div>\n{core.PROJECTS_END}\n</div>\n".encode()
            readme.write_bytes(original_readme)

            with (
                patch.object(core, "OUTPUT", output),
                patch.object(core, "README", readme),
                patch.object(
                    core,
                    "fetch_live_data",
                    side_effect=core.CoreError("authentication required"),
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                result = core.main(["--require-live"])

            self.assertEqual(result, 1)
            self.assertFalse(output.exists())
            self.assertEqual(readme.read_bytes(), original_readme)

    def test_failed_multi_file_install_rolls_back_replaced_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "github-core.svg"
            second = root / "README.md"
            first.write_bytes(b"old SVG")
            second.write_bytes(b"old README")
            original_replace = core.os.replace
            failed = False

            def fail_readme_once(source, destination):
                nonlocal failed
                if Path(destination) == second and not failed:
                    failed = True
                    raise OSError("injected replacement failure")
                return original_replace(source, destination)

            with patch.object(core.os, "replace", side_effect=fail_readme_once):
                with self.assertRaises(core.CoreError):
                    core.install_transactionally(
                        {
                            first: b"new SVG",
                            second: b"new README",
                        }
                    )

            self.assertEqual(first.read_bytes(), b"old SVG")
            self.assertEqual(second.read_bytes(), b"old README")


if __name__ == "__main__":
    unittest.main()
