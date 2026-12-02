"""Human-like browsing behavior for Playwright pages.

Bots jump: instant scrolls, zero mouse movement, machine-perfect timing.
This module makes the browser act like a person: uneven wheel scrolling
with "re-read" upward scrolls, smooth mouse drifts to random spots,
hover pauses on content, and jittered (never fixed) delays.
"""

from __future__ import annotations

import asyncio
import random
import re
import time

from playwright.async_api import Page

# ---------------------------------------------------------------------------
# Pauses
# ---------------------------------------------------------------------------


def _pause_scale() -> float:
    """1.0 = full human delays; SCRAPE_FAST uses config.PAUSE_SCALE (e.g. 0.25)."""
    try:
        import config as _cfg
        if not bool(getattr(_cfg, "SCRAPE_FAST", False)):
            return 1.0
        return max(0.0, float(getattr(_cfg, "PAUSE_SCALE", 0.25) or 0.0))
    except Exception:
        return 1.0


async def pause(lo: float = 0.35, hi: float = 1.1) -> None:
    """A short, jittered pause (click hesitation, scroll gap).

    Under SCRAPE_FAST these sleeps are scaled down (see config.PAUSE_SCALE)
    so we spend less time idle between clicks.
    """
    s = _pause_scale()
    if s <= 0:
        return
    await asyncio.sleep(random.uniform(lo * s, hi * s))


async def reading_pause() -> None:
    """A longer pause, as if reading a paragraph."""
    await pause(1.1, 2.9)


async def think_pause() -> None:
    """A 'hmm, what is this page' pause after navigation."""
    await pause(0.9, 2.1)


# ---------------------------------------------------------------------------
# Mouse
# ---------------------------------------------------------------------------


async def wander_mouse(page: Page, moves: int = 2) -> None:
    """Drift the mouse to a few random on-screen points with smooth motion."""
    vp = page.viewport_size or {"width": 1366, "height": 768}
    for _ in range(random.randint(1, max(1, moves))):
        x = random.randint(int(vp["width"] * 0.12), int(vp["width"] * 0.88))
        y = random.randint(int(vp["height"] * 0.15), int(vp["height"] * 0.85))
        # steps>1 sends interpolated mousemove events -> curved-ish, human speed
        await page.mouse.move(x, y, steps=random.randint(14, 38))
        await pause(0.12, 0.5)


async def hover_content(page: Page) -> None:
    """Occasionally hover visible content, like scanning the page.

    Deliberately avoids links/buttons (hovering nav opens mega-menus that
    later intercept clicks) — only headings and paragraphs.
    """
    try:
        els = await page.query_selector_all("h1, h2, h3, p")
        random.shuffle(els)
        for el in els[:12]:
            try:
                box = await el.bounding_box()
                if box and 0 <= box["y"] < 2000 and box["width"] > 0:
                    await el.hover(timeout=1500)
                    await pause(0.25, 0.7)
                    return
            except Exception:
                continue
    except Exception:
        pass  # hovering is best-effort garnish, never fatal


async def close_stray_menus(page: Page) -> None:
    """Move the pointer to a neutral spot and press Escape so hover-menus and
    other overlays don't intercept upcoming clicks."""
    try:
        vp = page.viewport_size or {"width": 1366, "height": 768}
        await page.mouse.move(vp["width"] // 2, int(vp["height"] * 0.6), steps=6)
        await page.keyboard.press("Escape")
        await pause(0.12, 0.35)
    except Exception:
        pass


async def safe_click(el, page: Page) -> bool:
    """Click an element; if overlays (menus, banners, shadow-root widgets)
    intercept the mouse, fall back to a DOM .click() dispatch."""
    try:
        if not await el.evaluate("e => e.isConnected"):
            return False  # stale handle — the page re-rendered under us
    except Exception:
        return False
    try:
        await el.scroll_into_view_if_needed(timeout=2500)
    except Exception:
        pass
    try:
        await el.click(timeout=2500, delay=random.uniform(50, 130))
        return True
    except Exception:
        pass
    try:
        await el.evaluate("e => e.click()")
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Expanding hidden content (reviews, long descriptions, extra list items)
# ---------------------------------------------------------------------------

# Inline expanders found *inside* items: "... more", "more", "Read more",
# "Show more", "Continue reading" — the per-review toggles that reveal the
# full text of a truncated review.
# Inline/inline-list expanders: "... more", "more", "Read more", "Show more",
# AND count variants like "View more (45)", "View 45 more", "View all (50)",
# "See all reviews (12)", "Load 10 more feedback" — the per-item toggles and
# the list "View more" buttons that hide the rest of the reviews.
_NOUN = (
    r"(?:reviews?|feedback|ratings?|testimonials?|comments?|details?|jobs?"
    r"|items?|proposals?|entries|replies|posts|history|contracts?|projects?)"
)
_COUNT = r"(?:\s*[（(]\d+[)）])?"  # trailing "(45)" / "（45）" — Upwork's "View more (45)"
_VERB = r"(?:load|show|see|read|view|open)"
# Link-safe: strong list-expander wording — allowed even on real <a href>s.
_LINK_SAFE_RE = re.compile(
    rf"^(?:load|show|see|view|open)\s+(?:all\s+)?(?:\d+\s+)?more"
    rf"(?:\s+(?:all\s+)?{_NOUN})?{_COUNT}$",
    re.I,
)

_EXPAND_RE = re.compile(
    rf"^(?:\.{{2,}}|…)?\s*(?:read\s+)?more{_COUNT}$"
    rf"|^{_VERB}\s+(?:all\s+)?(?:\d+\s+)?(?:more|all)"
    rf"(?:\s+(?:all\s+)?{_NOUN})?{_COUNT}$"
    rf"|^continue reading{_COUNT}$"
    rf"|^show (?:full|entire) (?:review|comment)$",
    re.I,
)

# List-level review loaders: "See more reviews", "Load more feedback",
# "More reviews", "Show all reviews", "View more (45)" …
_REVIEWS_MORE_RE = re.compile(
    rf"^(?:(?:see|load|show|view)\s+(?:all\s+)?(?:\d+\s+)?(?:more\s+)?"
    rf"(?:reviews?|feedback|ratings?|testimonials?|comments?)"
    rf"|(?:more|show all)\s+(?:reviews?|feedback|ratings?|testimonials?)"
    rf"|(?:see|load|show|view)\s+(?:all\s+)?(?:\d+\s+)?more)"
    rf"{_COUNT}$",
    re.I,
)

# Review pagination controls.
_NEXT_RE = re.compile(r"^(next|next\s*[›»→>]|older|›|»|→|>)$", re.I)


async def _matching_clickables(page: Page, pattern: re.Pattern, deep: bool = False, verbose: bool = False) -> list:
    """Visible, non-chrome clickables whose text matches `pattern`.

    Safety rules (learned the hard way):
    - never plain navigation links (they'd leave the page) — unless the text is
      unmistakably a list expander ("View more (45)")
    - never nav/header/footer items (e.g. the 'More' hamburger menu)

    `deep=True` scans EVERY element (spans/divs with click handlers, unusual
    markup) instead of just the usual suspects.
    """
    selector = (
        "a, button, [role='button'], [role='link'], [data-qa*='more'], [data-qa*='More'], "
        "[class*='toggle'], [class*='expand'], [class*='more' i]"
    )
    if deep:
        selector = "*"

    out: list = []
    try:
        candidates = await page.query_selector_all(selector)
    except Exception:
        return out

    for el in candidates:
        try:
            info = await el.evaluate(
                """el => {
                const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                const t = norm(el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '');
                if (!t || t.length > 60) return {ok: false};
                // leaf check: skip containers whose child already carries the text
                for (const c of el.children) {
                    if (norm(c.innerText || c.getAttribute('aria-label')) === t) return {ok: false};
                }
                const cs = getComputedStyle(el);
                const rawHref = ((el.getAttribute && el.getAttribute('href')) || '').trim().toLowerCase();
                const path = location.pathname.toLowerCase();
                // same-page anchors (href-less, '#', 'javascript:', or links that
                // just point at the current page/its query) are clickers, not nav
                const samePage = !rawHref || rawHref.startsWith('#') || rawHref.startsWith('javascript')
                    || rawHref === path || rawHref.startsWith(path + '#') || rawHref.startsWith(path + '?')
                    || rawHref === location.href.toLowerCase();
                const clickableish = ['BUTTON', 'A'].includes(el.tagName)
                    || ['button', 'link'].includes(el.getAttribute('role') || '')
                    || cs.cursor === 'pointer' || el.hasAttribute('onclick')
                    || /(^|\\s)(btn|link|toggle|expand|more)(\\s|$)/i.test(el.className || '');
                // Page chrome only — NOTE: plain <footer> is NOT excluded, because
                // cards wrap their "View more (45)" in <footer> elements too!
                const inChrome = !!el.closest('nav, header, [role=navigation], [role=banner], [role=contentinfo]');
                return {ok: true, t, tag: el.tagName, href: rawHref, samePage, clickableish, inChrome};
            }"""
            )
            if not info.get("ok"):
                continue
            if info["inChrome"] or not info["clickableish"]:
                continue
            txt = info["t"]
            if not pattern.match(txt):
                continue
            is_nav_link = info["tag"] == "A" and info["href"] and not info["samePage"]
            if is_nav_link and not _LINK_SAFE_RE.match(txt):
                if verbose:
                    print(f"    [expand] skipped nav link: {txt!r} -> {info['href'][:60]}")
                continue
            out.append(el)
        except Exception:
            continue
    return out


async def _click_all_pass(page: Page, pattern: re.Pattern, budget: int, deep: bool = False, verbose: bool = False) -> int:
    """One pass: click every currently-matching control. Returns clicks used."""
    clicked = 0
    for el in await _matching_clickables(page, pattern, deep=deep, verbose=verbose):
        if clicked >= budget:
            break
        try:
            await el.hover(timeout=1500)
        except Exception:
            pass
        await pause(0.3, 0.9)  # human aim time
        url_before = page.url
        if await safe_click(el, page):
            clicked += 1
            if verbose:
                try:
                    label = await el.evaluate("e => (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 40)")
                except Exception:
                    label = "?"
                print(f"    [expand] clicked: {label!r}")
            # If an expander unexpectedly navigated, come straight back.
            if page.url.split("#")[0] != url_before.split("#")[0]:
                if verbose:
                    print(f"    [expand] click navigated away — going back")
                try:
                    await page.go_back(timeout=8000, wait_until="domcontentloaded")
                    await pause(0.8, 1.6)
                except Exception:
                    pass
            # human reading rhythm — rapid-fire clicks trip bot detection
            await pause(1.2, 2.8)
    return clicked


async def expand_hidden(page: Page, max_clicks: int = 120, deep: bool = False, verbose: bool = False) -> int:
    """Click every per-item 'more / Read more / Show more / View more (45)'
    control until none remain — so truncated review texts and folded list
    items are fully revealed before capture. Never clicks plain navigation
    links. Returns total clicks."""
    clicks = 0
    stagnant = 0
    last_size = -1
    while clicks < max_clicks:
        got = await _click_all_pass(page, _EXPAND_RE, max_clicks - clicks, deep=deep, verbose=verbose)
        if not got:
            break
        clicks += got
        try:
            size = await page.evaluate("document.body.innerText.length")
        except Exception:
            break
        stagnant = stagnant + 1 if size == last_size else 0
        last_size = size
        if stagnant >= 2:
            break  # clicking is no longer revealing anything
        await pause(1.0, 2.2)  # breather between passes
    return clicks


async def expand_more_reviews(page: Page, max_clicks: int = 60, verbose: bool = False) -> int:
    """Click review-list loaders ('See more reviews', 'Load more feedback',
    'More reviews', 'View more (45)'…) until they run out, so ALL reviews
    load, not just the first batch. Returns total clicks."""
    clicks = 0
    stagnant = 0
    last_size = -1
    while clicks < max_clicks:
        got = await _click_all_pass(page, _REVIEWS_MORE_RE, max_clicks - clicks, verbose=verbose)
        if not got:
            break
        clicks += got
        await reading_pause()
        try:
            size = await page.evaluate("document.body.innerText.length")
        except Exception:
            break
        stagnant = stagnant + 1 if size == last_size else 0
        last_size = size
        if stagnant >= 2:
            break
    return clicks


async def find_reviews_next(page: Page, skip: set | None = None):
    """Find a pagination control (Next / › / page number) that belongs to a
    reviews section — i.e. it appears after a 'reviews/feedback' heading.

    Handles real-world markup, including Upwork's icon-only arrows
    (`data-test="next-page"`) and sr-only "go to page N" number buttons.

    Returns (element_handle, stable_key) or (None, None). `skip` holds keys
    already tried (page numbers / indexes).
    """
    skip = skip or set()
    try:
        candidates = await page.query_selector_all("a, button, [role='button']")
    except Exception:
        return None, None

    upwork_page_el, upwork_page_key, upwork_page_idx = None, None, None
    aria_next, text_next, number_el, number_key = None, None, None, None

    for el in candidates:
        try:
            info = await el.evaluate(
                """el => {
                const t = (el.innerText || '').trim();
                const dt = el.getAttribute('data-test') || '';
                const idx = el.getAttribute('data-ev-page_index') || '';
                const labelTxt = el.getAttribute('aria-label') || '';
                const lb = el.getAttribute('aria-labelledby');
                let labelBy = '';
                if (lb) {
                    for (const id of lb.split(/\\s+/)) {
                        const n = document.getElementById(id);
                        if (n) labelBy += ' ' + (n.innerText || n.textContent || '');
                    }
                }
                const dead = el.hasAttribute('disabled')
                    || el.getAttribute('aria-disabled') === 'true'
                    || el.getAttribute('aria-current') === 'true'
                    || /(^|\\s)is?-?disabled(\\s|$)/.test(el.className || '')
                    || el.getAttribute('aria-hidden') === 'true';
                const inChrome = el.closest('nav, header, footer, [role=navigation], [role=banner]') !== null
                    && !/pagination/i.test(el.closest('nav') ? (el.closest('nav').getAttribute('aria-labelledby') || el.closest('nav').className || '') : '');
                const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6,legend')]
                    .filter(h => /reviews?|feedback|ratings?|testimonials?/i.test(h.innerText || ''));
                let afterHead = false;
                for (const h of heads) {
                    if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) {
                        afterHead = true; break;
                    }
                }
                return { t, dt, idx, aria: (labelTxt + ' ' + labelBy).trim(), dead, inChrome, afterHead };
            }"""
            )
        except Exception:
            continue

        if info["dead"] or info["inChrome"] or not info["afterHead"]:
            continue

        # 1) Upwork icon-only next arrow — the ideal control.
        if info["dt"] == "next-page":
            return el, "next"

        # 2) Upwork numbered page buttons (sr-only "go to page N").
        if info["dt"] == "pagination-item":
            key = info["idx"] or re.sub(r"\D", "", info["t"] or "") or "0"
            if key not in skip:
                if upwork_page_idx is None or int(key or 0) < int(upwork_page_idx or 99):
                    upwork_page_el, upwork_page_key, upwork_page_idx = el, key, key
            continue

        txt = re.sub(r"\s+", " ", info["t"] or "").strip()
        aria = re.sub(r"\s+", " ", info["aria"] or "").strip()

        # 3) aria-label "Next" (icon buttons on other sites).
        if aria_next is None and (re.search(r"\bnext\b", aria, re.I) or _NEXT_RE.match(aria)):
            aria_next = el
            continue

        # 4) visible text "Next / › / »".
        if txt and txt not in skip:
            if text_next is None and _NEXT_RE.match(txt):
                text_next = el
                continue
            # 5) plain page numbers.
            if re.match(r"^\d{1,3}$", txt) and number_el is None:
                number_el, number_key = el, txt

        # labelled "Next" via aria-labelledby tooltip (Upwork arrows use popper ids)
        if aria_next is None and re.search(r"\bnext\b", aria, re.I):
            aria_next = el

    for el, key in (
        (upwork_page_el, upwork_page_key),
        (aria_next, "next"),
        (text_next, "next"),
        (number_el, number_key),
    ):
        if el is not None:
            return el, key or "next"
    return None, None


# ---------------------------------------------------------------------------
# Scrolling
# ---------------------------------------------------------------------------


async def human_scroll_to_bottom(
    page: Page,
    max_seconds: float = 40.0,
    chunk: tuple[int, int] = (80, 360),
) -> dict:
    """Scroll to the bottom of the page the way a human reads it.

    - uneven wheel chunks (occasional big jumps)
    - micro-pauses between chunks
    - occasional upward "re-read" scrolls
    - tolerates lazy-load growth of the page height
    """
    start = time.monotonic()
    total_down = 0
    idle_rounds = 0

    while time.monotonic() - start < max_seconds:
        dy = random.randint(*chunk)
        if random.random() < 0.12:
            dy = random.randint(520, 950)  # jump ahead a bit

        await page.mouse.wheel(0, dy)
        total_down += dy

        if dy >= 500:
            await reading_pause()
        else:
            await pause(0.12, 0.45)

        # Re-read: scroll back up a little now and then.
        if random.random() < 0.18:
            up = random.randint(120, 420)
            await page.mouse.wheel(0, -up)
            total_down -= up
            await pause(0.25, 0.85)

        try:
            pos = await page.evaluate(
                "({y: window.scrollY || document.documentElement.scrollTop,"
                " h: Math.max(document.body.scrollHeight, document.documentElement.scrollHeight),"
                " v: window.innerHeight})"
            )
        except Exception:
            break

        at_bottom = pos["y"] + pos["v"] >= pos["h"] - 10
        idle_rounds = idle_rounds + 1 if at_bottom else 0
        if idle_rounds >= 2:
            break

    return {"scrolled_px": total_down, "seconds": round(time.monotonic() - start, 2)}


async def drift_back_up(page: Page) -> None:
    """Slowly drift back toward the top, like finishing a read and looking again."""
    for _ in range(random.randint(2, 4)):
        await page.mouse.wheel(0, -random.randint(600, 1400))
        await pause(0.2, 0.6)
    try:
        await page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    except Exception:
        pass
    await pause(0.3, 0.9)


async def slow_scan(page: Page, step_frac: float = 0.25, max_seconds: float = 30.0) -> dict:
    """Trudge down the page in small steps so lazy, scroll-triggered widgets
    (IntersectionObserver / on-scroll fetches — e.g. "Client's recent history")
    have time to load and render as each area enters the viewport."""
    start = time.monotonic()
    try:
        dims = await page.evaluate(
            "({h: Math.max(document.body.scrollHeight, document.documentElement.scrollHeight),"
            " v: window.innerHeight})"
        )
    except Exception:
        return {}
    step = max(140, int(dims["v"] * step_frac))

    while time.monotonic() - start < max_seconds:
        await page.mouse.wheel(0, step)
        await pause(0.35, 0.9)  # let widgets fetch & render
        try:
            h = await page.evaluate(
                "Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
            )
            y = await page.evaluate("window.scrollY || document.documentElement.scrollTop")
        except Exception:
            break
        if y + dims["v"] >= h - 5:
            # one last longer pause at the bottom for final renders
            await pause(0.8, 1.6)
            break
    return {"scan_seconds": round(time.monotonic() - start, 2)}


# ---------------------------------------------------------------------------
# Page-load "settle" ritual
# ---------------------------------------------------------------------------


async def settle(page: Page) -> None:
    """Right after navigation: a human moves the mouse and waits to orient."""
    await wander_mouse(page, moves=1)
    await think_pause()
    await page.mouse.wheel(0, random.randint(60, 180))  # tiny initial scroll
    await pause(0.2, 0.5)
