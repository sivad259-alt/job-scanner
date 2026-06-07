"""Configuration for the LinkedIn job scanner.

Static, deterministic config only: keywords, geo map, filters, headers, delays,
threshold, Sheet target. No secrets here (Google creds come from env via sheet.py;
the Sheet ID comes from the JOB_SCANNER_SHEET_ID env var).

This is the example config that ships with the repo: a last-48h France search for
growth / performance / lifecycle marketing roles. Edit the knobs below (keywords,
geo, window, threshold) to retarget it to your own search. See README.md and
docs/DESIGN.md.
"""
import os
from typing import Dict, List

# --- Search endpoints (public jobs-guest API, no login) ---
SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"

# --- Geo ---
# Single small map so this generalizes later. France is the only Tier 1 geo.
GEO_IDS: Dict[str, str] = {
    "france": "105015875",
}
DEFAULT_GEO = "france"

# --- Keywords, one search each, deduped by jobId. ---
# Trimmed to 6 high-signal terms (2026-05-30): dropped French duplicates
# ("marketing digital", "génération de leads") and broad sales-magnet terms
# ("acquisition", "growth hacker", "demand generation") that flooded results
# with low-fit roles. English terms also surface more English-environment jobs,
# which suit a non-native-French candidate better and lower French-content risk.
KEYWORDS: List[str] = [
    "lead generation",
    "growth marketing",
    "performance marketing",
    "digital marketing",
    "go-to-market",
    "SEO",
    "Google Ads",
    # Added 2026-06-03 after a coverage audit found these categories blind-spotted
    # by the set above (each surfaced genuine net-new fits in a live France/48h probe).
    "product marketing",
    "CRM manager",
    "paid social",
    "marketing automation",
]

# --- Filters ---
# Time window, in hours. f_TPR is derived from it (r<seconds>). A strict
# deterministic age filter on each card re-enforces this (LinkedIn's f_TPR is loose).
MAX_AGE_HOURS = 48
F_TPR = "r{}".format(MAX_AGE_HOURS * 3600)  # e.g. 48h -> r172800
# NO f_E / f_JT hard filters: they wrongly exclude multi-hat startup roles.
# Seniority / employment-type fit is judged by Claude, not filtered here.

# --- Remote-Europe second pass (Tier 2). OFF by default for MVP. ---
ENABLE_REMOTE_EUROPE_PASS = False
REMOTE_EUROPE_GEO_ID = "100506914"  # Europe
F_WT_REMOTE = "2"  # remote work type

# --- Fit threshold (scoring done by Claude downstream) ---
FIT_THRESHOLD = 6

# --- HTTP headers (desktop Chrome). No cookies / CSRF / OAuth needed. ---
HEADERS: Dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9,fr-FR;q=0.8",
    "Referer": "https://www.linkedin.com/jobs/search",
}

# --- Rate limiting (seconds). Safe on a home IP, no proxy. ---
SEARCH_DELAY_MIN = 1.0
SEARCH_DELAY_MAX = 2.0
DETAIL_DELAY = 1.0

# --- Pagination / empty-page handling ---
PAGE_STEP = 25            # offset increment per page (observed 25-30; 25 is safe)
PAGINATION_CAP = 975      # hard stop offset (~1000 result cap)
MAX_EMPTY_STREAK = 2      # stop a keyword after this many consecutive empty pages
RETRIES_PER_OFFSET = 3    # retry a near-empty/failed offset this many times
EMPTY_PAGE_BYTES = 100    # responses smaller than this are treated as "empty page"
BACKOFF_BASE = 1.0        # exponential backoff base for retries (seconds)

# --- Block detection ---
BLOCK_MIN_BYTES = 1024    # page-1 search smaller than this => suspected block
BLOCK_MARKERS = ("captcha", "unusual activity", "/checkpoint/", "please verify")

# --- Google Sheet output ---
# The Sheet ID is read from the environment so no personal target leaks into the
# repo. Sheet output is OPTIONAL: with no ID set, `scan` still runs and writes the
# local candidates JSON (it just can't dedup against the Sheet or append keepers).
SPREADSHEET_ID = os.environ.get("JOB_SCANNER_SHEET_ID", "")
SHEET_TAB = "Sheet1"
SHEET_HEADERS: List[str] = [
    "Date Found", "Job ID", "Title", "Company", "Location", "Posted",
    "Remote?", "Fit Score", "Why", "French-content risk", "Priority", "Apply URL",
    "Source",
]
# Which scanner produced a row (last Sheet column). Other sources (e.g. WTTJ)
# reuse this same Sheet + seen-cache; rows are attributed via this column and
# Job IDs are namespaced per source ("li:" / "wttj:") so they never collide.
SOURCE = "LinkedIn"

# --- Local artifacts ---
CANDIDATES_PATH = ".tmp/linkedin_jobs/candidates.json"
KEEPERS_PATH = ".tmp/linkedin_jobs/keepers.json"

# Persistent "already seen/scored" cache: a separate tab IN THE SAME SHEET, so the
# dedup history is shared across machines (no local file). Holds every job ID we've
# fetched + scored before (kept OR rejected). Each run skips any ID here, so tokens
# are only ever spent on genuinely new postings.
SEEN_TAB = "seen"
SEEN_HEADERS: List[str] = ["Job ID", "Date Seen", "Fit Score", "Verdict", "Title", "Company"]
