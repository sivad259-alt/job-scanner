"""Parsing/mapping for WTTJ Algolia hits + job-detail JSON.

  - card_from_hit(hit)       -> card dict (id, title, company, location, dates, contract...)
  - age_hours(published_at)  -> float hours since posting (for the strict window filter)
  - detail_text(detail)      -> concatenated JD text (HTML stripped) for filters + scoring
  - apply_url(detail, hit)   -> canonical public job URL
"""
import datetime
import html
import re
from typing import Dict, List, Optional

from . import config

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")


def _strip_html(s: Optional[str]) -> str:
    if not s:
        return ""
    text = _TAG_RE.sub(" ", s)
    text = html.unescape(text)  # decode &#39; &amp; etc. so filters/scoring see real text
    # collapse runs of spaces but keep newlines so French/English marker counts are sane
    text = _WS_RE.sub(" ", text)
    return text.strip()


def age_hours(published_at: str) -> Optional[float]:
    """Hours between `published_at` (ISO 8601) and now (UTC). None if unparseable.

    Handles both WTTJ shapes: "2026-05-30T17:00:00.000+02:00" and "...Z".
    """
    if not published_at:
        return None
    s = published_at.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        # fallback: trim fractional seconds if they aren't 3/6 digits
        m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(.*)", s)
        if not m:
            return None
        try:
            dt = datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or ""))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - dt).total_seconds() / 3600.0


def _location(hit: Dict) -> str:
    office = hit.get("office") or {}
    if not office:
        offices = hit.get("offices") or []
        office = offices[0] if offices else {}
    parts = [office.get("city"), office.get("country") or "France"]
    return ", ".join(p for p in parts if p)


def _remote(hit: Dict) -> str:
    """Map WTTJ remote enum (no/partial/punctual/fulltime/unknown) to yes/no/unknown."""
    r = (hit.get("remote") or "").lower()
    if r in ("fulltime", "full", "partial", "punctual"):
        return "yes"
    if r == "no":
        return "no"
    return "unknown"


def card_from_hit(hit: Dict) -> Dict[str, object]:
    """Map one Algolia hit to a card dict (no detail fetch yet)."""
    org = hit.get("organization") or {}
    object_id = str(hit.get("objectID", "")).strip()
    slug = hit.get("slug") or ""
    org_slug = org.get("slug") or ""
    return {
        "job_id": config.ID_PREFIX + object_id,
        "object_id": object_id,
        "title": hit.get("name") or "",
        "company": org.get("name") or "",
        "org_slug": org_slug,
        "slug": slug,
        "location": _location(hit),
        "posted": (hit.get("published_at") or "")[:10],
        "published_at": hit.get("published_at") or "",
        "contract_type": (hit.get("contract_type") or "").upper(),
        "experience_min": hit.get("experience_level_minimum"),
        "language": (hit.get("language") or "").lower(),
        "remote": _remote(hit),
        "apply_url": config.JOB_PAGE_URL.format(org=org_slug, slug=slug)
        if org_slug and slug else "",
    }


def _key_missions_text(value) -> str:
    """key_missions is sometimes a list of {name/title, description} dicts, sometimes
    a string. Flatten whatever shape into plain text."""
    if not value:
        return ""
    if isinstance(value, str):
        return _strip_html(value)
    if isinstance(value, list):
        out: List[str] = []
        for item in value:
            if isinstance(item, dict):
                out.append(_strip_html(item.get("name") or item.get("title") or ""))
                out.append(_strip_html(item.get("description") or item.get("content") or ""))
            elif isinstance(item, str):
                out.append(_strip_html(item))
        return " ".join(p for p in out if p)
    return ""


def detail_text(detail: Optional[Dict]) -> str:
    """Concatenate the JD text fields from a detail payload (HTML stripped)."""
    if not detail:
        return ""
    org = detail.get("organization") or {}
    parts = [
        _strip_html(detail.get("profile")),
        _key_missions_text(detail.get("key_missions")),
        _strip_html(detail.get("recruitment_process")),
        _strip_html(detail.get("company_description") or org.get("description")),
    ]
    return "\n".join(p for p in parts if p).strip()


def apply_url(detail: Optional[Dict], card: Dict[str, object]) -> str:
    """Prefer the detail payload's canonical URL (en first), else the card fallback."""
    if detail:
        urls = detail.get("urls") or []
        canonical_en = ""
        canonical_any = ""
        for u in urls:
            if not isinstance(u, dict):
                continue
            if u.get("kind") == "canonical":
                href = u.get("href") or ""
                if u.get("language") == "en":
                    canonical_en = href
                canonical_any = canonical_any or href
        if canonical_en:
            return canonical_en
        if canonical_any:
            return canonical_any
        if detail.get("apply_url"):
            return str(detail["apply_url"])
    return str(card.get("apply_url") or "")
