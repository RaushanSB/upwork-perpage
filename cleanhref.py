#!/usr/bin/env python3
"""Option 4 — Cleaning href.

Takes an `all-hrefs.txt` (the one option 2 writes into `search-debug/`) and
keeps ONLY the job-card lines, then **rewrites that same file**. No new file,
no browser, no scraping.

THE RULE (exact):
    keep a line only if it ENDS WITH  /search/jobs
    -- strictly at the END: not at the start, not in the middle.

Why that works: every job card Upwork renders on a search page points at

    https://www.upwork.com/jobs/<Title-Slug>_~<ID>/?referrer_url_path=/nx/search/jobs

so a real job line always ends with `/search/jobs`. The junk lines never do:

    .../nx/search/jobs?amount=5000&location=...   <- query continues, so it does
                                                     NOT end with /search/jobs
    /nx/find-work     /ab/messages/rooms/      /apps/uma     /nx/tax/
    support.help...   /legal                   privacy...    javascript:

Everything that is kept is kept EXACTLY as it was written — not trimmed, not
rewritten, not shortened, not re-ordered, not de-duplicated.

Safety:
  * before the file is overwritten, the original is saved once as
    `all-hrefs.txt.bak` (created only if it does not already exist, so a second
    run never overwrites your one good backup);
  * if zero job lines are found, the file is left completely untouched — a
    wrong path or a differently-shaped page can never wipe your hrefs.

No imports from the scraper: this is pure text work.
"""

from __future__ import annotations

import sys
from pathlib import Path

KEEP_SUFFIX = "/search/jobs"   # the line must END with exactly this
BACKUP_SUFFIX = ".bak"


def _strip_wrapping_quotes(text: str) -> str:
    """Make a pasted path safe: drop one layer of quotes, incl. typographic."""
    s = (text or "").strip()
    for a, b in (('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019")):
        if len(s) >= 2 and s.startswith(a) and s.endswith(b):
            return s[1:-1].strip()
    return s


def is_job_line(line: str) -> bool:
    """True when the line ends with /search/jobs (optional trailing slash).

    Upwork currently emits:
      .../?referrer_url_path=/nx/search/jobs/
    so we strip a final '/' before the suffix check.
    """
    s = line.rstrip().lower().rstrip("/")
    return s.endswith(KEEP_SUFFIX)


def clean_href_file(path_text: str, *, stream=sys.stdout) -> int:
    """Clean one all-hrefs.txt in place. Returns a process exit code."""

    def say(msg: str = "") -> None:
        print(msg, file=stream, flush=True)

    raw_path = _strip_wrapping_quotes(path_text)
    if not raw_path:
        say("error: no path given.")
        return 1

    path = Path(raw_path).expanduser()
    if path.is_dir():
        say(f"error: that is a folder, not a file: {path}")
        say("       give the full path to all-hrefs.txt (e.g. .../search-debug/all-hrefs.txt)")
        return 1
    if not path.is_file():
        say(f"error: file not found: {path}")
        say("       paste the full path to all-hrefs.txt — no quotes needed at this prompt.")
        return 1

    try:
        original = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        say(f"error: could not read {path} ({type(e).__name__}: {e})")
        return 1

    lines = original.splitlines()
    kept = [ln for ln in lines if is_job_line(ln)]
    removed = [ln for ln in lines if not is_job_line(ln)]
    # a blank line is not "content" — do not report it as something removed
    removed_content = [ln for ln in removed if ln.strip()]

    say(f"[clean] file: {path}")
    say(f"[clean] {len(lines)} line(s) read — {len(kept)} job line(s), "
        f"{len(removed_content)} other line(s)")

    if not kept:
        say("[clean] 0 lines end with '/search/jobs' — file left UNCHANGED.")
        say("[clean] check that this is really an all-hrefs.txt from option 2,")
        say("[clean] and that the search page had job cards on it.")
        return 1

    duplicates = len(kept) - len(set(kept))
    if duplicates:
        say(f"[clean] note: {duplicates} duplicate line(s) kept as-is (the scraper "
            f"skips already-done jobs anyway)")

    # show a taste of what happened, so it is obvious the rule worked
    for ln in kept[:3]:
        say(f"[clean]   keep: {ln[:110]}{'…' if len(ln) > 110 else ''}")
    if len(kept) > 3:
        say(f"[clean]   … and {len(kept) - 3} more job line(s)")
    for ln in removed_content[:3]:
        say(f"[clean]   drop: {ln[:110]}{'…' if len(ln) > 110 else ''}")
    if len(removed_content) > 3:
        say(f"[clean]   … and {len(removed_content) - 3} more dropped line(s)")

    backup = path.with_name(path.name + BACKUP_SUFFIX)
    if not backup.exists():
        try:
            backup.write_text(original, encoding="utf-8")
            say(f"[clean] original saved once as: {backup.name}")
        except Exception as e:  # noqa: BLE001
            say(f"[clean] ⚠ could not write the backup ({e}) — aborting so nothing is lost.")
            return 1
    else:
        say(f"[clean] backup already exists ({backup.name}) — left alone")

    try:
        path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        say(f"[clean] error: could not write {path} ({type(e).__name__}: {e})")
        return 1

    say(f"[clean] ✓ rewritten in place: {len(kept)} job line(s) left in {path.name}")
    say("[clean] this file can now be used directly as the doc in option 3.")
    return 0


def ask_and_clean(stream=sys.stdout) -> int:
    """Menu entry: ask for the path, then clean it (whole line, no quotes)."""
    print("\U0001F9F9 Cleaning href — keep only the job links, rewrite the same file",
          file=stream, flush=True)
    print("   rule: keep a line only if it ends with '/search/jobs'", file=stream, flush=True)
    try:
        path_text = input("Path to the all-hrefs.txt: ")
    except (EOFError, KeyboardInterrupt):
        print("\n[clean] cancelled.", file=stream, flush=True)
        return 1
    return clean_href_file(path_text, stream=stream)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(clean_href_file(sys.argv[1]))
    sys.exit(ask_and_clean())
