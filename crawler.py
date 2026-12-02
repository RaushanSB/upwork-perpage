"""Phase 2 — client job-history crawler (built on top of phase 1).

HUB-AND-SPOKE model ("a loop with sense"):

    YOUR URL (hub)  →  full phase-1 scrape + reviews (once)
         │
         ├─► job link 1 → SUMMARY only → COME BACK to the hub
         ├─► job link 2 → SUMMARY only → COME BACK to the hub
         └─► … until every link from the hub page is done

Rules (from the user's spec):
- job links come ONLY from the pasted URL's page (history widget tabs +
  'View more (N)' reveals + 'Other open jobs by this Client');
- each visited job gets a SUMMARY only — title, description, budget/rate,
  skills, level, duration, status + the history row's numbers
  (period, hours @ rate / fixed price, billed, freelancer). NO reviews —
  reviews exist only for the pasted URL;
- we NEVER follow job links found on the visited jobs (no transitive crawl);
- after every job we come BACK to the hub before opening the next one;
- each job is scraped at most once — remembered in .job-state.json across
  ALL future runs (failed jobs are NOT remembered, so they retry);
- human pacing throughout.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from playwright.async_api import Page

import human
from extract import extract_full_content
from fields import extract_fields

STATE_PATH = Path(__file__).parent / ".job-state.json"

_JOB_ID_RE = re.compile(r"~(\d{10,})")
_JOB_LINK_RE = re.compile(r"/(?:jobs/~\d|freelance-jobs/apply/|nx/jobs/)")

# history row numbers shown next to each entry in the widget (real markup)
_ROW_PERIOD = re.compile(r"([A-Z][a-z]{2,8}\s+\d{4})\s*[-–—]\s*([A-Z][a-z]{2,8}\s+\d{4}|Ongoing|Present|O)\b")
_ROW_HOURS_RATE = re.compile(r"([\d,.]+)\s*hrs?\s*@\s*\$([\d,.]+)")
_ROW_BILLED = re.compile(r"Billed:\s*\$?([\d,.]+)")
_ROW_FIXED = re.compile(r"Fixed-price\s*\$?([\d,.]+)")
_ROW_FREELANCER = re.compile(r"To freelancer:\s*([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*){0,2})")

# fields kept in phase-2 job summaries (no reviews, no client identification)
_KEEP = (
    "title", "posted", "posted_date", "location",
    "budget", "budget_type", "budget_amounts",
    "experience_level", "project_type", "workplace_type", "contract_note",
    "skills", "skills_more_count", "description",
)


def job_key(url: str) -> str:
    """Stable identity for a job: its Upwork ID when present, else the URL."""
    m = _JOB_ID_RE.search(url or "")
    if m:
        return "id:" + m.group(1)
    p = urlparse(url or "")
    return "url:" + (p.netloc + p.path).rstrip("/").lower()


def load_state(path: Path = STATE_PATH) -> dict:
    try:
        s = json.loads(path.read_text(encoding="utf-8"))
        s.setdefault("done", {})
        s.setdefault("alias", {})
        return s
    except Exception:
        return {"done": {}, "alias": {}}


def save_state(state: dict, path: Path = STATE_PATH) -> None:
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_row(row_text: str) -> dict:
    """Pull the history-row numbers out of an entry's text block."""
    out: dict = {}
    if not row_text:
        return out
    m = _ROW_PERIOD.search(row_text)
    if m:
        out["period"] = f"{m.group(1)} - {m.group(2)}"
    m = _ROW_HOURS_RATE.search(row_text)
    if m:
        out["hours"] = m.group(1)
        out["rate"] = f"${m.group(2)}"
    m = _ROW_BILLED.search(row_text)
    if m:
        out["billed"] = f"${m.group(1)}"
    m = _ROW_FIXED.search(row_text)
    if m and "billed" not in out:
        out["fixed_price"] = f"${m.group(1)}"
    m = _ROW_FREELANCER.search(row_text)
    if m:
        name = m.group(1).strip()
        # don't swallow a following date word ("Shash Kumar Sep 2026 - ...")
        name = re.sub(r"\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*$", "", name)
        out["freelancer"] = name
    return out


async def _harvest_links(page: Page) -> list[dict]:
    """Job links from the CLIENT's widgets only (history + other open jobs).
    Never follows 'explore similar jobs' or any other clients' links."""
    try:
        return await page.evaluate(
            """() => {
            const out = [], seen = new Set();
            const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
            const jobPath = href => {
                let u;
                try { u = new URL(href, location.href); } catch (e) { return false; }
                const path = u.pathname;  // query is IGNORED — profile links carry
                                          // ?referrer_url_path=/jobs/... and must not match
                if (/(^|\\/)(freelancers|companies|agency|apps|ab)\\//.test(path)) return false;
                if (/\\/(nx\\/search|talent\\/direct|nx\\/freelancers)/.test(path)) return false;
                return /(^|\\/)jobs\\/~\\d|\\/freelance-jobs\\/apply\\/|\\/nx\\/jobs\\//.test(path);
            };
            const isJob = a => a.getClientRects().length > 0 && jobPath(a.getAttribute('href') || '');
            const heads = [...document.querySelectorAll(
                'h1,h2,h3,h4,h5,h6,[role=heading],header strong,strong,[class*=section-title],[class*=card-title]')]
                .filter(h => /Client's recent history|Other open jobs by this Client/i.test(norm(h.innerText || '')));
            for (const h of heads) {
                const source = /recent history/i.test(norm(h.innerText || '')) ? 'history' : 'open_jobs';
                let box = h;
                for (let d = 0; d < 6 && box; d++, box = box.parentElement) {
                    const jobLinks = [...(box.querySelectorAll('a[href]') || [])].filter(isJob);
                    const t = norm(box.innerText || '');
                    if (jobLinks.length >= 1 && t.length < 10000) {
                        for (const a of jobLinks) {
                            let href = a.getAttribute('href');
                            try { href = new URL(href, location.href).href; } catch (e) {}
                            href = href.split('?')[0].split('#')[0];
                            if (seen.has(href)) continue;
                            seen.add(href);
                            // entry container around the link (for row numbers):
                            // pick the LARGEST ancestor that still looks like one entry
                            let entry = a, best = a;
                            for (let k = 0; k < 8 && entry.parentElement; k++) {
                                entry = entry.parentElement;
                                const et = norm(entry.innerText || '');
                                if (et.length <= 1600) best = entry; else break;
                            }
                            out.push({
                                href,
                                label: norm(a.innerText || a.getAttribute('aria-label') || ''),
                                source,
                                row_text: norm((best && best.innerText) || '').slice(0, 1600),
                            });
                        }
                        break;
                    }
                }
            }
            return out;
        }"""
        )
    except Exception:
        return []


async def _click_history_tabs(page: Page, verbose: bool = False) -> int:
    """Click the history widget's tab labels ("Jobs in progress", "Completed…")
    so every tab's links get revealed."""
    clicked = 0
    try:
        els = await page.query_selector_all("a, button, [role='tab'], [role='button']")
    except Exception:
        return 0
    for el in els:
        try:
            t = await el.evaluate(
                "e => (e.innerText || e.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim()"
            )
        except Exception:
            continue
        if not re.fullmatch(r"(Jobs in progress|All completed jobs|Completed jobs|Completed|All jobs|Jobs \(\d+\))", t or "", re.I):
            continue
        if await human.safe_click(el, page):
            clicked += 1
            if verbose:
                print(f"    [crawl] tab clicked: {t!r}")
            await human.pause(1.2, 2.4)
    return clicked


def _detect_status(text: str) -> str:
    if re.search(r"This job is no longer available", text, re.I):
        return "no longer available"
    if re.search(r"Submit a proposal|Apply now|Accept and apply", text, re.I):
        return "open"
    return "unknown"


def _looks_like_job(text: str, fields: dict) -> bool:
    """Guard against profile/other pages sneaking in: a real job page always
    has job facts. Freelancer profiles have none of these."""
    if fields.get("budget") or fields.get("experience_level") or fields.get("project_type"):
        return True
    return bool(re.search(
        r"Activity on this job|About the client|Experience Level|Submit a proposal|Skills and Expertise",
        text or "", re.I))


def _summary_from(fields: dict, data: dict, url: str) -> dict:
    """Job summary for phase 2 — job facts only: no reviews, no client block."""
    s = {k: fields.get(k) for k in _KEEP if fields.get(k) is not None}
    s["job_key"] = job_key(data.get("final_url") or url)
    s["url"] = data.get("final_url") or url
    s["status"] = _detect_status(data.get("text") or "")
    return s


async def crawl_client_jobs(
    page: Page,
    input_url: str,
    input_title: str,
    out_root: str | Path,
    *,
    verbose: bool = False,
    max_jobs: int = 5,
    batch_size: int = 0,
    after_batch=None,
    deadline: float | None = None,
) -> dict:
    """Hub-and-spoke crawl. Called by scrape_url AFTER phase 1 finished on
    the input job page — the page is open, expanded and human-scrolled.

    batch_size > 0: after every N newly saved jobs, call after_batch(doc, stats).
    If it returns "stop" (or awaits to "stop"), the crawl ends early.
    max_jobs still caps the total when > 0 (0 = no total cap / end of list).
    deadline: time.monotonic() cutoff — stop cleanly when exceeded (cooperative
    timeout; works even when asyncio cancel is swallowed).
    """
    out_root = Path(out_root).expanduser().resolve()
    state = load_state()
    input_key = job_key(input_url)
    state["done"].setdefault(input_key, {"url": input_url, "title": input_title,
                                        "saved_at": "phase1", "via": "input"})

    # v2026.10.23.1: client.json sits at the SAME level as page.txt
    # (job-N/client.json), no extra sub-folder.
    client_dir = out_root
    client_dir.mkdir(parents=True, exist_ok=True)
    client_json = client_dir / "client.json"

    doc = {"source_job": {"url": input_url, "title": input_title},
           "updated_at": "", "jobs": []}
    if client_json.exists():
        try:
            old = json.loads(client_json.read_text(encoding="utf-8"))
            if isinstance(old.get("jobs"), list):
                doc["jobs"] = old["jobs"]
        except Exception:
            pass
    have = {j.get("job_key") for j in doc["jobs"]}

    stats = {
        "discovered": 0, "saved": 0, "skipped_done": 0, "skipped_not_job": 0,
        "failed": 0, "client_dir": str(client_dir), "stopped_early": False,
        "batches": 0, "queue_left": 0, "timed_out": False,
    }
    queue: list[dict] = []
    seen_keys = {input_key}
    saved_since_batch = 0

    def _expired(where: str = "") -> bool:
        if deadline is None or time.monotonic() < deadline:
            return False
        stats["timed_out"] = True
        stats["stopped_early"] = True
        left = max(0.0, time.monotonic() - deadline)
        print(
            f"  phase 2: deadline hit{(' @ ' + where) if where else ''} "
            f"(+{left:.0f}s over) — stopping crawl",
            flush=True,
        )
        return True

    # ---- discovery ONCE, on the hub page (already expanded by phase 1) ----
    try:
        from scraper import _phase1_limits
        _lim = _phase1_limits()
        _p2_expand = int(_lim.get("phase2_expand") or 80)
        _p2_scan = float(_lim.get("phase2_scan") or 12)
    except Exception:
        _p2_expand, _p2_scan = 80, 12.0
    if _expired("before discovery"):
        client_json.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        save_state(state)
        return stats
    await _click_history_tabs(page, verbose=verbose)
    if _expired("after history tabs"):
        client_json.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        save_state(state)
        return stats
    await human.expand_hidden(page, max_clicks=_p2_expand, verbose=verbose)  # View more (N)
    await human.pause(0.6, 1.4)
    for l in await _harvest_links(page):
        stats["discovered"] += 1
        k = job_key(l["href"])
        if k in seen_keys:
            continue
        seen_keys.add(k)
        queue.append({**l, "key": k, "ref": input_url})

    async def _maybe_stop_after_batch() -> bool:
        """Return True if the caller asked us to stop."""
        nonlocal saved_since_batch
        if not batch_size or saved_since_batch < batch_size or after_batch is None:
            return False
        saved_since_batch = 0
        stats["batches"] += 1
        print(f"  phase 2: batch {stats['batches']} complete "
              f"({stats['saved']} other job(s) saved) — identity check ...",
              flush=True)
        decision = after_batch(doc, stats)
        if hasattr(decision, "__await__"):
            decision = await decision
        if str(decision or "").strip().lower() == "stop":
            stats["stopped_early"] = True
            return True
        return False

    # ---- hub-and-spoke: each job one by one, COME BACK every time ----
    # RULE: NO link can stop the hunt. Job -> save; freelancer/other -> skip;
    # any error -> note it. In EVERY case: back to the hub, then the next link.
    while queue and (not max_jobs or len(doc["jobs"]) < max_jobs):  # 0 = to the end of the list
        if _expired("queue loop"):
            break
        item = queue.pop(0)
        key = state["alias"].get(item["key"], item["key"])
        if key in state["done"] or key in have:
            stats["skipped_done"] += 1
            if verbose:
                print(f"    [crawl] skip (already done): {item.get('label') or item['href']}")
            continue  # never left the hub — nothing to come back from

        try:
            await human.think_pause()
            await human.pause(0.8, 1.8)
            opened = True
            try:
                await page.goto(item["href"], timeout=60_000, wait_until="domcontentloaded")
                await human.pause(0.6, 1.2)
                try:
                    # analytics keep pinging forever on some pages — 'networkidle'
                    # is a bonus, never a requirement
                    await page.wait_for_load_state("networkidle", timeout=6_000)
                except Exception:
                    pass
            except asyncio.CancelledError:
                raise  # must not swallow — Python 3.9 CancelledError ⊂ Exception
            except Exception as e:
                opened = False
                stats["failed"] += 1
                print(f"  [crawl] ✗ failed to open {item['href']}: {e}", flush=True)
                # NOT remembered as done -> retried in a future run

            if opened:
                try:
                    # waits + expansion (description 'more' etc. — but we never save reviews)
                    await human.pause(0.6, 1.4)
                    await human.slow_scan(page, max_seconds=_p2_scan)
                    await human.expand_hidden(page, max_clicks=_p2_expand, verbose=verbose)
                    try:
                        from scraper import wait_dom_quiet
                        await wait_dom_quiet(page, quiet_ms=1500, max_s=8)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass

                    data = await extract_full_content(page, item["href"], include_html=False)
                    if (data.get("stats", {}).get("text_chars") or 0) < 80:
                        raise RuntimeError("almost no text")
                    fields = extract_fields(data)
                    # a non-job page (freelancer profile etc.) is skipped AND remembered,
                    # so we never waste a visit on it again — and the hunt CONTINUES
                    if not _looks_like_job(data.get("text") or "", fields):
                        stats["skipped_not_job"] += 1
                        nonjob_key = job_key(data.get("final_url") or item["href"])
                        state["done"][nonjob_key] = {"url": item["href"], "title": fields.get("title") or "",
                                                     "saved_at": "skipped:not-a-job", "via": item["ref"]}
                        save_state(state)
                        print(f"  [crawl] skipped (not a job page) — back to hub, trying the NEXT job link: {item['href']}")
                    else:
                        summary = _summary_from(fields, data, item["href"])
                        final_key = summary["job_key"]
                        if final_key != key:
                            state["alias"][key] = final_key
                            key = final_key
                        if key in state["done"] or key in have:
                            stats["skipped_done"] += 1
                            if verbose:
                                print(f"    [crawl] skip (already done): {summary.get('title') or item['href']}")
                        else:
                            summary["found_via"] = {"source": item["source"], "ref_url": item["ref"],
                                                    "label": item.get("label")}
                            row = parse_row(item.get("row_text") or "")
                            if row:
                                summary["found_via"]["row"] = row
                            summary["saved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

                            doc["jobs"].append(summary)
                            have.add(key)
                            state["done"][key] = {"url": summary["url"], "title": summary["title"],
                                                  "saved_at": summary["saved_at"], "via": item["ref"]}
                            save_state(state)
                            doc["updated_at"] = summary["saved_at"]
                            client_json.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
                            stats["saved"] += 1
                            saved_since_batch += 1
                            print(f"  [crawl] ✅ saved job ({stats['saved']}): {summary.get('title') or summary['url']}")
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    stats["failed"] += 1
                    print(f"  [crawl] ✗ extraction failed for {item['href']}: {e}", flush=True)
        except asyncio.CancelledError:
            # CRITICAL: on Py3.9 CancelledError subclasses Exception. Swallowing
            # it here made asyncio.wait_for "timeouts" wait until crawl finished.
            raise
        except Exception as e:
            # belt & braces: NOTHING may stop the hunt mid-list
            stats["failed"] += 1
            print(f"  [crawl] ✗ unexpected error on {item.get('href')}: {e}", flush=True)
        finally:
            # COME BACK to the hub before the next job — ALWAYS, like a real user
            # (skip if we were cancelled / deadline-hit — don't start more nav)
            if not stats.get("timed_out"):
                try:
                    await _come_back(page, input_url)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

        # identity gate between batches (after returning to hub)
        if stats.get("timed_out"):
            break
        if await _maybe_stop_after_batch():
            print("  phase 2: stopping early (identity gate)", flush=True)
            break

    # leftover partial batch: still offer one identity check when adaptive
    if (batch_size and after_batch and not stats["stopped_early"]
            and saved_since_batch > 0 and not queue and not stats.get("timed_out")):
        stats["batches"] += 1
        print(f"  phase 2: final partial batch ({saved_since_batch} job(s)) "
              f"— identity check ...", flush=True)
        decision = after_batch(doc, stats)
        if hasattr(decision, "__await__"):
            decision = await decision
        if str(decision or "").strip().lower() == "stop":
            stats["stopped_early"] = True

    stats["queue_left"] = len(queue)
    doc["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    client_json.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    save_state(state)
    return stats


async def _come_back(page: Page, hub_url: str) -> None:
    """Return to the pasted URL after each job (browser Back, then a direct
    hop as fallback). The hub page is where the next link is clicked from."""
    await human.pause(0.6, 1.4)
    try:
        await page.go_back(timeout=15_000, wait_until="domcontentloaded")
        if _JOB_ID_RE.search(page.url or "") and job_key(page.url) != job_key(hub_url):
            raise RuntimeError("back did not land on the hub")
        await human.pause(0.4, 1.0)
        return
    except Exception:
        pass
    try:
        await page.goto(hub_url, timeout=60_000, wait_until="domcontentloaded")
        await human.pause(0.5, 1.2)
    except Exception:
        pass
