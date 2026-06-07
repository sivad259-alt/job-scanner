"""HTTP fetching for the WTTJ scanner.

Two public surfaces, both deterministic GETs/POSTs with retry/backoff + rate limit:
  - search_page(keyword, page)        -> one Algolia results page (dict) or None
  - job_detail(org_slug, job_slug)    -> full JD JSON (dict) or None

Raises BlockedError if Algolia rejects the referer/key (so the caller can hard-stop
instead of hammering a credential that has rotated).
"""
import json
import random
import time
from typing import Optional

import requests

from . import config


class BlockedError(Exception):
    """Raised when Algolia rejects the public key/referer (likely rotated)."""


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def search_page(keyword: str, page: int) -> Optional[dict]:
    """Fetch one Algolia results page for `keyword` in France, sorted recency-desc.

    Returns the parsed JSON dict (with 'hits', 'nbPages', 'nbHits'), or None on a
    transient failure after retries. Raises BlockedError on a 403 (key/referer).
    """
    body = json.dumps(
        {
            "query": keyword,
            "hitsPerPage": config.HITS_PER_PAGE,
            "page": page,
            "facetFilters": [[config.FRANCE_FACET]],
            "attributesToRetrieve": config.ATTRIBUTES_TO_RETRIEVE,
        }
    )
    for attempt in range(config.RETRIES):
        try:
            resp = requests.post(
                config.ALGOLIA_QUERY_URL,
                headers=config.HEADERS_ALGOLIA,
                data=body,
                timeout=config.TIMEOUT,
            )
        except requests.RequestException:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue

        if resp.status_code == 403:
            raise BlockedError(
                "Algolia 403 (referer/key rejected) for index {}. The public search "
                "key may have rotated; re-harvest it from a live page load.".format(
                    config.ALGOLIA_INDEX
                )
            )
        if resp.status_code == 429:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue
        if resp.status_code == 200:
            try:
                return resp.json()
            except ValueError:
                return None
        _sleep(config.BACKOFF_BASE * (attempt + 1))
    return None


def job_detail(org_slug: str, job_slug: str) -> Optional[dict]:
    """Fetch one job's full detail JSON from WTTJ's public API. None on failure."""
    if not org_slug or not job_slug:
        return None
    url = config.DETAIL_URL.format(org=org_slug, slug=job_slug)
    for attempt in range(config.RETRIES):
        try:
            resp = requests.get(url, headers=config.HEADERS_DETAIL, timeout=config.TIMEOUT)
        except requests.RequestException:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue
        if resp.status_code == 429:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue
        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                return None
            return data.get("job", data) if isinstance(data, dict) else None
        if resp.status_code == 404:
            return None
        _sleep(config.BACKOFF_BASE * (attempt + 1))
    return None


def search_delay() -> None:
    _sleep(random.uniform(config.SEARCH_DELAY_MIN, config.SEARCH_DELAY_MAX))


def detail_delay() -> None:
    _sleep(config.DETAIL_DELAY)
