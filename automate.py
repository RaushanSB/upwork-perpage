"""Option 5/6 — Automate: search → clean hrefs → scrape all (scrape-only).

No Gemini / Serper. Output is search-*/job-N/{page.txt, client.json, md/}.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from logutil import start_run_log


def _find_run_dir(out_root: Path, run_key: str) -> Path | None:
    """Newest output/search-* folder from an earlier run of this same input."""
    for d in sorted(Path(out_root).glob("search-*"), reverse=True):
        try:
            if not d.is_dir():
                continue
            marker = d / ".run-source.txt"
            if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != run_key:
                continue
            lst = d / "all-hrefs.txt"
            if lst.is_file() and lst.read_text(encoding="utf-8").strip():
                return d
        except Exception:
            continue
    return None


def run_automate(args, search_url: str, threaded: bool = False) -> int:
    import search as search_mod
    from cleanhref import clean_href_file

    start_run_log("automate")

    print("\n" + "=" * 60)
    print("  AUTOMATE — scrape only: option 2 -> 4 -> 3")
    print("  Chrome CDP (like leads-gen) — run ./launch-chrome.sh first")
    print("=" * 60)
    if threaded:
        print("  MODE   : THREADED (two scrapers — odd / even jobs)")
    print(f"  search url : {search_url}")
    from browser import cdp_reachable, default_cdp_url, use_cdp_by_default
    if use_cdp_by_default() and not cdp_reachable():
        print(f"\n!!  No Chrome on {default_cdp_url()}")
        print("    Start it first:  ./launch-chrome.sh")
        print("    Log into Upwork there, leave it open, then re-run.\n")
        return 1

    profile_dir = None if getattr(args, "no_profile", False) else getattr(args, "profile", None)

    src = search_url.strip()
    if len(src) >= 2 and src[0] == src[-1] and src[0] in "\"'":
        src = src[1:-1].strip()
    src_path = Path(src).expanduser()
    src_is_file = src_path.is_file()

    if src_is_file:
        src_resolved = src_path.resolve()
        run_key = "href:" + str(src_resolved)
        parent = src_resolved.parent
        if parent.name.startswith("search-"):
            run_dir = parent
        else:
            run_dir = (_find_run_dir(Path(args.out), run_key)
                       or search_mod.search_run_dir(Path(args.out)))
        hrefs_path = run_dir / "all-hrefs.txt"
        if not hrefs_path.is_file() or not hrefs_path.read_text(encoding="utf-8").strip():
            if src_resolved != hrefs_path.resolve():
                hrefs_path.write_text(src_resolved.read_text(encoding="utf-8"), encoding="utf-8")
        (run_dir / ".run-source.txt").write_text(run_key, encoding="utf-8")
        print("\n[auto 1/3] href file given — search step skipped", flush=True)
        print(f"[auto 1/3] job list: {hrefs_path}", flush=True)
    else:
        run_key = "search:" + search_mod.canonical_search_identity(search_url)
        prev = _find_run_dir(Path(args.out), run_key)
        if prev is not None:
            run_dir = prev
            hrefs_path = prev / "all-hrefs.txt"
            print("\n[auto 1/3] resume: matching search list already collected", flush=True)
            print(f"[auto 1/3] continuing in {run_dir}", flush=True)
        else:
            print("\n[auto 1/3] Job scrape — collecting hrefs ...", flush=True)
            stats = asyncio.run(search_mod.search_scrape(
                search_url,
                out_root=args.out,
                headless=getattr(args, "headless", False),
                proxy=getattr(args, "proxy", None),
                profile_dir=profile_dir,
                verbose=getattr(args, "verbose", False),
            ))
            run_dir = Path(stats["run_dir"])
            hrefs_path = Path(stats["doc"])
            (run_dir / ".run-source.txt").write_text(run_key, encoding="utf-8")
            print(f"[auto 1/3] ✓ hrefs written: {hrefs_path}", flush=True)

    if src_is_file:
        print("\n[auto 2/3] Cleaning href — skipped (using existing href file)", flush=True)
        urls = [ln.strip() for ln in hrefs_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    else:
        print("\n[auto 2/3] Validating finalized job URLs ...", flush=True)
        raw_urls = [ln.strip() for ln in hrefs_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        _, req_per_page = search_mod.parse_search_params(search_url)
        validated = search_mod.filter_and_dedupe_job_urls(raw_urls, max_jobs=req_per_page)
        urls = validated["urls"]
        if not urls:
            print("[auto] ✗ 0 valid job URLs after validation — STOP.", file=sys.stderr)
            return 1
        if urls != raw_urls:
            hrefs_path.write_text("\n".join(urls) + "\n", encoding="utf-8")
    total = len(urls)
    skip_n = max(0, int(getattr(args, "skip", 0) or 0))
    scheduled = max(0, total - skip_n)
    print(f"[auto 2/3] ✓ {total} job link(s)", flush=True)
    print(f"[automate] Stage 2 scheduled jobs: {scheduled}", flush=True)

    print(f"\n[auto 3/3] Scrape from doc — {total} job(s)", flush=True)
    print(f"[auto 3/3] output: {run_dir}/job-N/", flush=True)

    stats3 = asyncio.run(search_mod.run_doc(
        hrefs_path,
        threaded=threaded,
        skip=getattr(args, "skip", 0),
        out_root=args.out,
        headless=getattr(args, "headless", False),
        proxy=getattr(args, "proxy", None),
        profile_dir=profile_dir,
        retries=getattr(args, "retries", 3),
        timeout_ms=getattr(args, "timeout", 60) * 1000,
        include_html=not getattr(args, "no_html", False),
        do_scroll=not getattr(args, "no_scroll", False),
        do_expand=not getattr(args, "no_expand", False),
        do_warmup=not getattr(args, "no_warmup", False),
        verbose=getattr(args, "verbose", False),
        referer=getattr(args, "referer", None),
        crawl_max=getattr(args, "crawl_max", None),  # None → config.CLIENT_JOBS_MAX
    ))

    print("\n" + "=" * 60)
    print("  AUTOMATE — SCRAPE DONE")
    print("=" * 60)
    print(f"  scraped : {stats3.get('saved', 0)} saved, "
          f"{stats3.get('skipped_done', 0)} skipped, {stats3.get('failed', 0)} failed")
    print(f"  folders : {run_dir}/job-N/  (page.txt + client.json)")
    return 0 if stats3.get("failed", 0) == 0 else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Automate: search -> clean hrefs -> scrape all (scrape-only)",
    )
    p.add_argument("search_url", nargs="?", default=None,
                   help="filtered Upwork SEARCH url (or href file with --threaded via menu)")
    p.add_argument("--out", default="output", help="output root directory")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--proxy", default=None)
    p.add_argument("--retries", type=int, default=3)
    p.add_argument("--timeout", type=int, default=60)
    p.add_argument("--no-html", action="store_true")
    p.add_argument("--no-scroll", action="store_true")
    p.add_argument("--no-expand", action="store_true")
    p.add_argument("--no-warmup", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--no-profile", action="store_true")
    p.add_argument("--profile", default=".browser-profile")
    p.add_argument("--referer", default=None)
    p.add_argument("--crawl-max", type=int, default=None)
    p.add_argument("--skip", type=int, default=0, help="skip the first N URLs when scraping an href file")
    return p


if __name__ == "__main__":
    try:
        _args = build_parser().parse_args()
        if not _args.search_url:
            build_parser().error("search_url is required")
        sys.exit(run_automate(_args, _args.search_url))
    except KeyboardInterrupt:
        print("\nstopped — already-scraped job folders are on disk (re-run resumes)")
        sys.exit(130)
