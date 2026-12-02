# ⚙️ Setup Guide

## macOS (step by step)

### 0. Prerequisites
You need Python 3.10+ and Terminal (built into macOS: `Cmd+Space` → type "Terminal").

Check if Python is already there:
```bash
python3 --version
```
If it prints a version (3.10 or newer) → continue. If "command not found":
- easiest: install [Homebrew](https://brew.sh), then `brew install python`
- or download Python from [python.org](https://www.python.org/downloads/)

### 1. Unzip and enter the folder
```bash
cd ~/Downloads/upwork-scraper        # or wherever you unzipped it
```

### 2. Create a virtual environment (recommended)
```bash
python3 -m venv .venv
source .venv/bin/activate
```
Your prompt should now start with `(.venv)`.
> This avoids macOS "externally managed environment" pip errors.

### 3. Install the dependencies
```bash
pip install -r requirements.txt
python -m playwright install chromium
```
(This downloads a real Chromium once, ~150 MB.)

### 4. One-time: log into Upwork
```bash
python3 scraper.py --login
```
A real browser window opens → **log in to Upwork yourself** (email/Google as usual —
the tool never sees your password) → go back to Terminal and press **Enter**.
Your session is saved in `.browser-profile/` and reused forever.

### 5. Scrape your post (reviews & all)
```bash
python3 scraper.py "https://www.upwork.com/jobs/~YOUR_JOB_ID"
```
Results land in `output/<timestamp>-<slug>/`:
`result.json` · `page.txt` (all text incl. reviews) · `page.md` · `page.html`

### Optional: web UI
```bash
python3 webapp.py
```
Then open **http://localhost:5000**, paste the URL, click **Scrape it**.

> ⚠️ Keep the Terminal open while it works. Next time, just re-activate:
> `cd ~/Downloads/upwork-scraper && source .venv/bin/activate`

---

## Windows (quick)

1. Install Python from [python.org](https://www.python.org/downloads/) — tick **"Add Python to PATH"**
2. Unzip `upwork-scraper.zip`, open **Command Prompt** in that folder:
```bat
cd %USERPROFILE%\Downloads\upwork-scraper
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
python scraper.py --login
python scraper.py "https://www.upwork.com/jobs/~YOUR_JOB_ID"
```

## Linux (quick)

```bash
cd ~/Downloads/upwork-scraper
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install --with-deps chromium
python scraper.py --login          # needs a desktop/display
python scraper.py "https://www.upwork.com/jobs/~YOUR_JOB_ID"
```

---

## 🔧 Troubleshooting

| Problem | Fix |
|---|---|
| `python3: command not found` | Install Python (see step 0) |
| `error: externally-managed-environment` | You skipped the venv — do step 2 |
| `playwright install` fails | Check internet, run `python -m playwright install chromium` again |
| `--login` says "could not open a visible browser" | Run it on a machine with a screen (your Mac/PC), not a server |
| First scrape shows "Just a moment…" | Normal — the tool waits it out and retries automatically |
| "this page needs your Upwork login" | Run `python3 scraper.py --login` once, then re-run the scrape |
| Result says "We'll be right back" / fake error shell | Upwork bot-flagged the session: run with `--headed`, confirm `--login` was done, retry (the tool now detects this page and won't save it) |
