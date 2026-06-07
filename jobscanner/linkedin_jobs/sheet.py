"""Google Sheet I/O for the job scanner (OPTIONAL output backend).

Uses a Google service account (GOOGLE_APPLICATION_CREDENTIALS) with write access
to the target sheet (JOB_SCANNER_SHEET_ID). Operations:
  - read_existing_job_ids() -> set of Job IDs already logged (dedup key)
  - append_rows(rows)       -> append keeper rows; returns count appended
  - ensure_header()         -> write the header row if the tab is empty
  - read_seen_ids() / append_seen() -> the cross-run "seen" cache tab

Append-only. Never clears existing data.

This whole module is optional. If GOOGLE_APPLICATION_CREDENTIALS or
JOB_SCANNER_SHEET_ID is unset, every entry point raises SheetUnavailable, which
the scan orchestrators catch and degrade past — `scan` still writes the local
candidates JSON; only Sheet dedup and the `append` step need it.
"""
import os
from typing import List, Set

from dotenv import load_dotenv
from google.oauth2 import service_account
from googleapiclient.discovery import build

from . import config

load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
JOB_ID_COL_INDEX = 1  # "Job ID" is column B (0-based index 1) per SHEET_HEADERS


class SheetUnavailable(RuntimeError):
    """Raised when the optional Google Sheet backend is not configured/reachable.

    A subclass of RuntimeError (so `except Exception` in the scan loop catches it)
    rather than calling sys.exit, which would kill a credential-less local scan."""


def _service():
    if not config.SPREADSHEET_ID:
        raise SheetUnavailable(
            "JOB_SCANNER_SHEET_ID not set — running without the Google Sheet backend."
        )
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not creds_path or not os.path.exists(creds_path):
        raise SheetUnavailable(
            "GOOGLE_APPLICATION_CREDENTIALS not set or file missing — "
            "running without the Google Sheet backend."
        )
    creds = service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)
    return build("sheets", "v4", credentials=creds)


def _read_all_values(svc) -> List[List[str]]:
    rng = "{tab}!A1:M100000".format(tab=config.SHEET_TAB)
    resp = (
        svc.spreadsheets()
        .values()
        .get(spreadsheetId=config.SPREADSHEET_ID, range=rng)
        .execute()
    )
    return resp.get("values", [])


def ensure_header(svc=None) -> None:
    """Write the header row if missing, or extend it if a new column was added.

    Only ever touches row 1 (the header) — never the data rows below it. This lets
    us add a trailing column (e.g. "Source") to an existing populated sheet safely:
    a shorter existing header is rewritten to the full SHEET_HEADERS in place."""
    svc = svc or _service()
    values = _read_all_values(svc)
    header = values[0] if values else []
    if header and len(header) >= len(config.SHEET_HEADERS):
        return  # header already complete (don't overwrite)
    svc.spreadsheets().values().update(
        spreadsheetId=config.SPREADSHEET_ID,
        range="{tab}!A1".format(tab=config.SHEET_TAB),
        valueInputOption="RAW",
        body={"values": [config.SHEET_HEADERS]},
    ).execute()


def read_existing_job_ids(svc=None) -> Set[str]:
    """Return the set of Job IDs already present in the sheet (for dedup)."""
    svc = svc or _service()
    values = _read_all_values(svc)
    ids: Set[str] = set()
    for i, row in enumerate(values):
        if i == 0:
            continue  # skip header
        if len(row) > JOB_ID_COL_INDEX:
            jid = str(row[JOB_ID_COL_INDEX]).strip()
            if jid:
                ids.add(jid)
    return ids


def append_rows(rows: List[List[str]], svc=None) -> int:
    """Append rows to the sheet. Returns the number of rows appended."""
    if not rows:
        return 0
    svc = svc or _service()
    ensure_header(svc)
    svc.spreadsheets().values().append(
        spreadsheetId=config.SPREADSHEET_ID,
        range="{tab}!A1".format(tab=config.SHEET_TAB),
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": rows},
    ).execute()
    return len(rows)


# --- Seen-cache tab (shared dedup history across machines) ---

def _ensure_tab(svc, tab: str, headers: List[str]) -> None:
    """Create `tab` with a header row if it doesn't exist yet."""
    meta = svc.spreadsheets().get(spreadsheetId=config.SPREADSHEET_ID).execute()
    titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
    if tab not in titles:
        svc.spreadsheets().batchUpdate(
            spreadsheetId=config.SPREADSHEET_ID,
            body={"requests": [{"addSheet": {"properties": {"title": tab}}}]},
        ).execute()
        svc.spreadsheets().values().update(
            spreadsheetId=config.SPREADSHEET_ID,
            range="{tab}!A1".format(tab=tab),
            valueInputOption="RAW",
            body={"values": [headers]},
        ).execute()


def read_seen_ids(svc=None) -> Set[str]:
    """Job IDs already fetched+scored on a prior run (from the `seen` tab, col A)."""
    svc = svc or _service()
    _ensure_tab(svc, config.SEEN_TAB, config.SEEN_HEADERS)
    resp = (
        svc.spreadsheets()
        .values()
        .get(spreadsheetId=config.SPREADSHEET_ID,
             range="{tab}!A1:A1000000".format(tab=config.SEEN_TAB))
        .execute()
    )
    values = resp.get("values", [])
    ids: Set[str] = set()
    for i, row in enumerate(values):
        if i == 0 or not row:
            continue  # skip header / blanks
        jid = str(row[0]).strip()
        if jid:
            ids.add(jid)
    return ids


def append_seen(rows: List[List[str]], svc=None) -> int:
    """Append rows to the `seen` tab. Each row matches SEEN_HEADERS. Returns count."""
    if not rows:
        return 0
    svc = svc or _service()
    _ensure_tab(svc, config.SEEN_TAB, config.SEEN_HEADERS)
    svc.spreadsheets().values().append(
        spreadsheetId=config.SPREADSHEET_ID,
        range="{tab}!A1".format(tab=config.SEEN_TAB),
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": rows},
    ).execute()
    return len(rows)
