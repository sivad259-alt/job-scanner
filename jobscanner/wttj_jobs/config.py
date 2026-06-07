"""Configuration for the WTTJ (Welcome to the Jungle) job scanner.

Static, deterministic config only. Shared scoring/window/Sheet knobs are imported
from jobscanner.linkedin_jobs.config so there is ONE source of truth for the
threshold, the 48h window, the keyword set, and the output Sheet/seen-cache.
WTTJ-specific bits (the public Algolia search endpoint + the public job-detail
API) live here.

No secrets: the Algolia application id + search-only API key below are the PUBLIC,
referer-restricted search credentials that WTTJ serves to every anonymous browser
(the same category as LinkedIn's public jobs-guest endpoint hardcoded in the
linkedin_jobs config). They are not account secrets. If WTTJ ever rotates the key
(rare), re-harvest it from a real page load: open the jobs page, watch the request
to `*-dsn.algolia.net`, copy the `x-algolia-api-key` header.
"""
from typing import Dict, List

from jobscanner.linkedin_jobs import config as li

# --- Shared knobs (single source of truth, imported from the LinkedIn config) ---
KEYWORDS: List[str] = li.KEYWORDS          # same high-signal marketing terms (11 as of 2026-06-03)
MAX_AGE_HOURS: int = li.MAX_AGE_HOURS      # 48h window (client-side filter on published_at)
FIT_THRESHOLD: int = li.FIT_THRESHOLD      # keep fit >= 6
SPREADSHEET_ID: str = li.SPREADSHEET_ID    # same Sheet as LinkedIn
SHEET_TAB: str = li.SHEET_TAB
SEEN_TAB: str = li.SEEN_TAB                 # shared cross-source seen-cache

# --- Source label + id namespace (so WTTJ never collides with LinkedIn) ---
SOURCE = "WTTJ"
ID_PREFIX = "wttj:"   # candidate/seen Job IDs are "wttj:<objectID>"; LinkedIn stays bare

# --- Public Algolia search endpoint (recency-sorted replica, France) ---
ALGOLIA_APP_ID = "CSEKHVMS53"
ALGOLIA_API_KEY = "4bd8f6215d0cc52b26430765769e65a0"  # public search-only key (referer-gated)
# Recency replica: results sorted by published_at desc, so a keyword scan can stop
# early once it pages past the MAX_AGE_HOURS window.
ALGOLIA_INDEX = "wk_cms_jobs_production_published_at_desc"
ALGOLIA_QUERY_URL = "https://{app}-dsn.algolia.net/1/indexes/{index}/query".format(
    app=ALGOLIA_APP_ID.lower(), index=ALGOLIA_INDEX
)
# France only (Tier 1). WTTJ facets country on offices.country_code.
FRANCE_FACET = "offices.country_code:FR"
HITS_PER_PAGE = 100                 # Algolia max page size; fewer round-trips
ALGOLIA_PAGINATION_CAP = 30         # hard stop: never page past this (safety; ~3000 hits)
ATTRIBUTES_TO_RETRIEVE = ["*"]

# --- Public job-detail API (full JD text; non-WAF, no key) ---
DETAIL_URL = "https://api.welcometothejungle.com/api/v1/organizations/{org}/jobs/{slug}"
# Canonical public job page (apply target) for a hit when the detail API omits one.
JOB_PAGE_URL = "https://www.welcometothejungle.com/en/companies/{org}/jobs/{slug}"

# --- Structured mechanical rejects (clean enum/number checks from the Algolia hit) ---
# Non-permanent contract types: the example profile wants permanent (CDI ~= FULL_TIME) only. These
# enum values are the WTTJ taxonomy (verified against the live France facet counts).
NON_PERMANENT_CONTRACT_TYPES = {
    "INTERNSHIP", "APPRENTICESHIP", "TEMPORARY", "VIE", "VOLUNTEER",
}
MAX_YEARS = 8       # experience_level_minimum > 8 => reject (matches rubric)

# --- HTTP ---
HEADERS_ALGOLIA: Dict[str, str] = {
    "X-Algolia-Application-Id": ALGOLIA_APP_ID,
    "X-Algolia-API-Key": ALGOLIA_API_KEY,
    "Content-Type": "application/json",
    # The search key is referer-restricted; this referer is required or Algolia 403s.
    "Referer": "https://www.welcometothejungle.com/",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}
HEADERS_DETAIL: Dict[str, str] = {
    "Accept": "application/json",
    "User-Agent": HEADERS_ALGOLIA["User-Agent"],
}

# --- Rate limiting (seconds). Algolia + WTTJ's API are fine at a gentle pace. ---
SEARCH_DELAY_MIN = 0.5
SEARCH_DELAY_MAX = 1.0
DETAIL_DELAY = 0.5
RETRIES = 3
BACKOFF_BASE = 1.0
TIMEOUT = 20

# --- Local artifacts (separate from LinkedIn's so the two never clobber) ---
CANDIDATES_PATH = ".tmp/wttj_jobs/candidates.json"
KEEPERS_PATH = ".tmp/wttj_jobs/keepers.json"
