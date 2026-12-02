"""Phase 3 — Search Scraper.

Two new jobs on top of the existing engine (which is NOT touched):

  * Job scrape  — open a filtered Upwork search like a human, turn pages through
    ALL results, collect ONLY the job IDs, and write them to a doc
    (job-ids.txt — strictly one URL per line). No job pages are opened.

  * Scrape from doc — read that doc top to bottom and treat EVERY URL as its
    own hub: FULL scrape + ALL reviews + the hub-and-spoke client crawl
    (the complete existing engine). Random 15-22.5s pause between doc jobs.
    Output is ADD-ONLY: a finished job's folders are never deleted; already
    done jobs are skipped from memory so the same doc can be re-run safely.
"""

from __future__ import annotations

import asyncio
import random
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from playwright.async_api import Page

import human
from crawler import job_key, load_state

# job links look like:
#   /jobs/~0221...
#   /jobs/Title-Slug_~0221...          (current search-card form)
#   /nx/search/jobs/details/~0221...   (slider form)
# Freelancer/profile paths must NEVER count — query strings are ignored because
# we match the RESOLVED PATHNAME only (the ?referrer_url_path=/jobs/~ trap).
_JOB_PATH_RE = re.compile(r"/jobs/(?:details/)?(?:[^/?]*_)?~(\d{8,})")
_NON_JOB_PATH_RE = re.compile(r"/(freelancers|companies|agency|apps|ab)/")
_LOAD_MORE_RE = re.compile(
    r"^(load|show|see|view)\s+more(\s+jobs)?(\s*\(\d+\))?$|^more jobs$",
    re.I,
)


def default_per_page() -> int:
    try:
        import config as _cfg
        val = int(getattr(_cfg, "DEFAULT_SEARCH_PER_PAGE", 50) or 50)
        return max(1, val)
    except Exception:
        return 50


def parse_search_params(search_url: str) -> Tuple[Optional[int], int]:
    """Return (requested_page, requested_per_page) from a search URL."""
    qs = parse_qs(urlsplit(search_url.strip()).query, keep_blank_values=True)
    page_num: Optional[int] = None
    if "page" in qs and qs["page"]:
        try:
            p = int(qs["page"][0])
            if p >= 1:
                page_num = p
        except (TypeError, ValueError):
            pass
    per_page = default_per_page()
    if "per_page" in qs and qs["per_page"]:
        try:
            pp = int(qs["per_page"][0])
            if pp >= 1:
                per_page = pp
        except (TypeError, ValueError):
            pass
    return page_num, per_page


def canonical_search_identity(search_url: str) -> str:
    """Normalize a search URL while preserving all result-defining parameters."""
    parts = urlsplit(search_url.strip())
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    qs = parse_qs(parts.query, keep_blank_values=True)
    pairs: list[tuple[str, str]] = []
    for k in sorted(qs.keys()):
        for v in sorted(qs[k]):
            pairs.append((k, v))
    query = urlencode(pairs, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def check_search_redirect(requested_url: str, actual_url: str) -> Optional[str]:
    """Detect if the browser was redirected away from the requested search page."""
    if not actual_url:
        return None
    req = urlsplit(requested_url.strip())
    act = urlsplit(actual_url.strip())
    req_path = req.path.rstrip("/") or "/"
    act_path = act.path.rstrip("/") or "/"
    if req.netloc.lower() != act.netloc.lower() or req_path != act_path:
        return f"redirected path from {req_path} to {act_path}"
    req_qs = parse_qs(req.query, keep_blank_values=True)
    act_qs = parse_qs(act.query, keep_blank_values=True)
    req_page = req_qs.get("page", [None])[0]
    act_page = act_qs.get("page", [None])[0]
    if req_page != act_page:
        return f"redirected page parameter from page={req_page} to page={act_page}"
    return None


def extract_job_id(url: str) -> Optional[str]:
    """Extract canonical Upwork job ID from a job URL's pathname only."""
    try:
        path = urlsplit(url.strip()).path
    except Exception:
        return None
    if not path or _NON_JOB_PATH_RE.search(path):
        return None
    m = _JOB_PATH_RE.search(path)
    return m.group(1) if m else None


def filter_and_dedupe_job_urls(
    raw_urls: Sequence[str],
    *,
    max_jobs: Optional[int] = None,
) -> dict:
    """Filter to valid job-card URLs, dedupe by canonical job ID, cap at max_jobs."""
    unique_urls: list[str] = []
    unique_ids: list[str] = []
    seen_ids: set[str] = set()
    duplicates_removed = 0
    invalid_rejected = 0

    for raw in raw_urls:
        u = (raw or "").strip()
        if not u:
            continue
        jid = extract_job_id(u)
        if not jid:
            invalid_rejected += 1
            continue
        if jid in seen_ids:
            duplicates_removed += 1
            continue
        seen_ids.add(jid)
        unique_ids.append(jid)
        unique_urls.append(u)
        if max_jobs is not None and len(unique_urls) >= max_jobs:
            break

    return {
        "urls": unique_urls,
        "ids": unique_ids,
        "duplicates_removed": duplicates_removed,
        "invalid_rejected": invalid_rejected,
    }


# ---------------------------------------------------------------------------
# job-ID collection (search/results pages only — IDs and nothing else)
# ---------------------------------------------------------------------------

async def _ids_on_page(page: Page) -> list[str]:
    """Job IDs from the current page: every job-card link AND a raw-HTML/JSON
    scan (the new nx search can render cards without plain anchors)."""
    out: list[str] = []

    # (a) visible anchors — true reading order
    try:
        paths = await page.evaluate(
            """() => Array.from(document.querySelectorAll('a[href]')).map(a => {
                   try { return new URL(a.getAttribute('href'), location.href).pathname; }
                   catch { return ''; }
               })"""
        )
    except Exception:
        paths = []
    for p in paths or []:
        if not p or _NON_JOB_PATH_RE.search(p):
            continue
        m = _JOB_PATH_RE.search(p)
        if m:
            out.append(m.group(1))

    # (b) raw page HTML + hydration JSON — freelancer/company strings masked
    #     first so the ?referrer_url_path=/jobs/~ trap can never leak in
    try:
        html = await page.content()
    except Exception:
        html = ""
    if html:
        masked = re.sub(r"freelancers/[^\"'\s<>]*", "", html)
        masked = re.sub(r"(companies|agency|apps)/[^\"'\s<>]*", "", masked)
        masked = re.sub(r"referrer_url_path=[^\"'\s<>]*", "", masked)
        for m in re.finditer(r"/jobs/(?:details/)?(?:[^/\"'\s?]*_)?~(\d{8,})", masked):
            out.append(m.group(1))
    return out


def _dedupe(seq: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


async def _click_load_more(page: Page) -> bool:
    """Click a visible 'Load more / Show more jobs' control if present."""
    try:
        els = await page.query_selector_all("a, button")
    except Exception:
        return False
    for el in els[:500]:
        try:
            if not await el.is_visible():
                continue
            t = ((await el.inner_text()) or "").strip()
        except Exception:
            continue
        if _LOAD_MORE_RE.match(t):
            if await human.safe_click(el, page):
                return True
    return False


async def _click_next_page(page: Page) -> bool:
    """Click pagination 'Next' if present (classic pagination searches)."""
    for sel in ("a[rel='next']", "a[aria-label='Next']", "a[aria-label*='Next ']", "a[title='Next']"):
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible() and await human.safe_click(el, page):
                await _settle(page)
                return True
        except Exception:
            continue
    try:
        els = await page.query_selector_all("a, button")
    except Exception:
        return False
    for el in els[-100:]:  # pagination lives at the bottom
        try:
            if not await el.is_visible():
                continue
            t = ((await el.inner_text()) or "").strip().lower()
        except Exception:
            continue
        if t == "next" or t.startswith("next "):
            if await human.safe_click(el, page):
                await _settle(page)
                return True
    return False


async def _settle(page: Page) -> None:
    await human.pause(1.2, 2.4)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15_000)
    except Exception:
        pass
    try:
        # bonus only — analytics-heavy pages never go network-idle
        await page.wait_for_load_state("networkidle", timeout=8_000)
    except Exception:
        pass


async def _goto_next_page_param(page: Page) -> bool:
    """Last resort for ?page=N searches: open page N+1."""
    m = re.search(r"([?&])page=(\d+)", page.url or "")
    if not m:
        return False
    nxt = int(m.group(2)) + 1
    new_url = re.sub(r"([?&])page=\d+", f"{m.group(1)}page={nxt}", page.url, count=1)
    if new_url == (page.url or ""):
        return False
    try:
        await page.goto(new_url, timeout=60_000, wait_until="domcontentloaded")
    except Exception:
        return False
    await _settle(page)
    return True


async def _harvest_hrefs(page: Page) -> list[str]:
    """Every <a href> on the page, resolved, in reading order."""
    try:
        return await page.evaluate(
            """() => Array.from(document.querySelectorAll('a[href]'))
                       .map(a => { try { return a.href; } catch (e) { return ''; } })
                       .filter(Boolean)"""
        ) or []
    except Exception:
        return []


async def _extract_job_card_links(page: Page) -> list[str]:
    """Extract resolved <a href> URLs from rendered job-result cards only.

    Never scans raw page HTML or hydration JSON, and ignores nav/header/footer.
    """
    try:
        return await page.evaluate(
            """() => {
                const cardSelectors = [
                    'article[data-test="JobTile"]',
                    '[data-test="job-tile-list"] article',
                    'section[data-test="JobsList"] article',
                    '[data-ev-label="search_results_impression"]',
                    'main article'
                ];
                let cards = [];
                for (const sel of cardSelectors) {
                    const found = Array.from(document.querySelectorAll(sel));
                    if (found.length) { cards = found; break; }
                }
                const isVisible = (el) => {
                    if (!el) return false;
                    const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    if (st && (st.display === 'none' || st.visibility === 'hidden')) return false;
                    return true;
                };
                const out = [];
                if (cards.length) {
                    for (const card of cards) {
                        if (!isVisible(card)) continue;
                        for (const a of Array.from(card.querySelectorAll('a[href]'))) {
                            if (!isVisible(a)) continue;
                            try {
                                const raw = a.getAttribute('href') || '';
                                out.push(new URL(raw, location.href).href);
                            } catch {}
                        }
                    }
                    return out;
                }
                const root = document.querySelector('main') || document.body;
                if (!root) return out;
                for (const a of Array.from(root.querySelectorAll('a[href]'))) {
                    if (a.closest && a.closest('nav, header, footer')) continue;
                    if (!isVisible(a)) continue;
                    try {
                        const raw = a.getAttribute('href') || '';
                        out.push(new URL(raw, location.href).href);
                    } catch {}
                }
                return out;
            }"""
        ) or []
    except Exception:
        return []


async def collect_single_page_jobs(
    page: Page,
    *,
    max_jobs: Optional[int] = None,
    verbose: bool = False,
) -> dict:
    """Strictly single-page extraction from rendered job cards (no pagination/scroll)."""
    print("[search] Waiting for current-page job cards...", flush=True)
    try:
        await page.wait_for_selector(
            "article[data-test='JobTile'], [data-test='job-tile-list'], "
            "a[href*='/jobs/~'], a[href*='jobs/details/']",
            timeout=25_000,
        )
    except Exception:
        pass

    raw_links = await _extract_job_card_links(page)
    filtered = filter_and_dedupe_job_urls(raw_links, max_jobs=max_jobs)
    if verbose:
        print(
            f"[search] card links raw={len(raw_links)}, unique={len(filtered['urls'])}, "
            f"dups={filtered['duplicates_removed']}, rejected={filtered['invalid_rejected']}",
            flush=True,
        )
    return filtered


async def collect_job_ids(
    page: Page,
    *,
    verbose: bool = False,
    hrefs_out: Optional[list] = None,
    single_page: bool = True,
    max_jobs: Optional[int] = None,
) -> list[str]:
    """Harvest job IDs from a search/results page.

    By default (single_page=True), strictly extracts rendered job-result cards
    from the current page only, with no pagination, no Load More, and no scrolling.
    """
    if single_page:
        res = await collect_single_page_jobs(page, max_jobs=max_jobs, verbose=verbose)
        if hrefs_out is not None:
            hrefs_out.extend(res["urls"])
        return res["ids"]

    ids: list[str] = []
    seen: set[str] = set()

    def _add(new: Sequence[str]) -> int:
        got = 0
        for jid in new:
            if jid not in seen:
                seen.add(jid)
                ids.append(jid)
                got += 1
        return got

    # cards can mount late (hydration) — wait like a human watching the page
    try:
        await page.wait_for_selector(
            "a[href*='/jobs/~'], a[href*='jobs/details/'], a[href*='/nx/jobs/']",
            timeout=25_000,
        )
    except Exception:
        pass

    quiet = 0
    for _round in range(1, 501):
        before = len(ids)
        _add(_dedupe(await _ids_on_page(page)))
        if hrefs_out is not None:
            have = set(hrefs_out)
            for h in await _harvest_hrefs(page):
                if h not in have:
                    have.add(h)
                    hrefs_out.append(h)
        if verbose:
            print(f"    [search] round {_round}: {len(ids)} job IDs so far", flush=True)
        if len(ids) > before:
            quiet = 0
        else:
            quiet += 1
            if quiet >= 4:
                break  # results exhausted
        await human.slow_scan(page, max_seconds=6)
        await human.pause(1.0, 2.0)

        if await _click_load_more(page):
            await human.pause(1.5, 3.0)
            continue
        if await _click_next_page(page):
            continue
        # infinite scroll: nudge the bottom, next round harvests what appeared
        try:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        except Exception:
            pass
        await human.pause(1.5, 2.5)
        if quiet >= 2 and await _goto_next_page_param(page):
            continue

    return ids


# ---------------------------------------------------------------------------
# the doc (strictly one URL per line)
# ---------------------------------------------------------------------------

def search_run_dir(out_root: Path) -> Path:
    """output/search-<YYYYMMDD-HHMMSS>/ — named with the date and time."""
    d = Path(out_root) / ("search-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_doc(doc_path: str | Path) -> list[str]:
    """Read a job-ids doc: strictly http(s) URLs, one per line. Hand-written OK."""
    urls: list[str] = []
    text = Path(doc_path).expanduser().read_text(encoding="utf-8")
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if not line.lower().startswith(("http://", "https://", "file://")):
            raise ValueError(
                f"{doc_path} line {lineno} is not a URL: {line!r} "
                f"(the doc must contain strictly one URL per line)"
            )
        urls.append(line)
    return urls


# ---------------------------------------------------------------------------
# the doc runner (each URL = a full hub; add-only; memory-skip; 15-22.5s pauses)
# ---------------------------------------------------------------------------

def _doc_pause_default() -> Tuple[float, float]:
    try:
        import config as _cfg
        p = getattr(_cfg, "DOC_PAUSE_SECONDS", None)
        if isinstance(p, (tuple, list)) and len(p) >= 2:
            return (float(p[0]), float(p[1]))
    except Exception:
        pass
    return (15.0, 22.5)


def _hub_folder_complete(run_dir: Path, i: int) -> bool:
    """True only when phase-1 + phase-2 finished (page.txt + client.json).

    Memory alone is not enough: crawl marks the hub 'phase1' before phase-2
    ends, so a killed mid-crawl job would otherwise be skipped forever.
    """
    d = Path(run_dir) / f"job-{i}"
    return (d / "page.txt").is_file() and (d / "client.json").is_file()


def _job_timeout_seconds() -> float:
    try:
        import config as _cfg
        return max(0.0, float(getattr(_cfg, "SCRAPE_JOB_TIMEOUT_SECONDS", 600) or 0))
    except Exception:
        return 600.0


async def _scrape_url_with_timeout(scrape_url, url: str, job_dir: Path, **kwargs) -> dict:
    """Run scrape_url; abort after SCRAPE_JOB_TIMEOUT_SECONDS if set.

    Uses race_timeout (close pages + cancel) instead of bare asyncio.wait_for,
    which on Py3.9 waits until cancel completes — and CancelledError used to
    be swallowed inside the crawl, so "600s" could mean an hour.

    On timeout: if page.txt exists, write a stub client.json so analysis can
    still run and the next resume skips this hub.
    """
    timeout = _job_timeout_seconds()
    try:
        from scraper import race_timeout
        return await race_timeout(
            scrape_url(url, out_root=job_dir, **kwargs),
            timeout,
        )
    except asyncio.TimeoutError:
        note = f"whole-job timed out after {timeout:.0f}s"
        print(f"[doc] ⏱ TIMEOUT ({timeout:.0f}s) — {url}", flush=True)
        page_txt = job_dir / "page.txt"
        if page_txt.is_file() and not (job_dir / "client.json").is_file():
            try:
                from scraper import _ensure_minimal_client_json
                _ensure_minimal_client_json(
                    job_dir, url, "", note=note,
                )
                print(f"[doc]   stub client.json written → analysis can still run",
                      flush=True)
            except Exception as e:
                print(f"[doc]   could not write stub client.json: {e}", flush=True)
        return {"ok": False, "error": note, "timed_out": True, "files": {"dir": str(job_dir)}}


async def run_doc(
    doc_path: str | Path,
    *,
    out_root: str | Path = "output",
    headless: bool = False,
    verbose: bool = False,
    pause: Tuple[float, float] | None = None,
    threaded: bool = False,
    threaded_gap: float = 23.0,
    skip: int = 0,
    **scrape_kwargs,
) -> dict:
    """Feed the doc to the full engine, one URL at a time.

    Every URL is treated as its own hub (FULL scrape + ALL reviews + the
    client crawl - 'stop only at the end of the hub list'). Output goes to
    job-N/ folders and is ADD-ONLY. Already-done jobs are skipped from
    memory, so the same doc can be re-run to resume after a stop.

    threaded=True (menu option 6, "Threaded search automation"): TWO scrapers
    run at the same time - scraper A takes the odd jobs (1, 3, 5, ...),
    scraper B the even jobs (2, 4, 6, ...). Strict split (a scraper never
    touches the other side's jobs), scraper B starts `threaded_gap` seconds
    after scraper A, and everything else (job-N folders, pauses, writing,
    resume, stats) is identical to the normal mode. Each scraper runs in
    its OWN browser window (scraper B gets its own copy of the login
    profile, refreshed at the start of every threaded run) - Chrome cannot
    run two windows on one profile.
    """
    if pause is None:
        pause = _doc_pause_default()
    try:
        import config as _cfg
        if bool(getattr(_cfg, "SCRAPE_FAST", False)):
            print(
                f"[doc] SCRAPE_FAST on — hub pause {pause[0]:.0f}–{pause[1]:.0f}s, "
                f"shorter scroll/expand/reviews",
                flush=True,
            )
        jt = _job_timeout_seconds()
        p2 = float(getattr(_cfg, "PHASE2_TIMEOUT_SECONDS", 0) or 0)
        if jt or p2:
            parts = []
            if jt:
                parts.append(f"job≤{jt:.0f}s")
            if p2:
                parts.append(f"phase2≤{p2:.0f}s")
            print(f"[doc] hang timeouts: {', '.join(parts)}", flush=True)
        try:
            from scraper import _client_jobs_max
            _cjm = _client_jobs_max(None)
            if _cjm:
                print(f"[doc] client other-jobs cap: {_cjm} per hub", flush=True)
        except Exception:
            pass
    except Exception:
        pass
    import shutil
    import scraper as scraper_mod  # lazy - avoids an import cycle
    scrape_url = scraper_mod.scrape_url

    def _clone_profile(src: Path, dst: Path) -> bool:
        """Copy a browser profile so the second browser starts logged-in too.
        Caches and lock files are skipped. Never raises."""
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        ignore = shutil.ignore_patterns(
            "Cache", "Code Cache", "GPUCache", "GrShaderCache", "ShaderCache",
            "DawnCache", "Crashpad", "Crash Reports",
            "SingletonLock", "SingletonSocket", "SingletonCookie",
            "lockfile", "LOCK", "LOCKFILE",
        )
        try:
            shutil.copytree(src, dst, ignore=ignore)
            return True
        except Exception as e:  # noqa: BLE001 - the run continues either way
            print(f"[doc] ⚠ could not copy the browser profile to {dst}: {e}", flush=True)
            try:
                dst.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
            return False

    urls = load_doc(doc_path)
    total = len(urls)
    skip_n = max(0, int(skip or 0))
    indexed_jobs = list(enumerate(urls, 1))[skip_n:]
    doc_p = Path(doc_path).expanduser().resolve()
    parent = doc_p.parent
    # job-N folders live under the doc's own search folder (or a fresh one)
    run_dir = parent if parent.name.startswith("search-") else search_run_dir(Path(out_root))

    stats = {
        "doc": str(doc_p),
        "run_dir": str(run_dir),
        "total": total,
        "saved": 0,
        "skipped_done": 0,
        "failed": 0,
        "jobs": [],
    }
    print(f"[doc] {total} job(s) in {doc_p}", flush=True)
    if skip_n > 0:
        remaining = len(indexed_jobs)
        start_pos = skip_n + 1 if remaining > 0 else total
        print(f"[resume] Skipping first {skip_n} URLs", flush=True)
        print(f"[resume] Remaining jobs to process: {remaining}", flush=True)
        if remaining > 0:
            print(f"[resume] Starting at job {start_pos} of {total}", flush=True)
    # None / missing → config.CLIENT_JOBS_MAX (default 5). 0 = no cap.
    _raw_crawl = scrape_kwargs.pop("crawl_max", None)
    try:
        from scraper import _client_jobs_max
        crawl_max = _client_jobs_max(_raw_crawl)
    except Exception:
        crawl_max = 5 if _raw_crawl is None else max(0, int(_raw_crawl))

    # ---- browsers: one profile (login) per scraper ----------------------
    # Chrome cannot run two windows on ONE profile: the second launch just
    # pokes a stray about:blank tab into the first window and freezes there.
    # So in threaded mode scraper B gets its own COPY of the login profile.
    _MISSING = object()
    base_profile = scrape_kwargs.pop("profile_dir", _MISSING)
    odd_profile, even_profile = base_profile, base_profile
    if threaded:
        base_path = None
        if base_profile is _MISSING:
            _dp = getattr(scraper_mod, "DEFAULT_PROFILE", None)
            base_path = Path(_dp).expanduser() if _dp else None
        elif base_profile is not None:
            base_path = Path(base_profile).expanduser()
        if base_path is not None:
            clone = base_path.with_name(base_path.name + "-threadB")
            if _clone_profile(base_path, clone):
                print(f"[doc] threaded: scraper B gets its own browser (login copied to {clone.name})",
                      flush=True)
            else:
                print(f"[doc] threaded: scraper B gets its own browser ({clone.name} - NOT logged in, see warning)",
                      flush=True)
            even_profile = clone

    async def work(jobs: list, profile=_MISSING) -> None:
        """One scraper worker over its own (i, url) list - same writing as before."""
        kw = dict(scrape_kwargs)
        if profile is not _MISSING:
            kw["profile_dir"] = profile
        for pos, (i, url) in enumerate(jobs):
            job_dir = run_dir / f"job-{i}"
            if _hub_folder_complete(run_dir, i):
                stats["skipped_done"] += 1
                print(f"[doc] job {i}/{total}: SKIP (already done) — {url}", flush=True)
                continue

            print(f"[doc] job {i}/{total}: {url}", flush=True)
            try:
                result = await _scrape_url_with_timeout(
                    scrape_url,
                    url,
                    job_dir,
                    flat_layout=True,       # page.txt + client.json + md/ right in job-N/
                    headless=headless,
                    verbose=verbose,
                    do_client_jobs=True,   # full hub treatment
                    crawl_max=crawl_max,   # config.CLIENT_JOBS_MAX unless overridden
                    **kw,
                )
            except Exception as e:  # never let one job kill the run
                result = {"ok": False, "error": str(e)}

            if result.get("ok"):
                stats["saved"] += 1
                title = ((result.get("summary") or {}).get("title") or "")[:60]
                print(f"[doc] ✅ job {i} done -> {job_dir}   ({title})", flush=True)
            else:
                stats["failed"] += 1
                print(f"[doc] ✗ job {i} failed: {result.get('error')}   (will retry next run)", flush=True)

            stats["jobs"].append({
                "n": i, "url": url, "ok": bool(result.get("ok")),
                "dir": str(job_dir), "error": result.get("error"),
            })

            # pause 15-22.5s (random) before the NEXT job of this worker that
            # still needs scraping
            upcoming = [u for _, u in jobs[pos + 1:] if job_key(u) not in load_state()["done"]]
            if upcoming:
                s = random.uniform(pause[0], pause[1])
                print(f"[doc] pausing {s:.0f}s before the next job...", flush=True)
                await asyncio.sleep(s)

    if threaded:
        odd = [(i, u) for i, u in indexed_jobs if i % 2 == 1]
        even = [(i, u) for i, u in indexed_jobs if i % 2 == 0]
        print(f"[doc] threaded mode: scraper A = odd jobs (1, 3, 5, ...) / "
              f"scraper B = even jobs (2, 4, 6, ...) - B starts {threaded_gap:.0f}s later",
              flush=True)

        async def staggered(jobs: list, delay: float, profile=_MISSING) -> None:
            if delay > 0 and jobs:
                await asyncio.sleep(delay)
            await work(jobs, profile)

        await asyncio.gather(
            staggered(odd, 0.0, odd_profile),
            staggered(even, float(threaded_gap), even_profile),
        )
    else:
        await work(indexed_jobs, base_profile)

    stats["jobs"].sort(key=lambda j: j["n"])
    print(
        f"[doc] run finished: {stats['saved']} saved, {stats['skipped_done']} skipped (done), "
        f"{stats['failed']} failed — output: {run_dir}",
        flush=True,
    )
    return stats
    """Feed the doc to the full engine, one URL at a time.

    Every URL is treated as its own hub (FULL scrape + ALL reviews + the
    client crawl - 'stop only at the end of the hub list'). Output goes to
    job-N/ folders and is ADD-ONLY. Already-done jobs are skipped from
    memory, so the same doc can be re-run to resume after a stop.

    threaded=True (menu option 6, "Threaded search automation"): TWO scrapers
    run at the same time - scraper A takes the odd jobs (1, 3, 5, ...),
    scraper B the even jobs (2, 4, 6, ...). Strict split (a scraper never
    touches the other side's jobs), scraper B starts `threaded_gap` seconds
    after scraper A, and everything else (job-N folders, pauses, writing,
    resume, stats) is identical to the normal mode.
    """
    from scraper import scrape_url  # lazy - avoids an import cycle

    urls = load_doc(doc_path)
    total = len(urls)
    skip_n = max(0, int(skip or 0))
    indexed_jobs = list(enumerate(urls, 1))[skip_n:]
    doc_p = Path(doc_path).expanduser().resolve()
    parent = doc_p.parent
    # job-N folders live under the doc's own search folder (or a fresh one)
    run_dir = parent if parent.name.startswith("search-") else search_run_dir(Path(out_root))

    stats = {
        "doc": str(doc_p),
        "run_dir": str(run_dir),
        "total": total,
        "saved": 0,
        "skipped_done": 0,
        "failed": 0,
        "jobs": [],
    }
    print(f"[doc] {total} job(s) in {doc_p}", flush=True)
    if skip_n > 0:
        remaining = len(indexed_jobs)
        start_pos = skip_n + 1 if remaining > 0 else total
        print(f"[resume] Skipping first {skip_n} URLs", flush=True)
        print(f"[resume] Remaining jobs to process: {remaining}", flush=True)
        if remaining > 0:
            print(f"[resume] Starting at job {start_pos} of {total}", flush=True)
    _raw_crawl = scrape_kwargs.pop("crawl_max", None)
    try:
        from scraper import _client_jobs_max
        crawl_max = _client_jobs_max(_raw_crawl)
    except Exception:
        crawl_max = 5 if _raw_crawl is None else max(0, int(_raw_crawl))

    async def work(jobs: list) -> None:
        """One scraper worker over its own (i, url) list - same writing as before."""
        for pos, (i, url) in enumerate(jobs):
            job_dir = run_dir / f"job-{i}"
            if _hub_folder_complete(run_dir, i):
                stats["skipped_done"] += 1
                print(f"[doc] job {i}/{total}: SKIP (already done) — {url}", flush=True)
                continue

            print(f"[doc] job {i}/{total}: {url}", flush=True)
            try:
                result = await _scrape_url_with_timeout(
                    scrape_url,
                    url,
                    job_dir,
                    flat_layout=True,       # page.txt + client.json + md/ right in job-N/
                    headless=headless,
                    verbose=verbose,
                    do_client_jobs=True,   # full hub treatment
                    crawl_max=crawl_max,   # config.CLIENT_JOBS_MAX unless overridden
                    **scrape_kwargs,
                )
            except Exception as e:  # never let one job kill the run
                result = {"ok": False, "error": str(e)}

            if result.get("ok"):
                stats["saved"] += 1
                title = ((result.get("summary") or {}).get("title") or "")[:60]
                print(f"[doc] ✅ job {i} done -> {job_dir}   ({title})", flush=True)
            else:
                stats["failed"] += 1
                print(f"[doc] ✗ job {i} failed: {result.get('error')}   (will retry next run)", flush=True)

            stats["jobs"].append({
                "n": i, "url": url, "ok": bool(result.get("ok")),
                "dir": str(job_dir), "error": result.get("error"),
            })

            # pause 15-22.5s (random) before the NEXT job of this worker that
            # still needs scraping
            upcoming = [u for _, u in jobs[pos + 1:] if job_key(u) not in load_state()["done"]]
            if upcoming:
                s = random.uniform(pause[0], pause[1])
                print(f"[doc] pausing {s:.0f}s before the next job...", flush=True)
                await asyncio.sleep(s)

    if threaded:
        odd = [(i, u) for i, u in enumerate(urls, 1) if i % 2 == 1]
        even = [(i, u) for i, u in enumerate(urls, 1) if i % 2 == 0]
        print(f"[doc] threaded mode: scraper A = odd jobs (1, 3, 5, ...) / "
              f"scraper B = even jobs (2, 4, 6, ...) - B starts {threaded_gap:.0f}s later",
              flush=True)

        async def staggered(jobs: list, delay: float) -> None:
            if delay > 0 and jobs:
                await asyncio.sleep(delay)
            await work(jobs)

        await asyncio.gather(
            staggered(odd, 0.0),
            staggered(even, float(threaded_gap)),
        )
    else:
        await work([(i, u) for i, u in enumerate(urls, 1)])

    stats["jobs"].sort(key=lambda j: j["n"])
    print(
        f"[doc] run finished: {stats['saved']} saved, {stats['skipped_done']} skipped (done), "
        f"{stats['failed']} failed — output: {run_dir}",
        flush=True,
    )
    return stats

    """Feed the doc to the full engine, one URL at a time.

    Every URL is treated as its own hub (FULL scrape + ALL reviews + the
    client crawl — 'stop only at the end of the hub list'). Output goes to
    job-N/ folders and is ADD-ONLY. Already-done jobs are skipped from
    memory, so the same doc can be re-run to resume after a stop.
    """
    from scraper import scrape_url  # lazy — avoids an import cycle

    urls = load_doc(doc_path)
    total = len(urls)
    skip_n = max(0, int(skip or 0))
    indexed_jobs = list(enumerate(urls, 1))[skip_n:]
    doc_p = Path(doc_path).expanduser().resolve()
    parent = doc_p.parent
    # job-N folders live under the doc's own search folder (or a fresh one)
    run_dir = parent if parent.name.startswith("search-") else search_run_dir(Path(out_root))

    stats = {
        "doc": str(doc_p),
        "run_dir": str(run_dir),
        "total": total,
        "saved": 0,
        "skipped_done": 0,
        "failed": 0,
        "jobs": [],
    }
    print(f"[doc] {total} job(s) in {doc_p}", flush=True)
    if skip_n > 0:
        remaining = len(indexed_jobs)
        start_pos = skip_n + 1 if remaining > 0 else total
        print(f"[resume] Skipping first {skip_n} URLs", flush=True)
        print(f"[resume] Remaining jobs to process: {remaining}", flush=True)
        if remaining > 0:
            print(f"[resume] Starting at job {start_pos} of {total}", flush=True)
    _raw_crawl = scrape_kwargs.pop("crawl_max", None)
    try:
        from scraper import _client_jobs_max
        crawl_max = _client_jobs_max(_raw_crawl)
    except Exception:
        crawl_max = 5 if _raw_crawl is None else max(0, int(_raw_crawl))

    for i, url in enumerate(urls, 1):
        job_dir = run_dir / f"job-{i}"
        if _hub_folder_complete(run_dir, i):
            stats["skipped_done"] += 1
            print(f"[doc] job {i}/{total}: SKIP (already done) — {url}", flush=True)
            continue

        print(f"[doc] job {i}/{total}: {url}", flush=True)
        try:
            result = await _scrape_url_with_timeout(
                scrape_url,
                url,
                job_dir,
                flat_layout=True,       # page.txt + client.json + md/ right in job-N/
                headless=headless,
                verbose=verbose,
                do_client_jobs=True,   # full hub treatment
                crawl_max=crawl_max,   # config.CLIENT_JOBS_MAX unless overridden
                **scrape_kwargs,
            )
        except Exception as e:  # never let one job kill the run
            result = {"ok": False, "error": str(e)}

        if result.get("ok"):
            stats["saved"] += 1
            title = ((result.get("summary") or {}).get("title") or "")[:60]
            print(f"[doc] ✅ job {i} done -> {job_dir}   ({title})", flush=True)
        else:
            stats["failed"] += 1
            print(f"[doc] ✗ job {i} failed: {result.get('error')}   (will retry next run)", flush=True)

        stats["jobs"].append({
            "n": i, "url": url, "ok": bool(result.get("ok")),
            "dir": str(job_dir), "error": result.get("error"),
        })

        # pause 15-22.5s (random) before the NEXT job that still needs scraping
        upcoming = [u for u in urls[i:] if job_key(u) not in load_state()["done"]]
        if upcoming:
            s = random.uniform(pause[0], pause[1])
            print(f"[doc] pausing {s:.0f}s before the next job...", flush=True)
            await asyncio.sleep(s)

    print(
        f"[doc] run finished: {stats['saved']} saved, {stats['skipped_done']} skipped (done), "
        f"{stats['failed']} failed — output: {run_dir}",
        flush=True,
    )
    return stats


# ---------------------------------------------------------------------------
# job-scrape mode (search URL -> doc -> STOP)
# ---------------------------------------------------------------------------

async def search_scrape(
    search_url: str,
    *,
    out_root: str | Path = "output",
    headless: bool = False,
    proxy: Optional[str] = None,
    profile_dir: Optional[str | Path] = None,
    verbose: bool = False,
    cdp_url: Optional[str] = None,
    use_cdp: Optional[bool] = None,
) -> dict:
    """Option 2: collect job IDs from a filtered search and write the doc.
    Nothing else is scraped — no job pages are opened."""
    from browser import stealth_browser  # lazy — avoids an import cycle

    req_page, req_per_page = parse_search_params(search_url)
    print(f"[search] Requested page: {req_page if req_page is not None else 'unspecified'}", flush=True)
    print(f"[search] Requested per_page: {req_per_page}", flush=True)
    print("[search] Mode: SINGLE PAGE ONLY", flush=True)
    print("[search] Pagination actions: disabled", flush=True)

    async with stealth_browser(
        headless=headless,
        proxy=proxy,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        use_cdp=use_cdp,
    ) as session:
        page = await session.context.new_page()
        redirect_warning: Optional[str] = None
        res = {"urls": [], "ids": [], "duplicates_removed": 0, "invalid_rejected": 0}
        try:
            await page.goto(search_url, timeout=60_000, wait_until="domcontentloaded")
            await _settle(page)
            effective_url = getattr(page, "url", "") or search_url
            print(f"[search] Effective URL: {effective_url}", flush=True)
            redirect_warning = check_search_redirect(search_url, effective_url)
            if redirect_warning:
                print(f"[search] ⚠ REDIRECT DETECTED: {redirect_warning}", flush=True)

            res = await collect_single_page_jobs(page, max_jobs=req_per_page, verbose=verbose)
            hrefs = res["urls"]
            ids = res["ids"]

            print(f"[search] Unique job cards extracted: {len(hrefs)}", flush=True)
            print(f"[search] Duplicates removed: {res['duplicates_removed']}", flush=True)
            print(f"[search] Invalid links rejected: {res['invalid_rejected']}", flush=True)
            print(f"[search] Final unique URL count: {len(hrefs)}", flush=True)

            run_dir = search_run_dir(Path(out_root))
            hrefs_path = run_dir / "all-hrefs.txt"
            try:
                hrefs_path.write_text(
                    "\n".join(hrefs) + ("\n" if hrefs else ""), encoding="utf-8"
                )
                print(f"[search] Saved: {hrefs_path}", flush=True)
            except Exception as e:  # noqa: BLE001 - never lose the run over a write
                print(f"[search] ⚠ could not write {hrefs_path}: {e}", flush=True)
            if not ids:
                body = ""
                try:
                    body = (await page.inner_text("body"))[:4000]
                except Exception:
                    pass
                if re.search(r"There are no results that match your search", body, re.I):
                    print("[search] ⚠ Diagnostic: Upwork says 'There are no results that match your search.'", flush=True)
                elif re.search(r"log\s*in|sign\s*up", body, re.I):
                    print("[search] ⚠ Diagnostic: page looks LOGGED OUT — run `python scraper.py --login`.", flush=True)
                elif re.search(r"checking your browser|just a moment|access denied|unusual traffic", body, re.I):
                    print("[search] ⚠ Diagnostic: access restriction / bot-check page detected.", flush=True)
                else:
                    print("[search] ⚠ Diagnostic: 0 job cards extracted (empty results or changed DOM).", flush=True)
        finally:
            try:
                await page.close()
            except Exception:
                pass

    doc_path = hrefs_path
    stats = {
        "search_url": search_url,
        "job_ids": ids,
        "count": len(ids),
        "duplicates_removed": res["duplicates_removed"],
        "invalid_rejected": res["invalid_rejected"],
        "redirect_warning": redirect_warning,
        "requested_page": req_page,
        "requested_per_page": req_per_page,
        "run_dir": str(run_dir),
        "doc": str(doc_path),
    }
    return stats
