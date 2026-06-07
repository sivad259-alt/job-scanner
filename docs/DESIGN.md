# Design notes

The rationale behind the scanner — why it's built the way it is, and the
source-specific gotchas that aren't obvious from the code.

## Goal

Surface only fresh, genuinely-matched job postings for one candidate, cheaply and
repeatably, without a browser, a login, or a paid scraping API. "Matched" is split
into two very different problems, handled by two different layers.

## Two-layer filtering: deterministic vs fuzzy

**Mechanical layer (`linkedin_jobs/filters.py`) — runs in code, before any LLM call.**
Cheap, unambiguous disqualifiers that a cheap model applies unreliably and an
expensive one shouldn't be paid for:

- **Non-permanent contracts** (CDD / stage / alternance / internship / VIE / interim).
  Title-first and CDI-aware: an explicit permanent signal anywhere suppresses a stray
  body mention of "alternance" (which is usually "we also hire alternants for *other*
  roles", a negation, or boilerplate).
- **>8 years experience required.** Anchored to an experience word and guarded against
  company-age boasts ("fort de 65 ans d'expertise", "notre agence fête ses 10 ans"),
  which are not experience requirements.
- **Title-obvious non-fits:** pure-sales (SDR/BDR/AE), social-media-only (community
  manager), offline/field/event marketing. A marketing signal in the *title* vetoes
  the drop so hybrid roles survive to the LLM.
- **French-only postings.** A JD written in French that asks for English *nowhere*
  means a French-only working environment. The safety valve: any
  `english`/`anglais`/`anglophone` token keeps the job; language is confirmed by
  French-vs-English function-word density before any reject.

This layer is conservative by design (high-precision patterns) and is the part with
behavioral tests, because a bad regex here silently drops real jobs.

**Fuzzy layer (`score.py`) — the LLM.** Everything that needs judgment: how well the
stack matches, whether a "GTM" role is really marketing-led or a sales role in
disguise, how central social media is, the soft language calls (fluent-French-ask vs
native-required, French copy as a core deliverable). The LLM scores 1-10 against the
profile + rubric and returns a one-line justification.

### Why the split matters (a real bug)

An earlier version let the LLM do the language filtering too. It silently dropped
~80 fitting roles per run by guessing "native-French-required" from any French text.
The fix was to move language handling into the high-precision code filter *with an
English escape hatch*, and lock the behavior with tests encoding the real
false-positives. Lesson: anything cheap and unambiguous belongs in deterministic,
testable code; only spend LLM judgment on genuinely fuzzy calls.

## Two sources, one schema

Both scanners emit the **same `candidates.json` schema**, so the scoring and append
steps are source-agnostic.

- **LinkedIn** uses the public `jobs-guest` HTML endpoints (search + job detail).
  Parsing uses layout-stable selectors with a JSON-LD `JobPosting` fallback because
  LinkedIn A/B-tests its markup.
- **Welcome to the Jungle** uses the public Algolia search index (a recency-sorted
  replica, so a keyword scan can stop early once it pages past the time window) plus
  the public `api.welcometothejungle.com` job-detail endpoint. **Why a different
  fetch path:** WTTJ's `www` frontend sits behind an AWS WAF JS-challenge, so the
  HTML pages can't be fetched headless — but the Algolia index and the JSON
  job-detail API are open. The Algolia search key in the config is the **public,
  referer-restricted** search-only key WTTJ serves to every anonymous browser (the
  same category as LinkedIn's public jobs-guest endpoint), not an account secret. If
  it ever rotates, re-harvest it from a live page load.

WTTJ also posts the same role once per office as separate object IDs, so the scanner
collapses duplicate `(company, normalized-title)` postings before scoring.

## Anti-block behavior

- Required desktop headers, randomized inter-request delays, exponential backoff.
- 429 / 999 (LinkedIn's rate-limit code) → back off and retry.
- Captcha / checkpoint / verify markers, or a persistently tiny first-page response,
  raise `BlockedError` and hard-stop the run instead of hammering.
- WTTJ: a 403 from Algolia means the public key rotated → hard-stop with a clear
  message, don't retry a dead credential.

## Cross-run dedup (the "seen" cache)

Each run dedups new postings against **both** the keepers already in the Sheet **and**
a persistent `seen` tab holding every job id ever fetched + scored (kept *or*
rejected). The cache lives in the Sheet, not a local file, so the history is shared
across machines. Net effect: JD-fetch + LLM scoring only ever run on genuinely new
postings, so repeat runs are cheap. To force a re-score (e.g. after a rubric change),
clear the `seen` tab.

When no Google Sheet is configured the scanner degrades gracefully: `scan` still
writes `candidates.json` and `score` still writes `keepers.json` — only the
cross-run dedup and the `append` step need the Sheet.

## JD-fetch failures are kept, not dropped

If a description can't be fetched (transient error, markup drift), the job is flagged
`description_missing` and routed to manual review at the fit threshold rather than
auto-rejected — so a real match is never silently lost to a fetch hiccup.
