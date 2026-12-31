from __future__ import annotations

import importlib.util
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate_projects.py"
SPEC = importlib.util.spec_from_file_location("generate_projects", SCRIPT)
projects = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(projects)


def repository(
    name: str,
    pushed: str,
    *,
    language: str | None = "Python",
    description: str | None = "Repository description",
    stars: int = 2,
    private: bool = False,
    fork: bool = False,
    archived: bool = False,
) -> dict:
    return {
        "name": name,
        "full_name": f"rokith-dev/{name}",
        "html_url": f"https://github.com/rokith-dev/{name}",
        "description": description,
        "language": language,
        "stargazers_count": stars,
        "pushed_at": pushed,
        "private": private,
        "fork": fork,
        "archived": archived,
    }


class GenerateProjectsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.assets = self.root / "assets"
        self.project_assets = self.assets / "projects"
        self.project_assets.mkdir(parents=True)
        self.reference = self.assets / "projects-reference.svg"
        self.reference.write_bytes(projects.REFERENCE.read_bytes())
        self.readme = self.root / "README.md"
        self.readme.write_text(
            '<!-- HERO -->\n<p><img src="assets/projects.svg"/></p>\n<!-- NEXT -->\n',
            encoding="utf-8",
        )
        self.patches = [
            patch.object(projects, "ROOT", self.root),
            patch.object(projects, "ASSETS", self.assets),
            patch.object(projects, "PROJECT_ASSETS", self.project_assets),
            patch.object(projects, "REFERENCE", self.reference),
            patch.object(projects, "README", self.readme),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temporary_directory.cleanup()

    def test_serialized_svg_trims_indentation_spaces_without_dropping_newlines(self) -> None:
        root = projects.ET.fromstring(
            '<svg xmlns="http://www.w3.org/2000/svg">\n'
            '  <text>\n'
            '    <tspan>first</tspan>\n'
            '    <tspan>second</tspan>\n'
            '  </text>\n'
            '</svg>'
        )

        serialized = projects.serialize_svg(root).decode("utf-8")

        self.assertNotRegex(serialized, r"[ \t]+\n")
        parsed = projects.ET.fromstring(serialized)
        text = parsed.find(f".//{{{projects.SVG_NS}}}text")
        self.assertIsNotNone(text)
        self.assertEqual([child.text for child in text], ["first", "second"])
        self.assertEqual([child.tail for child in text], ["\n", "\n"])

    def test_paginates_filters_and_sorts_by_push_time(self) -> None:
        recent = repository("new-repository", "2026-12-30T00:00:00Z")
        previous = repository("older-repository", "2026-12-20T00:00:00Z")
        page_one = [
            previous,
            repository("private", "2026-12-31T00:00:00Z", private=True),
            repository("fork", "2026-12-31T00:00:00Z", fork=True),
            repository("archived", "2026-12-31T00:00:00Z", archived=True),
            {
                **repository("rokith", "2026-12-31T00:00:00Z"),
                "full_name": "rokith-dev/rokith-dev",
            },
        ]
        page_two = [recent]
        next_url = (
            '<https://api.github.com/users/rokith-dev/repos?page=2>; rel="next"'
        )
        with patch.object(
            projects,
            "api_request",
            side_effect=[(page_one, next_url), (page_two, None)],
        ) as api_request:
            result = projects.fetch_repositories()

        self.assertEqual([item["name"] for item in result], ["new-repository", "older-repository"])
        self.assertEqual(api_request.call_count, 2)

    def test_cards_and_readme_links_stay_in_repository_order(self) -> None:
        repos = [
            repository(
                "a-very-long-repository-name-that-must-be-truncated",
                "2026-12-30T00:00:00Z",
                description="Description with <markup> & symbols",
                stars=12,
            ),
            repository(
                "no-language",
                "2026-12-29T00:00:00Z",
                language=None,
                description=None,
            ),
        ]
        outputs, readme = projects.prepare_outputs(repos)
        footer = outputs[self.project_assets / "footer.svg"]
        self.assertIsNotNone(footer)
        footer_root = projects.ET.fromstring(footer)
        self.assertEqual(footer_root.get("width"), "860")
        self.assertEqual(footer_root.get("height"), "22")
        self.assertEqual(footer_root.get("viewBox"), "0 0 860 22")
        self.assertEqual(
            footer_root.get("aria-label"),
            "View all repositories on GitHub",
        )
        self.assertIn(
            "Showing 2 recently pushed public repositories",
            "".join(footer_root.itertext()),
        )
        self.assertIn("View all repositories", "".join(footer_root.itertext()))
        self.assertEqual(footer_root[0].tag, f"{{{projects.SVG_NS}}}rect")
        self.assertEqual(footer_root[0].get("width"), "860")
        self.assertEqual(footer_root[0].get("height"), "22")
        self.assertTrue(
            any(
                element.tag.endswith("path")
                and "M492 12.5 H500" in element.get("d", "")
                for element in footer_root
            )
        )
        card_one = outputs[self.project_assets / "project-1.svg"]
        self.assertIsNotNone(card_one)
        card_root = projects.ET.fromstring(card_one)
        self.assertEqual(card_root.get("viewBox"), "0 0 430 90")
        self.assertEqual(card_root[0].get("fill"), "#000000")
        header_root = projects.ET.fromstring(
            outputs[self.project_assets / "header.svg"]
        )
        self.assertNotIn("rx", header_root[0].attrib)
        self.assertEqual(footer_root[0].get("fill"), "#000000")
        self.assertNotIn("rx", footer_root[0].attrib)
        self.assertIn(b"\xe2\x80\xa6", card_one)
        self.assertIn(b"&lt;markup&gt; &amp; symbols", card_one)
        self.assertIn('href="https://github.com/rokith-dev/a-very-long-repository-name-that-must-be-truncated"', readme)
        self.assertIn('href="https://github.com/rokith-dev/no-language"', readme)
        self.assertIn("assets/projects/project-1.svg", readme)
        self.assertIn("assets/projects/project-2.svg", readme)
        self.assertNotIn("<table", readme)
        self.assertEqual(readme.count('width="50%"'), 2)
        self.assertEqual(readme.count("View all repositories"), 1)
        self.assertIn(
            f'<a href="{projects.REPOSITORIES_URL}">'
            f"{projects.PROJECTS_FOOTER_IMAGE}</a>",
            readme,
        )
        self.assertNotIn(
            f'<a href="{projects.REPOSITORIES_URL}">View all repositories</a>',
            readme,
        )
        self.assertTrue(readme.index("<!-- HERO -->") < readme.index(projects.README_START))
        self.assertTrue(readme.index(projects.README_END) < readme.index("<!-- NEXT -->"))

    def test_marked_readme_keeps_core_image_adjacent_to_projects(self) -> None:
        source = (
            f"<div>\n{projects.README_START}\nold projects\n"
            f"{projects.README_END}\n"
            '<img src="assets/github-core.svg" width="100%"/>\n</div>\n'
        )
        repositories = [repository("repo", "2026-12-30T00:00:00Z")]

        updated = projects.update_readme(
            source,
            projects.make_readme_block(repositories),
        )

        marker_end = updated.index(projects.README_END) + len(projects.README_END)
        self.assertTrue(
            updated.startswith('<img src="assets/github-core.svg"', marker_end)
        )

    def test_invalid_repository_url_is_rejected(self) -> None:
        invalid = repository("bad", "2026-12-30T00:00:00Z")
        invalid["html_url"] = "https://example.com/rokith-dev/bad"
        with self.assertRaises(projects.ProjectsError):
            projects.validate_repository(invalid)

    def test_api_failure_preserves_existing_readme_and_assets(self) -> None:
        original_readme = self.readme.read_bytes()
        existing_card = self.project_assets / "project-1.svg"
        existing_card.write_bytes(b"last known good card")
        with patch.object(sys, "argv", ["generate_projects.py"]):
            with patch.object(
                projects,
                "api_request",
                side_effect=projects.ProjectsError("simulated network failure"),
            ):
                with contextlib.redirect_stderr(io.StringIO()):
                    result = projects.main()
        self.assertEqual(result, 1)
        self.assertEqual(self.readme.read_bytes(), original_readme)
        self.assertEqual(existing_card.read_bytes(), b"last known good card")

    def test_repeated_generation_with_same_data_is_deterministic(self) -> None:
        repos = [repository("stable", "2026-12-30T00:00:00Z")]
        first, _ = projects.prepare_outputs(repos)
        second, _ = projects.prepare_outputs(repos)
        self.assertEqual(first, second)

    def test_fewer_than_six_repositories_removes_stale_card_outputs(self) -> None:
        repos = [repository("only-repository", "2026-12-30T00:00:00Z")]
        outputs, readme = projects.prepare_outputs(repos)
        self.assertIsNotNone(outputs[self.project_assets / "project-1.svg"])
        for index in range(2, 7):
            self.assertIsNone(outputs[self.project_assets / f"project-{index}.svg"])
            self.assertNotIn(f"assets/projects/project-{index}.svg", readme)
        self.assertIn("only-repository", readme)

    def test_rate_limit_error_does_not_expose_token(self) -> None:
        error = HTTPError(
            "https://api.github.com/users/rokith-dev/repos",
            403,
            "Forbidden",
            {"X-RateLimit-Remaining": "0"},
            None,
        )
        with patch.dict("os.environ", {"GITHUB_TOKEN": "do-not-print-this"}):
            with patch.object(projects, "urlopen", side_effect=error):
                with self.assertRaises(projects.ProjectsError) as raised:
                    projects.api_request(projects.API_ROOT)
        self.assertNotIn("do-not-print-this", str(raised.exception))

    def test_transaction_rolls_back_after_replacement_failure(self) -> None:
        first = self.project_assets / "header.svg"
        second = self.project_assets / "footer.svg"
        first.write_bytes(b"old header")
        second.write_bytes(b"old footer")
        original_replace = projects.os.replace
        replacements = 0

        def fail_second_replace(source, destination):
            nonlocal replacements
            replacements += 1
            if replacements == 2:
                raise OSError("injected replace failure")
            return original_replace(source, destination)

        with patch.object(projects.os, "replace", side_effect=fail_second_replace):
            with self.assertRaises(projects.ProjectsError):
                projects.install_transactionally(
                    {
                        first: b"new header",
                        second: b"new footer",
                    }
                )
        self.assertEqual(first.read_bytes(), b"old header")
        self.assertEqual(second.read_bytes(), b"old footer")


if __name__ == "__main__":
    unittest.main()
