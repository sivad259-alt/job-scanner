"""Welcome to the Jungle (WTTJ) job scanner.

A second source for the job scanner, mirroring execution/linkedin_jobs. It reuses
the shared, source-agnostic pieces (filters.py, sheet.py, the Sonnet scoring
rubric, the `seen` cross-run cache, and the append step) and only adds a WTTJ-
specific fetch + parse. Output schema matches LinkedIn's candidates.json so the
downstream scoring + append are identical.

Data path (all public, no login, no paid API, no browser at runtime):
  - Search: WTTJ's public Algolia index (recency replica), France facet.
  - Full JD: WTTJ's public api.welcometothejungle.com job-detail endpoint.
See docs/DESIGN.md (covers both sources).
"""
