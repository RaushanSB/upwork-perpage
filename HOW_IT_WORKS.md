# 📘 How This Upwork Scraper Works — A Technical Guide

*What's used, what it does, and why — written to teach you the whole build.*

---

## 1. The problem we're solving

Websites like Upwork protect themselves with anti-bot systems (Cloudflare and
similar "bot managers"). If you fetch a page with a plain script, the site
instantly knows you're software — HTTP libraries send tell-tale headers, no
JavaScript runs, no mouse ever moves, and the request pattern is machine-perfect.

The core insight of this project:

> **Bots get blocked. Humans don't. So don't sneak past the defenses — become
> indistinguishable from a human using Chrome.**

Analogy: airport security. You don't crawl under the scanner — you show up with
a real passport, normal luggage, and natural body language. This tool is a real
browser with a real "passport" (session/cookies) that behaves like a person.

---

## 2. The tech stack (and why each piece)

| Technology | What it is | Why we use it |
|---|---|---|
| **Python 3** | Programming language | Simple, readable, huge ecosystem for scraping |
| **Playwright** | Browser automation library (by Microsoft) | Drives a **real Chromium browser** — JavaScript runs, exactly like a human's Chrome |
| **Chromium** | The open-source Chrome engine | The actual browser binary Playwright controls (≈150 MB download) |
| **playwright-stealth** | Evasion plugin | Patches the JavaScript fingerprints that bot-detectors read |
| **BeautifulSoup4** | HTML parsing/cleaning library | Strips `<script>`, `<style>`, etc. before Markdown conversion |
| **html2text** | HTML → Markdown converter | Turns messy HTML into readable `page.md` |
| **Flask** | Tiny web framework | Powers the paste-a-URL web UI |
| **Standard library** (`argparse`, `asyncio`, `re`, `json`, `time`) | Built into Python | CLI parsing, async timing, pattern detection, saving output |

Key distinction: we are **not** using `requests`/`urllib` (plain HTTP fetchers).
Those can't execute JavaScript and are trivially detected. Playwright launches
the same browser you use daily.

---

## 3. The three pillars (+ one safety net)

1. **LOOK human** — the browser's fingerprints say "Chrome on Windows", not
   "automation script" → `browser.py`
2. **ACT human** — timing, scrolling, mouse movement are irregular and organic
   → `human.py`
3. **BE a regular** — cookies & login persist between runs, so we're a
   *returning visitor*, not a brand-new stranger every time → `.browser-profile/`
4. **Safety net: detect & adapt** — if a wall/error/decoy appears, recognize it,
   wait it out, retry with human cooldowns — and never save garbage output
   → `scraper.py`

---

## 4. Project map

```
upwork-scraper/
├── scraper.py     🎯 CLI + orchestration (the "brain"): pipeline, wall
│                     detection, retries, login mode
├── browser.py     🥸 Stealth browser session: UA/Client-Hints, patches,
│                     persistent profile, realistic context
├── human.py       🚶 Human behavior: scrolling, mouse drift, pauses,
│                     clicking "Show more / Load more"
├── extract.py     📦 Content capture: text, Markdown, meta, links, images,
│                     HTML — plus noise scrubbing and saving
├── webapp.py      🌐 Optional Flask UI (paste a URL in the browser)
├── requirements.txt
├── README.md      # usage
├── SETUP.md       # install guide (Mac/Windows/Linux)
└── output/        # every scrape lands here as result.json/page.txt/page.md/page.html
```

---

## 5. The life of one scrape (pipeline)

```
  python3 scraper.py "<URL>"
          │
          ▼
  1. Launch stealth Chromium  (browser.py · stealth_browser)
          │
          ▼
  2. Warm-up: visit upwork.com homepage first  ← like a real person
          │        (earns Cloudflare clearance cookies)
          ▼
  3. Navigate to the target URL  (with a search-engine Referer)
          │
          ▼
  4. "Settle" ritual: mouse drift + think-pause + tiny scroll  (human.py)
          │
          ▼
  5. Bot-wall check: "Just a moment…"? → wait it out, click checkbox
     Fake "We'll be right back" shell? → treat as failure, retry
          │
          ▼
  6. Human scroll to bottom  (uneven wheel chunks, re-read up-scrolls)
          │
          ▼
  7. Expand hidden content: click "Show more / Load more / Read more"
          │
          ▼
  8. Wait for the page to finish becoming itself
     (text stops growing, SPA i18n hydration completes)
          │
          ▼
  9. Final wall check → extract everything (extract.py)
          │
          ▼
 10. Save result.json + page.txt + page.md + page.html  →  output/<run-id>/
```

Each stage exists because a bot would skip it. The stages *are* the disguise.

---

## 6. Deep dive: LOOKING human (`browser.py`)

### 6.1 A real browser in "new headless" mode
We launch full Chromium (`channel="chromium"`), not the stripped "headless
shell". It renders, executes JavaScript, and builds a DOM exactly like Chrome.
`--headed` (visible window) is even harder to detect — recommended for tough pages.

### 6.2 User-Agent + Client Hints must agree
Every browser announces itself:
- **User-Agent string**: `Mozilla/5.0 … Chrome/156.0.0.0 Safari/537.36`
- **Client Hints** (`sec-ch-ua` header + `navigator.userAgentData`): a structured
  version of the same story

We read the *actual* Chromium version from the installed binary and build both
from it — so they always match. A mismatch (e.g. UA says Chrome 120, Client
Hints say 156) is an instant bot flag. Modern Chrome also freezes UA versions at
`major.0.0.0` — we follow that convention.

### 6.3 playwright-stealth evasions (the fingerprint patches)
Automation leaves JS-visible traces. Each patched one is a detector's tool
blunted:

| Fingerprint | What automation looks like | What we fake |
|---|---|---|
| `navigator.webdriver` | `true` ← dead giveaway | `undefined` |
| `navigator.plugins` | empty list | realistic plugin list |
| `window.chrome.runtime` | missing in headless | mocked like real Chrome |
| WebGL vendor/renderer | "Google SwiftShader" (software GL) | GPU-like strings |
| `navigator.languages` | inconsistent | `['en-US', 'en']` |
| Permissions API | behaves oddly | mocked politely |
| Media codecs, hairline rendering, iframe `contentWindow` | subtle mismatches | normalized |

### 6.4 Launch arguments
- `--disable-blink-features=AutomationControlled` — removes the automation flag
  from the engine itself
- `ignore_default_args=["--enable-automation"]` — drops Chrome's "this browser is
  controlled by automation" banner/behavior
- `--window-size`, `--lang=en-US,en`, timer-throttling flags — make the session
  look like a normal desktop that's actively being used

### 6.5 The persistent profile (`.browser-profile/`)
A real person has **history**: cookies, localStorage, previous visits. Playwright's
persistent context stores all of that on disk between runs. Consequences:
- Cloudflare "clearance" cookies from an earlier visit are *kept* → fewer challenges
- After `--login`, your Upwork session lives here → you browse as yourself
- Returning visitor >> brand-new fingerprint (which screams "bot")

### 6.6 Realistic context
Viewport picked from common sizes (1366×768, 1920×1080 …), `en-US` locale,
`America/New_York` timezone, desktop (not mobile) — ordinary-person settings.

---

## 7. Deep dive: ACTING human (`human.py`)

Behavioral analysis looks at *how* a page is consumed. Bots teleport; humans
drowse, drift, and re-read.

### 7.1 Timing jitter
Every pause is `random.uniform(a, b)` — never a fixed `sleep(2)`. Fixed intervals
are as distinctive as a metronome in a heartbeat monitor.

### 7.2 Scrolling like a reader
- `page.mouse.wheel(0, dy)` — real wheel events (not `scrollTo` JavaScript jumps)
- Uneven chunks (80–360 px, occasional 520–950 px "jump ahead")
- 18% chance of scrolling **back up** — people re-read
- Micro-pauses between chunks; longer pauses on big jumps ("reading")
- Handles lazy-loading: if the page grows while scrolling, we keep going

### 7.3 Mouse drift
`mouse.move(x, y, steps=20)` sends interpolated sub-moves — a smooth glide, like
a hand on a trackpad. Random targets inside the viewport; occasional hovers over
headings/paragraphs ("scanning").

### 7.4 Expanding hidden content (reviews, "Read more")
Lots of content (review lists, long descriptions) is folded behind buttons. We:
- find `button / [role=button] / <a>` elements whose text matches
  "Load more", "Show more", "Read more", "See all reviews"…
- **never click real navigation links** (only href-less/#/javascript anchors) —
  clicking those would leave the page
- click with human delays, then re-check: if the page stopped growing after two
  clicks, stop (the button is spent)

### 7.4b Harvesting ALL reviews (pagination & expanders)
Reviews get special, thorough treatment (`expand_more_reviews`,
`expand_hidden`, and `_harvest_review_pages` in `scraper.py`):

1. **List loaders**: "See more reviews / Load more feedback / More reviews" are
   clicked until exhausted — every batch that can load, loads.
2. **Per-review toggles**: every "… more / Read more" inside every review is
   clicked so truncated quotes open fully.
3. **Pagination walking**: Upwork paginates feedback ("Current page 1 of 7")
   with icon-only arrows (`data-test="next-page"`) and sr-only "go to page N"
   number buttons — invisible to naive text matching. The detector matches
   those attributes plus generic "Next / › / 2" controls, restricted to
   pagination that appears after a reviews/feedback heading. Each page is
   harvested and merged (whitespace-normalized de-dupe) under
   `===== MORE REVIEWS (continued) =====` until the last page.
4. **Overlay-proof clicking**: open mega-menus and cookie-widget shadow roots
   intercept mouse clicks — `safe_click` falls back to DOM `.click()` dispatch
   and `close_stray_menus` moves the pointer away + presses Escape first.

Honest ceiling: if the server itself truncates a quote (Upwork ends some long
reviews at ~180 chars with `…` — that IS the complete DOM text), there is no
fuller text on the page to capture. The scraper extracts everything the page
actually contains.

### 7.5 The "settle" ritual
Right after navigation a human doesn't instantly scroll perfectly — there's a
pause, a small mouse move, a tiny scroll. That's `settle()`.

---

## 8. Deep dive: the walls, and how we handle them (`scraper.py`)

### Wall type 1 — Cloudflare interstitial ("Just a moment…")
**What it is:** a challenge *in progress*, not a dead end. The site is running a
JS challenge (sometimes with a "Verify you are human" checkbox) and will serve
the real page if it's satisfied.

**Our handling (`_wait_out_bot_wall`):**
1. Detect the signature (title/text patterns) via `_looks_blocked`
2. Wiggle the mouse like a waiting person
3. If a checkbox iframe (`challenges.cloudflare.com`) appears → **click it**
   at the widget's coordinates like a human would
4. Wait up to ~35 s for the wall to clear
5. Only if it *never* clears → treat as failure → cooldown → retry with a fresh
   browser

### Wall type 2 — the fake "We'll be right back" error shell
**What it is:** Upwork's bot-manager sometimes serves a convincing *fake outage
page* ("this page is offline right now") to flagged sessions instead of content.

**Our handling:** `ERROR_PAGE_RE` matches that exact decoy (verified: it never
appears in successful captures → zero false positives). If seen: don't save it,
don't believe it, retry; after all retries, the error message tells you to use
`--headed` + `--login`. (Bonus: the hidden fingerprint junk Upwork injects into
every page — `mmMwWLliI0fiflO…`, giant `word word…` runs — is scrubbed from
output by `_clean_noise`.)

### Wall type 3 — login walls
Members-only pages say "Log in to view…". Retrying won't help, so
`LoginRequiredError` fails **fast** with instructions: run `--login` once.

### Retry strategy
- Each attempt gets a **fresh browser** (clean state)
- Between attempts: `7 + attempt×9 + random(0–5)` seconds — an impatient human's
  cooldown, not a bot's tight loop
- One scrape at a time in the web UI (thread lock) — no parallel hammering

### Warm-up navigation
Before the important URL, we visit `https://www.upwork.com/` first, survive any
challenge there, *then* navigate deeper (with the homepage as `Referer`). Humans
land on the site and click around; they rarely teleport to a deep private URL
from nowhere. This also banks clearance cookies before the main event.

---

## 9. Deep dive: capturing content (`extract.py`)

### 9.1 What we capture (and what each format is for)
| Output | Source | Use |
|---|---|---|
| `page.txt` | `document.body.innerText` | Exactly the visible text a human reads (incl. reviews after expanding) |
| `page.md` | rendered HTML → cleaned → html2text | Readable, paste-into-notes format |
| `page.html` | `document.documentElement.outerHTML` | The full rendered DOM (what the browser actually built — post-JS) |
| `result.json` | everything + stats | Machine-readable: title, meta, canonical URL, all links, all images, counts |

### 9.2 Waiting for the page to become itself
Modern pages are SPAs (Vue/React): HTML first, content seconds later. Two waits:
- `wait_text_stable` — poll `innerText.length` until it stops growing (2 stable polls)
- `wait_hydration` — wait for raw translation keys (`jdnuxt_…`) to become real
  words (Upwork's i18n system renders keys first, text later)

If the title is *still* a raw key, we fall back to `og:title` meta → first `<h1>`.

### 9.3 Cleaning
BeautifulSoup removes `script/style/noscript/svg/iframe/canvas` before Markdown
conversion; `_clean_noise` removes bot-manager canaries; excess blank lines are
collapsed. The HTML file is kept raw (it's the DOM, artifacts included).

---

## 10. Logged-in mode (`--login`) — scraping *your* post

```bash
python3 scraper.py --login     # once
python3 scraper.py "https://www.upwork.com/jobs/~..."   # forever after
```

How it works: a **visible** browser opens on Upwork's login page. **You** type
your credentials yourself — the tool never sees or stores your password. When
you press Enter, the resulting cookies/session are kept in `.browser-profile/`
(and snapshotted to `storage_state.json`).

Why this matters:
- **Access**: your own post's page (proposals, reviews, private stats) only
  exists for your session
- **Trust**: authenticated, returning visitors get challenged far less often

---

## 11. The web UI (`webapp.py`)

~150 lines of Flask: a form (URL + checkboxes), one POST route that calls the
exact same `scrape_url()` as the CLI, a `<pre>` preview of the text, and download
links for the four output files. It shares `.browser-profile/`, so after one
`--login` in the terminal, the web UI is logged in too. A lock ensures only one
scrape runs at a time (shared cookies + politeness).

---

## 12. Design decisions & rejected alternatives

| Alternative | Why we didn't |
|---|---|
| `requests` + BeautifulSoup | No JS execution → blocked instantly (Upwork returns 403 to plain curl) |
| Selenium (plain) | Heavy `webdriver` fingerprint; Playwright is faster and stealthier |
| Scraping APIs (Apify etc.) | Cost money, less control, and you learn nothing |
| Sending password to the tool | Unnecessary risk; `--login` keeps credentials between you and Upwork |
| Aggressive parallel scraping | The fastest way to *get* blocked; we pace like humans |
| Skipping "human" behavior | Behavioral tells are cheap for sites to detect — the scroll/mouse work is the disguise |

---

## 13. Honest limitations

- **No absolute guarantees.** No tool can promise a site will *never* serve a
  challenge. Ours detects walls and recovers automatically — that's the real goal.
- **IP reputation matters.** Datacenter IPs (cloud servers) are scored badly;
  home/residential IPs pass far more easily. `--proxy` exists for tough cases.
- **Sites evolve.** Selectors and signatures change; the detection patterns in
  `scraper.py` may need updating over time.
- **Responsible use.** Low-volume, legitimate use (saving your own posts, jobs
  you're evaluating). Respect Upwork's Terms of Service; don't bypass paywalls or
  access controls.

---

## 14. Glossary (plain English)

| Term | Meaning |
|---|---|
| **DOM** | The page structure the browser builds after running JavaScript |
| **Headless** | Browser runs without a visible window (faster; slightly easier to detect) |
| **User-Agent (UA)** | The string every browser sends announcing what it is |
| **Client Hints** | Structured, newer version of the UA (must match it!) |
| **Fingerprinting** | Identifying bots by JS-visible quirks (plugins, WebGL, fonts…) |
| **Cloudflare / bot manager** | A security service standing between visitors and the site |
| **Interstitial / challenge** | The "Just a moment…" verification page |
| **Clearance cookie** | A cookie proving you passed a challenge — hugely valuable to keep |
| **SPA / hydration** | Pages that render real content via JavaScript after HTML arrives |
| **innerText** | Only the *visible* text of a page (what a human can read) |
| **Viewport** | The visible rectangle of the page (window size) |
| **Residential IP** | A home-internet address — trusted far more than cloud IPs |

---

## 15. Learn-by-doing (recommended order)

1. **Read `human.py`** — it's the smallest file and the most surprising ideas
2. **Run with `--headed`** and *watch* the browser behave — you'll see exactly
   the human mimicry described above
3. **Open `output/<run-id>/result.json`** — find `meta`, `links`, `images`, `stats`
4. **Run `python3 scraper.py --help`** — try each flag (`--no-scroll`,
   `--no-expand`, `--no-warmup`) and compare outputs
5. **Break it on purpose** — comment out `stealth.apply_stealth_async()` in
   `browser.py` and see how quickly a challenge appears (then restore it!)
6. **Compare `page.txt` vs `page.md` vs `page.html`** — three views of one page

If you understand *why* each stage exists, you'll be able to maintain and extend
this (structured job fields and batch mode are natural next steps — see README).

## Output layout (v2026.10.23.1)

No timestamps, no extra files. Every job gets one folder with exactly three
things inside it:

```
output/search-20261023-101500/
├── all-hrefs.txt                  <- option 2 writes ONLY this
├── job-1/
│   ├── page.txt                   <- full page text (reviews included)
│   ├── client.json                <- the client's other jobs (phase 2)
│   └── md/
│       └── page.md                <- same content, markdown
├── job-2/
│   ├── page.txt
│   ├── client.json
│   └── md/page.md
└── job-3/ ...
```

A single-URL run (option 1) is identical, one folder per page:

```
output/upwork.com-jobs-<slug>/
├── page.txt
├── client.json
└── md/page.md
```

Removed in this version: `page.html`, `result.json`, `job.json`, the
per-job timestamp folder, `client-jobs-<slug>/`, and the `search-debug/`
folder. The **content** of `page.txt` and `page.md` is unchanged — only the
locations are.

Flow: option 2 -> `all-hrefs.txt` -> option 4 cleans it in place -> option 3
turns every line into `job-N/`.
