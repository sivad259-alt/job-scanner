# job-scanner

A two-source job scanner that finds fresh, well-matched roles and scores each one
against a candidate profile with an LLM — no browser automation, no login, no paid
scraping API.

It pulls postings from **two public surfaces**, runs them through a deterministic
mechanical filter, then has an LLM judge each surviving job description against a
profile + rubric you control. Output goes to local JSON (and, optionally, a Google
Sheet).

The config that ships with the repo targets a real example search: **last-48h,
France, growth / performance / lifecycle marketing roles, permanent contracts only.**
Every knob (keywords, geo, time window, fit threshold, the profile itself) is
configurable, so the same engine retargets to a different search by editing config
and the profile file.

## Why it exists

Job boards are noisy. A keyword search for "growth marketing" in one city returns
hundreds of postings a week, most of them wrong: internships, fixed-term contracts,
pure-sales roles wearing a marketing label, postings that require native-French copy.
This scanner does the boring filtering deterministically and spends LLM tokens only
on the genuinely plausible roles, then scores those on a 1-10 fit scale with a
one-line justification.

## How it works

```
                 ┌─────────────────────────┐     ┌──────────────────────────┐
   LinkedIn ────▶│ scan (fetch + parse JD)  │     │  WTTJ (Welcome to the     │
 jobs-guest API  │  + mechanical filter     │     │  Jungle): Algolia search  │
                 └────────────┬─────────────┘     │  + public job-detail API  │
                              │                    └────────────┬─────────────┘
                              ▼                                 ▼
                       candidates.json   (same schema from both sources)
                              │
                              ▼
                    score  (LLM-as-judge vs profile.md)  ──▶  keepers.json
                              │
                              ▼
                  append  (optional Google Sheet, dedup + cross-run "seen" cache)
```

1. **scan** — for each keyword, page the source's public API, dedup by job id, drop
   anything outside the time window, then fetch + parse each new job's full
   description. A deterministic pre-filter (`filters.py`) rejects mechanical
   non-fits (non-permanent contracts, >8-years-experience demands, pure-sales /
   social-media-only / offline-marketing titles, French-only postings with no
   English ask) *before* any token is spent. Writes `candidates.json`.
2. **score** — an LLM scores each surviving JD 1-10 against the profile + rubric in
   `profile.example.md`, returning a fit score, a one-line why, and a
   French-content-risk flag. Writes `keepers.json` (fit ≥ threshold).
3. **append** *(optional)* — writes keepers to a Google Sheet, ordered by tier then
   fit, and records every scored job in a cross-run "seen" cache so future runs only
   ever spend tokens on genuinely new postings.

### Design choices worth calling out

- **No browser, no login, no paid API.** LinkedIn's public `jobs-guest` endpoints
  and WTTJ's public Algolia index + job-detail API are enough. The scanner detects
  blocks/captcha pages and hard-stops instead of hammering.
- **Deterministic filter, fuzzy scorer — split on purpose.** Cheap, unambiguous
  disqualifiers run in code (fast, free, testable — see `tests/`). Only the genuinely
  fuzzy "how good a match is this" call goes to the LLM. An earlier version let the
  LLM do the language filtering too; it silently dropped ~80 fitting roles per run, so
  that logic was moved into a high-precision, test-locked code filter with an English
  escape hatch.
- **JD-fetch failures are not auto-rejected.** If a description can't be fetched, the
  job is routed to manual review at the threshold rather than silently dropped.
- **Cross-run dedup lives in the Sheet, not a local file** — so the "already scored"
  history is shared across machines.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env        # add your ANTHROPIC_API_KEY
```

Google Sheet output is **optional**. With no Sheet configured, `scan` and `score`
run fine on local JSON.

## Usage

```bash
# 1. Scan LinkedIn -> .tmp/linkedin_jobs/candidates.json
python3 -m jobscanner.linkedin_jobs.scan_linkedin_jobs scan

# 2. Score the candidates against the profile -> keepers.json
python3 -m jobscanner.score \
    --candidates .tmp/linkedin_jobs/candidates.json \
    --keepers    .tmp/linkedin_jobs/keepers.json \
    --profile    profile.example.md

# 3. (optional) Append keepers to your Google Sheet
python3 -m jobscanner.linkedin_jobs.scan_linkedin_jobs append \
    --keepers .tmp/linkedin_jobs/keepers.json
```

The Welcome to the Jungle source mirrors the same commands under
`jobscanner.wttj_jobs.scan_wttj_jobs` and emits the identical `candidates.json`
schema, so the `score` step is the same.

### Retargeting it to your own search

- **Keywords / geo / time window / threshold:** edit
  `jobscanner/linkedin_jobs/config.py` (the WTTJ config imports the shared knobs).
- **Who you're scoring for:** edit `profile.example.md` (or point `--profile` at
  your own file). This one file adapts the whole pipeline to a different person.

## Tests

The mechanical filter is the riskiest piece (a bad regex silently drops real jobs),
so it has behavioral tests written test-first from real false-positives an audit
surfaced:

```bash
pytest -q
```

## Configuration reference

| Env var | Purpose | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Required for the scoring step | — |
| `JOB_SCANNER_MODEL` | Scoring model | `claude-sonnet-4-6` |
| `JOB_SCANNER_PROFILE` | Profile + rubric file | `profile.example.md` |
| `JOB_SCANNER_SHEET_ID` | Google Sheet id (optional output) | unset → no Sheet |
| `GOOGLE_APPLICATION_CREDENTIALS` | Service-account JSON path (optional) | unset → no Sheet |

See `docs/DESIGN.md` for the full rationale and the source-specific notes (why WTTJ
needs a different fetch path, how the seen-cache works, etc.).

## License

MIT — see `LICENSE`.
