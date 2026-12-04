from app.adapters.evidence import MAX_EVIDENCE_QUOTE_CHARS, verify_evidence
from app.adapters.pdf import PageText

PAGES = (
    PageText(page_number=1, text="Invoice No: INV-1042\nVendor: Cafe\u0301   Supplies\nSubtotal: 1000.00"),
    PageText(page_number=2, text="Tax: 180.00\nTotal Amount: 1,180.00"),
)


def test_verify_evidence_null_when_no_evidence_supplied() -> None:
    assert verify_evidence(None, None, PAGES) is None


def test_verify_evidence_matches_exact_whitespace_and_nfc_unicode() -> None:
    assert verify_evidence(1, "Invoice No: INV-1042", PAGES) is True
    # Whitespace collapse + composed vs decomposed Unicode
    assert verify_evidence(1, "Vendor: Caf\u00e9 Supplies", PAGES) is True
    # Page-two match
    assert verify_evidence(2, "Total Amount: 1,180.00", PAGES) is True


def test_verify_evidence_rejects_wrong_page_partial_missing_and_pathological() -> None:
    # Quote exists on page 2, claimed on page 1
    assert verify_evidence(1, "Total Amount: 1,180.00", PAGES) is False
    # Partial evidence
    assert verify_evidence(1, None, PAGES) is False
    assert verify_evidence(None, "Invoice No: INV-1042", PAGES) is False
    # Out-of-range or bool page
    assert verify_evidence(0, "Invoice No: INV-1042", PAGES) is False
    assert verify_evidence(3, "Invoice No: INV-1042", PAGES) is False
    assert verify_evidence(True, "Invoice No: INV-1042", PAGES) is False  # type: ignore[arg-type]
    # Blank or non-existent quote
    assert verify_evidence(1, "   \n\t ", PAGES) is False
    assert verify_evidence(1, "Total Amount: 9999.00", PAGES) is False
    # Oversized quote
    assert verify_evidence(1, "x" * (MAX_EVIDENCE_QUOTE_CHARS + 1), PAGES) is False
