import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import BigInteger, Integer, create_engine, select  # noqa: E402
from sqlalchemy.dialects.postgresql import ARRAY  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.types import JSON  # noqa: E402

from tender_intel.db import Base  # noqa: E402
from tender_intel.extraction.schema import TenderExtraction as TenderExtractionFields  # noqa: E402
from tender_intel.matching.compute import compute_match, recompute, requirement_facts  # noqa: E402
from tender_intel.matching.engine import (  # noqa: E402
    VERDICT_ELIGIBLE,
    VERDICT_GAPS,
    VERDICT_UNKNOWN,
)
from tender_intel.matching.scoring import should_alert  # noqa: E402
from tender_intel.models import Company, Match, Tender, TenderExtraction  # noqa: E402

TODAY = date(2026, 12, 8)

FIELDS = {
    "title": {"value": "Tender for laptops", "span": "Tender for laptops", "page": 1, "confidence": 0.9},
    "bid_end_datetime": {
        "value": "2026-12-20T18:00:00+05:30",
        "span": "Bid End Date: 20-Dec-2026",
        "page": 1,
        "confidence": 0.9,
    },
    "turnover_requirement": {"amount_inr": "30000000", "years": 3},
    "experience_requirement": {"years": 3},
    "required_documents": [{"name": "GST certificate"}, {"name": "ISO 9001 certificate"}],
    "state_restriction": [],
}


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    # SQLite can't render ARRAY; the arrays are exercised against Postgres.
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, ARRAY):
                column.type = JSON()
            # SQLite only autoincrements INTEGER primary keys.
            elif column.primary_key and isinstance(column.type, BigInteger):
                column.type = Integer()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


def _company(session, **overrides):
    values = dict(
        tenant_id=1,
        name="Acme",
        annual_turnover_inr=Decimal("50000000"),
        years_in_business=6,
        udyam_no="UDYAM-1",
        certifications=[],
        categories=["Laptop"],
        service_states=["Karnataka"],
    )
    values.update(overrides)
    company = Company(**values)
    session.add(company)
    session.flush()
    return company


def _tender(session, status="open"):
    tender = Tender(
        source="gem",
        source_id="B1",
        title="t",
        raw_url="u",
        content_hash="h1",
        status=status,
        doc_hashes=[],
    )
    session.add(tender)
    session.flush()
    return tender


def _extraction(session, tender, status="ok", fields=None):
    row = TenderExtraction(
        tender_id=tender.id,
        content_hash=tender.content_hash,
        schema_version="it_hardware.v1",
        fields=fields or FIELDS,
        model="m",
        prompt_version="p",
        status=status,
    )
    session.add(row)
    session.flush()
    return row


def test_requirement_facts_maps_documents_to_types():
    req = requirement_facts(TenderExtractionFields.model_validate(FIELDS))
    assert set(req.required_doc_types) == {"gst", "iso"}
    assert req.turnover_required_inr == Decimal("30000000")
    assert req.state_restriction == ()


def test_clean_extraction_scores_eligible_and_alerts(session):
    company, tender = _company(session), _tender(session)
    row = _extraction(session, tender)
    match = compute_match(session, company, tender, row, TODAY)
    # No documents uploaded: certificate requirements are gaps, not disqualifications.
    assert match.verdict == VERDICT_GAPS
    assert should_alert(match.verdict, float(match.match_score))
    assert {g["rule"] for g in match.gaps} == {"doc:gst", "doc:iso"}


def test_needs_review_extraction_is_unknown_and_never_alerts(session):
    company, tender = _company(session), _tender(session)
    row = _extraction(session, tender, status="needs_review")
    match = compute_match(session, company, tender, row, TODAY)
    assert match.verdict == VERDICT_UNKNOWN
    assert float(match.match_score) == 0.0
    assert not should_alert(match.verdict, float(match.match_score))
    assert match.gaps[0]["rule"] == "extraction"


def test_recompute_is_idempotent(session):
    _company(session)
    tender = _tender(session)
    _extraction(session, tender)
    assert recompute(session, limit_tenders=10) == 1
    first = session.scalars(select(Match)).all()
    assert recompute(session, limit_tenders=10) == 1
    second = session.scalars(select(Match)).all()
    # A rerun updates the row instead of creating a second one.
    assert len(first) == len(second) == 1


def test_recompute_skips_closed_tenders(session):
    _company(session)
    tender = _tender(session, status="closed")
    _extraction(session, tender)
    recompute(session)
    assert session.scalars(select(Match)).all() == []


def test_low_turnover_company_gets_a_low_score(session):
    company = _company(session, annual_turnover_inr=Decimal("1000"))
    tender = _tender(session)
    match = compute_match(session, company, tender, _extraction(session, tender), TODAY)
    assert match.verdict != VERDICT_ELIGIBLE
    assert float(match.match_score) <= 0.5
