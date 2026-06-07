"""HTTP fetching for the LinkedIn jobs-guest API.

Deterministic GET with required headers, retry/backoff, rate limiting, and
block detection. Raises BlockedError on suspected anti-bot response so the
orchestrator can hard-stop instead of hammering.
"""
import random
import time
from typing import Optional

import requests

from . import config


class BlockedError(Exception):
    """Raised when LinkedIn appears to be blocking / challenging the request."""


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _looks_blocked(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in config.BLOCK_MARKERS)


def _get(url: str, params: Optional[dict] = None, timeout: int = 20) -> requests.Response:
    return requests.get(url, params=params, headers=config.HEADERS, timeout=timeout)


def fetch_search_page(
    keywords: str,
    geo_id: str,
    start: int,
    f_wt: Optional[str] = None,
    is_first_page: bool = False,
) -> Optional[str]:
    """Fetch one search-results page.

    Returns the HTML string, or None if the page is empty after all retries
    (the caller treats None as an empty offset for the empty-streak logic).
    Raises BlockedError on suspected block (only meaningfully checked on page 1).
    """
    params = {
        "keywords": keywords,
        "geoId": geo_id,
        "f_TPR": config.F_TPR,
        "start": start,
    }
    if f_wt:
        params["f_WT"] = f_wt

    last_text = ""
    for attempt in range(config.RETRIES_PER_OFFSET):
        try:
            resp = _get(config.SEARCH_URL, params=params)
        except requests.RequestException:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue

        last_text = resp.text or ""
        size = len(last_text.encode("utf-8"))

        # 429 / 999 (LinkedIn's rate-limit code) => back off and retry.
        if resp.status_code in (429, 999):
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue

        # Unambiguous block markers (captcha / checkpoint / verify) are checked on
        # EVERY page so a mid-run block is caught, not just on the first request.
        if _looks_blocked(last_text):
            raise BlockedError(
                "Block markers found in response (captcha/checkpoint/verify)."
            )

        if resp.status_code == 200 and size >= config.EMPTY_PAGE_BYTES:
            return last_text

        # Near-empty page: retry with backoff. The <1KB size heuristic for a block
        # is only judged after retries exhaust, and only for the run's first page
        # (where a real result set is expected) -- see the post-loop check below.
        _sleep(config.BACKOFF_BASE * (attempt + 1))

    # Exhausted retries. On the first page, a persistently tiny/empty response
    # is a hard signal something is wrong (block or selector/endpoint drift).
    if is_first_page and len(last_text.encode("utf-8")) < config.BLOCK_MIN_BYTES:
        raise BlockedError(
            "Page-1 search returned a persistently tiny response (<%d bytes) "
            "after retries; suspected block or endpoint change." % config.BLOCK_MIN_BYTES
        )
    return None


def fetch_job_detail(job_id: str) -> Optional[str]:
    """Fetch one job detail page. Returns HTML or None on failure."""
    url = config.DETAIL_URL.format(job_id=job_id)
    for attempt in range(config.RETRIES_PER_OFFSET):
        try:
            resp = _get(url)
        except requests.RequestException:
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue

        if resp.status_code in (429, 999):
            _sleep(config.BACKOFF_BASE * (attempt + 1))
            continue

        text = resp.text or ""
        if resp.status_code == 200 and len(text.encode("utf-8")) >= config.EMPTY_PAGE_BYTES:
            return text

        _sleep(config.BACKOFF_BASE * (attempt + 1))
    return None


def search_delay() -> None:
    _sleep(random.uniform(config.SEARCH_DELAY_MIN, config.SEARCH_DELAY_MAX))


def detail_delay() -> None:
    _sleep(config.DETAIL_DELAY)
