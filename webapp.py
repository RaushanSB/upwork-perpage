#!/usr/bin/env python3
"""Tiny web UI for the scraper: the same 3-option menu as the terminal.

Run:  python3 webapp.py   →   http://localhost:5000
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from flask import Flask, abort, render_template_string, request, send_file

import search as search_mod
from scraper import DEFAULT_OUT, scrape_url

app = Flask(__name__)
SCRAPE_LOCK = threading.Lock()  # one scrape at a time (shared cookie profile)
LAST_RUN = {"dir": None}        # folder of the most recent single-URL run

PAGE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Upwork Scraper</title>
<style>
  :root { color-scheme: light; }
  body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         margin: 0; background: #f4f6f8; color: #16232e; }
  .wrap { max-width: 980px; margin: 0 auto; padding: 32px 20px 60px; }
  h1 { font-size: 26px; margin: 0 0 6px; }
  .sub { color: #5b6b78; margin: 0 0 24px; }
  form { background: #fff; border: 1px solid #dce4ea; border-radius: 12px;
         padding: 20px; box-shadow: 0 1px 3px rgba(15,40,60,.06); }
  label { display:block; font-weight: 600; font-size: 13px; margin: 0 0 6px; }
  input[type=text] { width: 100%; box-sizing: border-box; padding: 12px 14px;
         border: 1px solid #c4d0da; border-radius: 8px; font-size: 15px; }
  input[type=text]:focus { outline: 2px solid #3b82f6; border-color: transparent; }
  .modes { display: flex; gap: 10px; flex-wrap: wrap; margin: 4px 0 14px; }
  .modes label { font-weight: 500; margin: 0; display: flex; gap: 6px; align-items: center;
                 border: 1px solid #dce4ea; border-radius: 8px; padding: 9px 13px; cursor: pointer; }
  .modes input:checked + span { color: #1466b8; font-weight: 700; }
  .row { margin-top: 14px; display: flex; gap: 18px; flex-wrap: wrap; align-items: center; }
  .row label { font-weight: 500; margin: 0; display:flex; gap:6px; align-items:center; }
  button { margin-top: 16px; background: #1466b8; color: #fff; border: 0;
           padding: 12px 22px; font-size: 15px; font-weight: 600; border-radius: 8px;
           cursor: pointer; }
  button:hover { background: #0f5296; }
  button[disabled] { opacity: .6; cursor: wait; }
  .card { background:#fff; border:1px solid #dce4ea; border-radius:12px; padding:20px; margin-top:22px; }
  .ok   { border-left: 4px solid #16a34a; }
  .err  { border-left: 4px solid #dc2626; }
  h2 { font-size: 17px; margin: 0 0 10px; }
  .meta { color:#5b6b78; font-size: 13px; line-height: 1.7; }
  .meta b { color:#16232e; }
  a.file { display:inline-block; margin: 4px 8px 4px 0; padding: 7px 13px; background:#eef4fb;
           border:1px solid #cfe0f1; border-radius: 8px; text-decoration:none; color:#1466b8;
           font-size: 13px; font-weight:600; }
  pre { background:#0f172a; color:#d7e3ef; padding:16px; border-radius:10px;
        overflow:auto; max-height:520px; font-size:12.5px; white-space:pre-wrap; }
  table { border-collapse: collapse; width: 100%; font-size: 13px; }
  td, th { border: 1px solid #e3eaf0; padding: 7px 9px; text-align: left; }
  .spinner { display:none; margin-left:10px; color:#5b6b78; font-size:13px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>🧭 Upwork Scraper</h1>
  <p class="sub">Pick a mode — the page is browsed like a human (stealth Chromium, natural scrolling).
     One-time login keeps your session for every run.</p>

  <form method="post" action="/scrape" onsubmit="document.getElementById('spin').style.display='inline'; this.querySelector('button').disabled=true;">
    <label>Mode</label>
    <div class="modes">
      <label><input type="radio" name="mode" value="client" {% if mode != 'job' and mode != 'doc' %}checked{% endif %}>
        <span>1 · Client scrape (one job URL)</span></label>
      <label><input type="radio" name="mode" value="job" {% if mode == 'job' %}checked{% endif %}>
        <span>2 · Job scrape (search → job-ids doc)</span></label>
      <label><input type="radio" name="mode" value="doc" {% if mode == 'doc' %}checked{% endif %}>
        <span>3 · Scrape from doc</span></label>
    </div>

    <label for="url">Job URL / search URL / doc path</label>
    <input id="url" name="url" type="text" required
           placeholder="https://www.upwork.com/jobs/~...  ·  https://www.upwork.com/nx/search/jobs/?q=...  ·  output/search-.../job-ids.txt"
           value="{{ url or '' }}">
    <div class="row">
      <label><input type="checkbox" name="scroll" checked> human scroll (lazy content)</label>
      <label><input type="checkbox" name="expand" checked> expand reviews / "show more"</label>
      <label><input type="checkbox" name="html" checked> save rendered HTML</label>
    </div>
    <button type="submit">Run</button>
    <span class="spinner" id="spin">browsing… humans are not instant (job/doc runs can take a while)</span>
  </form>

  {% if error %}
  <div class="card err">
    <h2>Failed</h2>
    <p class="meta">{{ error }}</p>
    <p class="meta">Tips: run again (bot-walls are often temporary), or use the CLI with
      <b>--headed</b> / <b>--proxy</b> for stubborn cases.</p>
  </div>
  {% endif %}

  {% if search_result %}
  <div class="card ok">
    <h2>✓ {{ search_result.count }} job ID(s) collected — doc written, STOPPED</h2>
    <p class="meta">
      <b>Search:</b> {{ search_result.search_url }}<br>
      <b>Doc:</b> {{ search_result.doc }}<br>
      <b>Next:</b> edit the doc if you like, then run <b>mode 3 · Scrape from doc</b> with that path.
    </p>
    <pre>{% for u in search_preview %}{{ u }}
{% endfor %}</pre>
  </div>
  {% endif %}

  {% if doc_result %}
  <div class="card ok">
    <h2>✓ Doc run finished</h2>
    <p class="meta">
      <b>Doc:</b> {{ doc_result.doc }}<br>
      <b>Saved:</b> {{ doc_result.saved }} · <b>Skipped (done):</b> {{ doc_result.skipped_done }} ·
      <b>Failed (retry next run):</b> {{ doc_result.failed }}<br>
      <b>Output:</b> {{ doc_result.run_dir }}
    </p>
    <table>
      <tr><th>#</th><th>URL</th><th>Status</th><th>Folder</th></tr>
      {% for j in doc_result.jobs %}
      <tr><td>job-{{ j.n }}</td><td>{{ j.url }}</td>
          <td>{% if j.ok %}✅ saved{% else %}✗ {{ j.error }}{% endif %}</td>
          <td>{{ j.dir }}</td></tr>
      {% endfor %}
    </table>
  </div>
  {% endif %}

  {% if result %}
  <div class="card ok">
    <h2>✓ {{ result.summary.title }}</h2>
    <p class="meta">
      <b>URL:</b> {{ result.summary.final_url }}<br>
      <b>Text:</b> {{ "{:,}".format(result.summary.text_chars) }} chars ·
      <b>Links:</b> {{ "{:,}".format(result.summary.links) }} ·
      <b>Images:</b> {{ "{:,}".format(result.summary.images) }}
    </p>
    <p>
      {% for kind, path in result.files.items() %}
        {% if kind in ['txt','md'] %}
        <a class="file" href="/files/{{ kind }}">download {{ kind }}</a>
        {% endif %}
      {% endfor %}
    </p>
    <h2>Full page text</h2>
    <pre>{{ text_preview }}</pre>
  </div>
  {% endif %}
</div>
</body>
</html>
"""


@app.get("/")
def index():
    return render_template_string(PAGE)


@app.post("/scrape")
def scrape():
    mode = (request.form.get("mode") or "client").strip()
    value = (request.form.get("url") or "").strip()

    if mode == "client" and not value.lower().startswith(("http://", "https://")):
        return render_template_string(PAGE, error="Please enter a full http(s) URL.", url=value, mode=mode), 400
    if mode == "job" and not value.lower().startswith(("http://", "https://")):
        return render_template_string(PAGE, error="Please enter a full http(s) SEARCH URL.", url=value, mode=mode), 400
    if not value:
        return render_template_string(PAGE, error="Please enter a value.", url=value, mode=mode), 400

    if not SCRAPE_LOCK.acquire(blocking=False):
        return render_template_string(PAGE, error="Another scrape is running — try again in a minute.", url=value, mode=mode), 429

    try:
        if mode == "job":
            search_result = asyncio.run(
                search_mod.search_scrape(value, out_root=DEFAULT_OUT, headless=False)
            )
        elif mode == "doc":
            doc_path = Path(value).expanduser()
            if not doc_path.is_file():
                return render_template_string(PAGE, error=f"Doc not found: {value}", url=value, mode=mode), 400
            doc_result = asyncio.run(
                search_mod.run_doc(
                    doc_path,
                    out_root=DEFAULT_OUT,
                    headless=False,
                    do_scroll=request.form.get("scroll") == "on",
                    do_expand=request.form.get("expand") == "on",
                    include_html=request.form.get("html") == "on",
                )
            )
        else:
            result = asyncio.run(
                scrape_url(
                    value,
                    out_root=DEFAULT_OUT,
                    headless=False,  # visible — the user wants to watch it scrape
                    do_client_jobs=True,
                    do_scroll=request.form.get("scroll") == "on",
                    do_expand=request.form.get("expand") == "on",
                    include_html=request.form.get("html") == "on",
                )
            )
    except ValueError as e:  # bad doc line etc.
        return render_template_string(PAGE, error=str(e), url=value, mode=mode), 400
    finally:
        SCRAPE_LOCK.release()

    if mode == "job":
        preview = [f"https://www.upwork.com/jobs/~{jid}" for jid in search_result["job_ids"][:40]]
        return render_template_string(PAGE, search_result=search_result, search_preview=preview, url=value, mode=mode)

    if mode == "doc":
        return render_template_string(PAGE, doc_result=doc_result, url=value, mode=mode)

    if not result["ok"]:
        return render_template_string(PAGE, error=result["error"], url=value, mode=mode), 502

    LAST_RUN["dir"] = (result.get("files") or {}).get("dir")
    text_preview = result["data"]["text"]
    if len(text_preview) > 60_000:
        text_preview = text_preview[:60_000] + "\n\n… [preview truncated — download the file for everything]"
    return render_template_string(PAGE, result=result, text_preview=text_preview, url=value, mode=mode)


@app.get("/files/<kind>")
def files(kind: str):
    """Download one of the two files a run produces (txt / md)."""
    names = {"txt": "page.txt", "md": "md/page.md"}
    run_dir = LAST_RUN.get("dir")
    if kind not in names or not run_dir:
        abort(404)
    path = (Path(run_dir) / names[kind]).resolve()
    if not str(path).startswith(str(DEFAULT_OUT.resolve())) or not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=Path(names[kind]).name)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
