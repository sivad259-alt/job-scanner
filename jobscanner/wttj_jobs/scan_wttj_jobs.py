"""WTTJ Job Scanner — CLI orchestrator (deterministic layer).

Mirrors execution/linkedin_jobs/scan_linkedin_jobs but for Welcome to the Jungle.
Emits the SAME candidates.json schema, so the downstream Sonnet scoring step is
identical, and reuses the shared filters + Sheet + seen-cache + append.

  scan    (default)  Query WTTJ's public Algolia index (recency replica) for each
                     keyword in France, page until past the 48h window, dedup vs the
                     Sheet + shared seen-cache, drop structured non-fits (non-permanent
                     contract, >8yr) with no detail fetch, then fetch each survivor's
                     full JD and apply the shared mechanical text filters. Writes
                     .tmp/wttj_jobs/candidates.json. NEVER scores (Claude does that).

  append  --keepers <file>
                     Append Claude's scored keepers to the SAME Sheet (Source=WTTJ)
                     and record the scored ledger to the shared `seen` tab. Delegates
                     to the source-agnostic append in scan_linkedin_jobs.

Usage:
  python3 -m jobscanner.wttj_jobs.scan_wttj_jobs scan [--max-jobs N]
  python3 -m jobscanner.wttj_jobs.scan_wttj_jobs append --keepers .tmp/wttj_jobs/keepers.json
"""
import argparse
import datetime
import json
import os
import re
import sys
from typing import Dict, List, Optional

from jobscanner.linkedin_jobs import filters, sheet
from jobscanner.linkedin_jobs import scan_linkedin_jobs as li_scan

from . import config, fetch, parse


def _log(msg: str) -> None:
    print(msg, flush=True)


def _norm(s: str) -> str:
    """Normalize a string for duplicate-posting comparison (lowercase, collapse ws)."""
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _structured_reject(card: Dict[str, object]) -> Optional[str]:
    """Clean enum/number disqualifiers straight from the Algolia hit (no JD needed)."""
    ctype = str(card.get("contract_type") or "")
    if ctype in config.NON_PERMANENT_CONTRACT_TYPES:
        return "non-permanent contract ({})".format(ctype)
    exp = card.get("experience_min")
    try:
        if exp is not None and float(exp) > config.MAX_YEARS:
            return "requires >{} years ({})".format(config.MAX_YEARS, exp)
    except (TypeError, ValueError):
        pass
    return None


def _collect_cards() -> Dict[str, Dict[str, object]]:
    """Page the recency-sorted index per keyword, keeping only within-window cards.

    Because the index is sorted by published_at desc, a keyword stops as soon as a
    full page falls entirely outside the 48h window."""
    cards_by_id: Dict[str, Dict[str, object]] = {}
    for kw in config.KEYWORDS:
        page = 0
        kept_for_kw = 0
        while page < config.ALGOLIA_PAGINATION_CAP:
            data = fetch.search_page(kw, page)
            if data is None:
                break
            hits = data.get("hits") or []
            if not hits:
                break
            nb_pages = int(data.get("nbPages") or 0)
            page_all_old = True
            for hit in hits:
                card = parse.card_from_hit(hit)
                if not card.get("object_id"):
                    continue
                age = parse.age_hours(str(card.get("published_at", "")))
                within = (age is None) or (age <= config.MAX_AGE_HOURS)
                if within:
                    page_all_old = False
                    jid = str(card["job_id"])
                    if jid not in cards_by_id:
                        card["keyword"] = kw
                        cards_by_id[jid] = card
                        kept_for_kw += 1
            page += 1
            fetch.search_delay()
            if page_all_old:
                break  # recency-sorted: nothing fresher beyond this point
            if nb_pages and page >= nb_pages:
                break
        _log("  '{}' -> {} fresh FR cards (total unique so far: {})".format(
            kw, kept_for_kw, len(cards_by_id)))
    return cards_by_id


def scan(max_jobs: Optional[int]) -> Dict[str, int]:
    """Run the full WTTJ scrape pipeline and write candidates.json."""
    existing_ids = set()
    try:
        existing_ids = sheet.read_existing_job_ids()
        _log("Sheet dedup: {} Job IDs already logged.".format(len(existing_ids)))
    except Exception as e:  # noqa: BLE001 - sheet read should not abort a scan
        _log("WARNING: could not read existing Sheet IDs ({}). Proceeding without it.".format(e))
    try:
        seen_ids = sheet.read_seen_ids()
    except Exception as e:  # noqa: BLE001 - seen-cache read should never abort a scan
        _log("WARNING: could not read seen-cache ({}). Proceeding without it.".format(e))
        seen_ids = set()
    already = existing_ids | seen_ids

    cards_by_id = _collect_cards()
    new_ids = [jid for jid in cards_by_id if jid not in already]
    _log("Cards: {} unique within {}h, {} already seen (sheet+cache), {} new.".format(
        len(cards_by_id), config.MAX_AGE_HOURS, len(cards_by_id) - len(new_ids), len(new_ids)))

    today = datetime.date.today().isoformat()
    candidates: List[Dict[str, object]] = []
    rejects: List[List[str]] = []

    # Collapse duplicate postings: WTTJ posts the SAME role once per office as
    # separate objectIDs. Keep the first sighting per (company, normalized title);
    # record the rest as seen so we never re-fetch/re-score them.
    seen_keys = set()
    deduped_ids: List[str] = []
    for jid in new_ids:
        card = cards_by_id[jid]
        key = (_norm(str(card.get("company", ""))), _norm(str(card.get("title", ""))))
        if key in seen_keys:
            rejects.append([jid, today, "", "auto: duplicate posting",
                            str(card.get("title", "")), str(card.get("company", ""))])
            continue
        seen_keys.add(key)
        deduped_ids.append(jid)
    if len(deduped_ids) != len(new_ids):
        _log("Duplicate postings collapsed: {} -> {} unique roles.".format(
            len(new_ids), len(deduped_ids)))
    new_ids = deduped_ids

    if max_jobs and len(new_ids) > max_jobs:
        _log("Capping detail fetches: {} new, {} skipped (--max-jobs={}).".format(
            max_jobs, len(new_ids) - max_jobs, max_jobs))
        new_ids = new_ids[:max_jobs]

    for i, jid in enumerate(new_ids, 1):
        card = cards_by_id[jid]
        title = str(card.get("title", ""))
        company = str(card.get("company", ""))

        # 1) structured reject from the hit itself (no detail call wasted)
        reason = _structured_reject(card)
        if reason:
            rejects.append([jid, today, "", "auto: " + reason, title, company])
            continue

        # 2) fetch full JD, then apply the shared mechanical text filters
        detail = fetch.job_detail(str(card.get("org_slug", "")), str(card.get("slug", "")))
        fetch.detail_delay()
        jd_text = parse.detail_text(detail)
        apply_url = parse.apply_url(detail, card)

        reason = filters.mechanical_reject(title, jd_text)
        if reason:
            rejects.append([jid, today, "", "auto: " + reason, title, company])
            if i % 10 == 0:
                _log("  processed {}/{}".format(i, len(new_ids)))
            continue

        candidates.append(
            {
                "job_id": jid,
                "title": title,
                "company": company,
                "location": str(card.get("location", "")),
                "posted": str(card.get("posted", "")),
                "apply_url": apply_url,
                "keyword": str(card.get("keyword", "")),
                "geo_pass": "france",
                "tier": 1,
                "remote": str(card.get("remote", "")),
                "seniority": "",
                "employment_type": str(card.get("contract_type", "")),
                "job_function": "",
                "industries": "",
                "description": jd_text,
                "description_missing": not (jd_text or "").strip(),
                "language": str(card.get("language", "")),
                "source": config.SOURCE,
            }
        )
        if i % 10 == 0:
            _log("  processed {}/{}".format(i, len(new_ids)))

    # record mechanical rejects to the shared seen cache so they never recur
    if rejects:
        try:
            sheet.append_seen(rejects)
            _log("Pre-filter: dropped {} jobs mechanically (recorded as seen).".format(len(rejects)))
        except Exception as e:  # noqa: BLE001 - never abort a scan on cache write
            _log("WARNING: could not record rejects to seen cache ({}).".format(e))

    os.makedirs(os.path.dirname(config.CANDIDATES_PATH), exist_ok=True)
    with open(config.CANDIDATES_PATH, "w", encoding="utf-8") as f:
        json.dump(candidates, f, ensure_ascii=False, indent=2)

    _log("\nWrote {} candidates -> {} ({} mechanically pre-filtered out).".format(
        len(candidates), config.CANDIDATES_PATH, len(rejects)))
    _log("Summary: keywords={} unique={} new={} prefiltered={} to_score={}".format(
        len(config.KEYWORDS), len(cards_by_id), len(new_ids), len(rejects), len(candidates)))
    return {
        "unique": len(cards_by_id),
        "new": len(new_ids),
        "prefiltered": len(rejects),
        "candidates": len(candidates),
    }


def append(keepers_path: str, candidates_path: str = config.CANDIDATES_PATH) -> Dict[str, int]:
    """Append WTTJ keepers to the shared Sheet (Source=WTTJ). Delegates to the
    source-agnostic append in scan_linkedin_jobs."""
    return li_scan.append(keepers_path, candidates_path, source=config.SOURCE)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="WTTJ Job Scanner (deterministic layer).")
    sub = ap.add_subparsers(dest="mode")

    p_scan = sub.add_parser("scan", help="scrape WTTJ jobs -> candidates.json")
    p_scan.add_argument("--max-jobs", type=int, default=None,
                        help="cap detail fetches this run (for testing)")

    p_app = sub.add_parser("append", help="append Claude's scored keepers to the Sheet")
    p_app.add_argument("--keepers", default=config.KEEPERS_PATH,
                       help="path to keepers JSON produced by score.py")
    p_app.add_argument("--candidates", default=config.CANDIDATES_PATH,
                       help="path to the full candidates JSON (for the seen-cache ledger)")

    args = ap.parse_args(argv)

    if args.mode == "append":
        append(args.keepers, args.candidates)
        return 0

    try:
        scan(max_jobs=getattr(args, "max_jobs", None))
    except fetch.BlockedError as e:
        _log("\n*** BLOCKED / ABORTED ***\n{}".format(e))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
