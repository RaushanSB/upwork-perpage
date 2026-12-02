#!/usr/bin/env bash
#
# Launches a real Google Chrome with remote debugging so the Upwork scraper
# can drive it over CDP (same pattern as leads-gen).
#
# Uses a DEDICATED profile (isolated from everyday browsing) but still your
# real Chrome binary / IP / TLS fingerprint.
#
# Usage:
#   ./launch-chrome.sh
#
# Then, in the window that opens:
#   1. Log into Upwork once (you should land on the site already).
#   2. Leave the window open and run, e.g.:
#        python3 automate.py "https://www.upwork.com/nx/search/jobs/?q=android"
#
# The scraper connects to port 9222 and reuses this exact session.

set -euo pipefail

PORT="${CHROME_DEBUG_PORT:-9222}"
PROFILE_DIR="${CHROME_PROFILE_DIR:-$HOME/.upwork-scraper-chrome}"
START_URL="${CHROME_START_URL:-https://www.upwork.com/nx/find-work/best-matches}"

CHROME_BIN=""
for candidate in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "$(command -v google-chrome || true)" \
  "$(command -v google-chrome-stable || true)" \
  "$(command -v chromium || true)" \
  "$(command -v chromium-browser || true)"; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then
    CHROME_BIN="$candidate"
    break
  fi
done

if [[ -z "$CHROME_BIN" ]]; then
  echo "ERROR: Could not find a Chrome/Chromium binary." >&2
  echo "Set it manually, e.g.:  CHROME_BIN=/path/to/chrome ./launch-chrome.sh" >&2
  exit 1
fi

# If something is already listening on the debug port, don't launch a second Chrome.
if curl -fsS "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
  echo "Chrome already listening on debug port ${PORT} — leave it open and run the scraper."
  curl -fsS "http://127.0.0.1:${PORT}/json/version" | head -c 400
  echo
  exit 0
fi

mkdir -p "$PROFILE_DIR"

echo "Launching Chrome for Upwork scraping:"
echo "  binary      : $CHROME_BIN"
echo "  debug port  : $PORT"
echo "  profile dir : $PROFILE_DIR"
echo "  start url   : $START_URL"
echo
echo "Next: log into Upwork in that window (once), leave it open,"
echo "      then run  python3 automate.py \"<search url>\"  (or scraper.py --doc ...)."
echo

exec "$CHROME_BIN" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE_DIR" \
  --no-first-run \
  --no-default-browser-check \
  "$START_URL"
