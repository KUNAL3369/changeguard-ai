"""Deterministic PDF selectable-text extraction adapter using pypdf."""

from dataclasses import dataclass
from io import BytesIO
from typing import Protocol

from pypdf import PdfReader
from pypdf.errors import PdfReadError

DEFAULT_MAX_PDF_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_PDF_PAGES = 50
DEFAULT_MAX_EXTRACTED_CHARS = 500_000


class PdfExtractionError(Exception):
    """Raised when a PDF cannot be safely or deterministically extracted."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True, slots=True)
class PageText:
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    pages: tuple[PageText, ...]
    page_count: int
    total_chars: int


class PdfTextExtractor(Protocol):
    def extract_pages(self, pdf_bytes: bytes) -> ExtractedDocument: ...


class PypdfTextExtractor:
    """Page-preserving selectable-text extractor backed by pypdf (no OCR)."""

    def __init__(
        self,
        *,
        max_bytes: int = DEFAULT_MAX_PDF_BYTES,
        max_pages: int = DEFAULT_MAX_PDF_PAGES,
        max_total_chars: int = DEFAULT_MAX_EXTRACTED_CHARS,
    ) -> None:
        self.max_bytes = max_bytes
        self.max_pages = max_pages
        self.max_total_chars = max_total_chars

    def extract_pages(self, pdf_bytes: bytes) -> ExtractedDocument:
        if not isinstance(pdf_bytes, bytes) or not pdf_bytes:
            raise PdfExtractionError("malformed_pdf", "PDF payload is empty")
        if len(pdf_bytes) > self.max_bytes:
            raise PdfExtractionError("pdf_too_large", "PDF exceeds maximum byte limit")
        if not pdf_bytes.startswith(b"%PDF"):
            raise PdfExtractionError("invalid_pdf", "File is not a valid PDF header")

        try:
            reader = PdfReader(BytesIO(pdf_bytes), strict=False)
            if reader.is_encrypted:
                raise PdfExtractionError("encrypted_pdf", "Encrypted PDFs are not supported")
            num_pages = len(reader.pages)
        except PdfExtractionError:
            raise
        except (PdfReadError, ValueError, TypeError, OSError, RecursionError) as exc:
            raise PdfExtractionError("malformed_pdf", "PDF structure is unreadable") from exc

        if num_pages < 1:
            raise PdfExtractionError("malformed_pdf", "PDF contains no pages")
        if num_pages > self.max_pages:
            raise PdfExtractionError("page_limit_exceeded", "PDF exceeds maximum page limit")

        pages: list[PageText] = []
        total_chars = 0
        for idx, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception as exc:
                raise PdfExtractionError(
                    "malformed_pdf", f"Failed to extract text on page {idx}"
                ) from exc
            total_chars += len(text)
            if total_chars > self.max_total_chars:
                raise PdfExtractionError(
                    "text_limit_exceeded", "Extracted PDF text exceeds character budget"
                )
            pages.append(PageText(page_number=idx, text=text))

        if all(not p.text.strip() for p in pages):
            raise PdfExtractionError(
                "no_text_layer", "PDF contains no selectable text layer (OCR is not supported)"
            )

        return ExtractedDocument(
            pages=tuple(pages),
            page_count=num_pages,
            total_chars=total_chars,
        )
