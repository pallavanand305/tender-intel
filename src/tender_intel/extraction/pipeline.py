from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from tender_intel.config import get_settings
from tender_intel.extraction import validators
from tender_intel.extraction.gem_prompt import PROMPT_VERSION, build_messages  # noqa: F401
from tender_intel.extraction.schema import Field_
from tender_intel.extraction.schema import TenderExtraction as ExtractedFields
from tender_intel.models import Tender, TenderExtraction

log = structlog.get_logger(__name__)


@dataclass
class PipelineResult:
    status: str
    problems: list[str] = field(default_factory=list)
    extraction_id: int | None = None


def validate_extraction(
    extraction: ExtractedFields, pages: dict[int, str], now: datetime
) -> list[str]:
    """Runs the validators from EXTRACTION_SCHEMA.md. Returns human-readable problems;
    empty list means the extraction is trustworthy enough to show users."""
    if now.tzinfo is None:
        raise ValueError("validate_extraction needs a timezone-aware `now`")
    problems: list[str] = []

    # Each field carries its own span; a span must be a literal substring of the page it
    # claims to come from, otherwise the citation we show the user is fabricated.
    for name in _SPAN_FIELDS:
        field = getattr(extraction, name, None)
        if field is None:
            continue
        problems += _check_grounding(name, field, pages)

    document_text = _all_text(pages)
    for i, doc in enumerate(extraction.required_documents):
        if not validators.span_is_grounded(doc.name, document_text):
            problems.append(f"required_documents[{i}].name not found anywhere in the document")
    for i, clause in enumerate(extraction.penalty_clauses):
        if not validators.span_is_grounded(clause.text, document_text):
            problems.append(f"penalty_clauses[{i}].text not found anywhere in the document")
    for i, exemption in enumerate(extraction.emd_exemptions):
        if not validators.span_is_grounded(exemption, document_text):
            problems.append(f"emd_exemptions[{i}] '{exemption}' not found in the document")

    problems += validators.check_deadline(extraction.bid_end_datetime.value, now)
    emd = extraction.emd_amount_inr.value if extraction.emd_amount_inr else None
    problems += validators.check_emd(emd, extraction.tender_value_inr.value if extraction.tender_value_inr else None)
    tr = extraction.turnover_requirement
    problems += validators.check_turnover(tr.amount_inr, tr.years)
    if extraction.oem_authorisation is not None:
        problems += validators.check_oem(
            extraction.oem_authorisation.required, extraction.oem_authorisation.scope or ""
        )
    problems += validators.check_exemptions(
        extraction.emd_exemptions, _all_text(pages)
    )
    if not extraction.required_documents:
        problems.append("no required documents extracted")
    return problems


_SPAN_FIELDS = (
    "tender_ref",
    "title",
    "department",
    "bid_end_datetime",
    "bid_opening_datetime",
    "tender_value_inr",
    "emd_amount_inr",
)


def _check_grounding(name: str, field: Field_, pages: dict[int, str]) -> list[str]:
    page_text = pages.get(field.page)
    if page_text is None:
        return [f"{name} cites page {field.page}, which does not exist ({len(pages)} pages)"]
    if not validators.span_is_grounded(field.span, page_text):
        return [f"{name} span not found on page {field.page}"]
    return []


def _all_text(pages: dict[int, str]) -> str:
    return "\n".join(pages[p] for p in sorted(pages))


def persist(
    session: Session,
    tender: Tender,
    extraction: TenderExtraction,
    problems: list[str],
    model: str,
    doc_hashes: list[str] | None = None,
) -> PipelineResult:
    settings = get_settings()
    # An extraction with any problem is shown as "needs review", never as fact.
    status = "ok" if not problems else "needs_review"
    # Never invent confidence: an extraction with no per-field confidences is unknown,
    # not perfect.
    confidences = [f.confidence for f in _fields(extraction) if f is not None]
    overall_conf = min(confidences) if confidences else None
    row = TenderExtraction(
        tender_id=tender.id,
        content_hash=tender.content_hash,
        schema_version=settings.schema_version,
        fields=extraction.model_dump(mode="json"),
        overall_conf=overall_conf,
        model=model,
        prompt_version=PROMPT_VERSION,
        status=status,
        review_notes="\n".join(problems) or None,
    )
    existing = session.scalar(
        select(TenderExtraction).where(
            TenderExtraction.tender_id == tender.id,
            TenderExtraction.content_hash == tender.content_hash,
            TenderExtraction.schema_version == settings.schema_version,
        )
    )
    if existing is None:
        session.add(row)
    else:
        existing.fields = row.fields
        existing.status = row.status
        existing.review_notes = row.review_notes
        existing.model = row.model
        existing.prompt_version = row.prompt_version
        existing.overall_conf = row.overall_conf
        row = existing

    if status == "ok":
        # Only ok extractions may fill a blank authoritative field, never overwrite one:
        # the listing is the source of truth once it has given us a value.
        if tender.deadline is None:
            tender.deadline = extraction.bid_end_datetime.value
        if tender.tender_value_inr is None and extraction.tender_value_inr is not None:
            tender.tender_value_inr = extraction.tender_value_inr.value
    if doc_hashes != tender.doc_hashes:
        tender.doc_hashes = sorted(doc_hashes)

    session.commit()
    return PipelineResult(status=status, problems=problems, extraction_id=row.id)


def _fields(extraction: ExtractedFields) -> list[Field_ | None]:
    return [
        extraction.title,
        extraction.bid_end_datetime,
        extraction.emd_amount_inr,
        extraction.tender_value_inr,
        extraction.department,
    ]


def now_utc() -> datetime:
    return datetime.now(UTC)
