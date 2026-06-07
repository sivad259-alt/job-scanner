"""Behavioral tests for the mechanical pre-filter (jobscanner/linkedin_jobs/filters.py).

Written test-first from an adversarial audit, which found the mechanical
layer was silently killing jobs that actually fit the candidate. Each FALSE-POSITIVE test below
encodes a real example the audit surfaced and asserts the filter no longer drops it.
The TRUE-POSITIVE tests lock in the disqualifiers we still want enforced in code.

Design decision: STRICT French-only reject re-introduced. The example candidate is
not a native French speaker, so a JD written in French that asks for English NOWHERE is a
no-fit and is rejected mechanically. The safety valve (and why this does not repeat the
2026-06-03 over-rejection): any "english"/"anglais"/"anglophone" token keeps the job, and
language is confirmed by French-vs-English function-word density before any reject. The
LLM still backstops the nuanced calls (native-French-required, French-copy-as-core). The
rest of the mechanical layer is unchanged: non-permanent contract (title/contradiction-
aware), >8-years experience (requirement-anchored, not company-age), title-obvious non-fits.
"""
from jobscanner.linkedin_jobs import filters


# --------------------------------------------------------------------------
# FALSE POSITIVES the audit caught — these must now PASS (return None).
# --------------------------------------------------------------------------

class TestFrenchOnlyRejectedEnglishAskKept:
    """STRICT rule (2026-06-07): a French JD with NO English ask -> reject. The same
    French JD that asks for English (in EN or FR phrasing), or an English JD -> keep."""

    def test_french_growth_role_no_english_rejected(self):
        # French JD, never asks for English -> French-only, not a fit.
        title = "Growth Acquisition Manager - CDI - Paris"
        desc = ("Nous recherchons un Growth Manager pour piloter l'acquisition payante "
                "et organique. Vous gerez les campagnes Google Ads, le SEO et le suivi "
                "analytique. Vous travaillez avec notre equipe produit et marketing.")
        assert filters.mechanical_reject(title, desc) is not None

    def test_same_french_role_with_english_ask_kept(self):
        # identical role, but asks for English ("anglais") -> kept for the LLM.
        title = "Growth Acquisition Manager - CDI - Paris"
        desc = ("Nous recherchons un Growth Manager pour piloter l'acquisition payante "
                "et organique. Vous gerez les campagnes Google Ads et le SEO. Un bon "
                "niveau d'anglais est requis pour ce poste international.")
        assert filters.mechanical_reject(title, desc) is None

    def test_french_role_with_english_word_kept(self):
        # English ask phrased in English inside an otherwise French JD -> kept.
        title = "TRAFFIC MANAGER F/H"
        desc = ("Vous pilotez les campagnes paid media (SEA, social ads), optimisez le "
                "ROAS et analysez la performance des leviers d'acquisition. Fluent "
                "English is required to work with our international teams.")
        assert filters.mechanical_reject(title, desc) is None

    def test_english_jd_kept(self):
        title = "Growth Marketing Manager"
        desc = ("We are looking for a Growth Manager to own paid acquisition and SEO. "
                "You will run Google Ads campaigns and report on ROAS with our team.")
        assert filters.mechanical_reject(title, desc) is None

    def test_english_jd_with_french_boilerplate_kept(self):
        # English role, but the footer carries French legal/address boilerplate.
        # English must still dominate -> kept (no false reject).
        title = "Performance Marketing Manager"
        desc = ("We are looking for a Performance Marketing Manager to drive paid "
                "acquisition, SEO and CRM. You will own ROAS and work with our growth "
                "team. Notre siege est situe a Paris, France.")
        assert filters.mechanical_reject(title, desc) is None

    def test_native_french_request_rejected(self):
        # French JD, no English ask -> rejected (and the LLM would cap it anyway).
        title = "Responsable Marketing Digital"
        desc = ("Vous etes de langue maternelle francaise. Vous gerez le SEO, le SEA et "
                "les campagnes d'acquisition pour nos clients.")
        assert filters.mechanical_reject(title, desc) is not None

    def test_french_jd_with_anglaise_form_kept(self):
        # the feminine form "anglaise" ("de langue anglaise") must trip the safety valve.
        title = "Responsable Marketing"
        desc = ("Vous gerez le SEO et les campagnes d'acquisition pour nos clients. "
                "Une maitrise de la langue anglaise est requise.")
        assert filters.mechanical_reject(title, desc) is None

    def test_short_french_desc_not_rejected(self):
        # too little text to confidently call it French -> keep, let the LLM judge.
        assert filters.mechanical_reject("Growth Manager", "Poste en CDI.") is None


class TestCdiNotKilledByBodyMention:
    """CDI-titled jobs were dying because the description mentioned CDD/stage/alternance
    somewhere in the body (negations, or 'we also hire alternants for OTHER roles')."""

    def test_cdi_in_title_survives_alternance_in_body(self):
        # English ask present so this isolates the CONTRACT rule, not language.
        title = "Consultant Media (H/F) - CDI"
        desc = ("Poste en CDI. Nous accueillons egalement des alternants pour d'autres "
                "postes au sein de l'equipe media. English is required for this role.")
        assert filters.mechanical_reject(title, desc) is None

    def test_cdi_body_signal_overrides_stray_stage_mention(self):
        title = "Growth Marketing Manager"
        desc = ("Ce poste est un CDI a temps plein. Nous ne proposons pas de stages ni "
                "d'alternance sur cette fonction. Anglais courant requis.")
        assert filters.mechanical_reject(title, desc) is None


class TestYearsNotTriggeredByCompanyAge:
    """The years filter misread company-age boasts as experience requirements."""

    def test_company_age_expertise_not_a_requirement(self):
        # English ask present so this isolates the YEARS rule, not language.
        title = "Performance Marketing Manager"
        desc = ("Fort de 65 ans d'expertise sur le marche, notre groupe accompagne ses "
                "clients. Vous gerez les campagnes d'acquisition et le SEO. English required.")
        assert filters.mechanical_reject(title, desc) is None

    def test_company_anniversary_not_a_requirement(self):
        title = "Digital Marketing Manager"
        desc = ("Notre agence fete ses 10 ans avec une forte expertise en SEA et SEO. "
                "Vous pilotez les campagnes paid et l'acquisition. Anglais courant requis.")
        assert filters.mechanical_reject(title, desc) is None

    def test_reasonable_experience_requirement_survives(self):
        title = "Growth Manager"
        desc = "Vous justifiez de 5 ans d'experience en marketing digital. English required."
        assert filters.mechanical_reject(title, desc) is None


# --------------------------------------------------------------------------
# TRUE POSITIVES — disqualifiers we still want enforced mechanically.
# --------------------------------------------------------------------------

class TestStillRejected:
    def test_non_permanent_title_rejected(self):
        assert filters.mechanical_reject("Stage - Assistant Marketing Digital", "") is not None

    def test_alternance_title_rejected(self):
        assert filters.mechanical_reject("Alternance Growth Marketing", "") is not None

    def test_genuine_cdd_body_rejected(self):
        title = "Chef de projet Marketing"
        desc = "Type de contrat : CDD de 6 mois. Vous gerez les campagnes digitales."
        assert filters.mechanical_reject(title, desc) is not None

    def test_high_experience_requirement_rejected(self):
        title = "Head of Marketing"
        desc = "Vous justifiez d'au moins 10 ans d'experience en marketing B2B."
        assert filters.mechanical_reject(title, desc) is not None

    def test_pure_sales_title_rejected(self):
        assert filters.mechanical_reject("Sales Development Representative", "") is not None

    def test_smm_only_title_rejected(self):
        assert filters.mechanical_reject("Community Manager", "") is not None

    def test_marketing_signal_in_title_overrides_sales_drop(self):
        # hybrid: a marketing token in the title still hands it to the LLM
        assert filters.mechanical_reject("Business Developer - Growth & SEO", "") is None


class TestRegexEdgeCases:
    """Locks in the false-positive/negative fixes from the 2026-06-03 review."""

    def test_french_word_vie_not_a_vie_contract(self):
        # "vie" (life) is a common French word; only uppercase VIE is the contract.
        assert filters.mechanical_reject("Responsable Marketing - Assurance Vie", "") is None

    def test_uppercase_vie_contract_still_rejected(self):
        assert filters.mechanical_reject("Growth Hacker (VIE)", "") is not None

    def test_english_growth_stage_not_internship(self):
        assert filters.mechanical_reject("Growth Stage Marketing Manager", "") is None

    def test_early_stage_not_internship(self):
        assert filters.mechanical_reject("Early-stage Digital Marketing Lead", "") is None

    def test_french_stage_at_start_still_rejected(self):
        assert filters.mechanical_reject("Stage - Assistant Marketing", "") is not None

    def test_stage_in_parens_still_rejected(self):
        assert filters.mechanical_reject("Assistant Marketing (Stage)", "") is not None

    def test_high_experience_near_leader_word_still_rejected(self):
        # 'leader' no longer suppresses a genuine >8yr requirement nearby.
        desc = "Leader du marche. Vous justifiez de 10 ans d'experience en marketing."
        assert filters.mechanical_reject("Marketing Manager", desc) is not None
