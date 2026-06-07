"""Parsing for LinkedIn jobs-guest HTML.

Two surfaces:
  - parse_search_cards(html) -> list of card dicts (jobId + meta)
  - parse_job_detail(html)   -> dict with full JD text + criteria

Selectors are guest-page selectors with regex / label-text fallbacks, because
LinkedIn A/B tests layouts. jobId falls back to the raw urn regex.
"""
import re
from typing import Dict, List, Optional

from bs4 import BeautifulSoup

URN_RE = re.compile(r"urn:li:jobPosting:(\d+)")

# Criteria we care about, matched by their human label text (layout-stable).
CRITERIA_LABELS = {
    "seniority level": "seniority",
    "employment type": "employment_type",
    "job function": "job_function",
    "industries": "industries",
}


def _text(el) -> str:
    return el.get_text(" ", strip=True) if el else ""


def _job_id_from_card(card) -> Optional[str]:
    urn = card.get("data-entity-urn") or ""
    m = URN_RE.search(urn)
    if m:
        return m.group(1)
    # fallback: any nested element carrying the urn
    nested = card.select_one("[data-entity-urn]")
    if nested:
        m = URN_RE.search(nested.get("data-entity-urn") or "")
        if m:
            return m.group(1)
    # fallback: the apply link href usually ends in /view/<slug>-<id>
    link = card.select_one("a.base-card__full-link")
    if link and link.get("href"):
        m = re.search(r"-(\d+)\?", link["href"]) or re.search(r"/view/[^/]*?(\d+)(?:\?|$)", link["href"])
        if m:
            return m.group(1)
    return None


def parse_search_cards(html: str) -> List[Dict[str, str]]:
    """Parse a search-results page into a list of card dicts."""
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.base-card")
    if not cards:
        # fallback: some responses wrap each card only in <li>
        cards = soup.find_all("li")

    out: List[Dict[str, str]] = []
    for card in cards:
        job_id = _job_id_from_card(card)
        if not job_id:
            continue

        title = _text(card.select_one("h3.base-search-card__title"))
        company = _text(card.select_one("h4.base-search-card__subtitle"))
        location = _text(card.select_one("span.job-search-card__location"))

        link_el = card.select_one("a.base-card__full-link")
        apply_url = (link_el.get("href") or "").split("?")[0] if link_el else ""

        time_el = card.select_one("time")
        posted = ""           # YYYY-MM-DD from the datetime attr
        posted_relative = ""  # human "14 hours ago" -- used for the strict 24h filter
        if time_el:
            posted = time_el.get("datetime") or ""
            posted_relative = _text(time_el)
            if not posted:
                posted = posted_relative

        out.append(
            {
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "apply_url": apply_url,
                "posted": posted,
                "posted_relative": posted_relative,
            }
        )
    return out


def _parse_criteria(soup: BeautifulSoup) -> Dict[str, str]:
    """Extract job criteria by matching the human label text, not class names."""
    criteria: Dict[str, str] = {}
    items = soup.select("ul.description__job-criteria-list li")
    for li in items:
        header = li.select_one(".description__job-criteria-subheader") or li.find(
            ["h3", "span"]
        )
        label = _text(header).strip().lower()
        key = None
        for known_label, slug in CRITERIA_LABELS.items():
            if known_label in label:
                key = slug
                break
        if not key:
            continue
        value_el = li.select_one(".description__job-criteria-text") or li.find(
            ["span", "div"], recursive=True
        )
        # value is everything in the li minus the header text
        full = _text(li)
        value = full.replace(_text(header), "").strip() if header else full
        criteria[key] = value or _text(value_el)
    return criteria


def parse_job_detail(html: str) -> Dict[str, object]:
    """Parse a job detail page into description + criteria.

    Returns: {description, seniority, employment_type, job_function, industries}.
    Falls back to JSON-LD JobPosting schema when the CSS markup is empty.
    """
    soup = BeautifulSoup(html, "html.parser")

    desc_el = soup.select_one("div.show-more-less-html__markup")
    description = _text(desc_el)

    criteria = _parse_criteria(soup)

    # Fallback: JSON-LD JobPosting schema (when present and CSS came up empty).
    if not description:
        import json

        for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
            try:
                data = json.loads(tag.string or "")
            except (ValueError, TypeError):
                continue
            blobs = data if isinstance(data, list) else [data]
            for blob in blobs:
                if isinstance(blob, dict) and blob.get("@type") == "JobPosting":
                    raw = blob.get("description") or ""
                    # description in JSON-LD is HTML; strip tags
                    description = _text(BeautifulSoup(raw, "html.parser"))
                    break
            if description:
                break

    return {
        "description": description,
        "seniority": criteria.get("seniority", ""),
        "employment_type": criteria.get("employment_type", ""),
        "job_function": criteria.get("job_function", ""),
        "industries": criteria.get("industries", ""),
    }
