"""Phase 2 — structured job-field extraction.

Turns the captured page text into a tidy `fields` dict:
job facts, budget, skills, activity, client profile, client history, reviews.

Design:
- parse the FINAL captured text (works even if the page changed its HTML),
- label-driven patterns taken from real Upwork job pages,
- defensive: never raises — unknown shapes simply leave fields empty.

Nothing in the browsing layer changes; scraper.py calls extract_fields()
once, after expansion + review harvesting, and save_run() writes job.json.
"""

from __future__ import annotations

import re
from typing import Optional

_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE_RANGE = re.compile(
    rf"^({_MONTHS}\s+\d{{4}})\s*(?:-|–|—|to)\s*({_MONTHS}\s+\d{{4}}|Ongoing|Present|Current)\s*$",
    re.I,
)
_MONEY = re.compile(r"\$[\d][\d,.]*(?:\s*[KkMm]\+?)?")
_RATING = re.compile(r"^\d\.\d{2}$")


def _between(text: str, start: str, *stops: str) -> str:
    """Slice text from `start` marker to the first stop marker found."""
    i = text.find(start)
    if i < 0:
        return ""
    chunk = text[i + len(start):]
    for s in stops:
        j = chunk.find(s)
        if j >= 0:
            chunk = chunk[:j]
    return chunk.strip()


def _label_value(chunk: str, label: str) -> Optional[str]:
    """Upwork facts put the VALUE line directly ABOVE its label
    (… 'Expert' / 'Experience Level'), or 'Label:' + value on the next line."""
    m = re.search(rf"^(.+)\n{re.escape(label)}\s*$", chunk, re.M)
    if m:
        return m.group(1).strip()
    m = re.search(rf"^{re.escape(label)}:?\s*\n(.+)$", chunk, re.M)
    if m:
        return m.group(1).strip()
    m = re.search(rf"^{re.escape(label)}:\s*(.+)$", chunk, re.M)
    if m:
        return m.group(1).strip()
    return None


def _parse_job_facts(text: str, title_line: str, head: str) -> dict:
    """Facts block: '$300.00' / 'Fixed-price' / 'Expert' / 'Experience Level' …
    Lives BELOW the long description — locate it via its unique labels."""
    out: dict = {}
    # facts window: 500 chars before 'Experience Level' + 300 after
    i = text.find("Experience Level")
    window = text[max(0, i - 500): i + 300] if i >= 0 else head

    # the price sits on its own line ('$300.00' or '$15.00 - $25.00'); description
    # text like '$300-400/month' must not pollute it
    pm = re.search(r"^[ \t]*(\$[\d][\d,.]*(?:[ \t]*[-–—][ \t]*\$[\d,.]+)?)[ \t]*$", window, re.M)
    price = pm.group(1).strip() if pm else None
    if price is None:
        money = _MONEY.findall(window)
        price = f"{money[0]} - {money[1]}" if len(money) > 1 else (money[0] if money else None)
    if price:
        out["budget_amounts"] = price
    m = re.search(r"^(Fixed-price|Hourly)[ \t]*$", window, re.M | re.I)
    if m:
        out["budget_type"] = m.group(1)
        if price:
            out["budget"] = f"{price} {m.group(1)}"
    out["experience_level"] = _label_value(window, "Experience Level")
    out["project_type"] = _label_value(window, "Project Type")
    m = re.search(r"^(Contract-to-hire opportunity)\s*$", text, re.M | re.I)
    if m:
        out["contract_note"] = "Contract-to-hire opportunity"
    m = re.search(r"^(Remote Job|Onsite|Hybrid)\s*$", window, re.M)
    if m:
        out["workplace_type"] = m.group(1)
    return {k: v for k, v in out.items() if v}


def _parse_skills(text: str) -> dict:
    chunk = _between(text, "Skills and Expertise", "Activity on this job", "About the client", "Explore similar jobs")
    out: dict = {}
    if chunk:
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        skills = []
        for ln in lines:
            m = re.match(r"^\+\s*(\d+)\s+more$", ln, re.I)
            if m:
                out["skills_more_count"] = int(m.group(1))
                continue
            if len(ln) <= 60:
                skills.append(ln)
        if skills:
            out["skills"] = skills
    return out


def _parse_activity(text: str) -> dict:
    chunk = _between(text, "Activity on this job", "About the client", "Explore similar jobs", "How it works")
    out: dict = {}
    if not chunk:
        return out
    keys = {
        "Proposals": "proposals",
        "Last viewed by client": "last_viewed",
        "Interviewing": "interviewing",
        "Invites sent": "invites_sent",
        "Unanswered invites": "unanswered_invites",
    }
    for label, key in keys.items():
        v = _label_value(chunk, label)
        if v:
            out[key] = v
    return out


def _parse_client(text: str) -> dict:
    chunk = _between(text, "About the client", "Explore similar jobs", "How it works", "Client's recent history")
    out: dict = {}
    if not chunk:
        return out
    m = re.search(rf"Member since ({_MONTHS}\s+\d{{1,2}},?\s+\d{{4}})", chunk, re.I)
    if m:
        out["member_since"] = m.group(1)
    m = re.search(r"\$([\d.,KkMm+]+)\s+total spent", chunk, re.I)
    if m:
        out["total_spent"] = f"${m.group(1)}"
    m = re.search(r"(\d+)\s+hires,\s*(\d+)\s+active", chunk, re.I)
    if m:
        out["hires"] = int(m.group(1))
        out["active_hires"] = int(m.group(2))
    m = re.search(r"\((\d+-\d+ people|\d+\+ people)\)", chunk)
    if m:
        out["company_size"] = f"({m.group(1)})"
    m = re.search(r"^(.*?)(\d{1,2}:\d{2}\s*[AP]M)", chunk, re.M)
    if m and len(m.group(1).strip()) < 60:
        out["city"] = m.group(1).strip()
        out["local_time"] = m.group(2)
    # country: a lone short line not already used
    for ln in [l.strip() for l in chunk.splitlines() if l.strip()]:
        if (
            "member" not in ln.lower()
            and "spent" not in ln.lower()
            and "hires" not in ln.lower()
            and "people" not in ln
            and "AM" not in ln and "PM" not in ln
            and len(ln) < 40
            and ln not in ("About the client",)
        ):
            if out.get("city") and ln == out["city"]:
                continue
            out.setdefault("country", ln)
    m = re.search(r"^(?!Member|Small|\$|\d+ hires)[A-Z][A-Za-z &/,\-]{2,40}$", chunk, re.M)
    if m and m.group(0) not in (out.get("country"), out.get("city")):
        out.setdefault("industry", m.group(0))
    return out


def _parse_history(text: str) -> list[dict]:
    """Client's recent history card -> one dict per entry.

    Real layout per entry: TITLE line, then a DATE-RANGE line, then body:
    'client rating' + client feedback, 'talent rating' + talent feedback,
    hours, amount. Entries are split on the date-range lines (two-pass),
    so a title can never leak into the previous entry's feedback.
    """
    chunk = _between(text, "Client's recent history", "About the client",
                     "Explore similar jobs", "How it works")
    if not chunk:
        return []
    lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
    starts = [k for k, s in enumerate(lines) if _DATE_RANGE.match(s)]
    entries: list[dict] = []
    for n, k in enumerate(starts):
        m = _DATE_RANGE.match(lines[k])
        title = ""
        if k > 0:
            prev = lines[k - 1]
            is_meta = (
                _RATING.match(prev)
                or prev.startswith("$")
                or re.match(r"^([\d,.]+[\d,.+K]*\+?)[ \t]*hours?$", prev, re.I)
                or re.match(r"^([\d,.]+[\d,.+K]*\+?)[ \t]*spent$", prev, re.I)
            )
            if not is_meta:
                title = prev
        body_end = starts[n + 1] - 1 if n + 1 < len(starts) else len(lines)
        body = lines[k + 1:body_end]
        entry = {"title": title, "period": f"{m.group(1)} - {m.group(2)}",
                 "client_feedback": "", "talent_feedback": ""}
        slot = 0  # 0 -> awaiting client rating, 1 -> client feedback, 2+ -> talent side
        for s in body:
            if _RATING.match(s):
                if slot == 0:
                    entry["client_rating"] = s
                elif slot == 1:
                    entry["talent_rating"] = s
                slot += 1
                continue
            hm = re.match(r"^([\d,.]+[\d,.+K]*\+?)[ \t]*hours?$", s, re.I)
            if hm:
                entry["hours"] = hm.group(1)
                continue
            if s.startswith("$") or re.match(r"^[\d.,KkMm+]+[ \t]*spent$", s, re.I):
                entry["amount"] = s if s.startswith("$") else f"${s}"
                continue
            key = "client_feedback" if slot <= 1 else "talent_feedback"
            entry[key] = (entry.get(key, "") + " " + s).strip()
        entry["client_feedback"] = re.sub(r"[ \t]*\.{2,}?$|[ \t]*\u2026[ \t]*$|[ \t]+more$", "", entry["client_feedback"]).strip()
        entry["talent_feedback"] = re.sub(r"[ \t]*\.{2,}?$|[ \t]*\u2026[ \t]*$|[ \t]+more$", "", entry["talent_feedback"]).strip()
        if entry["title"] or entry["period"]:
            entries.append(entry)
    return entries


def _parse_reviews(text: str) -> list[dict]:
    """'Client's feedback' section → one dict per review (any page with reviews)."""
    chunk = _between(text, "Client's feedback", "About the client", "Explore similar jobs", "How it works", "Client's recent history")
    if not chunk:
        return []
    lines = [ln.rstrip() for ln in chunk.splitlines()]
    reviews: list[dict] = []
    cur: Optional[dict] = None
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if _RATING.match(s):
            if cur:
                reviews.append(cur)
            cur = {"rating": s, "text": ""}
            continue
        if cur is None:
            continue
        if re.match(r"^(by\s+\S.*|.{2,40}\s+\(\d+\s+reviews?\))$", s, re.I) and not cur["text"]:
            cur["author"] = s
            continue
        m = re.match(rf"^({_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})$", s)
        if m and not cur["text"]:
            cur["date"] = s
            continue
        cur["text"] = (cur["text"] + " " + s).strip()
    if cur:
        reviews.append(cur)
    for r in reviews:
        r["text"] = re.sub(r"\s*…?\s*more$", "", r.get("text", "")).strip()
    return [r for r in reviews if r.get("text")]


def extract_fields(data: dict) -> dict:
    """Public: data (from extract_full_content) → structured fields dict.

    Never raises — returns {'page_type': 'job', …} with whatever it could parse.
    """
    try:
        text = data.get("text") or ""
        title = (data.get("h1") or "").strip()
        first_lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:40]
        head = "\n".join(first_lines)

        # Title: prefer h1; fall back to first line after nav junk
        if not title:
            for ln in first_lines:
                if len(ln) > 8 and not re.match(r"^(Skip to|Upwork|Hire talent|Find work|Log in|Sign up)", ln):
                    title = ln
                    break

        url = (data.get("final_url") or data.get("requested_url") or "")
        is_job = "/jobs/" in url or "/freelance-jobs/" in url or "Activity on this job" in text
        fields: dict = {"page_type": "job" if is_job else "page"}

        # job title = the line right above 'Posted …'
        m = re.search(r"^(.+)\nPosted [^\n]+$", text, re.M)
        if m and len(m.group(1).strip()) > 3:
            title = m.group(1).strip()
        if not title:
            m2 = re.search(r"^(.+?)\s+-\s+Freelance Job in ", data.get("title") or "")
            if m2:
                title = m2.group(1).strip()
        fields["title"] = title

        m = re.search(r"^Posted ([^\n]+)$", text, re.M)
        if m:
            fields["posted"] = m.group(1).strip()
        m = re.search(r"posted ([A-Z][a-z]+ \d{1,2}, \d{4})", data.get("title") or "", re.I)
        if m:
            fields["posted_date"] = m.group(1)

        # Location: line between 'Posted …' and 'Summary'
        m = re.search(r"Posted [^\n]+\n\n([^\n]{2,60})\n", text)
        if m:
            fields["location"] = m.group(1).strip()

        fields.update(_parse_job_facts(text, title, head))
        fields.update(_parse_skills(text))
        fields["activity"] = _parse_activity(text)
        fields["client"] = _parse_client(text)
        fields["client_history"] = _parse_history(text)
        fields["reviews"] = _parse_reviews(text)

        # Description: from 'Summary' to the price/facts block
        desc = _between(text, "Summary", "\n$",
                        "Skills and Expertise", "Activity on this job", "About the client",
                        "Explore similar jobs")
        if desc:
            fields["description"] = desc
        elif title:
            # no 'Summary' heading — description is between title and the facts block
            body = _between(text, title, "Skills and Expertise", "Activity on this job", "About the client")
            if body and len(body) > 40:
                fields["description"] = body

        fields["counts"] = {
            "skills": len(fields.get("skills", [])),
            "history_entries": len(fields["client_history"]),
            "reviews": len(fields["reviews"]),
        }
        return fields
    except Exception:
        return {"page_type": "page", "error": "field extraction failed (raw content is still complete)"}
