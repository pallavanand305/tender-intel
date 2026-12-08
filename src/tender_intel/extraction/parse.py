from __future__ import annotations

from dataclasses import dataclass

import fitz  # PyMuPDF
import structlog

log = structlog.get_logger(__name__)

SCANNED_CHARS_PER_PAGE = 100


@dataclass
class ParsedDocument:
    pages: dict[int, str]  # 1-based page number -> text
    scanned: bool

    @property
    def text(self) -> str:
        return "\n\n".join(self.pages[p] for p in sorted(self.pages))


def parse_pdf(data: bytes) -> ParsedDocument:
    """Text layer first; flags the document as scanned when most pages are empty.
    OCR itself is injected (Textract in prod) so this module has no hard deps on it.

    An empty, truncated or encrypted download is a real occurrence on these portals.
    It is returned as a scanned document so the caller can route it to OCR, rather
    than raising and losing the other documents on the same tender.
    """
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # pymupdf raises several unrelated types here
        log.warning("pdf_unreadable", error=str(exc), size=len(data))
        return ParsedDocument(pages={}, scanned=True)
    with doc:
        pages = {i + 1: page.get_text("text") for i, page in enumerate(doc)}
    if not pages:
        return ParsedDocument(pages={}, scanned=True)
    # A sparse ratio alone calls a genuinely short document "scanned" (a one-page
    # tender with 80 characters on it is readable). Scanned means there is no usable
    # text at all, so require the text layer to be effectively empty.
    sparse = sum(1 for t in pages.values() if len(t.strip()) < SCANNED_CHARS_PER_PAGE)
    total_chars = sum(len(t.strip()) for t in pages.values())
    scanned = total_chars < SCANNED_CHARS_PER_PAGE or sparse / len(pages) > 0.8
    log.info("pdf_parsed", pages=len(pages), scanned=scanned, sparse=sparse)
    return ParsedDocument(pages=pages, scanned=scanned)
