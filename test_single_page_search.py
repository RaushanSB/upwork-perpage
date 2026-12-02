"""Automated regression tests for single-page Upwork search & automate flow."""

from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
from contextlib import asynccontextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import automate
import config
import search


def _job_url(jid: str, slug: str = "Test-Job") -> str:
    return f"https://www.upwork.com/jobs/{slug}_~{jid}/?referrer_url_path=/nx/search/jobs"


class FakeSearchPage:
    def __init__(
        self,
        *,
        card_links: list[str] | None = None,
        raw_html: str = "",
        body_text: str = "",
        final_url: str | None = None,
    ) -> None:
        self.card_links = card_links or []
        self.raw_html = raw_html
        self.body_text = body_text
        self.final_url = final_url
        self.url = ""
        self.goto_calls: list[str] = []
        self.closed = False
        self.eval_scripts: list[str] = []

    async def goto(self, url: str, **kwargs) -> None:
        self.goto_calls.append(url)
        self.url = self.final_url or url

    async def wait_for_load_state(self, *args, **kwargs) -> None:
        return None

    async def wait_for_selector(self, *args, **kwargs) -> None:
        return None

    async def evaluate(self, script: str, *args, **kwargs):
        self.eval_scripts.append(script)
        if "scrollTo" in script:
            raise AssertionError("Single-page mode must not scroll to load more results")
        return list(self.card_links)

    async def content(self) -> str:
        return self.raw_html

    async def inner_text(self, selector: str) -> str:
        return self.body_text

    async def close(self) -> None:
        self.closed = True


class SinglePageSearchTests(unittest.TestCase):
    def _run_search(self, url: str, page: FakeSearchPage, out_dir: Path) -> tuple[dict, str]:
        @asynccontextmanager
        async def fake_browser(**kwargs):
            class Ctx:
                async def new_page(self):
                    return page

            yield SimpleNamespace(context=Ctx(), browser_version="test")

        buf = io.StringIO()
        with (
            patch("browser.stealth_browser", fake_browser),
            patch("human.pause", self._async_noop),
            redirect_stdout(buf),
        ):
            stats = asyncio.run(search.search_scrape(url, out_root=out_dir))
        return stats, buf.getvalue()

    @staticmethod
    async def _async_noop(*args, **kwargs) -> None:
        return None

    def test_01_page2_per_page_50_max(self) -> None:
        links = [_job_url(f"022110000000000000{i:02d}") for i in range(65)]
        page = FakeSearchPage(card_links=links)
        with tempfile.TemporaryDirectory() as tmp:
            stats, out = self._run_search(
                "https://www.upwork.com/nx/search/jobs?q=python&page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["requested_page"], 2)
            self.assertEqual(stats["requested_per_page"], 50)
            self.assertEqual(stats["count"], 50)
            self.assertEqual(len(page.goto_calls), 1)
            self.assertTrue(page.closed)
            self.assertIn("[search] Mode: SINGLE PAGE ONLY", out)

    def test_02_page3_per_page_20_max(self) -> None:
        links = [_job_url(f"022120000000000000{i:02d}") for i in range(40)]
        page = FakeSearchPage(card_links=links)
        with tempfile.TemporaryDirectory() as tmp:
            stats, _ = self._run_search(
                "https://www.upwork.com/nx/search/jobs?q=python&page=3&per_page=20",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["requested_page"], 3)
            self.assertEqual(stats["count"], 20)

    def test_03_page7_per_page_10_max(self) -> None:
        links = [_job_url(f"022130000000000000{i:02d}") for i in range(25)]
        page = FakeSearchPage(card_links=links)
        with tempfile.TemporaryDirectory() as tmp:
            stats, _ = self._run_search(
                "https://www.upwork.com/nx/search/jobs?q=python&page=7&per_page=10",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["requested_page"], 7)
            self.assertEqual(stats["count"], 10)

    def test_04_missing_per_page_uses_default(self) -> None:
        req_page, req_per_page = search.parse_search_params(
            "https://www.upwork.com/nx/search/jobs?q=python&page=4"
        )
        self.assertEqual(req_page, 4)
        self.assertEqual(req_per_page, config.DEFAULT_SEARCH_PER_PAGE)

    def test_05_fewer_results_than_limit(self) -> None:
        links = [_job_url(f"022140000000000000{i:02d}") for i in range(37)]
        page = FakeSearchPage(card_links=links)
        with tempfile.TemporaryDirectory() as tmp:
            stats, _ = self._run_search(
                "https://www.upwork.com/nx/search/jobs?page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["count"], 37)

    def test_06_duplicate_job_links_deduped_by_id(self) -> None:
        links = [
            _job_url("02215000000000000001", "Slug-One"),
            "https://www.upwork.com/jobs/Different-Slug_~02215000000000000001/",
            _job_url("02215000000000000002", "Slug-Two"),
        ]
        res = search.filter_and_dedupe_job_urls(links, max_jobs=50)
        self.assertEqual(res["ids"], ["02215000000000000001", "02215000000000000002"])
        self.assertEqual(res["duplicates_removed"], 1)
        self.assertEqual(len(res["urls"]), 2)

    def test_07_freelancer_and_company_links_rejected(self) -> None:
        links = [
            "https://www.upwork.com/freelancers/~0123456789abcdef?referrer_url_path=/jobs/~02219999999999999999",
            "https://www.upwork.com/companies/~0123456789abcdef",
            "https://www.upwork.com/ab/messages/rooms/",
            _job_url("02216000000000000001"),
        ]
        res = search.filter_and_dedupe_job_urls(links, max_jobs=50)
        self.assertEqual(res["ids"], ["02216000000000000001"])
        self.assertEqual(res["invalid_rejected"], 3)

    def test_08_embedded_html_does_not_inflate_count(self) -> None:
        card_links = [_job_url(f"022170000000000000{i:02d}") for i in range(5)]
        embedded = " ".join(
            f"/jobs/Embedded_~02218000000000000{i:03d}" for i in range(200)
        )
        page = FakeSearchPage(card_links=card_links, raw_html=f"<html>{embedded}</html>")
        with tempfile.TemporaryDirectory() as tmp:
            stats, _ = self._run_search(
                "https://www.upwork.com/nx/search/jobs?page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["count"], 5)

    def test_09_and_10_no_next_load_more_or_page_increment(self) -> None:
        page = FakeSearchPage(card_links=[_job_url("02219000000000000001")])
        with (
            patch.object(search, "_click_load_more", side_effect=AssertionError("Load More called")),
            patch.object(search, "_click_next_page", side_effect=AssertionError("Next called")),
            patch.object(search, "_goto_next_page_param", side_effect=AssertionError("Page incremented")),
            tempfile.TemporaryDirectory() as tmp,
        ):
            stats, _ = self._run_search(
                "https://www.upwork.com/nx/search/jobs?page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["count"], 1)
            self.assertEqual(page.goto_calls, ["https://www.upwork.com/nx/search/jobs?page=2&per_page=50"])

    def test_11_empty_results_diagnostic(self) -> None:
        page = FakeSearchPage(card_links=[], body_text="There are no results that match your search.")
        with tempfile.TemporaryDirectory() as tmp:
            stats, out = self._run_search(
                "https://www.upwork.com/nx/search/jobs?page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertEqual(stats["count"], 0)
            self.assertIn("Diagnostic:", out)

    def test_12_13_14_search_identity_and_resume_isolation(self) -> None:
        u_p2 = "https://www.upwork.com/nx/search/jobs?q=python&page=2&per_page=50"
        u_p2_reordered = "https://www.upwork.com/nx/search/jobs?per_page=50&page=2&q=python"
        u_p3 = "https://www.upwork.com/nx/search/jobs?q=python&page=3&per_page=50"
        u_filter = "https://www.upwork.com/nx/search/jobs?q=rust&page=2&per_page=50"

        id_p2 = search.canonical_search_identity(u_p2)
        self.assertEqual(id_p2, search.canonical_search_identity(u_p2_reordered))
        self.assertNotEqual(id_p2, search.canonical_search_identity(u_p3))
        self.assertNotEqual(id_p2, search.canonical_search_identity(u_filter))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = root / "search-20260101-000000"
            stale.mkdir()
            (stale / "all-hrefs.txt").write_text(_job_url("02210000000000000099") + "\n", encoding="utf-8")

            p2_dir = root / "search-20260102-000000"
            p2_dir.mkdir()
            (p2_dir / "all-hrefs.txt").write_text(_job_url("02210000000000000002") + "\n", encoding="utf-8")
            (p2_dir / ".run-source.txt").write_text("search:" + id_p2, encoding="utf-8")

            self.assertEqual(automate._find_run_dir(root, "search:" + id_p2), p2_dir)
            self.assertIsNone(automate._find_run_dir(root, "search:" + search.canonical_search_identity(u_p3)))

    def test_15_stage2_receives_only_finalized_list(self) -> None:
        u_p2 = "https://www.upwork.com/nx/search/jobs?q=python&page=2&per_page=2"
        urls = [_job_url(f"0221950000000000000{i}") for i in range(2)]
        captured: dict = {}

        async def fake_search_scrape(url, **kwargs):
            run_dir = Path(kwargs["out_root"]) / "search-20261202-150000"
            run_dir.mkdir(parents=True, exist_ok=True)
            doc = run_dir / "all-hrefs.txt"
            doc.write_text("\n".join(urls) + "\n", encoding="utf-8")
            return {"run_dir": str(run_dir), "doc": str(doc), "count": len(urls)}

        async def fake_run_doc(doc_path, **kwargs):
            lines = [ln.strip() for ln in Path(doc_path).read_text(encoding="utf-8").splitlines() if ln.strip()]
            captured["lines"] = lines
            return {"saved": len(lines), "skipped_done": 0, "failed": 0}

        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(
                out=tmp, headless=False, proxy=None, retries=1, timeout=30,
                no_html=True, no_scroll=True, no_expand=True, no_warmup=True,
                verbose=False, no_profile=True, profile=".browser-profile",
                referer=None, crawl_max=0, skip=0,
            )
            with (
                patch("automate.start_run_log"),
                patch("browser.cdp_reachable", return_value=True),
                patch("browser.use_cdp_by_default", return_value=True),
                patch("search.search_scrape", fake_search_scrape),
                patch("search.run_doc", fake_run_doc),
            ):
                rc = automate.run_automate(args, u_p2)
            self.assertEqual(rc, 0)
            self.assertEqual(captured["lines"], urls)

    def test_16_redirect_detected_and_reported(self) -> None:
        page = FakeSearchPage(
            card_links=[],
            final_url="https://www.upwork.com/ab/account-security/login",
        )
        with tempfile.TemporaryDirectory() as tmp:
            stats, out = self._run_search(
                "https://www.upwork.com/nx/search/jobs?page=2&per_page=50",
                page,
                Path(tmp),
            )
            self.assertIsNotNone(stats["redirect_warning"])
            self.assertIn("REDIRECT DETECTED", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
