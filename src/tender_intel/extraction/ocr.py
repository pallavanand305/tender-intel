"""OCR for scanned tender PDFs. The text layer is always tried first; this is the
fallback parse_documents calls when a document has no usable text."""

from __future__ import annotations

import io

import structlog

from tender_intel.config import get_settings

log = structlog.get_logger(__name__)

OCR_DPI = 200


class NoOcr:
    """Default provider: refuses to invent text. A scanned document stays unreadable
    and lands in the review queue instead of being extracted from nothing."""

    def text_for_pdf(self, data: bytes) -> dict[int, str]:
        raise RuntimeError("no OCR provider configured (set TI_OCR_PROVIDER=tesseract)")


class TesseractOcr:
    def __init__(self, dpi: int = OCR_DPI) -> None:
        self.dpi = dpi

    def text_for_pdf(self, data: bytes) -> dict[int, str]:
        import fitz
        import pytesseract
        from PIL import Image

        pages: dict[int, str] = {}
        with fitz.open(stream=data, filetype="pdf") as doc:
            for index, page in enumerate(doc):
                pix = page.get_pixmap(dpi=self.dpi)
                image = Image.open(io.BytesIO(pix.tobytes("png")))
                pages[index + 1] = pytesseract.image_to_string(image)
        return pages


def default_ocr():
    provider = get_settings().ocr_provider
    if provider == "tesseract":
        return TesseractOcr()
    if provider == "none":
        return NoOcr()
    raise ValueError(f"unknown TI_OCR_PROVIDER: {provider}")
