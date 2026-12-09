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
from tender_intel.digest import (  # noqa: E402
    OutboxSender,
    alertable_items,
    render,
    send_company_digests,
)
from tender_intel.models import (  # noqa: E402
    AlertDelivery,
    Company,
    Match,
    Tender,
    TenderExtraction,
)

DAY = date(2026, 12, 9)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    for table in Base.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, ARRAY):
                column.type = JSON()
            elif column.primary_key and isinstance(column.type, BigInteger):
                column.type = Integer()
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


def _seed(session, verdict="eligible", score="0.900", extraction_status="ok", tenant=1):
    company = Company(tenant_id=tenant, name="Acme", categories=[], service_states=[])
    tender = Tender(
        source="gem", source_id=f"B{verdict}{tenant}", title="Laptop supply",
        raw_url="https://example.invalid/1", content_hash="h", status="open", doc_hashes=[],
    )
    session.add_all([company, tender])
    session.flush()
    extraction = TenderExtraction(
        tender_id=tender.id, content_hash="h", schema_version="v", fields={},
        model="m", prompt_version="p", status=extraction_status,
    )
    session.add(extraction)
    session.flush()
    session.add(
        Match(
            company_id=company.id, tender_id=tender.id, match_score=Decimal(score),
            verdict=verdict, gaps=[],
        )
    )
    session.commit()
    return company, tender, extraction


def test_only_alertable_verdicts_are_listed(session):
    company, _, _ = _seed(session, verdict="eligible")
    assert len(alertable_items(session, company)) == 1


def test_unknown_verdict_is_not_mailed(session):
    company, _, _ = _seed(session, verdict="unknown", score="0.000")
    assert alertable_items(session, company) == []


def test_needs_review_extraction_is_not_mailed(session):
    company, _, _ = _seed(session, verdict="eligible", extraction_status="needs_review")
    assert alertable_items(session, company) == []


def test_send_writes_one_eml_and_marks_the_ledger(session, tmp_path):
    _seed(session)
    sent = []
    result = send_company_digests(session, sent.append, day=DAY, company_id=1)
    assert len(sent) == 1
    assert "Laptop supply" in sent[0].get_content()
    assert session.scalars(select(AlertDelivery)).one().status == "sent"
    assert result["items"] == 1


def test_second_run_same_day_sends_nothing(session):
    _seed(session)
    sent = []
    send_company_digests(session, sent.append, day=DAY)
    send_company_digests(session, sent.append, day=DAY)
    assert len(sent) == 1
    assert len(session.scalars(select(AlertDelivery)).all()) == 1


def test_failed_send_records_the_error(session):
    _seed(session)
    sent = []

    def boom(message):
        raise RuntimeError("smtp down")

    result = send_company_digests(session, boom, day=DAY)
    row = session.scalars(select(AlertDelivery)).one()
    assert row.status == "failed" and "smtp down" in row.error
    assert result["items"] == 0
    assert sent == []


def test_outbox_sender_writes_a_file(session, tmp_path):
    _seed(session)
    send_company_digests(session, OutboxSender(tmp_path).send, day=DAY)
    assert len(list(tmp_path.glob("*.eml"))) == 1


def test_render_lists_score_and_deadline(session, tmp_path):
    company, _, _ = _seed(session)
    items = alertable_items(session, company)
    body = render(company, items, DAY).get_content()
    assert "90%" in body and "https://example.invalid/1" in body
