import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import Integer, create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from tender_intel.db import Base  # noqa: E402
from tender_intel.extraction.run import (  # noqa: E402
    DocumentPayload,
    ExtractError,
    download_documents,
    extract_fields,
    parse_documents,
    run_extraction,
)
from tender_intel.models import Tender, TenderExtraction  # noqa: E402

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def _field(value, span, page=1, confidence=0.9):
    return {"value": value, "span": span, "page": page, "confidence": confidence}


GOOD_PAYLOAD = {
    "title": _field("Tender for 100 laptops", "Tender for 100 laptops"),
    "bid_end_datetime": _field("2026-12-20T18:00:00+05:30", "Bid End Date: 20-Dec-2026 18:00"),
    "emd_amount_inr": _field("50000", "EMD: Rs 50,000"),
    "required_documents": [{"name": "GST certificate"}],
    "penalty_clauses": [{"text": "Late delivery attracts a penalty", "category": "ld", "severity": "high"}],
    "oem_authorisation": {"required": False},
}

def _pdf(text: str, wrap: bool = False) -> bytes:
    """A real one-page PDF with a text layer, so parse_pdf is exercised for real."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    if wrap:
        # Unwrapped text is clipped at the page edge, and a clipped PDF loses half the
        # sentence: wrap on a narrow box so every word lands on the page.
        rect = pymupdf.Rect(72, 72, 300, 700)
        page.insert_textbox(rect, text, fontsize=9)
    else:
        page.insert_text((72, 72), text)
    return doc.tobytes()


GOOD_TEXT = _pdf(
    "Tender for 100 laptops. Bid End Date: 20-Dec-2026 18:00. "
    "EMD: Rs 50,000. Turnover of Rs 30,00,000 required in the last 3 years. "
    "Required: GST certificate. Late delivery attracts a penalty.",
    wrap=True,
)
GOOD_PAGES = {
    1: "Tender for 100 laptops\nBid End Date: 20-Dec-2026 18:00\nEMD: Rs 50,000.\n"
    "Required: GST certificate. Late delivery attracts a penalty.\n"
}


class FakeLlm:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.last_messages = None

    def complete_json(self, messages):
        self.calls += 1
        self.last_messages = messages
        if isinstance(self.payload, Exception):
            raise self.payload
        return json.dumps(self.payload)


class FakeOcr:
    def __init__(self, pages):
        self.pages = pages
        self.calls = 0

    def text_for_pdf(self, data):
        self.calls += 1
        return self.pages


@pytest.fixture
def session():
    # Only the tables this path writes: companies uses PostgreSQL ARRAY, which SQLite
    # cannot compile, and it is irrelevant to extraction.
    engine = create_engine("sqlite://")
    # SQLite only auto-assigns a rowid to a declared `INTEGER PRIMARY KEY`; SQLAlchemy
    # renders BigInteger as BIGINT. Production is Postgres, where BIGSERIAL works. The
    # type is swapped only for this throwaway test engine.
    for model in (Tender, TenderExtraction):
        model.__table__.c.id.type = Integer()
    Base.metadata.create_all(engine, tables=[Tender.__table__, TenderExtraction.__table__])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


_counter = iter(range(1, 10_000))


def _tender(**kw) -> Tender:
    # BigInteger primary keys do not autoincrement on SQLite (they do on Postgres),
    # so ids are supplied explicitly in tests.
    tender = Tender(id=next(_counter), **kw)
    return tender


def _parsed(pages):
    from tender_intel.extraction.parse import ParsedDocument

    return ParsedDocument(pages=pages, scanned=False)


def test_download_skips_a_dead_link_but_keeps_the_rest():
    tender = _tender(source="gem", source_id="1", title="t", raw_url="u", content_hash="h")

    def fetch(url):
        if url == "bad":
            raise OSError("404")
        return b"%PDF"

    docs = download_documents(tender, ["bad", "good"], fetch)
    assert [d.url for d in docs] == ["good"]


def test_no_downloadable_documents_is_an_error():
    tender = _tender(source="gem", source_id="1", title="t", raw_url="u", content_hash="h")

    def fetch(url):
        raise OSError("boom")

    with pytest.raises(ExtractError):
        download_documents(tender, ["a"], fetch)


def test_parse_keeps_a_unique_page_per_source_document():
    docs = [DocumentPayload(data=GOOD_TEXT, url="a"), DocumentPayload(data=GOOD_TEXT, url="b")]
    parsed = parse_documents(docs)
    assert sorted(parsed.pages) == [1, 2]
    assert "laptops" in parsed.pages[2]


def test_unreadable_download_is_routed_to_ocr_not_crashed():
    ocr = FakeOcr({1: "scanned page text"})
    parsed = parse_documents([DocumentPayload(data=b"not a pdf", url="scan")], ocr)
    assert ocr.calls == 1
    assert parsed.pages[1] == "scanned page text"


def test_unreadable_download_without_ocr_is_an_error():
    with pytest.raises(ExtractError):
        parse_documents([DocumentPayload(data=b"not a pdf", url="scan")])


def test_bad_schema_output_raises_rather_than_persisting():
    llm = FakeLlm({"title": "not a Field_"})
    with pytest.raises(ExtractError):
        extract_fields(_parsed(GOOD_PAGES), llm, NOW)


def test_llm_transport_error_propagates_unchanged():
    llm = FakeLlm(TimeoutError("slow"))
    with pytest.raises(TimeoutError):
        extract_fields(_parsed(GOOD_PAGES), llm, NOW)


def test_clean_extraction_returns_no_problems():
    llm = FakeLlm(GOOD_PAYLOAD)
    extraction, problems = extract_fields(_parsed(GOOD_PAGES), llm, NOW)
    assert problems == []
    assert extraction.emd_amount_inr.value == 50000


def test_ungrounded_span_is_reported_not_raised():
    payload = dict(GOOD_PAYLOAD)
    payload["emd_amount_inr"] = _field("1", "EMD: Rs 1")
    llm = FakeLlm(payload)
    _, problems = extract_fields(_parsed(GOOD_PAGES), llm, NOW)
    assert any("emd_amount_inr span" in p for p in problems)


def test_prompt_gets_the_full_document_text():
    llm = FakeLlm(GOOD_PAYLOAD)
    extract_fields(_parsed({1: "hello world"}), llm, NOW)
    assert "hello world" in llm.last_messages[-1]["content"]


def test_run_extraction_persists_a_row(session):
    tender = _tender(source="gem", source_id="9", title="t", raw_url="u", content_hash="h1")
    session.add(tender)
    session.commit()
    result = run_extraction(
        session,
        tender,
        [DocumentPayload(data=GOOD_TEXT, url="a")],
        FakeLlm(GOOD_PAYLOAD),
    )
    assert result.status == "ok", result.problems
    rows = session.query(TenderExtraction).all()
    assert len(rows) == 1
    assert rows[0].tender_id == tender.id
    assert rows[0].overall_conf is not None


def test_run_extraction_marks_needs_review_on_a_problem(session):
    tender = _tender(source="gem", source_id="10", title="t", raw_url="u", content_hash="h2")
    session.add(tender)
    session.commit()
    past = (NOW - timedelta(days=5)).isoformat()
    payload = dict(GOOD_PAYLOAD)
    payload["bid_end_datetime"] = _field(past, "Bid End Date: 20-Dec-2026 18:00")
    result = run_extraction(
        session, tender, [DocumentPayload(data=GOOD_TEXT, url="a")], FakeLlm(payload)
    )
    assert result.status == "needs_review"
    assert session.query(TenderExtraction).one().status == "needs_review"


def test_rerun_updates_the_same_row_instead_of_duplicating(session):
    tender = _tender(source="gem", source_id="11", title="t", raw_url="u", content_hash="h3")
    session.add(tender)
    session.commit()
    for _ in range(2):
        run_extraction(session, tender, [DocumentPayload(data=GOOD_TEXT, url="a")], FakeLlm(GOOD_PAYLOAD))
    assert session.query(TenderExtraction).count() == 1
