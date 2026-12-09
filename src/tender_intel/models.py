from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from tender_intel.db import Base


class AdapterState(Base):
    """Per-portal crawl cursor. One row per source keeps a resume across worker restarts
    and hosts: the listing snapshot detects pages shifted by a deleted bid."""

    __tablename__ = "adapter_state"

    source: Mapped[str] = mapped_column(String(40), primary_key=True)
    cursor: Mapped[str | None] = mapped_column(String(40))
    last_listing: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class Tender(Base):
    __tablename__ = "tenders"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_tender_identity"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str | None] = mapped_column(String(60))
    # Source-of-truth listing fields; only extraction can fill them for the first time
    # (see extraction/pipeline.py), never overwrite a value already set.
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tender_value_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2))
    raw_url: Mapped[str] = mapped_column(Text, nullable=False)
    doc_hashes: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenderExtraction(Base):
    __tablename__ = "tender_extractions"
    __table_args__ = (
        UniqueConstraint("tender_id", "content_hash", "schema_version", name="uq_extraction_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(40), nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)
    overall_conf: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok|needs_review|failed
    review_notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # The Django login that owns this tenant; unique so two sign-ups can't share one.
    owner_username: Mapped[str | None] = mapped_column(String(150), unique=True)
    gstin: Mapped[str | None] = mapped_column(String(15))
    udyam_no: Mapped[str | None] = mapped_column(String(40))
    annual_turnover_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2))
    turnover_fy_end: Mapped[date | None] = mapped_column(Date)
    years_in_business: Mapped[int | None] = mapped_column(Integer)
    certifications: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    categories: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)
    service_states: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, default=list)


class CompanyDocument(Base):
    __tablename__ = "company_documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    doc_type: Mapped[str] = mapped_column(String(40), nullable=False)
    s3_key: Mapped[str] = mapped_column(Text, nullable=False)
    issued_on: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    extracted: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class AlertDelivery(Base):
    """One row per (company, tender, extraction, channel, day): the unique key is the
    idempotency guarantee, so a retried digest cannot mail the same tender twice."""

    __tablename__ = "alert_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "tender_id", "extraction_id", "channel", "digest_date",
            name="uq_alert_delivery",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False, index=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), nullable=False)
    extraction_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    digest_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    provider_id: Mapped[str | None] = mapped_column(String(120))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class Match(Base):
    __tablename__ = "matches"

    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), primary_key=True)
    match_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    verdict: Mapped[str] = mapped_column(String(24), nullable=False)
    gaps: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
