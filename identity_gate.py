"""Identity strength checks for adaptive phase-2 crawling.

Heuristic (no Gemini): look at page.txt + client.json for org / strong name / city.
Gemini profile: look at the structured client_profile Gemini returned.
"""

from __future__ import annotations

import json
import re
from typing import Any

# country-only locations are weak by themselves (e.g. "United States")
_COUNTRY_ONLY = {
    "united states", "usa", "us", "u.s.", "u.s.a.", "united kingdom", "uk",
    "canada", "australia", "india", "germany", "france", "worldwide",
}

_ORG_SUFFIX = re.compile(
    r"\b([A-Z][A-Za-z0-9&'’.-]*(?:\s+[A-Z][A-Za-z0-9&'’.-]*){0,5}\s+"
    r"(?:Inc|LLC|Ltd|Limited|Corp|Corporation|Studios?|Productions?|"
    r"Agency|Labs?|Technologies|Group|Partners))\b"
)
# "for Ace High Production" / "Consultation with Logan for Ace High Production"
_FOR_ORG = re.compile(
    r"\b(?:for|at)\s+([A-Z][A-Za-z0-9&'’.-]*(?:\s+[A-Z][A-Za-z0-9&'’.-]*){1,5})\b"
)
_WORKING_WITH = re.compile(
    r"\bWorking with\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b"
)

_ORG_STOP = {
    "social media", "video production", "graphic design", "tax law",
    "market research", "product reviews", "web development", "software development",
    "data analysis", "machine learning", "artificial intelligence", "the client",
    "this client", "upwork", "phone communication", "english", "adobe illustrator",
}


def _clean(s: Any) -> str:
    t = str(s or "").strip()
    if not t or t.lower() in ("not found", "null", "none", "n/a", "-"):
        return ""
    return t


def _is_country_only(loc: str) -> bool:
    return loc.strip().lower() in _COUNTRY_ONLY


def _looks_like_place(s: str) -> bool:
    t = (s or "").strip()
    if not t or len(t) > 60:
        return False
    low = t.lower()
    if any(x in low for x in ("payment", "verified", "member", "hire", "spent", "connect")):
        return False
    return True


def _location_from_page(page_text: str) -> str:
    """Best location clue from the About the client block / page text."""
    try:
        from fields import extract_fields
        client = (extract_fields({"text": page_text or ""}) or {}).get("client") or {}
    except Exception:
        client = {}
    city = _clean(client.get("city"))
    country = _clean(client.get("country"))
    if city and not _looks_like_place(city):
        city = ""
    if country and not _looks_like_place(country) and country.lower() not in _COUNTRY_ONLY:
        country = ""
    if city and country:
        return f"{city}, {country}"
    if city:
        return city
    if country:
        return country
    for ln in (page_text or "").splitlines():
        s = ln.strip()
        if s and s.lower() in _COUNTRY_ONLY:
            return s
    return ""


def _ok_org_name(s: str) -> bool:
    """Accept Inc/LLC/Productions-style names, or 3+ Title Case tokens."""
    if not s or " " not in s or len(s) < 4:
        return False
    low = s.lower()
    if low in _ORG_STOP or any(low.startswith(x + " ") or low == x for x in _ORG_STOP):
        return False
    if re.search(r"\b(Rating|Posted|Hourly|Fixed-price|Proposals)\b", s):
        return False
    if re.search(
        r"\b(Inc|LLC|Ltd|Limited|Corp|Corporation|Studios?|Productions?|"
        r"Agency|Labs?|Technologies|Group|Partners)\b",
        s,
    ):
        return True
    parts = [p for p in s.split() if p[:1].isalpha()]
    return len(parts) >= 3 and all(p[:1].isupper() for p in parts)


def _org_candidates(blob: str) -> list[str]:
    found = []
    for rx in (_ORG_SUFFIX, _FOR_ORG):
        for m in rx.finditer(blob or ""):
            s = re.sub(r"\s+", " ", m.group(1).strip(" .,;:\"'"))
            # trim trailing lowercase junk ("Ace High Production about …")
            toks = s.split()
            while toks and toks[-1][:1].islower():
                toks.pop()
            s = " ".join(toks)
            if not _ok_org_name(s):
                continue
            if s not in found:
                found.append(s)
    return found


def _strong_names(blob: str) -> list[str]:
    """Multi-token person names (not a lone first name)."""
    found = []
    for rx in (_WORKING_WITH,):
        for m in rx.finditer(blob or ""):
            s = m.group(1).strip()
            if " " in s and s not in found:
                found.append(s)
    return found


def heuristic_identity_strong(page_text: str, client_doc: dict | None = None) -> bool:
    """True when scraped text already has identity-grade clues.

    Strong if:
      - organization + location, or
      - multi-token person name + organization, or
      - multi-token person name + non-country-only location
    Lone first name + country (e.g. Logan + United States) is WEAK.
    """
    jobs = []
    if isinstance(client_doc, dict):
        jobs = client_doc.get("jobs") or []
    job_blob = "\n".join(
        f"{j.get('title', '')}\n{j.get('description', '')}"
        for j in jobs if isinstance(j, dict)
    )
    blob = f"{page_text or ''}\n{job_blob}"

    loc = _location_from_page(page_text or "")
    orgs = _org_candidates(blob)
    names = _strong_names(blob)

    has_org = bool(orgs)
    has_strong_name = bool(names)
    has_loc = bool(loc)
    loc_specific = has_loc and not _is_country_only(loc)

    if has_org and has_loc:
        return True
    if has_strong_name and has_org:
        return True
    if has_strong_name and loc_specific:
        return True
    return False


def heuristic_identity_summary(page_text: str, client_doc: dict | None = None) -> dict:
    """Debug-friendly breakdown of what the heuristic saw."""
    jobs = (client_doc or {}).get("jobs") if isinstance(client_doc, dict) else []
    job_blob = "\n".join(
        f"{j.get('title', '')}\n{j.get('description', '')}"
        for j in (jobs or []) if isinstance(j, dict)
    )
    blob = f"{page_text or ''}\n{job_blob}"
    loc = _location_from_page(page_text or "")
    return {
        "strong": heuristic_identity_strong(page_text, client_doc),
        "location": loc,
        "location_specific": bool(loc) and not _is_country_only(loc),
        "organizations": _org_candidates(blob)[:5],
        "strong_names": _strong_names(blob)[:5],
        "other_jobs": len(jobs or []),
    }


