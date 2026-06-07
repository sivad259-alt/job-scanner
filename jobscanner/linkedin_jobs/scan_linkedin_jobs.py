"""LinkedIn Job Scanner — CLI orchestrator (deterministic layer).

Two modes:

  scan    (default)  Run all keyword searches against the jobs-guest API,
                     dedup by jobId, dedup vs the Sheet's existing Job IDs,
                     fetch + parse each new job's full JD, write candidates.json.
                     The script NEVER scores — score.py reads candidates.json next.

  append  --keepers <file>
                     Read a keepers JSON (Claude's scored output, fit >= threshold),
                     order Tier 1 (France) first then Fit Score desc, append to the
                     Sheet, then read back the appended Job IDs and report the count.

Usage:
  python3 -m jobscanner.linkedin_jobs.scan_linkedin_jobs scan [--remote-europe] [--max-jobs N]
  python3 -m jobscanner.linkedin_jobs.scan_linkedin_jobs append --keepers .tmp/linkedin_jobs/keepers.json
"""
import argparse
import datetime
import json
import os
import re
import sys
from typing import Dict, List, Optional

from . import config, fetch, filters, parse, sheet


# --------------------------- helpers ---------------------------

def _is_remote(location: str, employment_type: str = "") -> str:
    """Best-effort remote flag from card/criteria text. yes/no/unknown."""
    blob = ("{} {}".format(location, employment_type)).lower()
    if any(k in blob for k in ("remote", "télétravail", "teletravail", "à distance", "a distance")):
        return "yes"
    return "unknown"


def _age_hours(relative_text: str) -> Optional[float]:
    """Estimate a card's age in hours from its posted-time text (EN or FR).

    Returns None when the format is unrecognised (caller keeps it). Examples:
    "30 minutes ago"->0.5, "14 hours ago"/"il y a 14 heures"->14, "1 day ago"->24,
    "2 days ago"/"il y a 2 jours"->48, "1 week ago"->168.
    """
    t = (relative_text or "").lower()
    if not t:
        return None
    m = re.search(r"(\d+)", t)
    n = int(m.group(1)) if m else 1
    if "minute" in t:
        return n / 60.0
    if "hour" in t or "heure" in t:
        return float(n)
    if "day" in t or "jour" in t:
        return n * 24.0
    if "week" in t or "semaine" in t:
        return n * 24.0 * 7
    if "month" in t or "mois" in t:
        return n * 24.0 * 30
    if "year" in t or "an" in t:
        return n * 24.0 * 365
    return None


def _within_window(relative_text: str) -> bool:
    """True if a card is within config.MAX_AGE_HOURS. Unknown formats are kept
    (f_TPR already filtered them; we don't over-drop when we can't tell)."""
    age = _age_hours(relative_text)
    if age is None:
        return True
    return age <= config.MAX_AGE_HOURS


def load_seen_ids(svc=None) -> set:
    """Job IDs already fetched + scored on a prior run (kept or rejected).

    Lives in the `seen` tab of the same Sheet, so the dedup history is shared
    across machines. Failure to read must not block a scan (return empty set).
    """
    try:
        return sheet.read_seen_ids(svc)
    except Exception as e:  # noqa: BLE001 - seen-cache read should never abort a scan
        _log("WARNING: could not read seen-cache ({}). Proceeding without it.".format(e))
        return set()


def _tier(location: str) -> int:
    """France-located => Tier 1; everything else (remote-Europe pass) => Tier 2."""
    loc = (location or "").lower()
    france_markers = (
        "france", "paris", "lyon", "marseille", "toulouse", "bordeaux", "lille",
        "nantes", "nice", "strasbourg", "île-de-france", "ile-de-france", "rennes",
        "montpellier", "grenoble",
    )
    if any(m in loc for m in france_markers):
        return 1
    return 2


def _log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------- scan mode ---------------------------

def scan(remote_europe: bool, max_jobs: Optional[int]) -> Dict[str, int]:
    """Run the full scrape pipeline and write candidates.json."""
    existing_ids = set()
    try:
        existing_ids = sheet.read_existing_job_ids()
        _log("Sheet dedup: {} Job IDs already logged.".format(len(existing_ids)))
    except Exception as e:  # noqa: BLE001 - sheet read should not abort a scan
        _log("WARNING: could not read existing Sheet IDs ({}). Proceeding without Sheet dedup.".format(e))

    # passes: (geo_id, f_wt). France always; remote-Europe optional (Tier 2).
    passes = [(config.GEO_IDS[config.DEFAULT_GEO], None)]
    if remote_europe or config.ENABLE_REMOTE_EUROPE_PASS:
        passes.append((config.REMOTE_EUROPE_GEO_ID, config.F_WT_REMOTE))

    cards_by_id: Dict[str, Dict[str, str]] = {}
    keywords_scanned = 0
    raw_card_count = 0
    first_request = True

    for geo_id, f_wt in passes:
        for kw in config.KEYWORDS:
            keywords_scanned += 1
            start = 0
            empty_streak = 0
            page_no = 0
            while start <= config.PAGINATION_CAP and empty_streak < config.MAX_EMPTY_STREAK:
                html = fetch.fetch_search_page(
                    keywords=kw,
                    geo_id=geo_id,
                    start=start,
                    f_wt=f_wt,
                    is_first_page=first_request,
                )
                first_request = False

                if html is None:
                    empty_streak += 1
                    start += config.PAGE_STEP
                    fetch.search_delay()
                    continue

                cards = parse.parse_search_cards(html)
                if not cards:
                    empty_streak += 1
                else:
                    empty_streak = 0
                    raw_card_count += len(cards)
                    for c in cards:
                        # keep first sighting; record which keyword matched
                        if c["job_id"] not in cards_by_id:
                            c["keyword"] = kw
                            c["geo_pass"] = "remote-europe" if f_wt else "france"
                            cards_by_id[c["job_id"]] = c

                page_no += 1
                start += config.PAGE_STEP
                fetch.search_delay()

            _log("  [{}] '{}' -> {} unique cards so far".format(
                "remote" if f_wt else "FR", kw, len(cards_by_id)))

    # strict age filter (LinkedIn's f_TPR can be loose; validate the card time text)
    fresh_ids = [jid for jid in cards_by_id
                 if _within_window(cards_by_id[jid].get("posted_relative", ""))]
    dropped_old = len(cards_by_id) - len(fresh_ids)
    if dropped_old:
        _log("Age filter: dropped {} jobs older than {}h.".format(
            dropped_old, config.MAX_AGE_HOURS))

    # dedup vs the Sheet (keepers) AND the persistent seen-cache (kept OR rejected
    # on a prior run) so we only ever spend tokens scoring genuinely new postings.
    seen_ids = load_seen_ids()
    already = existing_ids | seen_ids
    new_ids = [jid for jid in fresh_ids if jid not in already]
    _log("Cards: {} raw, {} unique, {} within {}h, {} already seen (sheet+cache), {} new.".format(
        raw_card_count, len(cards_by_id), len(fresh_ids), config.MAX_AGE_HOURS,
        len(fresh_ids) - len(new_ids), len(new_ids)))

    if max_jobs and len(new_ids) > max_jobs:
        _log("Capping JD fetches: {} new jobs, {} skipped (--max-jobs={}).".format(
            max_jobs, len(new_ids) - max_jobs, max_jobs))
        new_ids = new_ids[:max_jobs]

    # fetch + parse JDs for new jobs; apply deterministic mechanical pre-filters
    # (CDD/internship, French-only-JD, native-French, >8yr) BEFORE the LLM ever
    # sees them — these rules don't need an LLM and a cheap model applies them
    # unreliably. Rejected jobs are recorded as 'seen' so they never recur.
    candidates: List[Dict[str, object]] = []
    prefilter_rejects: List[List[str]] = []
    jd_parsed = 0
    today = datetime.date.today().isoformat()
    for i, jid in enumerate(new_ids, 1):
        card = cards_by_id[jid]
        detail_html = fetch.fetch_job_detail(jid)
        detail = {}
        if detail_html:
            detail = parse.parse_job_detail(detail_html)
            if detail.get("description"):
                jd_parsed += 1
        fetch.detail_delay()

        reason = filters.mechanical_reject(card.get("title", ""), detail.get("description", ""))
        if reason:
            prefilter_rejects.append([jid, today, "", "auto: " + reason,
                                      card.get("title", ""), card.get("company", "")])
            if i % 10 == 0:
                _log("  fetched JD {}/{}".format(i, len(new_ids)))
            continue

        candidates.append(
            {
                "job_id": jid,
                "title": card.get("title", ""),
                "company": card.get("company", ""),
                "location": card.get("location", ""),
                "posted": card.get("posted", ""),
                "apply_url": card.get("apply_url", ""),
                "keyword": card.get("keyword", ""),
                "geo_pass": card.get("geo_pass", "france"),
                "tier": _tier(card.get("location", "")),
                "remote": _is_remote(card.get("location", ""), detail.get("employment_type", "")),
                "seniority": detail.get("seniority", ""),
                "employment_type": detail.get("employment_type", ""),
                "job_function": detail.get("job_function", ""),
                "industries": detail.get("industries", ""),
                "description": detail.get("description", ""),
                # JD fetch sometimes returns empty; flag so scoring routes it to
                # manual review instead of auto-rejecting a job it couldn't read.
                "description_missing": not (detail.get("description", "") or "").strip(),
            }
        )
        if i % 10 == 0:
            _log("  fetched JD {}/{}".format(i, len(new_ids)))

    # record mechanical rejects to the seen cache so they're never re-processed
    if prefilter_rejects:
        try:
            sheet.append_seen(prefilter_rejects)
            _log("Pre-filter: dropped {} jobs mechanically (recorded as seen).".format(
                len(prefilter_rejects)))
        except Exception as e:  # noqa: BLE001 - never abort a scan on cache write
            _log("WARNING: could not record pre-filter rejects to seen cache ({}).".format(e))

    os.makedirs(os.path.dirname(config.CANDIDATES_PATH), exist_ok=True)
    with open(config.CANDIDATES_PATH, "w", encoding="utf-8") as f:
        json.dump(candidates, f, ensure_ascii=False, indent=2)

    _log("\nWrote {} candidates -> {} ({} mechanically pre-filtered out).".format(
        len(candidates), config.CANDIDATES_PATH, len(prefilter_rejects)))
    _log("Summary: keywords={} raw_cards={} unique={} new={} prefiltered={} to_score={}".format(
        keywords_scanned, raw_card_count, len(cards_by_id), len(new_ids),
        len(prefilter_rejects), len(candidates)))
    return {
        "keywords": keywords_scanned,
        "raw_cards": raw_card_count,
        "unique": len(cards_by_id),
        "new": len(new_ids),
        "jd_parsed": jd_parsed,
        "prefiltered": len(prefilter_rejects),
        "candidates": len(candidates),
    }


# --------------------------- append mode ---------------------------

def _keeper_row(k: Dict[str, object], date_found: str, source: str = config.SOURCE) -> List[str]:
    tier = k.get("priority") or k.get("tier") or _tier(str(k.get("location", "")))
    tier_label = "Tier 1" if str(tier).strip() in ("1", "Tier 1") else "Tier 2"
    return [
        date_found,
        str(k.get("job_id", "")),
        str(k.get("title", "")),
        str(k.get("company", "")),
        str(k.get("location", "")),
        str(k.get("posted", "")),
        str(k.get("remote", "")),
        str(k.get("fit_score", "")),
        str(k.get("why", "")),
        str(k.get("french_content_risk", "")),
        tier_label,
        str(k.get("apply_url", "")),
        str(k.get("source") or source),
    ]


def _record_seen_ledger(svc, keepers: List[Dict[str, object]], candidates_path: str,
                        date_seen: str) -> int:
    """Record EVERY job scored this run into the `seen` tab (keepers with their
    score, the rest as rejected) so future runs never re-score them. Deduped
    against IDs already in the seen tab. Returns rows newly recorded."""
    try:
        with open(candidates_path, "r", encoding="utf-8") as f:
            candidates = json.load(f)
    except (FileNotFoundError, ValueError):
        candidates = []
    if not candidates:
        return 0
    keep_by_id = {str(k.get("job_id", "")): k for k in keepers}
    already_seen = sheet.read_seen_ids(svc)
    rows = []
    for c in candidates:
        jid = str(c.get("job_id", ""))
        if not jid or jid in already_seen:
            continue
        k = keep_by_id.get(jid)
        verdict = "KEEP" if k else "rejected"
        score = str(k.get("fit_score", "")) if k else "<6"
        rows.append([jid, date_seen, score, verdict,
                     str(c.get("title", "")), str(c.get("company", ""))])
    recorded = sheet.append_seen(rows, svc)
    if recorded:
        _log("Seen-cache: recorded {} scored jobs ({} keep / {} rejected) to '{}' tab.".format(
            recorded, len(keep_by_id), recorded - len(keep_by_id), config.SEEN_TAB))
    return recorded


def append(keepers_path: str, candidates_path: str = config.CANDIDATES_PATH,
           source: str = config.SOURCE) -> Dict[str, int]:
    """Append Claude's scored keepers to the Sheet, ordered Tier 1 first then Fit desc.
    Also records the full scored ledger to the `seen` tab for cross-run dedup.

    `source` labels the row's origin scanner (LinkedIn/WTTJ) in the Source column;
    a per-keeper `source` field overrides it. This append is source-agnostic, so
    sibling scanners (e.g. wttj_jobs) reuse it with their own paths + source label."""
    with open(keepers_path, "r", encoding="utf-8") as f:
        keepers: List[Dict[str, object]] = json.load(f)

    # enforce threshold defensively (Claude should already have filtered)
    kept = [k for k in keepers if float(k.get("fit_score", 0) or 0) >= config.FIT_THRESHOLD]

    # dedup vs sheet again (idempotent appends)
    svc = sheet._service()
    existing = sheet.read_existing_job_ids(svc)
    kept = [k for k in kept if str(k.get("job_id", "")) not in existing]

    def _tier_of(k):
        t = k.get("priority") or k.get("tier") or _tier(str(k.get("location", "")))
        return 1 if str(t).strip() in ("1", "Tier 1") else 2

    # Tier 1 first, then Fit Score desc
    kept.sort(key=lambda k: (_tier_of(k), -float(k.get("fit_score", 0) or 0)))

    date_found = datetime.date.today().isoformat()
    rows = [_keeper_row(k, date_found, source) for k in kept]

    appended = sheet.append_rows(rows, svc)
    _log("Appended {} keeper rows to Sheet {} (tab {}).".format(
        appended, config.SPREADSHEET_ID, config.SHEET_TAB))

    # read-back verification
    after = sheet.read_existing_job_ids(svc)
    appended_ids = {str(k.get("job_id", "")) for k in kept}
    confirmed = len(appended_ids & after)
    _log("Read-back: {}/{} appended Job IDs now present in Sheet.".format(confirmed, len(appended_ids)))

    # record the full scored ledger (keepers + rejects) to the seen tab for dedup
    recorded = _record_seen_ledger(svc, kept, candidates_path, date_found)

    return {"appended": appended, "confirmed": confirmed,
            "total_in_sheet": len(after), "seen_recorded": recorded}


# --------------------------- CLI ---------------------------

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="LinkedIn Job Scanner (deterministic layer).")
    sub = ap.add_subparsers(dest="mode")

    p_scan = sub.add_parser("scan", help="scrape jobs -> candidates.json")
    p_scan.add_argument("--remote-europe", action="store_true",
                        help="also run the Tier 2 remote-Europe pass")
    p_scan.add_argument("--max-jobs", type=int, default=None,
                        help="cap JD fetches this run (for testing)")

    p_app = sub.add_parser("append", help="append Claude's scored keepers to the Sheet")
    p_app.add_argument("--keepers", default=config.KEEPERS_PATH,
                       help="path to keepers JSON produced by score.py")
    p_app.add_argument("--candidates", default=config.CANDIDATES_PATH,
                       help="path to the full candidates JSON (for the seen-cache ledger)")

    args = ap.parse_args(argv)

    if args.mode == "append":
        append(args.keepers, args.candidates)
        return 0

    # default to scan
    remote = getattr(args, "remote_europe", False)
    max_jobs = getattr(args, "max_jobs", None)
    try:
        scan(remote_europe=remote, max_jobs=max_jobs)
    except fetch.BlockedError as e:
        _log("\n*** BLOCKED / ABORTED ***\n{}".format(e))
        _log("Not hammering. Re-check selectors/endpoint or wait before retrying.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
