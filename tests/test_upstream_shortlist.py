"""Offline tests for scripts/upstream_shortlist.py using a fake fetch function (no network)."""

import datetime as dt
import json
import unittest
from unittest import mock

from scripts import upstream_shortlist


def _coverage_doc():
    return {
        "targets": [
            {"label": "3.14 win-arm64"},
            {"label": "3.14t linux-x86_64"},
            {"label": "3.14 musl-aarch64"},
        ],
        "packages": [
            {
                "rank": 10,
                "name": "purepkg",
                "version": "1.0.0",
                "pure": True,
                "results": ["source", "source", "source"],
            },
            {
                "rank": 20,
                "name": "fast-lib",
                "version": "2.1.0",
                "pure": False,
                "results": ["source", "wheel", "wheel"],
            },
            {
                "rank": 30,
                "name": "old-lib",
                "version": "0.9.0",
                "pure": False,
                "results": ["wheel", "wheel", "source"],
            },
            {
                "rank": 40,
                "name": "claimed-lib",
                "version": "3.0.0",
                "pure": False,
                "results": ["wheel", "source", "wheel"],
            },
            {
                "rank": 50,
                "name": "gil-re-enabled",
                "version": "1.2.0",
                "pure": False,
                "results": ["wheel", "source", "wheel"],
            },
        ],
    }


def _builds_doc():
    return {
        "results": [
            # Pure-Python package must be dropped.
            {"name": "purepkg", "version": "1.0.0", "target": "3.14 win-arm64", "outcome": "built", "import": "ok", "gil": None, "date": "2026-11-28"},
            # Clean active candidate without a wheel on 3.14 win-arm64.
            {"name": "fast-lib", "version": "2.1.0", "target": "3.14 win-arm64", "outcome": "built", "import": "ok", "gil": None, "date": "2026-11-28"},
            # Inactive repo (> 6 months since last merged PR).
            {"name": "old-lib", "version": "0.9.0", "target": "3.14 musl-aarch64", "outcome": "built", "import": "ok", "gil": None, "date": "2026-11-28"},
            # Already has an open PR for free-threaded.
            {"name": "claimed-lib", "version": "3.0.0", "target": "3.14t linux-x86_64", "outcome": "built", "import": "ok", "gil": "kept-off", "date": "2026-11-28"},
            # Free-threaded build that re-enables the GIL must be skipped.
            {"name": "gil-re-enabled", "version": "1.2.0", "target": "3.14t linux-x86_64", "outcome": "built", "import": "ok", "gil": "re-enabled", "date": "2026-11-28"},
        ]
    }


class UpstreamShortlistTests(unittest.TestCase):
    def test_shortlist_drops_pure_and_marks_inactive_and_existing_pr(self):
        responses = {
            "https://pypi.org/pypi/fast-lib/2.1.0/json": (200, json.dumps({"info": {"project_urls": {"Source": "https://github.com/org/fast-lib"}}})),
            "https://pypi.org/pypi/old-lib/0.9.0/json": (200, json.dumps({"info": {"project_urls": {"Repository": "https://github.com/org/old-lib"}}})),
            "https://pypi.org/pypi/claimed-lib/3.0.0/json": (200, json.dumps({"info": {"home_page": "https://github.com/org/claimed-lib"}})),
        }

        def fake_fetch(url: str) -> tuple[int, str]:
            if url in responses:
                return responses[url]
            if "/repos/org/fast-lib/pulls?" in url:
                return 200, json.dumps([{"merged_at": None}, {"merged_at": "2026-11-20T10:00:00Z"}])
            if "/repos/org/old-lib/pulls?" in url:
                return 200, json.dumps([{"merged_at": "2025-12-01T10:00:00Z"}])
            if "/repos/org/claimed-lib/pulls?" in url:
                return 200, json.dumps([{"merged_at": "2026-11-25T10:00:00Z"}])
            if "repo%3Aorg%2Fclaimed-lib" in url and "is%3Aopen" in url:
                return 200, json.dumps({
                    "items": [{"number": 99, "title": "Add free-threaded wheels", "html_url": "https://github.com/org/claimed-lib/pull/99", "pull_request": {}}]
                })
            if "is%3Aopen" in url:
                return 200, json.dumps({"items": []})
            raise AssertionError(f"Unexpected URL: {url}")

        result = upstream_shortlist.build_shortlist(
            _builds_doc(),
            _coverage_doc(),
            fetch=fake_fetch,
            today=dt.date(2026, 11, 30),
        )
        names = [c["name"] for c in result["candidates"]]
        self.assertEqual(names, ["fast-lib", "old-lib", "claimed-lib"])
        self.assertNotIn("purepkg", names)
        self.assertNotIn("gil-re-enabled", names)

        fast, old, claimed = result["candidates"]
        self.assertFalse(fast["blocked"])
        self.assertEqual(fast["repo"], "org/fast-lib")
        self.assertEqual(fast["last_merged_pr"], "2026-11-20")

        self.assertTrue(old["blocked"])
        self.assertIn("inactive more than 6 months", old["reason"])

        self.assertTrue(claimed["blocked"])
        self.assertIn("existing PR #99", claimed["reason"])
        self.assertEqual(result["ready_count"], 1)

    def test_default_fetch_sends_token_to_github_only_and_uses_timeout(self):
        seen = []

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n):
                return b"{}"

        def fake_urlopen(req, timeout=None):
            seen.append((req.full_url, dict(req.header_items()), timeout))
            return FakeResp()

        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "tok-secret"}, clear=False):
            upstream_shortlist.default_fetch("https://api.github.com/search/issues?q=x", opener=fake_urlopen)
            upstream_shortlist.default_fetch("https://pypi.org/pypi/fast-lib/json", opener=fake_urlopen)

        self.assertEqual(seen[0][1].get("Authorization"), "Bearer tok-secret")
        self.assertIsNone(seen[1][1].get("Authorization"))
        self.assertEqual(seen[0][2], upstream_shortlist.TIMEOUT)

    def test_default_fetch_returns_422_without_raising(self):
        import urllib.error

        def fail_422(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 422, "Unprocessable Entity", hdrs=None, fp=None)

        status, body = upstream_shortlist.default_fetch(
            "https://api.github.com/search/issues?q=repo%3Aorg%2Fpkg",
            token="",
            opener=fail_422,
        )
        self.assertEqual((status, body), (422, ""))


    def _evaluate(self, fake_fetch):
        return upstream_shortlist.evaluate_candidate(
            {"name": "fast-lib", "version": "2.1.0", "target": "3.14t linux-x86_64"},
            fetch=fake_fetch,
            today=dt.date(2026, 11, 30),
            pypi_cache={},
            merged_cache={},
            existing_cache={},
        )

    def test_failed_search_blocks_instead_of_reading_as_no_existing_pr(self):
        def fake_fetch(url):
            if url.startswith("https://pypi.org/"):
                return 200, json.dumps({"info": {"project_urls": {"Source": "https://github.com/org/fast-lib"}}})
            if "/pulls?" in url:
                return 200, json.dumps([{"merged_at": "2026-11-20T10:00:00Z"}])
            return 422, ""

        result = self._evaluate(fake_fetch)
        self.assertTrue(result["blocked"])
        self.assertIn("couldn't search", result["reason"])

    def test_ambiguous_pypi_repo_is_not_guessed(self):
        def fake_fetch(url):
            if url.startswith("https://pypi.org/"):
                return 200, json.dumps({"info": {"project_urls": {
                    "Source": "https://github.com/org/fast-lib", "Repository": "https://github.com/other/fork"}}})
            raise AssertionError(f"Unexpected URL: {url}")

        result = self._evaluate(fake_fetch)
        self.assertIsNone(result["repo"])
        self.assertTrue(result["blocked"])

    def test_pypi_error_is_reported_as_such(self):
        result = self._evaluate(lambda url: (404, ""))
        self.assertIn("PyPI lookup failed (HTTP 404)", result["reason"])

    def test_retry_delay_uses_rate_limit_reset(self):
        with mock.patch.object(upstream_shortlist.time, "time", return_value=1000.0):
            self.assertEqual(upstream_shortlist._retry_delay({"x-ratelimit-reset": "1010"}, 0), 11)
        self.assertEqual(upstream_shortlist._retry_delay({"Retry-After": "5"}, 0), 5)
        self.assertEqual(upstream_shortlist._retry_delay(None, 1), 30)

if __name__ == "__main__":
    unittest.main()
