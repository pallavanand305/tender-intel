from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import structlog
from pydantic import ValidationError
from sqlalchemy.orm import Session

from tender_intel.config import get_settings
from tender_intel.extraction.gem_prompt import build_messages
from tender_intel.extraction.parse import ParsedDocument, parse_pdf
from tender_intel.extraction.pipeline import PipelineResult, persist, validate_extraction
from tender_intel.extraction.schema import TenderExtraction as ExtractedFields
from tender_intel.ingestion.gem import doc_hash
from tender_intel.models import Tender

log = structlog.get_logger(__name__)


class LlmClient(Protocol):
    def complete_json(self, messages: list[dict[str, str]]) -> str: ...


class Ocr(Protocol):
    def text_for_pdf(self, data: bytes) -> dict[int, str]: ...


@dataclass
class DocumentPayload:
    data: bytes
    url: str = ""


class ExtractError(RuntimeError):
    """The LLM output could not be turned into a trustworthy extraction."""


def download_documents(
    tender: Tender,
    anchors: list[str],
    fetch: Callable[[str], bytes],
) -> list[DocumentPayload]:
    """Fetch each document anchor, skipping (not failing on) ones that error.
    A single dead link on a tender must not lose the other documents."""
    out: list[DocumentPayload] = []
    for url in anchors:
        try:
            out.append(DocumentPayload(data=fetch(url), url=url))
        except Exception as exc:  # noqa: BLE001 - one bad document is not fatal
            log.warning("document_fetch_failed", tender_id=tender.id, url=url, error=str(exc))
    if not out:
        raise ExtractError(f"no downloadable documents for tender {tender.id}")
    return out


def parse_documents(docs: list[DocumentPayload], ocr: Ocr | None = None) -> ParsedDocument:
    """Text layer first; OCR only for documents flagged as scanned. Page numbers are
    shifted so a merged document keeps a unique, cited page per source page."""
    merged: dict[int, str] = {}
    offset = 0
    for doc in docs:
        parsed = parse_pdf(doc.data)
        if parsed.scanned:
            if ocr is None:
                log.warning("scanned_document_without_ocr", url=doc.url)
                continue
            parsed = ParsedDocument(pages=ocr.text_for_pdf(doc.data), scanned=True)
        for page, text in parsed.pages.items():
            merged[offset + page] = text
        offset += max(parsed.pages) if parsed.pages else 0
    if not merged:
        raise ExtractError("no readable pages; every document was scanned and no OCR ran")
    return ParsedDocument(pages=merged, scanned=False)


def extract_fields(
    parsed: ParsedDocument, llm: LlmClient, now: datetime | None = None
) -> tuple[ExtractedFields, list[str]]:
    """One LLM call per tender over the full text, then the shared validators.
    Persistence is the caller's job because it needs the tender row and a session."""
    raw = llm.complete_json(build_messages(parsed.text))
    try:
        extraction = ExtractedFields.model_validate_json(raw)
    except ValidationError as exc:
        raise ExtractError(f"LLM output failed schema validation: {exc}") from exc
    problems = validate_extraction(extraction, parsed.pages, now or datetime.now(UTC))
    return extraction, problems


def run_extraction(
    session: Session,
    tender: Tender,
    docs: list[DocumentPayload],
    llm: LlmClient,
    ocr: Ocr | None = None,
) -> PipelineResult:
    parsed = parse_documents(docs, ocr)
    extraction, problems = extract_fields(parsed, llm)
    return persist(
        session,
        tender,
        extraction,
        problems,
        model=get_settings().llm_model,
        doc_hashes=[doc_hash(d.data) for d in docs],
    )
