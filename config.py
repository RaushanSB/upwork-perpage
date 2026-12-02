# ============================================================
#  SCRAPE-ONLY CONFIG  (feat/scrape-only-upwork)
#  Upwork -> job-N/page.txt + client.json. No Gemini / Serper.
# ============================================================

SCRAPE_ONLY = True

# --- Real Chrome via CDP (leads-gen style) --------------------
# 1) ./launch-chrome.sh   → opens Google Chrome on debug port 9222
# 2) Log into Upwork once in that window, leave it open
# 3) Run automate.py / scraper.py — they attach to this session
USE_CDP = True
CDP_URL = "http://127.0.0.1:9222"
# Dedicated profile used by launch-chrome.sh (not your everyday Chrome profile)
CHROME_PROFILE_DIR = ""  # empty → ~/.upwork-scraper-chrome

# --- Phase-2 adaptive crawl (local heuristic only) ------------
# After every PHASE2_BATCH_SIZE other-jobs: heuristic identity check.
# Strong → stop crawl. Weak → keep crawling until list/timeout ends.
PHASE2_ADAPTIVE = True
PHASE2_BATCH_SIZE = 5
# Cap how many of the client's *other* jobs we open per hub (0 = no cap / end of list).
CLIENT_JOBS_MAX = 5

# --- Scrape speed ---------------------------------------------
SCRAPE_FAST = True
# When SCRAPE_FAST: multiply every human.pause / reading / think delay by this.
# 1.0 = full “human” waits; 0.25 ≈ 4× snappier; 0 = no intentional sleep
# (keep a little >0 so Upwork lazy widgets still have a beat to render).
PAUSE_SCALE = 0.25
DOC_PAUSE_SECONDS = (8.0, 12.0)   # between main jobs
REVIEW_MAX_PAGES = 2
EXPAND_MAX_CLICKS = 35
SCROLL_MAX_SECONDS = 16
SLOW_SCAN_MAX_SECONDS = 10
PHASE2_EXPAND_MAX = 25
PHASE2_SCAN_MAX = 6

# --- Hang timeouts (0 = off) ----------------------------------
SCRAPE_JOB_TIMEOUT_SECONDS = 600  # whole hub, seconds
PHASE2_TIMEOUT_SECONDS = 180      # client other-jobs crawl only

# --- Search collection ----------------------------------------
# Default max jobs per search page when per_page is omitted from the URL.
DEFAULT_SEARCH_PER_PAGE = 50

# --- Output / logs --------------------------------------------
OUTPUT_ROOT = "output"
LOG_TO_FILE = True
LOG_DIR = "logs"
