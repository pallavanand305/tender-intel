import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from tender_intel.extraction.pipeline import validate_extraction  # noqa: E402
from tender_intel.extraction.schema import Field_, TenderExtraction  # noqa: E402

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)

PAGES = {
    1: "Tender for 100 laptops.\nBid End Date: 20-Dec-2026 18:00\nEMD: Rs 50,000.00\n",
    2: "Annual turnover of at least Rs 30,00,000 in the last 3 years.\n",
    3: "Required: GST certificate. Late delivery attracts a penalty.\n",
}


def _field(value, span, page=1, confidence=0.9):
    return Field_(value=value, span=span, page=page, confidence=confidence)


def _valid(**overrides) -> TenderExtraction:
    payload = {
        "title": _field("Tender for 100 laptops", "Tender for 100 laptops"),
        "bid_end_datetime": _field(
            datetime(2026, 12, 20, 18, 0, tzinfo=UTC), "Bid End Date: 20-Dec-2026 18:00"
        ),
        "emd_amount_inr": _field(Decimal("50000.00"), "EMD: Rs 50,000.00"),
        "required_documents": [{"name": "GST certificate"}],
        "penalty_clauses": [{"text": "Late delivery attracts a penalty", "category": "ld", "severity": "high"}],
        "oem_authorisation": {"required": False},
    }
    payload.update(overrides)
    return TenderExtraction(**payload)


def test_clean_extraction_has_no_problems():
    assert validate_extraction(_valid(), PAGES, NOW) == []


def test_emd_is_optional():
    # "Not specified" is common; a required EMD would reject real tenders at parse time.
    assert _valid(emd_amount_inr=None).emd_amount_inr is None


def test_oem_authorisation_is_optional():
    assert _valid(oem_authorisation=None).oem_authorisation is None


def test_empty_required_documents_is_flagged():
    extraction = _valid().model_copy(update={"required_documents": []})
    assert any("no required documents" in p for p in validate_extraction(extraction, PAGES, NOW))


def test_fabricated_span_is_caught_per_field():
    bad = _valid(emd_amount_inr=_field(Decimal("9000"), "EMD: Rs 9,000.00"))
    problems = validate_extraction(bad, PAGES, NOW)
    assert "emd_amount_inr span not found on page 1" in problems


def test_span_found_on_a_different_page_is_a_problem():
    bad = _valid(title=_field("Tender for 100 laptops", "Tender for 100 laptops", page=2))
    assert "title span not found on page 2" in validate_extraction(bad, PAGES, NOW)


def test_citation_to_a_page_that_does_not_exist():
    bad = _valid(title=_field("Tender for 100 laptops", "Tender for 100 laptops", page=99))
    assert any("page 99" in p for p in validate_extraction(bad, PAGES, NOW))


def test_fabricated_required_document_is_caught():
    # A document list is only trustworthy if each name appears in the tender text.
    bad = _valid(required_documents=[{"name": "ISO 14001 certificate"}])
    assert any("required_documents[0]" in p for p in validate_extraction(bad, PAGES, NOW))


def test_fabricated_penalty_clause_is_caught():
    bad = _valid(
        penalty_clauses=[
            {"text": "Unlimited liability for all delays", "category": "ld", "severity": "high"}
        ]
    )
    assert any("penalty_clauses[0]" in p for p in validate_extraction(bad, PAGES, NOW))


def test_fabricated_emd_exemption_is_caught():
    bad = _valid(emd_exemptions=["startup"])
    assert any("emd_exemptions[0]" in p for p in validate_extraction(bad, PAGES, NOW))


def test_department_span_is_validated_too():
    bad = _valid(department=_field("Ministry of Railways", "Ministry of Railways"))
    assert any("department" in p for p in validate_extraction(bad, PAGES, NOW))


def test_naive_now_is_refused():
    with pytest.raises(ValueError):
        validate_extraction(_valid(), PAGES, datetime(2026, 12, 8, 10, 0))


def test_past_deadline_is_flagged_not_stored_as_fact():
    bad = _valid(
        bid_end_datetime=_field(
            NOW - timedelta(days=1), "Bid End Date: 20-Dec-2026 18:00"
        )
    )
    assert any("not in the future" in p for p in validate_extraction(bad, PAGES, NOW))


def test_confidence_is_bounded():
    with pytest.raises(ValidationError):
        _field("x", "x", confidence=1.5)


def test_old_plain_string_schema_is_rejected():
    # Guards against a model silently regressing to ungrounded values.
    with pytest.raises(ValidationError):
        TenderExtraction(title="Tender", bid_end_datetime=NOW)
