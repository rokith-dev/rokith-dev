from __future__ import annotations

import email.message
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

from scripts import generate_contributions, generate_github_core, generate_projects


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


class _FakeResponse:
    def __init__(self, payload: object, status: int = 200, headers: dict | None = None):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


def _http_error(code: int, headers: dict[str, str] | None = None) -> HTTPError:
    msg = email.message.Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return HTTPError("https://api.github.com/graphql", code, "err", msg, io.BytesIO(b""))


class AutomationHardeningTests(unittest.TestCase):
    def test_graphql_queries_omit_invalid_include_private_argument(self) -> None:
        for name, query in (
            ("github_core", generate_github_core.CONTRIBUTIONS_QUERY),
            ("contributions", generate_contributions.CONTRIBUTIONS_QUERY),
        ):
            with self.subTest(module=name):
                self.assertNotIn("includePrivateContributions", query)
                self.assertIn("contributionsCollection(", query)
                self.assertIn("hasAnyRestrictedContributions", query)
                self.assertIn("contributionCalendar", query)

    def test_graphql_request_retries_transient_503_and_succeeds(self) -> None:
        attempts = [
            _http_error(503),
            _FakeResponse({"data": {"user": {"createdAt": "2024-01-01T00:00:00Z"}}}),
        ]
        with (
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"}, clear=False),
            mock.patch.object(generate_github_core, "urlopen", side_effect=attempts) as open_mock,
            mock.patch.object(generate_github_core.time_module, "sleep") as sleep_mock,
        ):
            data = generate_github_core.graphql_request("query { viewer { login } }", {})
        self.assertEqual(data["user"]["createdAt"], "2024-01-01T00:00:00Z")
        self.assertEqual(open_mock.call_count, 2)
        sleep_mock.assert_called_once()

    def test_graphql_request_does_not_retry_401(self) -> None:
        with (
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"}, clear=False),
            mock.patch.object(
                generate_github_core, "urlopen", side_effect=_http_error(401)
            ) as open_mock,
            mock.patch.object(generate_github_core.time_module, "sleep") as sleep_mock,
        ):
            with self.assertRaises(generate_github_core.CoreError) as context:
                generate_github_core.graphql_request("query { viewer { login } }", {})
        self.assertEqual(open_mock.call_count, 1)
        sleep_mock.assert_not_called()
        self.assertNotIn("fake-token", str(context.exception))

    def test_projects_api_request_retries_transient_network_error(self) -> None:
        attempts = [
            URLError("temporary dns failure"),
            _FakeResponse([{"id": 1}]),
        ]
        with (
            mock.patch.object(generate_projects, "urlopen", side_effect=attempts) as open_mock,
            mock.patch.object(generate_projects.time, "sleep") as sleep_mock,
        ):
            data, _ = generate_projects.api_request(generate_projects.API_ROOT)
        self.assertEqual(data, [{"id": 1}])
        self.assertEqual(open_mock.call_count, 2)
        sleep_mock.assert_called_once()

    def test_projects_api_request_does_not_retry_exhausted_rate_limit(self) -> None:
        err = _http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"})
        with (
            mock.patch.object(generate_projects, "urlopen", side_effect=err) as open_mock,
            mock.patch.object(generate_projects.time, "sleep") as sleep_mock,
        ):
            with self.assertRaises(generate_projects.ProjectsError):
                generate_projects.api_request(generate_projects.API_ROOT)
        self.assertEqual(open_mock.call_count, 1)
        sleep_mock.assert_not_called()

    def test_workflows_are_hardened_and_staggered(self) -> None:
        expected_crons = {
            "update-projects.yml": 'cron: "5 * * * *"',
            "update-github-core.yml": 'cron: "15 * * * *"',
            "snake.yml": 'cron: "25 0 * * *"',
        }
        seen_crons: set[str] = set()
        for filename, cron in expected_crons.items():
            with self.subTest(workflow=filename):
                text = (WORKFLOWS / filename).read_text(encoding="utf-8")
                self.assertIn(cron, text)
                self.assertNotIn(cron, seen_crons)
                seen_crons.add(cron)
                self.assertIn("workflow_dispatch:", text)
                self.assertIn("contents: write", text)
                self.assertIn("timeout-minutes:", text)
                self.assertIn("concurrency:", text)
                self.assertIn("git rebase --abort", text)
                self.assertIn('python-version: "3.12"', text)
                self.assertIn("uses: actions/checkout@v5", text)
                self.assertIn("uses: actions/setup-python@v6", text)
                self.assertNotIn("cache: none", text)
                self.assertNotIn("cache: 'none'", text)
                self.assertNotIn('cache: "none"', text)
                self.assertNotIn("--force", text)


if __name__ == "__main__":
    unittest.main()
