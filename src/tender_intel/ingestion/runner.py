from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from tender_intel.ingestion.base import TenderStub
from tender_intel.ingestion.gem import content_hash
from tender_intel.models import Tender

log = structlog.get_logger(__name__)

# India has no DST, so a fixed offset is exact. Portal timestamps are local IST.
IST = timezone(timedelta(hours=5, minutes=30))


class IngestionRunner:
    """Dedup + upsert stage. Idempotent: running twice with the same stubs is a no-op.
    Returns the tenders whose content changed and therefore need (re-)extraction."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def known_source_ids(self, source: str | None = None) -> set[tuple[str, str]]:
        """(source, source_id) pairs already stored. Keyed by the pair, not by id alone:
        different portals can and do mint the same id string."""
        stmt = select(Tender.source, Tender.source_id)
        if source is not None:
            stmt = stmt.where(Tender.source == source)
        return {(row.source, row.source_id) for row in self.session.execute(stmt)}

    def upsert(self, stubs: list[TenderStub]) -> list[Tender]:
        changed: list[Tender] = []
        seen: set[tuple[str, str]] = set()
        for stub in stubs:
            key = (stub.source, stub.source_id)
            if key in seen:
                continue
            seen.add(key)
            existing = self.session.scalar(
                select(Tender).where(
                    Tender.source == stub.source, Tender.source_id == stub.source_id
                )
            )
            # Listing stubs carry no document hashes; the parse stage re-hashes with
            # the real documents, so a hash built here must never claim to include them.
            new_hash = content_hash(stub, [])
            if existing is None:
                tender = Tender(
                    source=stub.source,
                    source_id=stub.source_id,
                    title=stub.title,
                    department=stub.department,
                    category=stub.category,
                    state=stub.state,
                    deadline=_parse_datetime(stub.deadline),
                    tender_value_inr=_parse_amount(stub.tender_value_inr),
                    raw_url=stub.raw_url,
                    doc_hashes=[],
                    content_hash=new_hash,
                )
                self.session.add(tender)
                changed.append(tender)
            elif existing.content_hash != new_hash:
                existing.title = stub.title
                existing.department = stub.department
                existing.category = stub.category
                existing.state = stub.state
                existing.raw_url = stub.raw_url
                # Portal listing values win only when the listing actually provided one;
                # a null stub field must not erase a deadline extracted from the PDF.
                existing.deadline = _parse_datetime(stub.deadline) or existing.deadline
                existing.tender_value_inr = (
                    _parse_amount(stub.tender_value_inr) or existing.tender_value_inr
                )
                existing.content_hash = new_hash
                existing.status = "amended"
                changed.append(existing)
            else:
                log.debug("tender_unchanged", source_id=stub.source_id)
        self.session.commit()
        return changed

    def today(self) -> date:
        return date.today()


def _parse_datetime(raw: str | None) -> datetime | None:
    """Portal date strings are unvalidated; a bad one must not abort the whole crawl."""
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        log.warning("unparseable_deadline", raw=raw)
        return None
    # Everything downstream compares against timezone-aware UTC (validators, digests).
    if value.tzinfo is None:
        value = value.replace(tzinfo=IST)
    return value


def _parse_amount(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    try:
        return Decimal(raw.replace(",", "").strip())
    except InvalidOperation:
        log.warning("unparseable_tender_value", raw=raw)
        return None
