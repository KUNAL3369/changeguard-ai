"""Deterministic quote-and-page evidence verification."""

import unicodedata
from collections.abc import Sequence

from app.adapters.pdf import PageText

MAX_EVIDENCE_QUOTE_CHARS = 2000


def _normalize_for_match(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def verify_evidence(
    page: int | None,
    quote: str | None,
    pages: Sequence[PageText],
) -> bool | None:
    """Verify whether a model-supplied quote appears on the claimed 1-based page.

    Returns:
        None: when neither page nor quote was supplied.
        True: when both are valid and normalized quote occurs in the claimed page's text.
        False: when evidence is partial, out of range, blank, or not found on that page.
    """
    if page is None and quote is None:
        return None
    if isinstance(page, bool) or not isinstance(page, int) or page < 1 or page > len(pages):
        return False
    if not isinstance(quote, str) or len(quote) > MAX_EVIDENCE_QUOTE_CHARS:
        return False

    normalized_quote = _normalize_for_match(quote)
    if not normalized_quote:
        return False

    target_page = next((p for p in pages if p.page_number == page), None)
    if target_page is None:
        return False

    normalized_page = _normalize_for_match(target_page.text)
    return normalized_quote in normalized_page
