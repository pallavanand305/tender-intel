import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tender_intel.matching.engine import (  # noqa: E402
    VERDICT_ELIGIBLE,
    VERDICT_GAPS,
    VERDICT_INELIGIBLE,
    VERDICT_UNKNOWN,
    assess,
    doc_type_for,
)
from tender_intel.matching.rules import CompanyFacts, RequirementFacts  # noqa: E402

TODAY = date(2026, 12, 8)

GOOD = CompanyFacts(
    annual_turnover_inr=Decimal("50000000"),
    years_in_business=6,
    udyam_no="UDYAM-X",
    service_states=("Kerala", "Karnataka"),
    doc_types=frozenset({"turnover_cert", "gst"}),
)

REQ = RequirementFacts(
    turnover_required_inr=Decimal("30000000"),
    experience_required_years=3,
    required_doc_types=("turnover_cert",),
    state_restriction=(),
    emd_exemptions=(),
)


def test_fully_eligible():
    verdict, gaps = assess(GOOD, REQ, TODAY)
    assert verdict == VERDICT_ELIGIBLE
    assert gaps == []


def test_missing_document_is_a_gap_not_ineligible():
    company = CompanyFacts(**{**GOOD.__dict__, "doc_types": frozenset({"gst"})})
    verdict, gaps = assess(company, REQ, TODAY)
    assert verdict == VERDICT_GAPS
    assert gaps[0]["rule"] == "doc:turnover_cert"


def test_low_turnover_is_ineligible():
    company = CompanyFacts(**{**GOOD.__dict__, "annual_turnover_inr": Decimal("1000")})
    verdict, gaps = assess(company, REQ, TODAY)
    assert verdict == VERDICT_INELIGIBLE
    assert any(g["rule"] == "turnover" for g in gaps)


def test_unknown_turnover_does_not_pass():
    company = CompanyFacts(**{**GOOD.__dict__, "annual_turnover_inr": None})
    verdict, _ = assess(company, REQ, TODAY)
    assert verdict == VERDICT_INELIGIBLE


def test_state_restriction_without_company_states_is_unknown():
    # The tender restricts states but the company never declared any: missing evidence,
    # so the verdict must be 'unknown', never a pass and never 'ineligible'.
    company = CompanyFacts(**{**GOOD.__dict__, "service_states": ()})
    req = RequirementFacts(**{**REQ.__dict__, "state_restriction": ("Karnataka",)})
    verdict, gaps = assess(company, req, TODAY)
    assert verdict == VERDICT_UNKNOWN
    assert gaps[0]["rule"] == "state"


def test_state_restriction():
    req = RequirementFacts(**{**REQ.__dict__, "state_restriction": ("Tamil Nadu",)})
    verdict, gaps = assess(GOOD, req, TODAY)
    assert verdict == VERDICT_INELIGIBLE
    assert any(g["rule"] == "state" for g in gaps)


def test_incomplete_extraction_is_unknown():
    verdict, _ = assess(GOOD, REQ, TODAY, extraction_missing_hard_fields=True)
    assert verdict == VERDICT_UNKNOWN


def test_unstated_requirement_is_unknown_not_eligible():
    # A tender whose turnover requirement the LLM never found must not come out
    # as "you qualify".
    req = RequirementFacts(**{**REQ.__dict__, "turnover_required_inr": None})
    verdict, gaps = assess(GOOD, req, TODAY)
    assert verdict == VERDICT_UNKNOWN
    assert gaps[0]["rule"] == "turnover"
    assert gaps[0]["undetermined"] is True


def test_a_known_hard_failure_outranks_an_undetermined_rule():
    # We do know they fail experience, so "unknown" would be less useful than "no".
    req = RequirementFacts(
        **{**REQ.__dict__, "turnover_required_inr": None, "experience_required_years": 50}
    )
    verdict, gaps = assess(GOOD, req, TODAY)
    assert verdict == VERDICT_INELIGIBLE
    assert any(g["rule"] == "experience" for g in gaps)


def test_every_requirement_unstated_never_yields_eligible():
    req = RequirementFacts(None, None, (), (), ())
    verdict, _ = assess(GOOD, req, TODAY)
    assert verdict == VERDICT_UNKNOWN


def test_state_exclusion_list_is_not_an_allow_list():
    req = RequirementFacts(**{**REQ.__dict__, "state_restriction": ("except Bihar",)})
    verdict, gaps = assess(GOOD, req, TODAY)
    assert verdict == VERDICT_ELIGIBLE, gaps
    bihar = CompanyFacts(**{**GOOD.__dict__, "service_states": ("Bihar",)})
    verdict, gaps = assess(bihar, req, TODAY)
    assert verdict == VERDICT_INELIGIBLE
    assert any(g["rule"] == "state" for g in gaps)


def test_doc_type_mapping():
    assert doc_type_for("Annual Turnover Certificate FY23-25") == "turnover_cert"
    assert doc_type_for("OEM Authorisation Letter") == "oem"
    assert doc_type_for("Something Else") is None
