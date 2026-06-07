"""Deterministic pre-filters for mechanical disqualifiers.

These rules don't need an LLM and a cheap model applies them unreliably, so we
enforce them in code BEFORE scoring: non-permanent contracts (CDD/stage/alternance),
>8-years experience demands, and title-obvious non-fits. Conservative by design
(high-precision patterns) — the LLM still scores survivors as a backstop.

LANGUAGE — strict French-only reject. The example candidate is not a native French
speaker, so a JD written in French that NEVER asks for English means the working
language is French-only and the candidate adds no value -> reject. This deliberately re-introduces
a language filter that was removed on 2026-06-03, but in a SAFE form: the old regex
killed ~80 fitting roles/run because it had no English escape hatch and guessed at
"native-French-required". This version only rejects when BOTH (a) the JD is French by
function-word density AND (b) no "english"/"anglais"/"anglophone" token appears anywhere.
Any English ask (phrased in EN or FR), or an English-language JD, is kept and handed to
the LLM, which still judges the nuanced cases (native-French-required, French-copy-as-
core-deliverable). See `_french_only_reject`.

Returns a short reason string when a job should be rejected, else None.
"""
import re
from typing import Optional

# --- Rule 7: non-permanent contracts ------------------------------------
# Split title vs body. In a TITLE, a bare "stage" means internship; in the body
# that's too noisy (e.g. "early-stage startup"), so the body pattern is stricter.
# A CDI signal anywhere suppresses a stray body mention (negations / "we also hire
# alternants for OTHER roles"), which was killing CDI-titled jobs.
_NONPERM_TITLE = re.compile(
    r"\bCDD\b"
    # "stage" = internship ONLY in French-title positions (start / after a
    # separator / "stage de|en"), NOT English "growth/early stage".
    r"|^stage\b|[\(\[]\s*stage\b|\s[-–:]\s*stage\b|\bstage\s+(?:de|en|d')|\bstagiaire\b"
    r"|\balternance\b|\balternant"
    r"|\bapprentissage\b|\bapprenti\b|\bintern(?:ship)?\b|\bint[ée]rim\b"
    r"|(?-i:\bVIE\b)"  # case-sensitive: the French word "vie" (e.g. "assurance vie") is NOT a VIE contract
    r"|fixed[\s-]term|temporary\s+contract|maternity\s+cover|\bfreelance\b",
    re.IGNORECASE,
)
_NONPERM_BODY = re.compile(
    r"\bCDD\b"
    r"|contrat[s]?\s+(?:à|a)\s+dur[ée]e\s+d[ée]termin"
    r"|dur[ée]e\s+d[ée]termin[ée]e"
    r"|fixed[\s-]term"
    r"|temporary\s+contract"
    r"|maternity\s+cover"
    r"|\bint[ée]rim\b"
    r"|\balternance\b|\balternant"
    r"|\bapprentissage\b|\bapprenti\b"
    r"|contrat\s+de\s+stage|\bstage\s+de\b|\bstagiaire\b"
    r"|\binternship\b",
    re.IGNORECASE,
)
_CDI_SIGNAL = re.compile(
    r"\bCDI\b|dur[ée]e\s+ind[ée]termin|ind[ée]termin[ée]e"
    r"|permanent\s+(?:contract|position|role)|poste\s+permanent",
    re.IGNORECASE,
)

# --- Rule 6: >8 years experience required --------------------------------
# number near an experience word, but NOT when it's a company-age boast
# ("fort de 65 ans d'expertise", "notre agence fête ses 10 ans").
_YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:ans|ann[ée]es|years?|yrs?)", re.IGNORECASE)
_EXP_WORD = re.compile(r"exp[ée]rien|seniority", re.IGNORECASE)  # NOT 'expertise' (boast word)
# Only high-precision company-age/boast cues. NOT "depuis"/"leader" — those are common
# in real experience requirements and would suppress genuine >8yr rejects (review 2026-06-03).
_AGE_CUE = re.compile(
    r"fort[e]?\s+de|f[êe]te|d'existence|d'exp[ée]rtise|sur\s+le\s+march|"
    r"fond[ée]|cr[ée]{2}|anniversaire|notre\s+groupe\s+f|notre\s+agence\s+f",
    re.IGNORECASE,
)
MAX_YEARS = 8


def _max_years_required(text: str) -> Optional[int]:
    """Highest 'N years' figure that sits near an experience word AND is not a
    company-age boast, else None."""
    best = None
    for m in _YEARS.finditer(text):
        window = text[max(0, m.start() - 40): m.end() + 40]
        if _EXP_WORD.search(window) and not _AGE_CUE.search(window):
            n = int(m.group(1))
            if best is None or n > best:
                best = n
    return best


def _contract_reject(title: str, description: str) -> Optional[str]:
    """Non-permanent contract check, title-first and CDI-aware."""
    title = title or ""
    description = description or ""
    blob = "{}\n{}".format(title, description)

    # Title is the strongest signal. A non-permanent title wins unless the title
    # itself also says CDI (rare belt-and-suspenders postings).
    if _NONPERM_TITLE.search(title) and not _CDI_SIGNAL.search(title):
        return "non-permanent title (stage/CDD/alternance)"

    # An explicit CDI/permanent signal anywhere means a stray body mention of
    # CDD/stage/alternance is almost always about OTHER roles or a negation.
    if _CDI_SIGNAL.search(blob):
        return None

    if _NONPERM_BODY.search(description):
        return "fixed-term/internship (CDD/stage/alternance)"

    return None


# --- Title-obvious non-fits (pure sales / SMM-only / event-field) ---
# A marketing signal in the TITLE vetoes these drops (hybrid roles survive to the LLM).
_MKT_GUARD = re.compile(
    r"growth|acquisition|performance|\bseo\b|\bsea\b|\bsem\b|\bppc\b|paid|demand|"
    r"digital marketing|marketing manager|media buyer|traffic|crm|lifecycle|content|"
    r"e-?commerce|webmarketing|web marketing|\bgtm\b|go.?to.?market",
    re.IGNORECASE,
)
_PURE_SALES_TITLE = re.compile(
    r"\bSDR\b|\bBDR\b|sales development|business development representative|"
    r"account executive|\bsales\s+(?:manager|representative|rep|executive|associate|consultant)\b|"
    r"inside sales|sales partner|t[ée]l[ée]acteur|t[ée]l[ée]vendeur|"
    r"d[ée]veloppeur commercial|business developer",
    re.IGNORECASE,
)
_SMM_ONLY_TITLE = re.compile(
    r"social media (?:manager|specialist|lead|executive|coordinator)|community manager|"
    r"responsable r[ée]seaux sociaux|social media officer",
    re.IGNORECASE,
)
_EVENT_TITLE = re.compile(
    r"event(?:s)? (?:manager|marketing|coordinator)|field marketing|"
    r"[ée]v[ée]nementiel|charg[ée].{0,6}d.?[ée]v[ée]nement",
    re.IGNORECASE,
)


def _title_reject(title: str) -> Optional[str]:
    t = title or ""
    if _MKT_GUARD.search(t):
        return None  # a marketing signal in the title -> let the LLM judge it
    if _PURE_SALES_TITLE.search(t):
        return "pure-sales title"
    if _SMM_ONLY_TITLE.search(t):
        return "social-media-only title"
    if _EVENT_TITLE.search(t):
        return "event/field-marketing title"
    return None


# --- French-only JD (strict, user rule 2026-06-07) -----------------------
# Reject ONLY when the JD is French AND asks for English nowhere. The English ask is
# the safety valve (and the reason this won't repeat the 2026-06-03 over-rejection):
# any "english"/"anglais"/"anglophone" token -> keep, let the LLM judge. Language is
# detected by French-vs-English function-word density because fetched JD text is
# accent-stripped (can't rely on é/à). Word lists are curated to avoid tokens that
# collide across the two languages once accents are removed (e.g. "experience").
_ENGLISH_ASK = re.compile(
    r"\benglish\b|\banglais(?:e|es)?\b|\banglophone\b", re.IGNORECASE
)
# Only French-exclusive structural words. Short tokens that can collide with embedded
# French in an otherwise-English JD (sur/aux/profil) were dropped to bias toward KEEP.
_FR_STOP = re.compile(
    r"\b(?:vous|nous|votre|notre|nos|les|une|un|des|du|pour|avec|dans|est|sont|"
    r"qui|que|cette|ses|leur|leurs|afin|chez|recherche|recherchons|poste|"
    r"entreprise|comp[ée]tences|mission[s]?|au\s+sein)\b",
    re.IGNORECASE,
)
_EN_STOP = re.compile(
    r"\b(?:the|and|you|your|our|with|for|are|this|that|will|have|from|who|about|"
    r"we|role|team|skills|requirements|looking)\b",
    re.IGNORECASE,
)
MIN_FR_HITS = 3


def _french_only_reject(title: str, description: str) -> Optional[str]:
    """Reject a French-language JD that asks for English nowhere (user rule)."""
    blob = "{}\n{}".format(title or "", description or "")
    if _ENGLISH_ASK.search(blob):
        return None  # asks for English (EN or FR phrasing) -> keep, LLM judges
    fr = len(_FR_STOP.findall(blob))
    en = len(_EN_STOP.findall(blob))
    if fr >= MIN_FR_HITS and fr > en:
        return "French-only JD, no English requirement"
    return None


def mechanical_reject(title: str, description: str) -> Optional[str]:
    """Return a reason string if the job hits a mechanical disqualifier, else None.

    Mechanical layer = only cheap, unambiguous checks. Language fit is judged by the
    LLM, not here (see module docstring)."""
    blob = "{}\n{}".format(title or "", description or "")

    title_reason = _title_reject(title)
    if title_reason:
        return title_reason

    contract_reason = _contract_reject(title, description)
    if contract_reason:
        return contract_reason

    yrs = _max_years_required(blob)
    if yrs is not None and yrs > MAX_YEARS:
        return "requires >{} years ({} yrs)".format(MAX_YEARS, yrs)

    lang_reason = _french_only_reject(title, description)
    if lang_reason:
        return lang_reason

    return None
