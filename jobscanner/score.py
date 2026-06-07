"""LLM-as-judge scoring step (the one non-deterministic stage of the pipeline).

Reads a `candidates.json` written by a scanner (`linkedin_jobs` / `wttj_jobs`),
scores every job description against a candidate profile + rubric loaded from a
Markdown file, and writes a `keepers.json` of the jobs at or above the fit
threshold — in exactly the shape the scanners' `append` step expects.

The mechanical disqualifiers (non-permanent contract, >8 years, title-obvious
non-fits, French-only JD) are already filtered upstream in `filters.py`. This
step makes the fuzzy call: how well does each surviving JD match the profile.

Usage:
  python3 -m jobscanner.score \
      --candidates .tmp/linkedin_jobs/candidates.json \
      --keepers    .tmp/linkedin_jobs/keepers.json \
      --profile    profile.example.md

Model: the Anthropic model id is read from JOB_SCANNER_MODEL (default
`claude-sonnet-4-6` — scoring runs over every surviving JD, so the cheaper,
fast model is the sensible default; set `claude-opus-4-8` for maximum judgment).
Requires ANTHROPIC_API_KEY in the environment (or a .env file).
"""
import argparse
import json
import os
import sys
from typing import Dict, List, Optional

from dotenv import load_dotenv

from .linkedin_jobs import config as li_config

load_dotenv()

DEFAULT_MODEL = os.environ.get("JOB_SCANNER_MODEL", "claude-sonnet-4-6")
DEFAULT_PROFILE = os.environ.get("JOB_SCANNER_PROFILE", "profile.example.md")
CHUNK_SIZE = 8          # JDs scored per API call (keeps each request small + cacheable)
MAX_JD_CHARS = 6000     # truncate very long JDs to bound token cost

# The fit threshold lives in the LinkedIn config so the scanners and scorer agree.
FIT_THRESHOLD = li_config.FIT_THRESHOLD

SYSTEM_TEMPLATE = """You are a precise hiring-fit judge. You score how well a job \
description matches ONE candidate, described by the profile and rubric below.

Score each job from 1 to 10 on overall fit. Apply the rubric's hard caps (a triggered \
"BIG NO" rule caps the score around 3-4 no matter how good the rest of the role is). \
Mechanical disqualifiers (non-permanent contract, >8 years required, pure-sales / \
social-media-only / offline-marketing titles, French-only postings) have already been \
filtered out upstream, so you will not see most of those — but still apply the rubric's \
softer language and seniority judgments.

For each job return:
  - job_id: echo the id you were given, unchanged
  - fit_score: integer 1-10
  - why: one concise sentence justifying the score (no preamble)
  - french_content_risk: "low" | "medium" | "high" — risk that the role's core output \
is French-language copy/SEO the candidate cannot produce. "low" if the role works in \
English or output is not French copy; "high" if producing polished French content is central.

Return ONLY the structured array, one entry per job, same order as given.

=== CANDIDATE PROFILE & RUBRIC ===
{profile}
"""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "fit_score": {"type": "integer"},
                    "why": {"type": "string"},
                    "french_content_risk": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                    },
                },
                "required": ["job_id", "fit_score", "why", "french_content_risk"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["scores"],
    "additionalProperties": False,
}


def _log(msg: str) -> None:
    print(msg, flush=True)


def _load_profile(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        _log("ERROR: profile file not found at '{}'. Pass --profile or set "
             "JOB_SCANNER_PROFILE.".format(path))
        sys.exit(1)


def _chunk(items: List, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _score_chunk(client, model: str, system: str, chunk: List[Dict]) -> Dict[str, Dict]:
    """Score one chunk; return {job_id: {fit_score, why, french_content_risk}}."""
    payload = [
        {
            "job_id": str(c.get("job_id", "")),
            "title": str(c.get("title", "")),
            "company": str(c.get("company", "")),
            "location": str(c.get("location", "")),
            "seniority": str(c.get("seniority", "")),
            "employment_type": str(c.get("employment_type", "")),
            "description": str(c.get("description", ""))[:MAX_JD_CHARS],
        }
        for c in chunk
    ]
    user = (
        "Score these {} job(s). Return one array entry per job_id.\n\n{}".format(
            len(payload), json.dumps(payload, ensure_ascii=False, indent=2)
        )
    )
    resp = client.messages.create(
        model=model,
        max_tokens=4000,
        thinking={"type": "adaptive"},
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
    )
    text = next((b.text for b in resp.content if b.type == "text"), "")
    data = json.loads(text)
    out: Dict[str, Dict] = {}
    for row in data.get("scores", []):
        jid = str(row.get("job_id", ""))
        if jid:
            out[jid] = row
    return out


def score(candidates_path: str, keepers_path: str, profile_path: str,
          model: str = DEFAULT_MODEL, threshold: int = FIT_THRESHOLD) -> Dict[str, int]:
    """Score candidates.json -> keepers.json (fit >= threshold)."""
    import anthropic  # imported here so `scan` works without the anthropic dep installed

    with open(candidates_path, "r", encoding="utf-8") as f:
        candidates: List[Dict] = json.load(f)

    if not candidates:
        _log("No candidates to score. Writing empty keepers file.")
        with open(keepers_path, "w", encoding="utf-8") as f:
            json.dump([], f)
        return {"scored": 0, "kept": 0}

    profile = _load_profile(profile_path)
    system = [{
        "type": "text",
        "text": SYSTEM_TEMPLATE.format(profile=profile),
        # Cache the profile+rubric prefix: it is identical across every chunk.
        "cache_control": {"type": "ephemeral"},
    }]
    client = anthropic.Anthropic()

    # JDs whose text could not be fetched are NOT auto-rejected — they are routed to
    # manual review at exactly the threshold, so a real fit is never silently dropped.
    to_score = [c for c in candidates if not c.get("description_missing")]
    manual = [c for c in candidates if c.get("description_missing")]

    scores: Dict[str, Dict] = {}
    for n, chunk in enumerate(_chunk(to_score, CHUNK_SIZE), 1):
        try:
            scores.update(_score_chunk(client, model, system, chunk))
        except (anthropic.APIError, ValueError, KeyError) as e:
            _log("WARNING: scoring chunk {} failed ({}). Routing it to manual review.".format(n, e))
            manual.extend(chunk)
        _log("  scored chunk {} ({} jobs total)".format(n, len(scores)))

    keepers: List[Dict] = []
    for c in candidates:
        jid = str(c.get("job_id", ""))
        s = scores.get(jid)
        if s is not None:
            fit = int(s.get("fit_score", 0))
            why = str(s.get("why", ""))
            risk = str(s.get("french_content_risk", "unknown"))
        elif c in manual:
            fit = threshold  # keep for manual review rather than drop
            why = "manual review (JD text could not be read / scored automatically)"
            risk = "unknown"
        else:
            continue
        if fit < threshold:
            continue
        keepers.append({
            "job_id": jid,
            "title": c.get("title", ""),
            "company": c.get("company", ""),
            "location": c.get("location", ""),
            "posted": c.get("posted", ""),
            "apply_url": c.get("apply_url", ""),
            "remote": c.get("remote", ""),
            "fit_score": fit,
            "why": why,
            "french_content_risk": risk,
            "tier": c.get("tier", 1),
            "priority": c.get("tier", 1),
            "source": c.get("source", ""),
        })

    keepers.sort(key=lambda k: (k.get("tier", 1), -int(k.get("fit_score", 0))))
    with open(keepers_path, "w", encoding="utf-8") as f:
        json.dump(keepers, f, ensure_ascii=False, indent=2)

    _log("\nScored {} JDs ({} routed to manual review). Kept {} at fit >= {} -> {}".format(
        len(to_score), len(manual), len(keepers), threshold, keepers_path))
    return {"scored": len(candidates), "kept": len(keepers)}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="LLM-as-judge scorer for job candidates.")
    ap.add_argument("--candidates", required=True, help="candidates.json from a scanner")
    ap.add_argument("--keepers", required=True, help="output keepers.json path")
    ap.add_argument("--profile", default=DEFAULT_PROFILE, help="candidate profile + rubric (Markdown)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="Anthropic model id")
    ap.add_argument("--threshold", type=int, default=FIT_THRESHOLD, help="keep fit >= this")
    args = ap.parse_args(argv)
    score(args.candidates, args.keepers, args.profile, args.model, args.threshold)
    return 0


if __name__ == "__main__":
    sys.exit(main())
