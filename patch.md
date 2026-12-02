# scraper.py — the ONLY file touched in your existing code (5 small edits)

> **NEW FEATURE:** every report now carries `job_source` — the job's own link
> from `all-hrefs.txt` (line N = job-N). It is the FIRST key in the result JSON,
> printed at the top of the PDF, and the first data row of the CSV. It is added
> by CODE (never guessed by the AI). In standalone mode `run.py` asks one extra
> optional paste ("Job link"); empty -> the value is `null`. Files changed for
> this: `run.py` + `automate.py` only.

> **NEW FEATURE:** `master.json` — the crisp file you can SHARE. Inside
> `automation-output/`, one entry per job: `"job-N": {name, contact, links, ...}`.
> Written after every job and refreshed at the end of the run. Exactly one
> Upwork link inside it: the job's own post under the key `"upwork job post"`
> (second last, before `other_important`), taken from `job_source` by code.
> All other Upwork links are stripped. Fill old folders without re-analyzing:
> `python3 automate.py --build-master`. The search queries are also steered to
> LinkedIn / social-media / people-search, and Upwork queries are dropped in
> code. Files changed: `run.py` + `automate.py` + ONE new rule line in
> `prompt.txt` (exact block at the bottom of this file).

> **NEW FEATURE:** options 1 & 3 now run the FULL Gemini/Serper pipeline,
> exactly like option 5. Every finished job gets `result_*.pdf/csv/json` in
> `automation-output/job-N/` (option 1: `automation-output/<page-name>/`) and
> `master.json` keeps updating — with resume: re-run option 3 on the same doc
> and done jobs are skipped while the rest are scraped AND analyzed into the
> same folders. New code lives in `automate.py`; `scraper.py` gets 3 more tiny
> menu edits (Edits 6–9 at the bottom of this file).

> **NEW FEATURE (2026-10-24):** menu OPTION 6 - "Threaded search
> automation". The same pipeline as option 5, but TWO scrapers work at
> the same time: odd jobs (1, 3, 5, ...) to scraper A, even jobs
> (2, 4, 6, ...) to scraper B. Strict split, B starts 23 seconds after A,
> same pauses, same `job-N` folders and writing, same one analysis worker.
> Options 1-5 are unchanged. Files changed: `search.py` (`run_doc` gets a
> `threaded` mode, default off), `automate.py` (3 tiny pass-through
> edits), `scraper.py` (Edit 9 - the menu entry). See CHANGES-BY-HAND 8.

> **UPDATE (2026-10-24, option 6 round 2):** option 6 now accepts BOTH
> inputs - a search link AND an href file. Href file = the file IS the job
> list (search step skipped; Cleaning runs on a copy inside the run folder,
> the original file is never touched). And it resumes FULLY: each run folder
> remembers its input (`.run-source.txt`); starting option 6 again with the
> same input continues in the SAME folder - done jobs skip, the rest finish,
> one `master.json` holds ALL jobs. Options 1-5 unchanged. Files changed:
> `automate.py` only (`_find_run_dir` helper + the [auto 1/3] dispatcher;
> see CHANGES-BY-HAND 8.5).

> **NEW FEATURE (2026-10-24):** Serper details are now TESTED by Gemini. One
> extra Gemini call per job checks EVERY Google hit against the client and
> grades it with a confidence metric (`High (90%)`, `Medium (60%)`,
> `Low (30%)`; `Unverified` only if the check itself failed). Nothing is
> dropped: all hits land in a NEW `"web research"` list inside `master.json`
> (right before `"upwork job post"`), each as `{"detail": ..., "confidence":
> ...}`. Only verified values fill the report fields. Verification ALWAYS
> runs now - the old `SERPER_VERIFY` / `SERPER_MAX_ROUNDS` lines in
> `config.py` are ignored (one Serper round + one verify call per job).
> The verify call rides the same key failover (rolling key circle). Files
> changed: `run.py` + a 1-line `automate.py` banner fix (7.9 in
> CHANGES-BY-HAND). `run.py` keeps a `SERPER_MAX_ROUNDS = 1` compat
> constant so an OLDER `automate.py` keeps working too. `prompt.txt` and
> `scraper.py` untouched. IMPORTANT: if you mix new `run.py` with an old
> `automate.py` and see `AttributeError: ... SERPER_MAX_ROUNDS`, either
> take the new `run.py` (it has the compat constant) or apply the 1-line
> fix in CHANGES-BY-HAND section 7.9.

> **NEW FEATURE (updated 2026-10-24, v3):** Gemini keys now run in a ROLLING
> circle: every call continues with the NEXT key after the one that answered
> (a new job never restarts at key 1), and every attempt flips to the next
> model (3.5-flash <-> 3.8-flash). A rate-limited key gets ONE turn:
> try -> wait 45s -> try -> wait 90s -> DIRECTLY the next key (no 3rd try).
> One cycle through all keys only; if every key is still rate-limited the job
> is marked failed and the run continues (nothing is lost). The waits are ONE
> optional `config.py` line: `RATE_LIMIT_WAITS = [45, 90]`. Files changed:
> `run.py` + optionally that one `config.py` line (older lines like
> `RATE_LIMIT_WAIT_S` / `RATE_LIMIT_MAX_WAITS` are ignored).

> **BUG FIX (important):** if you installed `automate.py` earlier and it crashed at
> the end with `worker.join()` / `self._stop()` / `'Event' object is not callable`
> (Python 3.12 only) — that is fixed. Either copy the new `automate.py` from this
> kit over the old one, or apply the 2-line rename shown at the bottom of this file.

Your scraper engine core (the scraping itself) and the web app are
**untouched**. The menu edits below only add option 5, the options-1/3
analysis hooks. Apply them by hand if your
local `scraper.py` differs from the export — or just use the pre-patched
`scraper.py` from this kit (it is byte-identical to your export apart from
the 5 edits below).

---

## Edit 1 — menu docstring (inside `interactive_menu`)

BEFORE:
```python
    """The 4-option menu (terminal). The web UI shows the three scrape modes."""
```
AFTER:
```python
    """The 5-option menu (terminal). The web UI shows the three scrape modes."""
```

## Edit 2 — new menu line (after the "4. Cleaning href" print)

BEFORE:
```python
    print("  4. Cleaning href    (an all-hrefs.txt \u2014 keep ONLY the job links, rewrite the same file)")
```
AFTER:
```python
    print("  4. Cleaning href    (an all-hrefs.txt \u2014 keep ONLY the job links, rewrite the same file)")
    print("  5. Automate         (search URL -> option 2 -> 4 -> 3 + Gemini/Serper analysis in parallel)")
```

## Edit 3 — the choice prompt

BEFORE:
```python
    choice = input("Choose 1/2/3/4: ").strip()
```
AFTER:
```python
    choice = input("Choose 1/2/3/4/5: ").strip()
```

## Edit 4 — the option-5 branch (inserted just before the final error line)

BEFORE:
```python
    print("error: choose 1, 2, 3 or 4", file=sys.stderr)
```
AFTER:
```python
    if choice == "5":
        url = input("Search/filter URL: ").strip()
        if not re.match(r"^https?://", url, re.I):
            print(f"error: URL must start with http:// or https:// \u2014 got: {url}", file=sys.stderr)
            return 1
        from automate import run_automate
        return run_automate(args, url)
    print("error: choose 1, 2, 3, 4 or 5", file=sys.stderr)
```

## Edit 5 — the error message text

Covered by edit 4 (`"1, 2, 3, 4 or 5"`).

---

## Bug fix — `automate.py` (2 lines, if you keep your current copy)

**Fix 3 (mid-phase-2 firing):** older `automate.py` started analysis as soon as
`client.json` + `page.txt` merely *existed* — but the engine writes `client.json`
progressively during phase 2, so analysis could start with an incomplete client
(only some of the client's other jobs crawled). The new `automate.py` queues a
job for analysis only when its FULL scrape (incl. phase 2) has finished.
Copy the new file over the old one.

**Fix 2 (also important):** older `automate.py` wrapped the analysis call in
`asyncio.run(...)`, but `run.py`'s `process_pair` is a plain synchronous function.
The analysis still ran and wrote its files, but then every job was wrongly marked
"failed". The new `automate.py` calls it directly (and still supports an async
version if that ever changes). Just copy the new file over the old one.

The old file had `self._stop = threading.Event()` inside `AnalyzeWorker.__init__`.
That name **shadows** `threading.Thread`'s internal `_stop()` cleanup method, so on
Python 3.12 `worker.join()` crashes at the end (after all analyses are done).
Fix — rename the flag in exactly 2 places:

BEFORE:
```python
        self._stop = threading.Event()
```
AFTER:
```python
        self._halt = threading.Event()
```
and in `run()`:
```python
        while not self._stop.is_set():     # BEFORE
        while not self._halt.is_set():     # AFTER
```

---

### That is all
`search.py`, `crawler.py`, `cleanhref.py`, `browser.py`, `extract.py`,
`fields.py`, `human.py`, `webapp.py`, `requirements.txt`, docs — **zero changes**.

---

## prompt.txt — the one new rule line (paste into yours)

If your `prompt.txt` is customized (don't overwrite it with the kit copy),
add this one rule inside the `# SERPER SEARCH QUERIES` section, right after
the "NEVER create queries that search Upwork" rule:

```
- FOCUS PRIORITY - LinkedIn and social media FIRST: most of the 6-12 queries
  must target LinkedIn people/company pages or social profiles (X, GitHub,
  Facebook, Instagram, YouTube, Crunchbase, people-search directories)
  before any other kind of source.
```

(The kit's `prompt.txt` already contains it.)

---

## Edit 6 — option 1 analyzes too (inside `run_client_scrape`)

**FIND** (end of the success block):

```python
                print(f"  {kind:5}: {result['files'][kind]}")
        return 0
```

**REPLACE with:**

```python
                print(f"  {kind:5}: {result['files'][kind]}")
        from automate import analyze_single_folder
        analyze_single_folder(result["files"].get("dir"), args.url)  # + Gemini/Serper
        return 0
```

## Edit 7 — option 3 analyzes in parallel (inside `run_doc_scrape`)

**FIND** the whole block:

```python
    stats = asyncio.run(
        search_mod.run_doc(
            ...
        )
    )
    return 0 if stats["failed"] == 0 else 2
```

(the `...` is the existing `run_doc(...)` call with all its arguments — keep it)

**REPLACE with** the same call wrapped like this:

```python
    from automate import DocAnalysis
    ap = DocAnalysis(Path(doc_path).expanduser(), args.out)  # + Gemini/Serper in parallel
    try:
        stats = asyncio.run(
            search_mod.run_doc(
                ...
            )
        )
    finally:
        ap.finish()   # drain the analysis queue, restore the hooks
    return 0 if stats["failed"] == 0 else 2
```

(only the two import/call lines, `try:` / `finally:` and the extra indent are
new — the `run_doc(...)` arguments stay exactly as they are.)

## Edit 8 — menu text (inside `interactive_menu`)

**FIND:**

```python
    print("  1. Client scrape    (one job URL \u2014 full page + ALL reviews + the client's other jobs)")
```

**ADD right after it:**

```python
    print("                        (+ Gemini/Serper report per job: PDF + CSV + JSON + master.json)")
```

**FIND:**

```python
    print("  3. Scrape from doc  (a job-ids doc \u2014 every URL runs as a full hub, pauses in between)")
```

**ADD right after it:**

```python
    print("                        (+ Gemini/Serper reports in parallel + master.json)")
```

> NOTE: in `scraper.py` the dash inside those print lines is the LITERAL text
> `\u2014` (backslash-u-2014), not a dash character — the FIND lines above
> show it exactly as it appears in the file.


## Edit 9 — option 6 menu entry (inside `interactive_menu`)

FIND:

```python
    print("  5. Automate         (search URL -> option 2 -> 4 -> 3 + Gemini/Serper analysis in parallel)")
```

REPLACE WITH:

```python
    print("  5. Automate         (search URL -> option 2 -> 4 -> 3 + Gemini/Serper analysis in parallel)")
    print("  6. Threaded search automation (search URL -> option 2 -> 4 -> two parallel odd/even scrapers + Gemini/Serper analysis)")
```

FIND:

```python
    choice = input("Choose 1/2/3/4/5: ").strip()
```

REPLACE WITH:

```python
    choice = input("Choose 1/2/3/4/5/6: ").strip()
```

FIND:

```python
        from automate import run_automate
        return run_automate(args, url)
    print("error: choose 1, 2, 3, 4 or 5", file=sys.stderr)
```

REPLACE WITH:

```python
        from automate import run_automate
        return run_automate(args, url)
    if choice == "6":
        url = input("Search/filter URL: ").strip()
        if not re.match(r"^https?://", url, re.I):
            print(f"error: URL must start with http:// or https:// - got: {url}", file=sys.stderr)
            return 1
        from automate import run_automate
        return run_automate(args, url, threaded=True)
    print("error: choose 1, 2, 3, 4, 5 or 6", file=sys.stderr)
```
