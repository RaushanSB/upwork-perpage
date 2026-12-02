# 🧭 Upwork URL Scraper (human-like, anti-block) + Gemini/Serper Analyst

Give it an Upwork URL (or any URL) — it browses the page **like a human** with a
stealthed Chromium and captures the **whole content** of the page: full visible
text (including reviews and anything behind "Show more"), readable Markdown,
metadata, every link & image, and the rendered HTML.

Works for **public pages and your own logged-in pages** (your posts, proposals,
reviews — anything you can see in your account).

**And now it also THINKS.** Option 5 (**Automate**) runs the whole pipeline by
itself and, for every job it scrapes, sends the full page + client data to
**Gemini** (one call) and researches the client on Google via **Serper** — then
writes a clean client report (PDF + CSV + JSON) per job. No hand-holding: pick
option 5, paste a search URL, walk away.

---

## 🍼 Setup — baby steps (do these in order, one time)

> Read slowly. Do exactly what each step says. Nothing here needs coding.

### Step 0 — what you need
- A computer with internet (this guide uses **Mac + Terminal**; Windows is the
  same commands in PowerShell).
- **Python 3** — the little program that runs everything. Check you have it:
  ```bash
  python3 --version
  ```
  You should see something like `Python 3.12`. If it says "command not found",
  install Python from python.org first, then open Terminal again.

### Step 1 — put the project folder somewhere easy
- Unzip the tool so you have a folder called `upwork-scraper`.
- Put it on your Desktop (or anywhere you like).
- Open **Terminal**, and "walk into" that folder:
  ```bash
  cd Desktop/upwork-scraper
  ```
  (If it lives somewhere else, type `cd ` then DRAG the folder onto the
  Terminal window and press Enter — the path fills itself in.)

### Step 2 — make a private toy box for this project (`.venv`)
- A **venv** is a small private box: this project's tools live inside it, and
  the rest of your Mac stays clean. You make it **once**.
- In Terminal (you must be inside the project folder — see Step 1), paste:
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  ```
  - line 1 builds the box (a hidden folder called `.venv`)
  - line 2 *wakes the box up* so the tools go inside it
- **How you know it worked:** your prompt gets `(.venv)` in front, like:
  `(.venv) yourname@MacBook-Pro upwork-scraper %`
- ⚠️ **Every NEW Terminal window must wake the box up again** before working:
  ```bash
  source .venv/bin/activate
  ```
  (If something suddenly says "command not found", you forgot this — it's the
  #1 beginner stumble.)
- To leave the box later: `deactivate`. To enter it again: the same
  `source .venv/bin/activate` line.

### Step 3 — install the tools it needs
Paste this and press Enter (box awake — `(.venv)` visible in the prompt):
```bash
python3 -m pip install -r requirements.txt -r requirements-gemini.txt
```
- `pip` is Python's "app store". This downloads everything the tool needs:
  the browser helper (`playwright`), the text helpers (`html2text`, `lxml`),
  and the report makers (`fpdf2` makes the PDF, `certifi` makes HTTPS safe).
- Wait until it finishes. No red "error" lines = all good.

### Step 4 — install the browser engine
```bash
python3 -m playwright install chromium
```
- This downloads a real Chrome-like browser that the tool drives invisibly.
  It's big-ish, so give it a minute.

### Step 5 — add your API keys (the ONLY file you ever edit)
Open the file **`config.py`** in any text editor (double-click works on Mac).
Fill in these lines:

| what | line in `config.py` | what to paste |
|---|---|---|
| **Gemini key(s)** | `GEMINI_API_KEYS = [ "..." ]` | your Google AI Studio key between the quotes. You can add several: `"key1", "key2"` — when one gets tired (rate-limited), the tool switches to the next by itself |
| **Serper key** | `SERPER_API_KEY = "..."` | your key from serper.dev (2500 free searches) |

Rules for babies (and adults):
- **`config.py` is the ONLY place for keys.** Never paste keys anywhere else.
- **Never edit `run.py`** — it reads `config.py` by itself. There is a tempting
  line in it that *looks* like a setting spot. Leave it alone.
- Get a Gemini key at **aistudio.google.com** → "Get API key".
- Get a Serper key at **serper.dev** → sign up → dashboard → copy the key.
- If a key ever appeared in a screenshot/chat, **regenerate it** — both sites
  let you do that free in seconds.

### Step 6 — one-time login (only if you scrape your own logged-in pages)
```bash
python3 scraper.py --login
```
- A real browser opens. Log into Upwork **yourself** (the tool never sees your
  password). Then press Enter in Terminal. Your session is saved in
  `.browser-profile/` and reused forever after. Skip this step for public pages.

### Step 7 — run it 🎉
```bash
python3 scraper.py
```
A menu appears. Type `5`, paste your search URL, press Enter. That's the whole
pipeline, hands-free. (More about the menu further down.)

**Where the results land:** `output/search-<date>/` — details in
"Output layout" below. Read the "ALL DONE" block at the end of the run; it
lists every report folder.

---

## ⚡ Quick start (after setup)

```bash
# one-time: log in like a normal human (session is kept afterwards)
python3 scraper.py --login

# now scrape anything — public or your own logged-in post
python3 scraper.py "https://www.upwork.com/jobs/~0123456789abcdef"

# or the full automatic pipeline (search -> jobs -> reports)
python3 scraper.py      # then choose 5
```

## 🔐 Scraping your logged-in post (reviews & all)

1. Run `python3 scraper.py --login` — a real browser opens.
2. Log in to Upwork **yourself** in that window (email / Google / anything —
   the tool never touches your password).
3. Press Enter in the terminal. Your session is saved to `.browser-profile/`.
4. Paste the URL of your post:
   `python3 scraper.py "https://www.upwork.com/..."`.
   The scraper sees exactly what **you** see: full description, activity,
   proposals, **reviews**, client/freelancer details — all of it.
5. Hidden parts ("Read more", "Load more", review lists) are clicked open
   automatically before capture.

## Why it won't get blocked (and what to do on the rare wall)

| Technique | What it does |
|---|---|
| **Real Chromium + playwright-stealth** | Patches `navigator.webdriver`, plugins, chrome runtime, WebGL vendor, Client Hints — the classic bot fingerprints |
| **Human behavior** (`human.py`) | Uneven wheel scrolling with "re-read" upward scrolls, smooth mouse drifts, hover pauses, jittered timing — never instant jumps |
| **Your logged-in session** | Authenticated, returning visitors are treated like real people — Cloudflare clearance cookies stick in `.browser-profile/` |
| **Sits through bot-walls** | If a "Just a moment…" / "Verify you are human" shows up, it *waits it out and clicks the checkbox* like a person — then continues |
| **Human arrival** | Search-engine `Referer`, realistic viewport/locale/timezone |
| **Cooldown retries** | If a wall is stubborn, it backs off like a human and tries again later — never hammers the site |

Tested live against Upwork job pages: passes cleanly (sometimes on retry after a
human-paced cooldown — that's normal and handled automatically). Honest note:
no tool on earth can *promise* a site will never ever serve a challenge — but
between stealth + human pacing + your own session + auto-retries, this is as
close as a legitimate scraper gets. If you ever see `--login` mentioned in an
error, it just means the page needs your session — run it once and continue.

**Fake error pages:** Upwork's bot-manager sometimes serves a convincing
"We'll be right back / this page is offline" shell instead of the content.
The scraper *detects* that page, refuses to save it as a result, and retries.
If retries still hit it: run with `--headed` on your own machine and make sure
`--login` was completed.

**Noise scrubbing:** Upwork injects hidden fingerprint junk on every page
(`mmMwWLliI0fiflO…`, long `word word word…` runs). It is stripped from the
saved text/markdown automatically.

## 🔍 Full reviews — nothing skipped

The scraper treats reviews as a first-class citizen:

1. **Per-review expansion** — clicks *every* "… more / Read more / Show more"
   toggle so truncated review texts open fully
1b. **"View more (N)" buttons** — Upwork's list expanders ("View more (45)",
   "View 45 more", "View all (50)", "See all reviews (12)") are clicked
   repeatedly until every hidden item is loaded — verified 50/50 on a
   simulated "Client's recent history (50)" widget
2. **Review list loaders** — clicks "See more reviews / Load more feedback /
   More reviews" until they run out
3. **Review pagination** — walks "Next ›" and page numbers (including Upwork's
   icon-only arrows and sr-only "go to page N" buttons) until the last page,
   harvesting every review block on the way, de-duplicated and merged into the
   output under `===== MORE REVIEWS (continued) =====`
4. **Overlay-proof clicks** — hover-menus and cookie widgets that would
   intercept clicks are worked around (DOM-dispatch fallback)
5. **Lazy-widget patience** — a slow stepwise scan + "wait until the DOM goes
   quiet" so late-loading sections finish rendering before capture

Verified on a live profile with "Client feedback (13)" spread over 7 pages:
all 13 reviews captured end-to-end.

> ⚠️ **"Client's recent history" needs your login.** On job pages, the
> client-reviews section ("Client's recent history") is **login-gated** —
> Upwork only renders it for authenticated sessions. If you scrape logged-out,
> it is simply not on the page (the tool will print a warning). Fix: run
> `python3 scraper.py --login` once, then re-scrape — you'll capture exactly
> what your account sees, including those reviews and their "… more" toggles.

> **Honest limitation:** for a few very long reviews, Upwork *itself* serves a
> quote truncated at ~180 chars ending in `…` (verified: that truncated string
> is the complete DOM text — no hidden full text exists in the page or its JS
> state). The scraper captures 100% of what the page contains; if a site
> hides the rest server-side, nobody can scrape what isn't there.

## Usage — CLI

```bash
python3 scraper.py --login                                     # one-time login
python3 scraper.py "https://www.upwork.com/jobs/~0123..."       # scrape
python3 scraper.py "https://www.upwork.com/jobs/..." --headed   # visible browser
python3 scraper.py "https://www.upwork.com/jobs/..." --proxy socks5://user:pass@host:1080
python3 scraper.py --help
```

| Flag | Meaning |
|---|---|
| `--login` | open a browser once, log in manually; session kept for future runs |
| `--headed` | show the browser window |
| `--no-expand` | don't click "Show more / Load more / Read more" |
| `--no-scroll` | don't human-scroll (faster, less lazy content) |
| `--no-html` | skip saving rendered `page.html` |
| `--proxy` | route through a proxy (residential works best) |
| `--retries` | attempts with human cooldowns between them (default 3) |

## Usage — Web UI

```bash
python3 webapp.py
# open http://localhost:5000 → paste a URL → done
```

The web UI shares the same `.browser-profile/`, so after one `--login` in the
terminal it scrapes your logged-in pages too.

---

## 🧭 The menu — 5 options (v2026.10.23.1 + Automate)

Run `python3 scraper.py` with no arguments (or `python3 webapp.py` for the UI):

```
1. Client scrape    one job URL -> full page + ALL reviews + the client's other jobs
2. Job scrape       a filtered SEARCH url -> ONLY the job links -> all-hrefs.txt -> STOP
3. Scrape from doc  a job-ids doc -> every URL runs as a full hub, one by one
4. Cleaning href    an all-hrefs.txt -> keep ONLY the job links, rewrite the same file
5. Automate         search URL -> option 2 -> 4 -> 3 + Gemini/Serper analysis in parallel
```

**Option 2** turns pages through ALL search results (Load more + pagination),
collects job links only, and writes `output/search-<date-time>/all-hrefs.txt`
(strictly one URL per line — edit it freely; every run gets its own new
`search-<date-time>/` folder, so nothing is ever overwritten).

**Option 3** reads the doc top to bottom (line 1 = `job-1`) and gives every URL
the full client-scrape treatment — reviews only on the hub, the client's other
jobs as summaries, never freelancers — with a random 30-45s pause between doc
jobs. Output is ADD-ONLY inside `job-N/` folders. Re-running the same doc
resumes: already-done jobs are skipped.

**Option 4** cleans an `all-hrefs.txt` in place: it keeps only the real job
links (the ones ending in `/search/jobs`) and drops everything else. The
original is kept once as `all-hrefs.txt.bak`. Run it after option 2 — the
cleaned file is exactly what option 3 eats.

**Option 5 — Automate** is the whole thing on autopilot (see the next section).

CLI shortcuts:
```
python3 scraper.py --search "https://www.upwork.com/nx/search/jobs/?q=..."
python3 scraper.py --doc output/search-20261021-1430/all-hrefs.txt
```

---

## 🤖 Option 5 — Automate (the full pipeline, hands-free)

Pick **5**, paste your filtered search URL, walk away. It runs:

```
option 2 (collect job links) -> option 4 (clean the list) -> option 3 (scrape every job)
                                        ↘  for EVERY job: Gemini + Serper -> client report
```

What happens, in order:

1. **Job scrape** — collects every job link from the search pages into
   `all-hrefs.txt`, then cleans it (option 4 for you).
2. **Scrape every job** — each job gets the full deep scrape (page + ALL
   reviews + the client's other jobs — the full DFS), with the normal 30-45s
   human pauses. Jobs land in `job-1/`, `job-2/`, … as always.
3. **Analysis, in parallel** — a second thread waits for jobs to become truly
   done. The moment one job's **FULL scrape finishes** (main page + ALL reviews +
   phase 2 — every one of the client's other jobs crawled), it grabs BOTH files
   and fires:
   - **Gemini — exactly 1 call per job**: the FULL contents of both files +
     your `prompt.txt` → client profile + 6–12 Google search queries.
   - **Serper — 6–12 searches** (one per query) on Google.
   - The results are **trusted as-is** (no verification call — Gemini stays at
     one call per job). Want the old verified behavior back? Set
     `SERPER_VERIFY = True` in `config.py`.
4. **Report per job** — PDF + CSV + JSON written to
   `output/<search-date>/automation-output/job-N/` **the moment that job is
   done** (stop the run anytime — finished reports stay on disk).

Notes:
- **Never mid-scrape.** `client.json` is written *progressively* while phase 2
  crawls (it exists after the first client job), so "files exist" is too early.
  The worker only fires when the job's whole scrape is done — then the analysis
  sees the complete client data.
- **No y/n prompts.** Once option 5 starts, it runs to the end by itself.
- **Scraping never waits** for analysis — slow analysis never pauses the
  browser.
- Missing job folder for a number? It simply moves to the next one.
- **Upwork is fully blocked from the research**: no query and no finding may
  touch upwork.com (enforced in the prompt AND in code).
- Re-running the same search **resumes** — nothing is ever analyzed twice
  (see the duplicate-check section).
- Terminal shows everything: which job is being scraped, when each
  `Gemini + Serper` run starts, `scraping finished`, and the final
  `ALL DONE` summary.

You can also skip the menu entirely:
```bash
python3 automate.py "https://www.upwork.com/nx/search/jobs/?q=python&amount=5000..."
```

---

## 📄 What every client report contains

Three files per job — `result_<date-time>.pdf`, `.csv`, `.json` — all with the
same short, crisp content:

- **`client_profile`** —
  `client_name`, `organization`, `organization_type`, `location`,
  `linkedin_url`, `company_website`, `other_social_media`, `other`.
  Missing text → `"Not found"`, missing links → `null`, missing lists → `[]`.
  Anything extra the tool finds goes into `client_profile.other` as short
  key-value notes, and Google findings go into `other.web_research`
  (platform, name, url, snippet, and the query that found it).
- **`serper_search_queries`** — 6–12 plain Google search strings for this
  client. Never any Upwork terms (Upwork is blocked from research).

**API usage per job** (so you can count your credits):
- Gemini: **1 call** (the big analysis). Rate-limit? It retries on your next
  key automatically.
- Serper: **6–12 calls** (one per query, one round).

**Single-pair mode (no scraper):** `run.py` works alone too —
```bash
python3 run.py
# asks: JSON file path  -> paste it, press Enter
# asks: TXT  file path  -> paste it, press Enter
```
It analyzes that one pair and writes the same three files under the output
folder from `config.py` (`OUTPUT_ROOT`).

---

## 📦 Output layout (v2026.10.23.1)

No timestamps per job, no extra files. Every job gets one folder with exactly
three things inside it:

```
output/search-20261023-101500/          <- one folder per pipeline run
├── all-hrefs.txt                       <- option 2 writes ONLY this (then option 4 cleans it)
├── job-1/
│   ├── page.txt                        <- full page text (reviews included)
│   ├── client.json                     <- the client's other jobs (phase 2)
│   └── md/
│       └── page.md                     <- same content, markdown
├── job-2/
│   ├── page.txt
│   ├── client.json
│   └── md/page.md
├── job-3/ ...
├── .analyze-state.json                 <- analysis memory (resume bookkeeping)
└── automation-output/                  <- option 5 reports — ONE central folder
    ├── job-1/
    │   ├── result_20261023-102233.pdf
    │   ├── result_20261023-102233.csv
    │   └── result_20261023-102233.json
    ├── job-2/ ...
    └── job-3/ ...
```

A single-URL run (option 1) is identical, one folder per page:

```
output/upwork.com-jobs-<slug>/
├── page.txt
├── client.json
└── md/page.md
```

Single-pair analysis (`python3 run.py`) writes to `OUTPUT_ROOT` from
`config.py` (for example `serper_output/<file-name>/result_*.{pdf,csv,json}`).

Removed in this version: `page.html`, `result.json`, `job.json`, the
per-job timestamp folder, `client-jobs-<slug>/`, and the `search-debug/`
folder. The **content** of `page.txt` and `page.md` is unchanged — only the
locations are.

Flow: option 2 → `all-hrefs.txt` → option 4 cleans it in place → option 3
turns every line into `job-N/` → option 5 does all of that **plus** the
Gemini/Serper reports.

---

## 🔁 Re-runs, skips and the duplicate check

"Skip" messages come from **memory files**, not from your output folders.
Deleting output alone never triggers a redo.

| memory file | where it lives | what it remembers | clears |
|---|---|---|---|
| `.job-state.json` | next to the code (project root) | every job already **scraped** (by its Upwork ID) → prints `SKIP (already done)` | which jobs to re-scrape |
| `.analyze-state.json` | inside `output/<search-date>/` | every job already **analyzed** (`done`/`failed`) | which jobs to re-analyze |

To force something to run again:

| you want | delete this |
|---|---|
| re-analyze only (job files still there) | that job's entry in `.analyze-state.json` (or the whole file) |
| re-scrape the job too | its entry in `.job-state.json` (or the whole file) **and** the analysis entry |
| fresh run of everything | both files |

Why it works this way: the memory files are the source of truth, so a run that
is stopped, resumed, or moved never does the same work twice.

---

## 🛠 Setup (once, short version)

```bash
python3 -m venv .venv                 # make the private box
source .venv/bin/activate             # wake it up (do this in EVERY new terminal)
python3 -m pip install -r requirements.txt -r requirements-gemini.txt
python3 -m playwright install chromium
```

## Roadmap

- [x] Whole-page content capture (text, markdown, links, images, HTML)
- [x] Logged-in session support (`--login`) for your own posts / reviews
- [x] Auto-expand hidden content ("Show more", "Load more", "Read more")
- [ ] Structured Upwork job extraction (title, budget, skills, client stats…)
- [ ] Batch mode (URL list) with per-domain rate limits

## ⚠️ Responsible use

Scraping may be restricted by a site's Terms of Service. This tool is for
legitimate, low-volume use (e.g. saving your own posts and the pages you're
evaluating), it respects rate pacing, and it is not intended to bypass paywalls
or access controls. You are responsible for how you use it.

---

## 🆘 If something goes wrong (baby FAQ)

| what you see | what it means | what to do |
|---|---|---|
| `error: URL must start with http:// or https://` | the paste was missing or wrong | copy the FULL search URL from the browser and paste again |
| `NO API KEY FOUND` | `config.py` is still empty | go back to Step 5, paste your Gemini key(s) |
| `Serper key is invalid` | wrong or old Serper key | get a fresh key at serper.dev → paste it in `config.py` |
| `SKIP (already done)` but you deleted the output | the memory file still remembers it | see "Re-runs, skips and the duplicate check" above |
| errors mentioning `fpdf2` / `certifi` | report-maker missing | run Step 3 again |
| errors mentioning `playwright` | browser engine missing | run Step 4 again |
| `Missing Python package: html2text` | dependencies missing | run Step 3 again |
| `command not found` after opening a new Terminal | the venv box is sleeping | `source .venv/bin/activate` |
| Gemini says 503 / 429 sometimes | free-tier rate limits — normal | the tool already retries on your next key / next model by itself |
| `--login` mentioned in an error | the page needs your session | run `python3 scraper.py --login` once |
| everything looks frozen | it's probably in the 30-45s human pause | wait — the terminal prints `pausing Xs before the next job...` |

---

## 📎 Appendix — if you keep this in git

Add these lines to your `.gitignore` (the engine's outputs and secret keys
must never be committed):

```gitignore
# Gemini/Serper engine — local outputs & secrets
serper_output/
.env
```

If the repo is ever **shared or public**, also keep your keys out of git:

```gitignore
config.py
```

…and give people a `config.example.py` with empty placeholders instead.
(If it's your own private repo, ignoring `config.py` is optional — but the
two lines above (`serper_output/`, `.env`) are not.)
