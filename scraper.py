#!/usr/bin/env python3
"""Upwork URL scraper — human-like browsing, full-page content capture.

Usage:
    python3 scraper.py <url> [options]
    python3 scraper.py --login          # log in once, then scrape your own
                                        # logged-in pages (posts, reviews, ...)

Examples:
    python3 scraper.py "https://www.upwork.com/jobs/~0123456789abcdef"
    python3 scraper.py --login
    python3 scraper.py "https://www.upwork.com/jobs/..." --headed --out my-output
    python3 scraper.py "https://www.upwork.com/jobs/..." --proxy socks5://user:pass@host:1080
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from playwright.async_api import Page, TimeoutError as PWTimeout

import human
from browser import stealth_browser
from extract import clean_text, extract_full_content, save_run, split_blocks
from fields import extract_fields

TOOL_VERSION = "2026.10.23.1"

DEFAULT_PROFILE = Path(__file__).parent / ".browser-profile"
DEFAULT_OUT = Path(__file__).parent / "output"
LOGIN_URL = "https://www.upwork.com/ab/account-security/login"

# Signals that a bot-wall / interstitial is in front of the real content.
# Two tiers — important: words like "captcha" / "rate limit" / "just a moment"
# appear in REAL job text too ("captcha integration", "Just a moment ago…"),
# so weak signals only count when the page is a short shell (no real content).
WALL_STRONG_RE = re.compile(
    r"(we'?ll be right back|checking your browser|pardon our interruption"
    r"|unusual traffic|this (site|page) (is|has been) (blocked|disabled))",
    re.I,
)
WALL_WEAK_RE = re.compile(
    r"(just a moment|verifying (that )?you are human|are you a robot"
    r"|attention required|access denied|security (check|checkpoint)"
    r"|cf-chl|captcha|enable javascript and cookies|too many requests|rate limit)",
    re.I,
)
WALL_SHELL_CHARS = 1500  # a real content page is never this small

# Upwork's bot-manager serves a convincing fake "offline" page to flagged
# sessions instead of the real content. Never save it as a result.
ERROR_PAGE_RE = re.compile(
    r"(we'?ll be right back|this page is (currently )?(offline|down)"
    r"|the page you('re| are) looking for is temporarily unavailable)",
    re.I,
)

# The page is members-only and wants us to authenticate first.
LOGIN_WALL_RE = re.compile(
    r"(log\s*in to (view|see|continue|apply)|sign ?up to (view|see)"
    r"|please (log ?in|sign up)|create an account to view)",
    re.I,
)


class BlockedError(RuntimeError):
    """The site served a bot-check / block page instead of the content."""


class LoginRequiredError(RuntimeError):
    """The page needs an authenticated (logged-in) session."""


async def wait_text_stable(page: Page, settle_s: float = 0.6, max_s: float = 10.0) -> int:
    """Wait until the visible text stops growing (SPAs / lazy hydration)."""
    last, stable, waited = None, 0, 0.0
    while waited < max_s:
        try:
            cur = await page.evaluate("document.body ? document.body.innerText.length : 0")
        except Exception:
            cur = -1
        stable = stable + 1 if (cur == last and cur > 0) else 0
        last = cur
        if stable >= 2:
            return cur
        await asyncio.sleep(settle_s)
        waited += settle_s
    return last or 0


async def wait_hydration(page: Page, max_s: float = 8.0) -> None:
    """Wait for SPA i18n hydration (raw keys like 'jdnuxt_...' become real words)."""
    deadline = time.monotonic() + max_s
    while time.monotonic() < deadline:
        try:
            blob = await page.evaluate(
                "document.title + ' ' + (document.body ? document.body.innerText.slice(0, 4000) : '')"
            )
        except Exception:
            return
        if not re.search(r"jdnuxt_\w+|\{\{\s*\w+", blob):
            return
        await asyncio.sleep(0.7)


async def wait_dom_quiet(page: Page, quiet_ms: int = 2500, max_s: float = 15.0) -> None:
    """Wait until the DOM stops mutating — lazy widgets (e.g. "Client's recent
    history") fetch and render *after* the main content; we're not done until
    the page stops adding things."""
    try:
        await page.evaluate(
            """async ({quietMs, maxMs}) => {
                await new Promise((resolve) => {
                    const start = performance.now();
                    let last = performance.now();
                    const target = document.body || document.documentElement;
                    const obs = new MutationObserver(() => { last = performance.now(); });
                    obs.observe(target, { subtree: true, childList: true, characterData: true });
                    const iv = setInterval(() => {
                        const now = performance.now();
                        if (now - last >= quietMs || now - start >= maxMs) {
                            obs.disconnect();
                            clearInterval(iv);
                            resolve();
                        }
                    }, 200);
                });
            }""",
            {"quietMs": quiet_ms, "maxMs": max_s * 1000},
        )
    except Exception:
        await asyncio.sleep(quiet_ms / 1000)


async def _looks_blocked(page: Page, sample_chars: int = 3000) -> Optional[str]:
    try:
        title = await page.title()
        text, real_len = await page.evaluate(
            f"""() => {{
                const t = document.body ? document.body.innerText : '';
                // length with bot-canary filler removed, so junk can't make a
                // shell page look like real content
                const clean = t
                    .replace(/mmMwWLliI0fiflO\\S*/g, '')
                    .replace(/(\\bword\\b[\\s.,;:!?\\u2026\\-\\u2013\\u2014]*){{4,}}/gi, '');
                return [t.slice(0, {sample_chars}), clean.trim().length];
            }}"""
        )
    except Exception:
        return None
    blob = f"{title}\n{text}"
    if ERROR_PAGE_RE.search(blob):
        return "fake 'We'll be right back' error shell (bot-flag or outage)"
    m = WALL_STRONG_RE.search(blob)
    if m:
        return f"bot-check wall: '{m.group(0)}'"
    m = WALL_WEAK_RE.search(blob)
    if m and real_len < WALL_SHELL_CHARS:
        return f"bot-check interstitial: '{m.group(0)}'"
    # Weak phrase on a full page (e.g. "captcha" inside a job spec, or a small
    # "verify you are human" sheet over real content) = the content is THERE.
    return None


async def _try_click_challenge(page: Page) -> bool:
    """If a 'Verify you are human' checkbox is showing, click it like a person."""
    try:
        iframe = await page.query_selector("iframe[src*='challenges.cloudflare.com']")
        if iframe:
            box = await iframe.bounding_box()
            if box and box["width"] > 0:
                # The turnstile checkbox sits on the left side of the widget.
                await page.mouse.click(
                    box["x"] + random.uniform(24, 40),
                    box["y"] + box["height"] / 2 + random.uniform(-3, 3),
                    delay=random.uniform(60, 160),
                )
                return True
    except Exception:
        pass
    return False


async def _wait_out_bot_wall(page: Page, max_s: float = 35.0) -> Optional[str]:
    """Sit through a bot interstitial the way a human would.

    'Just a moment...' is not a dead end — it's a challenge *in progress*.
    We wiggle the mouse, click the checkbox if one appears, and wait for the
    real content. Returns None if the wall cleared, else its label.
    """
    deadline = time.monotonic() + max_s
    clicked = False
    while time.monotonic() < deadline:
        label = await _looks_blocked(page)
        if label is None:
            return None
        if not clicked:
            clicked = await _try_click_challenge(page)
        await wander_mouse_quiet(page)
        await asyncio.sleep(random.uniform(2.2, 5.0))
    return (await _looks_blocked(page)) or "bot wall did not clear"


async def wander_mouse_quiet(page: Page) -> None:
    try:
        await human.wander_mouse(page, moves=1)
    except Exception:
        pass


async def _check_login_wall(page: Page) -> Optional[str]:
    """Detect members-only pages that need an authenticated session."""
    try:
        text = await page.evaluate("document.body ? document.body.innerText.slice(0, 2500) : ''")
    except Exception:
        return None
    return "this page needs your Upwork login" if LOGIN_WALL_RE.search(text) else None


async def _is_logged_out(page: Page) -> bool:
    """Heuristic: the logged-out nav shows both 'Log in' and 'Sign up'."""
    try:
        head = await page.evaluate("document.body ? document.body.innerText.slice(0, 1500) : ''")
    except Exception:
        return False
    return bool(re.search(r"\bLog in\b", head) and re.search(r"\bSign up\b", head))


async def _dump_unexpanded(page: Page) -> list[str]:
    """If an expander survived our clicks, describe it precisely — so the
    console log alone is enough to fix the matcher."""
    try:
        return await page.evaluate(
            """() => {
            const out = [];
            const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
            for (const el of document.querySelectorAll('*')) {
                const t = norm(el.innerText || el.getAttribute('aria-label') || '');
                if (t && t.length < 60 && /^(?:view|load|show|see|open)\\s+(?:all\\s+)?(?:\\d+\\s+)?more/i.test(t)) {
                    // only report leaf-ish elements
                    let leaf = true;
                    for (const c of el.children) { if (norm(c.innerText) === t) { leaf = false; break; } }
                    if (!leaf) continue;
                    out.push(
                        el.tagName
                        + ' | class="' + ((el.className || '').toString().slice(0, 60)) + '"'
                        + ' | href="' + (el.getAttribute('href') || '-') + '"'
                        + ' | role="' + (el.getAttribute('role') || '-') + '"'
                        + ' | data-qa="' + (el.getAttribute('data-qa') || '-') + '"'
                        + ' | text="' + t + '"'
                        + ' | html=' + el.outerHTML.slice(0, 180)
                    );
                    if (out.length >= 6) break;
                }
            }
            return out;
        }"""
        )
    except Exception:
        return []


def _phase1_limits() -> dict:
    """Scroll / expand / review caps from config (SCRAPE_FAST shortens them)."""
    try:
        import config as _cfg
        fast = bool(getattr(_cfg, "SCRAPE_FAST", False))
    except Exception:
        _cfg = None  # type: ignore
        fast = False
    if fast and _cfg is not None:
        return {
            "review_pages": int(getattr(_cfg, "REVIEW_MAX_PAGES", 2) or 2),
            "expand_max": int(getattr(_cfg, "EXPAND_MAX_CLICKS", 35) or 35),
            "scroll_max": float(getattr(_cfg, "SCROLL_MAX_SECONDS", 16) or 16),
            "scan_max": float(getattr(_cfg, "SLOW_SCAN_MAX_SECONDS", 10) or 10),
            "phase2_expand": int(getattr(_cfg, "PHASE2_EXPAND_MAX", 25) or 25),
            "phase2_scan": float(getattr(_cfg, "PHASE2_SCAN_MAX", 6) or 6),
        }
    return {
        "review_pages": 12,
        "expand_max": 120,
        "scroll_max": 40.0,
        "scan_max": 30.0,
        "phase2_expand": 80,
        "phase2_scan": 12.0,
    }


def _client_jobs_max(override: int | None = None) -> int:
    """How many of the client's other jobs to open per hub.

    override=None → config.CLIENT_JOBS_MAX (default 5).
    0 means no cap (crawl until end of list / timeout).
    """
    if override is not None:
        return max(0, int(override))
    try:
        import config as _cfg
        return max(0, int(getattr(_cfg, "CLIENT_JOBS_MAX", 5) or 0))
    except Exception:
        return 5


async def _harvest_review_pages(page: Page, data: dict, max_pages: int = 12) -> list[str]:
    """Walk reviews pagination (Next / page numbers) and collect every review
    text block not already captured — full text, nothing truncated.

    Handles both kinds of pagination: full page navigation AND client-side
    list swaps (no URL change). Returns the new blocks.
    """

    def block_key(b: str) -> str:
        # whitespace-insensitive key so the same review harvested twice
        # (with different spacing) is still recognized as a duplicate
        return re.sub(r"\s+", " ", b).strip()

    seen = {block_key(b) for b in split_blocks(data["text"])}
    collected: list[str] = []
    tried_numbers: set[str] = set()

    for _ in range(max_pages):
        await human.close_stray_menus(page)
        nxt, key = await human.find_reviews_next(page, skip=tried_numbers)
        if nxt is None:
            break
        if re.match(r"^\d+$", key or ""):
            tried_numbers.add(key)

        if not await human.safe_click(nxt, page):
            break

        try:
            await page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        await wait_text_stable(page, max_s=6)
        await wait_hydration(page, max_s=4)
        await human.expand_hidden(
            page, max_clicks=_phase1_limits()["expand_max"]
        )  # this page's own "more"s
        await human.pause(0.5, 1.2)

        try:
            raw = await page.evaluate("document.body ? document.body.innerText : ''")
        except Exception:
            break

        new = []
        for b in split_blocks(clean_text(raw)):
            k = block_key(b)
            if k in seen:
                continue
            lines = [block_key(x) for x in b.splitlines() if block_key(x)]
            # A re-harvest can split the same content into different blocks
            # (e.g. a quote alone instead of inside its review card). If every
            # line of this block is already known, it's a duplicate in disguise.
            if lines and all(li in seen for li in lines):
                seen.add(k)
                continue
            seen.add(k)
            for li in lines:
                seen.add(li)
            new.append(b)

        if not new:
            # A wrong page number reveals nothing — try another control.
            # 'Next' with nothing new means the reviews truly end here.
            if re.match(r"^\d+$", key or ""):
                continue
            break
        collected.extend(new)

    return collected


def _phase2_settings() -> tuple[bool, int]:
    """(adaptive?, batch_size) from config.py with safe defaults."""
    try:
        import config as _cfg
        adaptive = bool(getattr(_cfg, "PHASE2_ADAPTIVE", True))
        batch = int(getattr(_cfg, "PHASE2_BATCH_SIZE", 5) or 5)
    except Exception:
        return True, 5
    return adaptive, max(1, batch)


def _timeout_seconds(name: str, default: float) -> float:
    """Read a timeout knob from config; 0 / missing → disabled (0)."""
    try:
        import config as _cfg
        v = float(getattr(_cfg, name, default) or 0)
    except Exception:
        v = float(default or 0)
    return max(0.0, v)


# Pages currently in use — closed on hard timeout so Playwright unblocks.
_ACTIVE_PAGES: set = set()


def _track_page(page: Page) -> None:
    try:
        _ACTIVE_PAGES.add(page)
    except Exception:
        pass


def _untrack_page(page: Page) -> None:
    try:
        _ACTIVE_PAGES.discard(page)
    except Exception:
        pass


async def abort_active_pages() -> None:
    """Force-close open scrape pages so a hung Playwright await fails fast."""
    for p in list(_ACTIVE_PAGES):
        try:
            await p.close()
        except Exception:
            pass
        _untrack_page(p)


async def race_timeout(coro, timeout: float, *, grace: float = 8.0):
    """wait_for that does NOT sit forever if cancel is ignored.

    On timeout: close active pages (unblocks Playwright), cancel the task,
    wait up to `grace` seconds, then raise TimeoutError even if the task
    is still dying. (Py3.9 asyncio.wait_for awaits cancel completion forever.)
    """
    if not timeout or timeout <= 0:
        return await coro
    task = asyncio.create_task(coro)
    done, _pending = await asyncio.wait({task}, timeout=timeout)
    if task in done:
        return task.result()
    await abort_active_pages()
    task.cancel()
    await asyncio.wait({task}, timeout=grace)
    if not task.done():
        def _silence(t: asyncio.Task) -> None:
            try:
                t.exception()
            except Exception:
                pass
        task.add_done_callback(_silence)
    raise asyncio.TimeoutError()


def _ensure_minimal_client_json(
    job_dir: Path,
    hub_url: str,
    hub_title: str,
    *,
    note: str,
) -> Path:
    """Write a stub client.json so analysis/resume can proceed after a timeout."""
    path = Path(job_dir) / "client.json"
    if path.is_file():
        return path
    doc = {
        "source_job": {"url": hub_url, "title": hub_title or ""},
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "jobs": [],
        "incomplete": True,
        "note": note,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


async def _phase2_crawl(
    page: Page,
    hub_url: str,
    hub_title: str,
    job_dir: str | Path,
    *,
    verbose: bool = False,
    crawl_max: int | None = None,
    job_source: str | None = None,
) -> tuple[dict, bool]:
    """Run phase-2 client crawl. Returns (crawl_stats, early_analysis_done).

    Scrape-only branch: no Gemini / Serper. Adaptive mode uses a local
    heuristic only — strong identity → stop; weak → keep crawling until
    CLIENT_JOBS_MAX / list end / PHASE2_TIMEOUT.
    """
    from crawler import crawl_client_jobs
    from identity_gate import heuristic_identity_strong, heuristic_identity_summary

    job_dir = Path(job_dir)
    page_txt = job_dir / "page.txt"
    client_json = job_dir / "client.json"
    adaptive, batch_size = _phase2_settings()
    max_jobs = _client_jobs_max(crawl_max)

    def _load_page_text() -> str:
        try:
            return page_txt.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""

    async def after_batch(doc, stats):
        page_text = _load_page_text()
        summary = heuristic_identity_summary(page_text, doc)
        if summary.get("strong"):
            print(
                f"  phase 2: heuristic STRONG "
                f"(org={summary.get('organizations')[:2]}, "
                f"names={summary.get('strong_names')[:2]}, "
                f"loc={summary.get('location')!r}) → stop crawl",
                flush=True,
            )
            return "stop"
        print(
            f"  phase 2: heuristic WEAK "
            f"(org={summary.get('organizations')[:2]}, "
            f"names={summary.get('strong_names')[:2]}, "
            f"loc={summary.get('location')!r}) → crawl next batch",
            flush=True,
        )
        return "continue"

    print("  phase 2: discovering the client's other jobs ...", flush=True)
    if max_jobs:
        print(f"  phase 2: cap {max_jobs} client job(s) per hub", flush=True)
    p2_timeout = _timeout_seconds("PHASE2_TIMEOUT_SECONDS", 180)
    deadline = (time.monotonic() + p2_timeout) if p2_timeout > 0 else None
    if p2_timeout:
        print(f"  phase 2: timeout {p2_timeout:.0f}s (then continue to next hub)",
              flush=True)

    async def _run_crawl():
        if adaptive:
            print(f"  phase 2: adaptive heuristic gate ON "
                  f"(batch={batch_size}, scrape-only — no Gemini)", flush=True)
            return await crawl_client_jobs(
                page, hub_url, hub_title, job_dir,
                verbose=verbose, max_jobs=max_jobs,
                batch_size=batch_size, after_batch=after_batch,
                deadline=deadline,
            )
        return await crawl_client_jobs(
            page, hub_url, hub_title, job_dir,
            verbose=verbose, max_jobs=max_jobs,
            deadline=deadline,
        )

    crawl_info: dict = {}
    try:
        crawl_info = await race_timeout(_run_crawl(), p2_timeout)
    except asyncio.TimeoutError:
        print(
            f"  phase 2: ⏱ TIMEOUT after {p2_timeout:.0f}s — "
            f"saving what we have and moving on",
            flush=True,
        )
        _ensure_minimal_client_json(
            job_dir, hub_url, hub_title,
            note=f"phase2 timed out after {p2_timeout:.0f}s",
        )
        crawl_info = {
            "discovered": 0, "saved": 0, "failed": 0,
            "stopped_early": True, "timed_out": True,
            "client_dir": str(job_dir),
        }
    if (crawl_info or {}).get("timed_out") and not client_json.is_file():
        _ensure_minimal_client_json(
            job_dir, hub_url, hub_title,
            note="phase2 cooperative deadline hit",
        )

    if adaptive and not (crawl_info or {}).get("batches"):
        page_text = _load_page_text()
        doc = {}
        try:
            if client_json.exists():
                doc = json.loads(client_json.read_text(encoding="utf-8"))
        except Exception:
            doc = {}
        if heuristic_identity_strong(page_text, doc):
            print("  phase 2: heuristic STRONG on hub alone → done", flush=True)
        elif (crawl_info or {}).get("saved", 0) == 0:
            print("  phase 2: no other client jobs found", flush=True)

    return crawl_info or {}, False


async def scrape_url(
    url: str,
    *,
    out_root: str | Path = DEFAULT_OUT,
    headless: bool = False,  # visible by default — you can watch it work
    proxy: Optional[str] = None,
    profile_dir: Optional[str | Path] = DEFAULT_PROFILE,
    retries: int = 3,
    timeout_ms: int = 60_000,
    include_html: bool = True,
    do_scroll: bool = True,
    do_expand: bool = True,
    do_warmup: bool = True,
    verbose: bool = False,
    referer: str = "https://www.google.com/",
    do_client_jobs: bool = True,  # phase 2 ON by default (hub-and-spoke crawl)
    crawl_max: int | None = None,  # None → config.CLIENT_JOBS_MAX (default 5)
    flat_layout: bool = False,  # True -> write straight into out_root (doc run: job-N/)
    cdp_url: Optional[str] = None,
    use_cdp: Optional[bool] = None,
) -> dict:
    """Scrape one URL like a human and save its full content.

    Returns {"ok": bool, "files": {...}, "summary": {...}, "error": str|None, ...}
    """
    last_err: Optional[str] = None

    # ONE browser window for the whole run — it stays open and visible across
    # retries, so you can watch it work (and it behaves like a real user's window).
    async with stealth_browser(
        headless=headless,
        proxy=proxy,
        profile_dir=profile_dir,
        cdp_url=cdp_url,
        use_cdp=use_cdp,
    ) as session:
        for attempt in range(1, max(1, retries) + 1):
            page = None
            try:
                page = await session.context.new_page()
                _track_page(page)
                try:
                    await page.bring_to_front()  # raise the window above others
                except Exception:
                    pass

                # Warm-up: real people arrive at the site first and *then* go to
                # the page. This also earns Cloudflare clearance cookies before
                # the important navigation.
                effective_referer = referer
                target_host = urlparse(url).hostname or ""
                if do_warmup and target_host.endswith("upwork.com"):
                    try:
                        await page.goto(
                            "https://www.upwork.com/",
                            wait_until="domcontentloaded",
                            timeout=min(timeout_ms, 45_000),
                        )
                        await human.settle(page)
                        if (await _wait_out_bot_wall(page, max_s=25)) is None:
                            await human.wander_mouse(page, moves=1)
                            await human.pause(0.6, 1.6)
                            if referer == "https://www.google.com/":
                                effective_referer = "https://www.upwork.com/"
                    except Exception:
                        pass  # warm-up is best-effort

                # Arrive the way a person usually does: from a search engine.
                try:
                    await page.goto(
                        url,
                        wait_until="domcontentloaded",
                        timeout=timeout_ms,
                        referer=effective_referer or None,
                    )
                except PWTimeout:
                    # DOM may already be usable even if the load event drags.
                    pass

                await human.settle(page)
                try:
                    await page.wait_for_load_state("load", timeout=10_000)
                except Exception:
                    pass

                # A Cloudflare-style interstitial may be solving right now:
                # give it time (and a checkbox click) before doing anything else.
                wall = await _wait_out_bot_wall(page)
                if wall:
                    raise BlockedError(wall)

                lim = _phase1_limits()
                expand_cap = lim["expand_max"]

                if do_scroll:
                    await human.wander_mouse(page, moves=1)
                    scroll_stats = await human.human_scroll_to_bottom(
                        page, max_seconds=lim["scroll_max"]
                    )
                    await human.reading_pause()
                    # Slow stepwise scan: scroll-triggered lazy widgets
                    # ("Client's recent history"…) load as they enter view.
                    scan_stats = await human.slow_scan(
                        page, max_seconds=lim["scan_max"]
                    )
                    scroll_stats.update(scan_stats or {})
                    await human.drift_back_up(page)
                else:
                    scroll_stats = {}

                # Reveal hidden content: per-review "more" toggles AND review
                # list loaders ("See more reviews") — keep going until nothing
                # is left hidden.
                expand_clicks = 0
                review_more_clicks = 0
                if do_expand:
                    review_more_clicks = await human.expand_more_reviews(
                        page, max_clicks=min(60, expand_cap), verbose=verbose
                    )
                    expand_clicks = await human.expand_hidden(
                        page, max_clicks=expand_cap, verbose=verbose
                    )
                    if review_more_clicks or expand_clicks:
                        await human.human_scroll_to_bottom(
                            page, max_seconds=min(20.0, lim["scroll_max"])
                        )
                        # newly loaded batches carry their own "more" toggles
                        expand_clicks += await human.expand_hidden(
                            page, max_clicks=expand_cap, verbose=verbose
                        )

                # Late-loading widgets render after the main content — wait for
                # the DOM to stop growing, then expand whatever THEY brought.
                # The final pass runs DEEP (scans every element) so even bare
                # <span>/<div> clickers like "View more (45)" can't slip through.
                await wait_dom_quiet(page)
                await wait_text_stable(page)
                await wait_hydration(page)
                if do_expand:
                    expand_clicks += await human.expand_hidden(
                        page, max_clicks=expand_cap, deep=True, verbose=verbose
                    )
                await human.hover_content(page)

                # Late-appearing walls after the content pass.
                wall = await _wait_out_bot_wall(page, max_s=20.0)
                if wall:
                    raise BlockedError(wall)

                login_wall = await _check_login_wall(page)
                if login_wall:
                    raise LoginRequiredError(login_wall)

                data = await extract_full_content(page, url, include_html=include_html)

                if data["stats"]["text_chars"] < 80:
                    raise BlockedError("page returned almost no text")

                # Self-heal: if an un-expanded "View more (N)" survived into the
                # capture, click harder (deep scan of EVERY element) and capture
                # again — so no folded list ever slips through.
                if do_expand and re.search(
                    r"\b(?:view|load|show|see|open)\s+(?:all\s+)?(?:\d+\s+)?more"
                    r"(?:\s*\(\d+\))?",
                    data["text"],
                    re.I,
                ):
                    if verbose:
                        print("    [self-heal] un-expanded 'View more' found — deep click pass")
                    healed = await human.expand_hidden(
                        page, max_clicks=min(150, expand_cap * 2), deep=True, verbose=verbose
                    )
                    if healed:
                        expand_clicks += healed
                        await wait_dom_quiet(page, quiet_ms=1500, max_s=8)
                        await wait_text_stable(page, max_s=5)
                        data = await extract_full_content(page, url, include_html=include_html)
                        data["stats"]["text_chars"] = len(data["text"])

                    # STILL unexpanded? Dump the element's exact markup so the
                    # console log alone is enough to fix the matcher.
                    if re.search(
                        r"\b(?:view|load|show|see|open)\s+(?:all\s+)?(?:\d+\s+)?more"
                        r"(?:\s*\(\d+\))?",
                        data["text"],
                        re.I,
                    ):
                        dump = await _dump_unexpanded(page)
                        if dump:
                            msg = (
                                "An expander could not be clicked. Paste this to support:\n"
                                + "\n".join(dump)
                            )
                            print(f"  ⚠ {msg}")
                            data.setdefault("warnings", []).append(msg)

                # Follow reviews pagination ("Next", 2, 3 …) and merge in every
                # review block we haven't seen — full text, nothing truncated.
                extra_reviews = (
                    await _harvest_review_pages(
                        page, data, max_pages=lim["review_pages"]
                    )
                    if do_expand
                    else []
                )
                if extra_reviews:
                    data["text"] += (
                        "\n\n===== MORE REVIEWS (continued) =====\n\n"
                        + "\n\n".join(extra_reviews)
                    )
                    data["markdown"] += (
                        "\n\n---\n\n## More reviews (continued)\n\n"
                        + "\n\n".join(extra_reviews)
                    )
                data["reviews_extra_pages"] = extra_reviews
                data["stats"]["review_blocks_extra"] = len(extra_reviews)
                data["stats"]["text_chars"] = len(data["text"])

                # Some sections (e.g. "Client's recent history" — client reviews)
                # are login-gated: Upwork only renders them for authenticated
                # users. Warn instead of silently missing them.
                warnings: list[str] = []
                if target_host.endswith("upwork.com") and await _is_logged_out(page):
                    if "About the client" in data["text"] or "/jobs/" in url:
                        warnings.append(
                            "Scraped WITHOUT a logged-in Upwork session. Login-gated "
                            "sections (like \"Client's recent history\" / client reviews) "
                            "won't appear. Run `python3 scraper.py --login` once, then "
                            "re-scrape to capture everything your account can see."
                        )
                data["warnings"] = warnings

                # Phase 2: structured fields from the FINAL captured text
                # (after expansion + review harvesting, so nothing is missed).
                data["fields"] = extract_fields(data)

                files = save_run(data, out_root, flat=flat_layout)

                # ---- Phase 2: crawl the client's other jobs (summaries, no
                # reviews, each job once, human-paced) on the same open page.
                # Adaptive mode: every N jobs → heuristic → (maybe) Gemini.
                crawl_info = None
                early_analysis = False
                if do_client_jobs:
                    crawl_info, early_analysis = await _phase2_crawl(
                        page, url, data.get("title") or "",
                        files["dir"], verbose=verbose, crawl_max=crawl_max,
                        job_source=url,
                    )
                return {
                    "ok": True,
                    "error": None,
                    "attempt": attempt,
                    "files": files,
                    "early_analysis": early_analysis,
                    "summary": {
                        "title": data["title"],
                        "final_url": data["final_url"],
                        "text_chars": data["stats"]["text_chars"],
                        "links": data["stats"]["links"],
                        "images": data["stats"]["images"],
                        "scroll": scroll_stats,
                        "expand_clicks": expand_clicks,
                        "review_more_clicks": review_more_clicks,
                        "review_blocks_extra": data["stats"]["review_blocks_extra"],
                        "browser": session.browser_version,
                        "client_jobs": crawl_info,
                        "early_analysis": early_analysis,
                    },
                    "data": data,
                }

            except LoginRequiredError as e:
                # Retrying won't help — the user has to authenticate once.
                return {
                    "ok": False,
                    "error": (
                        f"{e}. Run `python3 scraper.py --login` once in a terminal "
                        f"(a real browser opens, you log in, the session is kept), "
                        f"then re-run this scrape — it will see exactly what you see."
                    ),
                    "files": {},
                    "summary": {},
                    "data": None,
                    "login_required": True,
                }
            except BlockedError as e:
                last_err = f"bot-check/block page detected ({e})"
            except asyncio.CancelledError:
                # Py3.9: CancelledError ⊂ Exception — must not retry a timeout abort
                raise
            except Exception as e:  # noqa: BLE001 - surface any failure as a retryable error
                last_err = f"{type(e).__name__}: {e}"
            finally:
                if page is not None:
                    _untrack_page(page)
                    try:
                        await page.close()
                    except Exception:
                        pass

            if attempt < retries:
                # exponential-ish human cooldown — quick bursts look machinelike
                backoff = 20 + attempt * 25 + random.uniform(0, 15)
                print(
                    f"  [!] attempt {attempt} failed: {last_err} — retrying in {backoff:.0f}s "
                    f"(human cooldown) ...",
                    file=sys.stderr,
                )
                await asyncio.sleep(backoff)

    return {
        "ok": False,
        "error": (
            f"{last_err or 'unknown error'} — Upwork served its fake 'We'll be right "
            f"back' error shell (its bot-manager does this to flagged sessions). "
            f"How to fix: (1) run it on your own Mac/PC with --headed, (2) make sure "
            f"`python3 scraper.py --login` was completed so the session is really "
            f"yours, (3) confirm the URL opens for you in your own browser, then retry."
        )
        if last_err and "right back" in last_err
        else (
            (last_err or "unknown error")
            + " — If EVERY page shows this, Upwork has temporarily flagged your "
            "network/session from the rapid runs. Cool down 15–30 minutes (or switch "
            "to a phone hotspot), then retry — the new build also clicks expanders at "
            "a much more human pace."
        ),
        "files": {},
        "summary": {},
        "data": None,
    }


# ---------------------------------------------------------------------------
# Login (one-time) — your session is kept in the browser profile
# ---------------------------------------------------------------------------


async def interactive_login(profile_dir: str | Path, start_url: str = LOGIN_URL) -> int:
    """Log into Upwork once (CDP Chrome preferred — same as leads-gen).

    Preferred flow:
      1) ./launch-chrome.sh
      2) log into Upwork in that Chrome window
      3) python3 scraper.py --login   (attaches and confirms)
    """
    from browser import cdp_reachable, default_cdp_url, use_cdp_by_default

    if use_cdp_by_default() and not cdp_reachable():
        print("→ CDP Chrome is not running yet.")
        print("  Run this in another terminal, then come back and press Enter:")
        print("    ./launch-chrome.sh")
        print("  (log into Upwork in that window and leave it open)")
        try:
            await asyncio.get_running_loop().run_in_executor(None, input)
        except EOFError:
            print("✗ no interactive terminal — run ./launch-chrome.sh yourself, then re-run --login",
                  file=sys.stderr)
            return 1
        if not cdp_reachable():
            print(f"✗ still no Chrome on {default_cdp_url()}", file=sys.stderr)
            return 1

    print("→ attaching for login check ...")
    try:
        async with stealth_browser(headless=False, profile_dir=profile_dir) as session:
            page = await session.context.new_page()
            try:
                await page.goto(start_url, wait_until="domcontentloaded", timeout=60_000)
            except Exception:
                pass
            if session.via_cdp:
                print(f"   CDP session: {default_cdp_url()}")
                print("   1) make sure you are logged into Upwork in that Chrome window")
                print("   2) when you can see your account, come back here and press Enter")
            else:
                print("   1) log in to Upwork in that window (email / Google / anything)")
                print("   2) when you can see your account, come back here and press Enter")
            try:
                await asyncio.get_running_loop().run_in_executor(None, input)
            except EOFError:
                print("✗ need an interactive terminal to confirm login", file=sys.stderr)
                return 1
            if not session.via_cdp:
                try:
                    state = await session.context.storage_state()
                    Path(profile_dir).mkdir(parents=True, exist_ok=True)
                    Path(profile_dir, "storage_state.json").write_text(
                        json.dumps(state), encoding="utf-8"
                    )
                    print(f"✓ session saved in {profile_dir}")
                except Exception:
                    pass
            else:
                print("✓ using your real Chrome login (CDP) — leave ./launch-chrome.sh running")
            print("  scrapes will reuse this logged-in session.")
            return 0
    except Exception as e:  # noqa: BLE001
        print(f"✗ could not open / attach browser ({e})", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Scrape an Upwork (or any) URL like a human — full page content, anti-block.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("url", nargs="?", help="the page URL to scrape (e.g. your Upwork post's link)")
    p.add_argument("--search", default=None, metavar="URL", help="job scrape: a filtered Upwork SEARCH url — collect ONLY the job IDs into a job-ids doc, then stop")
    p.add_argument("--doc", default=None, metavar="PATH", help="scrape from doc: a job-ids txt (one URL per line) — every URL runs as a full hub")
    p.add_argument("--skip", type=int, default=0, help="skip the first N URLs when using --doc")
    p.add_argument("--login", action="store_true",
                   help="confirm Upwork login (prefer ./launch-chrome.sh + CDP, like leads-gen)")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="output root directory")
    p.add_argument("--headed", action="store_true", help="(default) show browser — kept for compatibility")
    p.add_argument("--headless", action="store_true", help="run WITHOUT showing the browser (Playwright mode only)")
    p.add_argument("--proxy", default=None, help="proxy server, e.g. socks5://user:pass@host:1080")
    p.add_argument("--retries", type=int, default=3, help="attempts before giving up")
    p.add_argument("--timeout", type=int, default=60, help="navigation timeout in seconds")
    p.add_argument("--no-html", action="store_true", help="skip saving the rendered page.html")
    p.add_argument("--no-scroll", action="store_true", help="don't human-scroll (faster, less lazy content)")
    p.add_argument("--no-expand", action="store_true", help="don't click Show more / Load more / Read more")
    p.add_argument("--no-warmup", action="store_true", help="skip warm-up visit to upwork.com first")
    p.add_argument("--verbose", action="store_true", help="log every expand click / skip")
    p.add_argument("--no-client-jobs", action="store_true", help="disable phase 2 client-job crawl")
    p.add_argument("--crawl-max", type=int, default=None,
                   help="cap client jobs per hub (default: config.CLIENT_JOBS_MAX=5; 0 = end of list)")
    p.add_argument("--no-profile", action="store_true", help="don't reuse Playwright persistent profile")
    p.add_argument("--profile", default=str(DEFAULT_PROFILE), help="Playwright profile dir (ignored in CDP mode)")
    p.add_argument("--cdp", default=None, metavar="URL",
                   help="Chrome CDP endpoint (default from config CDP_URL / CHROME_CDP_URL)")
    p.add_argument("--no-cdp", action="store_true",
                   help="do not attach to real Chrome — launch Playwright Chromium instead")
    p.add_argument(
        "--referer",
        default="https://www.google.com/",
        help="Referer on arrival (humans come from search engines)",
    )
    return p


def _cdp_kwargs(args) -> dict:
    return {
        "use_cdp": False if getattr(args, "no_cdp", False) else None,
        "cdp_url": getattr(args, "cdp", None),
    }


def run_client_scrape(args) -> int:
    """Option 1 — the existing engine, exactly as before."""
    print(f"\u2192 scraping: {args.url}   [upwork-scraper {TOOL_VERSION}]")
    if not getattr(args, "no_cdp", False):
        print("\u2192 using real Chrome via CDP (./launch-chrome.sh) — like leads-gen")
    elif not args.headless:
        print("\u2192 Playwright Chromium window opening")
    result = asyncio.run(
        scrape_url(
            args.url,
            out_root=args.out,
            headless=args.headless,
            proxy=args.proxy,
            profile_dir=None if args.no_profile else args.profile,
            retries=args.retries,
            timeout_ms=args.timeout * 1000,
            include_html=not args.no_html,
            do_scroll=not args.no_scroll,
            do_expand=not args.no_expand,
            do_warmup=not args.no_warmup,
            verbose=args.verbose,
            referer=args.referer,
            do_client_jobs=not args.no_client_jobs,
            crawl_max=args.crawl_max,  # None → config.CLIENT_JOBS_MAX
            **_cdp_kwargs(args),
        )
    )

    if result["ok"]:
        s = result["summary"]
        print(f"\u2713 done in {result['attempt']} attempt(s) \u2014 {s['title'][:80]}")
        print(
            f"  text: {s['text_chars']:,} chars | links: {s['links']:,} | "
            f"images: {s['images']:,} | expand clicks: {s.get('expand_clicks', 0)}"
        )
        print(
            f"  reviews: loader clicks {s.get('review_more_clicks', 0)} | "
            f"extra review blocks from pagination: {s.get('review_blocks_extra', 0)}"
        )
        for w in (result.get("data") or {}).get("warnings", []):
            print(f"  \u26a0 {w}")
        for kind in ("txt", "md", "dir"):
            if kind in result["files"]:
                print(f"  {kind:5}: {result['files'][kind]}")
        return 0

    print(f"\u2717 failed: {result['error']}", file=sys.stderr)
    if not result.get("login_required"):
        print(
            "  hints: try --headed, a --proxy (residential works best), or re-run later.",
            file=sys.stderr,
        )
    return 2


def run_job_scrape(args, search_url: str) -> int:
    """Option 2 \u2014 search URL -> job IDs only -> job-ids doc -> STOP."""
    import search as search_mod

    print(f"\u2192 job scrape: {search_url}   [upwork-scraper {TOOL_VERSION}]")
    if not getattr(args, "no_cdp", False):
        print("\u2192 using real Chrome via CDP (./launch-chrome.sh)")
    elif not args.headless:
        print("\u2192 Playwright Chromium opening — collecting job IDs")
    stats = asyncio.run(
        search_mod.search_scrape(
            search_url,
            out_root=args.out,
            headless=args.headless,
            proxy=args.proxy,
            profile_dir=None if args.no_profile else args.profile,
            verbose=args.verbose,
            **_cdp_kwargs(args),
        )
    )
    print(f"\u2713 done \u2014 {stats['count']} job ID(s) written to {stats['doc']}")
    return 0


def run_doc_scrape(args, doc_path: str) -> int:
    """Option 3 \u2014 every URL in the doc runs as a full hub, one by one."""
    import search as search_mod

    if not Path(doc_path).expanduser().is_file():
        print(f"error: doc not found: {doc_path}", file=sys.stderr)
        return 1
    print(f"\u2192 scrape from doc: {doc_path}   [upwork-scraper {TOOL_VERSION}]")
    print("\u2192 scrape-only mode — no Gemini / Serper analysis")
    if not getattr(args, "no_cdp", False):
        print("\u2192 using real Chrome via CDP (./launch-chrome.sh)")
    elif not args.headless:
        print("\u2192 Playwright Chromium — each job gets the full treatment")
    stats = asyncio.run(
        search_mod.run_doc(
            doc_path,
            out_root=args.out,
            headless=args.headless,
            proxy=args.proxy,
            profile_dir=None if args.no_profile else args.profile,
            retries=args.retries,
            timeout_ms=args.timeout * 1000,
            include_html=not args.no_html,
            do_scroll=not args.no_scroll,
            do_expand=not args.no_expand,
            do_warmup=not args.no_warmup,
            verbose=args.verbose,
            referer=args.referer,
            crawl_max=args.crawl_max,  # None → config.CLIENT_JOBS_MAX
            skip=getattr(args, "skip", 0),
            **_cdp_kwargs(args),
        )
    )
    return 0 if stats["failed"] == 0 else 2


def interactive_menu(args) -> int:
    """The 5-option menu (terminal). The web UI shows the three scrape modes."""
    print(f"\n\U0001f9ed Upwork Scraper \u2014 menu   [upwork-scraper {TOOL_VERSION}]")
    print("  scrape-only + real Chrome CDP (like leads-gen)")
    print("  First time:  ./launch-chrome.sh  → log into Upwork → leave it open")
    print("  1. Client scrape    (one job URL — full page + reviews + client's other jobs)")
    print("  2. Job scrape       (a filtered SEARCH url — collect job IDs -> job-ids doc -> stop)")
    print("  3. Scrape from doc  (a job-ids doc — every URL runs as a full hub, pauses in between)")
    print("  4. Cleaning href    (an all-hrefs.txt — keep ONLY the job links, rewrite the same file)")
    print("  5. Automate         (search URL -> option 2 -> 4 -> 3 scrape only)")
    print("  6. Threaded search automation (search URL or href file -> two parallel odd/even scrapers)")

    login_q = input("Confirm / refresh Upwork login now? [y/N]: ").strip().lower()
    if login_q == "y":
        return asyncio.run(interactive_login(args.profile, start_url=LOGIN_URL))

    choice = input("Choose 1/2/3/4/5/6: ").strip()
    if choice == "1":
        url = input("Job URL: ").strip()
        if not re.match(r"^https?://", url, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {url}", file=sys.stderr)
            return 1
        args.url = url
        return run_client_scrape(args)
    if choice == "2":
        url = input("Search/filter URL: ").strip()
        if not re.match(r"^https?://", url, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {url}", file=sys.stderr)
            return 1
        return run_job_scrape(args, url)
    if choice == "3":
        path = input("Path to the job-ids doc: ").strip()
        return run_doc_scrape(args, path)
    if choice == "4":
        # pure text work \u2014 no browser, no login, nothing from the engine
        from cleanhref import ask_and_clean
        return ask_and_clean()
    if choice == "5":
        url = input("Search/filter URL: ").strip()
        if not re.match(r"^https?://", url, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {url}", file=sys.stderr)
            return 1
        from automate import run_automate
        return run_automate(args, url)
    if choice == "6":
        url = input("URL or href file path: ").strip()
        ok_input = re.match(r"^https?://", url, re.I) or Path(url).expanduser().is_file()
        if not ok_input:
            print(f"error: give an http(s) URL or the path to an href file - got: {url}", file=sys.stderr)
            return 1
        from automate import run_automate
        return run_automate(args, url, threaded=True)
    print("error: choose 1, 2, 3, 4, 5 or 6", file=sys.stderr)
    return 1


def main(argv: Optional[list[str]] = None) -> int:
    from logutil import start_run_log
    start_run_log("scraper")

    args = build_parser().parse_args(argv)

    if args.login:
        start = args.url if args.url and re.match(r"^https?://", args.url, re.I) else LOGIN_URL
        return asyncio.run(interactive_login(args.profile, start_url=start))

    if args.search and args.url:
        build_parser().error("give EITHER a job URL or --search, not both")
    if args.doc and (args.url or args.search):
        build_parser().error("--doc runs on its own (no URL / --search alongside)")

    if args.search:
        if not re.match(r"^https?://", args.search, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {args.search}", file=sys.stderr)
            return 1
        return run_job_scrape(args, args.search)

    if args.doc:
        return run_doc_scrape(args, args.doc)

    if args.url:
        if not re.match(r"^https?://", args.url, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {args.url}", file=sys.stderr)
            return 1
        return run_client_scrape(args)

    return interactive_menu(args)


if __name__ == "__main__":
    sys.exit(main())
