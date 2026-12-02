"""Full-page content extraction and saving.

"Whole content of the URL page" means everything a human would see:
the complete visible text, a readable Markdown rendering, page metadata,
every link and image on the page — plus the rendered HTML if you want it.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import html2text
from bs4 import BeautifulSoup
from playwright.async_api import Page

_COLLECT_JS = """
() => {
  const abs = (u) => { try { return new URL(u, location.href).href; } catch { return null; } };
  const links = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const href = abs(a.getAttribute('href'));
    if (!href) continue;
    const text = (a.innerText || a.getAttribute('aria-label') || a.getAttribute('title') || '').trim().replace(/\\s+/g, ' ').slice(0, 300);
    links.push({ text, href });
  }
  const images = [];
  for (const img of document.querySelectorAll('img')) {
    const src = abs(img.currentSrc || img.getAttribute('src'));
    if (!src) continue;
    images.push({ alt: (img.alt || '').trim().slice(0, 300), src });
  }
  const meta = {};
  for (const m of document.querySelectorAll('meta[name], meta[property]')) {
    const k = m.getAttribute('name') || m.getAttribute('property');
    const v = m.getAttribute('content');
    if (k && v && !(k in meta)) meta[k] = v.trim().slice(0, 2000);
  }
  return {
    title: document.title || '',
    h1: (document.querySelector('h1') || {}).innerText || '',
    lang: document.documentElement.lang || '',
    final_url: location.href,
    canonical: (document.querySelector('link[rel="canonical"]') || {}).href || location.href,
    text: document.body ? document.body.innerText : '',
    html: document.documentElement.outerHTML,
    meta, links, images,
  };
}
"""


def _slug(url: str) -> str:
    p = urlparse(url)
    tail = re.sub(r"[^a-zA-Z0-9]+", "-", p.path.strip("/") or "page").strip("-")[:40]
    return re.sub(r"-+", "-", f"{p.netloc.replace('www.', '')}-{tail}").lower().strip("-")


# Hidden bot-manager fingerprint canaries that every Upwork page injects
# (e.g. "mmMwWLliI0fiflO&1", giant "word word word..." runs). They are not
# page content — scrub them from the human-readable outputs.
_NOISE_RE = re.compile(r"mmMwWLliI0fiflO\S*|(?:\bword\b[\s.,;:!?…\-–—]*){4,}", re.I)
# A whole line made of nothing but the word "word" (short runs the main
# pattern above would leave behind).
_WORD_ONLY_LINE = re.compile(r"^\W*(?:\bword\b\W*)+$", re.I)


def clean_text(text: str) -> str:
    """Public: scrub fingerprint noise and tidy blank lines."""
    text = _NOISE_RE.sub("", text or "")
    keep = []
    for ln in text.splitlines():
        if _WORD_ONLY_LINE.match(ln) and len(re.findall(r"\bword\b", ln, re.I)) >= 2:
            continue  # leftover canary tail like "word word word word"
        keep.append(ln)
    text = "\n".join(keep)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()


def split_blocks(text: str) -> list[str]:
    """Split visible text into paragraph blocks (used to dedupe review pages)."""
    return [b.strip() for b in re.split(r"\n\s*\n", text or "") if b.strip()]


# backwards-compatible alias
_clean_noise = clean_text


def _html_to_markdown(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template", "svg", "iframe", "canvas"]):
        tag.decompose()
    h = html2text.HTML2Text()
    h.body_width = 0  # don't hard-wrap lines
    h.ignore_emphasis = False
    h.ignore_images = False
    h.ignore_links = False
    h.inline_links = True
    h.skip_internal_links = True
    h.protect_links = True
    h.wrap_list_items = False
    return h.handle(str(soup))


def _dedupe(seq: list, key) -> list:
    seen, out = set(), []
    for item in seq:
        k = key(item)
        if k and k not in seen:
            seen.add(k)
            out.append(item)
    return out


async def extract_full_content(
    page: Page,
    requested_url: str,
    *,
    include_html: bool = True,
) -> dict:
    """Pull the entire visible page out of the DOM."""
    raw = await page.evaluate(_COLLECT_JS)

    links = _dedupe(raw["links"], lambda l: l["href"])
    images = _dedupe(raw["images"], lambda i: i["src"])
    markdown = _clean_noise(_html_to_markdown(raw["html"]))
    text = _clean_noise(raw["text"] or "")

    # SPA titles sometimes capture mid-hydration (raw i18n keys) — fall back.
    title = (raw["title"] or "").strip()
    if not title or re.search(r"jdnuxt_\w+|\{\{\s*\w+", title):
        title = (
            (raw["meta"].get("og:title") or "").strip()
            or (raw.get("h1") or "").strip()
            or title
        )

    return {
        "requested_url": requested_url,
        "final_url": raw["final_url"],
        "canonical": raw["canonical"],
        "title": title,
        "lang": raw["lang"],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "meta": raw["meta"],
        "text": text,
        "markdown": markdown,
        "links": links,
        "images": images,
        "html": raw["html"] if include_html else None,
        "stats": {
            "text_chars": len(text),
            "markdown_chars": len(markdown),
            "links": len(links),
            "images": len(images),
            "html_chars": len(raw["html"] or ""),
        },
    }


def save_run(data: dict, out_root: str | Path, *, flat: bool = False) -> dict:
    """Write the run's two output files.

    Layout (v2026.10.23.1 — no timestamp folder, no html/json):
        <out>/
        ├── page.txt          full visible text (reviews included)
        ├── md/page.md        the same content as markdown
        └── client.json       written later by the phase-2 crawl

    `flat=True`  -> write straight into <out> (the job-N folder of a doc run)
    `flat=False` -> write into <out>/<url-slug>/ (a single-URL / option-1 run)
    """
    out = Path(out_root).expanduser().resolve()
    if flat:
        run_dir = out
    else:
        run_dir = out / _slug(data["final_url"] or data["requested_url"])
    md_dir = run_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)

    files = {}
    txt_path = run_dir / "page.txt"
    txt_path.write_text(data["text"], encoding="utf-8")
    files["txt"] = str(txt_path)

    md_path = md_dir / "page.md"
    md_path.write_text(data["markdown"], encoding="utf-8")
    files["md"] = str(md_path)

    files["dir"] = str(run_dir)
    files["run_id"] = run_dir.name
    return files
