"""Browser session for Upwork scraping.

Default (leads-gen style): attach to a real Google Chrome started by
`./launch-chrome.sh` over CDP — reuses your real login / cookies / fingerprint.

Fallback: launch Playwright Chromium with a persistent profile + stealth patches
(only when CDP is disabled or unreachable and USE_CDP is False).
"""

from __future__ import annotations

import os
import random
import re
import subprocess
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Optional

from playwright.async_api import Browser, BrowserContext, async_playwright

COMMON_VIEWPORTS = [
    (1366, 768),
    (1536, 864),
    (1440, 900),
    (1920, 1080),
    (1280, 800),
]

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--lang=en-US,en",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
]


@dataclass
class StealthSession:
    context: BrowserContext
    browser_version: str
    user_agent: str
    viewport: tuple[int, int]
    via_cdp: bool = False


def _cfg(name: str, default=None):
    try:
        import config as _c
        return getattr(_c, name, default)
    except Exception:
        return default


def default_cdp_url() -> str:
    return (
        (os.environ.get("CHROME_CDP_URL") or "").strip()
        or str(_cfg("CDP_URL", "http://127.0.0.1:9222") or "http://127.0.0.1:9222")
    )


def use_cdp_by_default() -> bool:
    env = (os.environ.get("UPWORK_USE_CDP") or "").strip().lower()
    if env in ("0", "false", "no", "off"):
        return False
    if env in ("1", "true", "yes", "on"):
        return True
    return bool(_cfg("USE_CDP", True))


def cdp_reachable(cdp_url: str | None = None, timeout: float = 1.5) -> bool:
    url = (cdp_url or default_cdp_url()).rstrip("/") + "/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except Exception:
        return False


def _chromium_version(executable: str) -> str:
    try:
        out = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout.strip()
        m = re.search(r"(\d+(?:\.\d+)+)", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "120.0.0.0"


def _cdp_connect_hint(cdp_url: str) -> str:
    return (
        f"Could not connect to Chrome at {cdp_url}.\n"
        f"  1) Run:  ./launch-chrome.sh\n"
        f"  2) Log into Upwork in that window\n"
        f"  3) Leave it open, then re-run the scraper\n"
        f"Or set USE_CDP=False in config.py to use Playwright Chromium instead."
    )


@asynccontextmanager
async def stealth_browser(
    *,
    headless: bool = False,
    proxy: Optional[str] = None,
    profile_dir: Optional[str | Path] = None,
    locale: str = "en-US",
    timezone_id: str = "America/New_York",
    viewport: Optional[tuple[int, int]] = None,
    cdp_url: Optional[str] = None,
    use_cdp: Optional[bool] = None,
) -> AsyncIterator[StealthSession]:
    """Attach to real Chrome (CDP) or launch Playwright Chromium.

        async with stealth_browser() as s:
            page = await s.context.new_page()
    """
    pw = await async_playwright().start()
    context: Optional[BrowserContext] = None
    browser: Optional[Browser] = None
    via_cdp = False
    w, h = viewport or random.choice(COMMON_VIEWPORTS)

    try:
        want_cdp = use_cdp_by_default() if use_cdp is None else bool(use_cdp)
        endpoint = (cdp_url or default_cdp_url()).strip()

        if want_cdp:
            if not cdp_reachable(endpoint):
                raise RuntimeError(_cdp_connect_hint(endpoint))
            try:
                browser = await pw.chromium.connect_over_cdp(endpoint)
            except Exception as e:
                raise RuntimeError(_cdp_connect_hint(endpoint) + f"\n  detail: {e}") from e
            if browser.contexts:
                context = browser.contexts[0]
            else:
                context = await browser.new_context()
            via_cdp = True
            version = "cdp-chrome"
            try:
                # Best-effort version from CDP
                ver = await browser.version()
                if ver:
                    version = ver
            except Exception:
                pass
            ua = ""
            try:
                if context.pages:
                    ua = await context.pages[0].evaluate("navigator.userAgent")
            except Exception:
                pass
            print(f"[browser] CDP attached → {endpoint}  (real Chrome session)", flush=True)
            yield StealthSession(
                context=context,
                browser_version=version,
                user_agent=ua or "cdp",
                viewport=(w, h),
                via_cdp=True,
            )
            return

        # ---- fallback: Playwright Chromium + stealth ----
        from playwright_stealth import Stealth

        exe = pw.chromium.executable_path
        version = _chromium_version(exe)
        major = version.split(".")[0]
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
        )
        sec_ch_ua = (
            f'"Not_A Brand";v="8", "Chromium";v="{major}", "Google Chrome";v="{major}"'
        )
        ctx_opts = dict(
            user_agent=ua,
            viewport={"width": w, "height": h},
            screen={"width": w, "height": h},
            locale=locale,
            timezone_id=timezone_id,
            device_scale_factor=1,
            is_mobile=False,
            has_touch=False,
        )
        launch_opts = dict(
            headless=headless,
            args=[*LAUNCH_ARGS, f"--window-size={w},{h}"],
            ignore_default_args=["--enable-automation"],
        )
        if proxy:
            launch_opts["proxy"] = {"server": proxy}

        stealth = Stealth(
            chrome_runtime=True,
            navigator_user_agent_override=ua,
            sec_ch_ua_override=sec_ch_ua,
            navigator_languages_override=(locale, "en"),
            navigator_platform_override="Win32",
        )

        if profile_dir:
            profile_path = Path(profile_dir).expanduser().resolve()
            profile_path.mkdir(parents=True, exist_ok=True)
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_path),
                channel="chromium",
                **launch_opts,
                **ctx_opts,
            )
        else:
            browser = await pw.chromium.launch(channel="chromium", **launch_opts)
            context = await browser.new_context(**ctx_opts)

        await stealth.apply_stealth_async(context)
        print("[browser] Playwright Chromium launched (CDP off)", flush=True)
        yield StealthSession(
            context=context,
            browser_version=version,
            user_agent=ua,
            viewport=(w, h),
            via_cdp=False,
        )
    finally:
        # CDP: never close the user's Chrome — only drop the Playwright connection.
        if via_cdp:
            if browser is not None:
                try:
                    await browser.close()  # disconnects CDP client; Chrome stays up
                except Exception:
                    pass
        else:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
        try:
            await pw.stop()
        except Exception:
            pass
