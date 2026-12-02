# Launches Google Chrome with remote debugging for the Upwork scraper (CDP).
# Same idea as launch-chrome.sh / clutch launch-chrome.ps1.
#
# Usage:
#   .\launch-chrome.ps1
#
# Then log into Upwork in that window, leave it open, and run:
#   python automate.py "https://www.upwork.com/nx/search/jobs/?q=android"

$ErrorActionPreference = "Stop"

$Port = if ($env:CHROME_DEBUG_PORT) { $env:CHROME_DEBUG_PORT } else { "9222" }
$ProfileDir = if ($env:CHROME_PROFILE_DIR) { $env:CHROME_PROFILE_DIR } else {
    Join-Path $env:USERPROFILE ".upwork-scraper-chrome"
}
$StartUrl = if ($env:CHROME_START_URL) { $env:CHROME_START_URL } else {
    "https://www.upwork.com/nx/find-work/best-matches"
}

$ChromeBin = $null
if ($env:CHROME_BIN -and (Test-Path -LiteralPath $env:CHROME_BIN)) {
    $ChromeBin = $env:CHROME_BIN
}
else {
    $candidates = @(
        (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
        (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path -LiteralPath $c)) {
            $ChromeBin = $c
            break
        }
    }
}

if (-not $ChromeBin) {
    Write-Error "Could not find Chrome. Set env CHROME_BIN to chrome.exe, then re-run."
    exit 1
}

# If debug port already has Chrome, do not launch a second one.
$alreadyUp = $false
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/json/version" -UseBasicParsing -TimeoutSec 2
    $alreadyUp = $true
    Write-Host "Chrome already listening on debug port $Port - leave it open and run the scraper."
    $snippet = $resp.Content
    if ($snippet.Length -gt 400) {
        $snippet = $snippet.Substring(0, 400)
    }
    Write-Host $snippet
}
catch {
    $alreadyUp = $false
}

if ($alreadyUp) {
    exit 0
}

New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

Write-Host "Launching Chrome for Upwork scraping:"
Write-Host "  binary      : $ChromeBin"
Write-Host "  debug port  : $Port"
Write-Host "  profile dir : $ProfileDir"
Write-Host "  start url   : $StartUrl"
Write-Host ""
Write-Host "Next: log into Upwork in that window (once), leave it open,"
Write-Host "      then run:  python automate.py ""<search url>"""
Write-Host ""

$chromeArgs = @(
    "--remote-debugging-port=$Port",
    "--user-data-dir=$ProfileDir",
    "--no-first-run",
    "--no-default-browser-check",
    $StartUrl
)

Start-Process -FilePath $ChromeBin -ArgumentList $chromeArgs
