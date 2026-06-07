# Candidate profile & scoring rubric (EXAMPLE)

This is the profile the LLM scores each job description against. It ships as a
**generic example** — replace it with your own. The scanner and `score.py` read
whatever Markdown you point `--profile` / `JOB_SCANNER_PROFILE` at, so this file
is the one knob that adapts the whole pipeline to a different person or search.

The example below describes a fictional mid-level digital growth marketer based
in France. Edit freely.

## Candidate

Digital growth marketer, ~6 years experience, based in France.
- **Stack:** SEO, paid search (Google Ads), content + light video, WordPress +
  Core Web Vitals, web analytics (GA4 / SEMrush / Screaming Frog).
- **Languages:** English (fluent/working). French conversational (B2) — can speak
  French with colleagues but CANNOT produce polished French-language marketing
  copy or French SEO content.
- **Wants:** a permanent role (CDI), broad multi-channel "many hats" scope.

## Scoring rubric (1-10 fit)

- **+** Core role is lead gen / growth / acquisition / demand gen / performance /
  digital marketing / go-to-market (GTM). GTM counts when it is marketing-led;
  penalize when it is really a sales / revenue-ops role wearing a GTM label.
- **++ (the edge)** "wear many hats" multi-skill role: SEO + paid + WordPress +
  content + email.
- **+** per stack match; **+** English-working or international environment.
- **Language fit (hard caps — cap ~3-4 if any trigger):**
  - Role requires producing **French-language content/copy/SEO** as the core
    deliverable. (French-located is fine if the *output* can be English.)
  - JD **demands a native-level French speaker** → NO. (Asking for "fluent" /
    B2-C1 French is a softer signal; native-required is the disqualifier.)
  - JD **written in French AND does not ask for English** → NO. French JD that
    explicitly wants English fluency / English-working environment is FINE.
- **Social media marketing (SMM):** judge by centrality.
  - SMM is the *whole* role (Social Media Manager, community-only) → NO, cap ~3-4.
  - SMM is the *main focus* → penalize, usually <6.
  - SMM is *one channel among several* (with SEO / paid / email / web) → fine.
- **Traditional / field / offline marketing → cap ~3-4.** Field marketing,
  event/trade-show activation, print/OOH as the *core* are not a fit (this is a
  *digital* marketer). Digital roles that merely promote an event online are fine.
- **−** narrow senior specialist outside the stack (pure brand/PR, data science,
  pure sales SDR/AE, pure PM). **mild −** seniority far from ~5-6 yrs.
- **Experience requirement > 8 years → cap ~3-4.** ~6 yrs of experience; roles
  gated on 8+/10+ years or senior/lead/head/director long-tenure are not a fit.
- **Fixed-term contract (CDD) → cap ~3-4.** Permanent (CDI) only.
- Pure sales (SDR/AE/BD) with no marketing component → LOW (3-5).

(Most of the hard "cap ~3-4" disqualifiers are already enforced mechanically in
`filters.py` before scoring; the rubric repeats them so the LLM applies the
softer, judgment-call versions consistently.)
