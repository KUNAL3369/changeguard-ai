import hashlib
import json
import re
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from pypdf import PdfReader

from sample_data.generate_invoices import (
    FOOTER,
    SEED,
    display_date,
    display_money,
    generate_invoices,
    invoice_cases,
)

_DATA = Path(__file__).resolve().parents[1] / "sample_data"
_EXPECTED_KEYS = {
    "invoice_number",
    "vendor_name",
    "invoice_date",
    "currency",
    "subtotal",
    "tax_amount",
    "total_amount",
}
_MONEY = re.compile(r"\d+\.\d{2}")


def _ground_truth() -> dict[str, object]:
    return json.loads((_DATA / "ground_truth.json").read_text(encoding="utf-8"))


def _pdf_files(directory: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (directory / "pdfs").glob("*.pdf")
    }


def test_ground_truth_has_25_unique_balanced_cases() -> None:
    data = _ground_truth()
    cases = data["cases"]
    assert data["dataset"] == {
        "synthetic": True,
        "seed": SEED,
        "generator": "backend/sample_data/generate_invoices.py",
        "case_count": 25,
    }
    assert [case["name"] for case in cases] == [f"inv-{n:03d}" for n in range(1, 26)]
    assert Counter(case["layout"] for case in cases) == dict.fromkeys("ABCDE", 5)
    assert Counter(case["tags"][0] for case in cases) == {"normal": 20, "hard": 5}

    for case in cases:
        assert case["file"] == f"pdfs/{case['name']}.pdf"
        assert (_DATA / case["file"]).is_file()
        assert set(case["expected"]) == _EXPECTED_KEYS
        expected = case["expected"]
        parsed_date = date.fromisoformat(expected["invoice_date"])
        assert parsed_date.isoformat() == expected["invoice_date"]
        assert date(2025, 1, 1) <= parsed_date <= date(2026, 12, 31)
        subtotal, tax, total = (expected[key] for key in ("subtotal", "tax_amount", "total_amount"))
        assert _MONEY.fullmatch(subtotal) and _MONEY.fullmatch(total)
        assert (tax is None) == ("tax_free" in case["tags"])
        if tax is not None:
            assert _MONEY.fullmatch(tax)
        assert Decimal(subtotal) + Decimal(tax or "0") == Decimal(total)


def test_every_pdf_has_labeled_text_and_expected_identifiers_and_amounts() -> None:
    for case in _ground_truth()["cases"]:
        path = _DATA / case["file"]
        assert path.read_bytes().startswith(b"%PDF")
        pdf = PdfReader(path, strict=True)
        assert len(pdf.pages) >= (2 if case["layout"] == "E" else 1)
        assert "/CreationDate" not in pdf.metadata
        assert "/ModDate" not in pdf.metadata
        assert "/ID" not in pdf.trailer
        pages = [page.extract_text() for page in pdf.pages]
        assert all(FOOTER in text for text in pages)
        text = " ".join(" ".join(pages).split())
        expected = case["expected"]
        assert expected["invoice_number"] in text
        assert " ".join(expected["vendor_name"].split()) in text
        assert expected["total_amount"] in text.replace(",", "").replace(" ", "")
        if case["layout"] == "E":
            assert "Invoice total\n" not in pages[0]
            assert "Invoice total" in pages[1]


def test_two_runs_reproduce_pdf_hashes_and_the_committed_ground_truth(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    generate_invoices(first)
    generate_invoices(second)

    first_hashes = _pdf_files(first)
    assert len(first_hashes) == 25
    assert first_hashes == _pdf_files(second)
    assert (first / "ground_truth.json").read_bytes() == (second / "ground_truth.json").read_bytes()
    assert (first / "ground_truth.json").read_bytes() == (_DATA / "ground_truth.json").read_bytes()


def test_dataset_meets_every_variation_minimum() -> None:
    invoices = invoice_cases()
    cases = _ground_truth()["cases"]
    assert {item.date_style for item in invoices} == {"iso", "day_month", "month_day", "slash"}
    assert sum(item.date_style == "slash" for item in invoices) >= 4
    assert all(
        sum(item.currency == currency for item in invoices) >= 3
        for currency in ("USD", "EUR", "GBP", "INR")
    )
    assert sum(item.tax is None for item in invoices) >= 3
    assert sum(item.has_po for item in invoices) >= 6
    assert sum("," in display_money(item.total, item.grouping) for item in invoices) >= 5
    assert sum(item.currency == "INR" and item.grouping == "indian" for item in invoices) >= 2
    assert (
        sum(
            item.tax_rate is not None and item.subtotal * item.tax_rate != item.tax
            for item in invoices
        )
        >= 3
    )
    assert {item.vendor.split()[-1] for item in invoices} >= {"Ltd.", "LLC", "Inc.", "Ltd"}
    assert Counter(item.hard_tag for item in invoices if item.hard_tag) == {
        "competing_totals": 2,
        "lookalike_identifiers": 1,
        "totals_on_page_two": 1,
        "noisy_text_order": 1,
    }

    for invoice, case in zip(invoices, cases, strict=True):
        pdf = PdfReader(_DATA / case["file"])
        text = "\n".join(page.extract_text() for page in pdf.pages)
        assert f"Invoice date: {display_date(invoice)}" in text
        assert f"Currency: {invoice.currency_display}" in text
        assert ("Purchase order:" in text) == invoice.has_po
        tax_rows = [
            amount
            for page in pdf.pages
            for amount in re.findall(
                r"^[^\S\r\n]*Tax\s+([0-9][0-9,]*\.[0-9]{2})[^\S\r\n]*\r?$",
                page.extract_text(),
                flags=re.MULTILINE,
            )
        ]
        expected_tax = case["expected"]["tax_amount"]
        expected_rows = (
            [] if expected_tax is None else [display_money(Decimal(expected_tax), invoice.grouping)]
        )
        assert tax_rows == expected_rows, invoice.name
        assert display_money(invoice.total, invoice.grouping) in text
        if invoice.tax_rate is not None:
            rounded_tax = (invoice.subtotal * invoice.tax_rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            assert Decimal(case["expected"]["tax_amount"]) == rounded_tax
        if invoice.grouping == "indian":
            assert re.fullmatch(
                r"\d{1,2},\d{2},\d{3}\.\d{2}", display_money(invoice.total, "indian")
            )
        if invoice.hard_tag == "competing_totals":
            assert all(
                marker in text
                for marker in ("Total before tax", "Amount due", "Balance carried forward")
            )
        elif invoice.hard_tag == "lookalike_identifiers":
            assert "Reference: REF-" in text and "Order: ORD-" in text
        elif invoice.hard_tag == "totals_on_page_two":
            assert "Subtotal" not in pdf.pages[0].extract_text()
            assert "Subtotal" in pdf.pages[1].extract_text()
        elif invoice.hard_tag == "noisy_text_order":
            assert text.index("Invoice total") < text.index("Purchase invoice")

    for currency in ("USD", "EUR", "GBP", "INR"):
        displays = {item.currency_display for item in invoices if item.currency == currency}
        assert currency in displays and len(displays) == 2
