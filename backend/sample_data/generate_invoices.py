"""Generate the 25 synthetic ChangeGuard invoice fixtures."""

import argparse
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

SEED = 20260101
FOOTER = "SYNTHETIC SAMPLE - NOT A REAL INVOICE"
_CENT = Decimal("0.01")
_CURRENCIES = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "Rs."}
_DATE_STYLES = ("iso", "day_month", "month_day", "slash")
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_VENDORS = (
    "Alder Kestrel Ltd.",
    "Brindle Lantern LLC",
    "Cinder Spruce Inc.",
    "Dovetail Juniper Pvt Ltd",
    "Ember Quill Supply Ltd.",
    "Foxglove Loom LLC",
    "Granite Tern Works Inc.",
    "Hollow Reed Tools Pvt Ltd",
)
_HARD_CASES = {
    4: "competing_totals",
    8: "lookalike_identifiers",
    14: "competing_totals",
    19: "noisy_text_order",
    22: "totals_on_page_two",
}


@dataclass(frozen=True, slots=True)
class Invoice:
    index: int
    layout: str
    vendor: str
    invoice_date: date
    date_style: str
    currency: str
    currency_display: str
    grouping: str
    subtotal: Decimal
    tax_rate: Decimal | None
    has_po: bool
    hard_tag: str | None

    @property
    def name(self) -> str:
        return f"inv-{self.index:03d}"

    @property
    def number(self) -> str:
        return f"INV-{1041 + self.index}"

    @property
    def tax(self) -> Decimal | None:
        if self.tax_rate is None:
            return None
        return (self.subtotal * self.tax_rate).quantize(_CENT, rounding=ROUND_HALF_UP)

    @property
    def total(self) -> Decimal:
        return self.subtotal + (self.tax or Decimal("0"))


def invoice_cases() -> tuple[Invoice, ...]:
    rng = random.Random(SEED)
    cases = []
    for index in range(1, 26):
        position = index - 1
        currency = tuple(_CURRENCIES)[position % len(_CURRENCIES)]
        grouping = "plain" if index % 3 == 1 else "western"
        subtotal = Decimal(rng.randint(1050, 8700)) + Decimal("0.47")
        if index in (12, 20):
            grouping = "indian"
            subtotal += Decimal("118000.00")
        tax_rate = Decimal("0.0825") if index in (3, 9, 13, 17, 23) else Decimal("0.18")

        cases.append(
            Invoice(
                index=index,
                layout="ABCDE"[position // 5],
                vendor=_VENDORS[position % len(_VENDORS)],
                invoice_date=date(2025, 1, 1) + timedelta(days=rng.randrange(730)),
                date_style=_DATE_STYLES[position % len(_DATE_STYLES)],
                currency=currency,
                currency_display=_CURRENCIES[currency] if position // 4 % 2 == 0 else currency,
                grouping=grouping,
                subtotal=subtotal,
                tax_rate=None if index in (5, 10, 18, 25) else tax_rate,
                has_po=index % 3 == 0 or index == 8,
                hard_tag=_HARD_CASES.get(index),
            )
        )
    return tuple(cases)


def display_date(invoice: Invoice) -> str:
    value = invoice.invoice_date
    month = _MONTH_NAMES[value.month - 1]
    match invoice.date_style:
        case "day_month":
            return f"{value.day} {month[:3]} {value.year}"
        case "month_day":
            return f"{month} {value.day}, {value.year}"
        case "slash":
            return f"{value.day:02d}/{value.month:02d}/{value.year}"
        case _:
            return value.isoformat()


def display_money(amount: Decimal, grouping: str) -> str:
    if grouping == "western":
        return f"{amount:,.2f}"
    text = f"{amount:.2f}"
    integer, fraction = text.split(".")
    if grouping != "indian" or len(integer) <= 3:
        return text
    head, tail = integer[:-3], integer[-3:]
    groups = [tail]
    while head:
        groups.append(head[-2:])
        head = head[:-2]
    return f"{','.join(reversed(groups))}.{fraction}"


def _text(
    canvas: Canvas, x: int, y: int, value: str, *, size: int = 11, bold: bool = False
) -> None:
    canvas.setFillColorRGB(0.11, 0.16, 0.21)
    canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    canvas.drawString(x, y, value)


def _rule(canvas: Canvas, y: int) -> None:
    canvas.setStrokeColorRGB(0.66, 0.72, 0.75)
    canvas.line(48, y, 564, y)


def _footer(canvas: Canvas, page: int) -> None:
    _rule(canvas, 53)
    _text(canvas, 48, 35, FOOTER, size=9, bold=True)
    canvas.drawRightString(564, 35, f"Page {page}")


def _currency(canvas: Canvas, invoice: Invoice, x: int, y: int) -> None:
    _text(canvas, x, y, f"Currency: {invoice.currency_display}")
    if invoice.currency_display != "Rs.":
        return

    # Helvetica supplies the searchable Rs. form. Draw the rupee symbol alongside it.
    mark = canvas.beginPath()
    x += 68
    mark.moveTo(x, y + 10)
    mark.lineTo(x + 9, y + 10)
    mark.moveTo(x, y + 7)
    mark.lineTo(x + 9, y + 7)
    mark.moveTo(x + 2, y + 10)
    mark.curveTo(x + 8, y + 10, x + 8, y + 4, x + 1, y + 4)
    mark.lineTo(x + 8, y - 1)
    canvas.setStrokeColorRGB(0.11, 0.16, 0.21)
    canvas.drawPath(mark)


def _details(canvas: Canvas, invoice: Invoice, x: int, y: int) -> None:
    _text(canvas, x, y, f"Invoice number: {invoice.number}", bold=True)
    _text(canvas, x, y - 20, f"Invoice date: {display_date(invoice)}")
    _currency(canvas, invoice, x, y - 40)
    if invoice.has_po:
        _text(canvas, x, y - 60, f"Purchase order: PO-{1040 + invoice.index}")
    if invoice.hard_tag == "lookalike_identifiers":
        _text(canvas, x + 233, y, f"Reference: REF-{1041 + invoice.index}")
        _text(canvas, x + 233, y - 20, f"Order: ORD-{1042 + invoice.index}")


def _line_items(canvas: Canvas, invoice: Invoice, y: int, *, detailed: bool) -> int:
    _rule(canvas, y + 16)
    _text(canvas, 48, y, "Description", size=10, bold=True)
    _text(canvas, 356, y, "Units", size=10, bold=True)
    canvas.drawRightString(564, y, "Amount")
    _rule(canvas, y - 9)

    descriptions = ("Tooling supply", "Workshop materials", "Packing", "Delivery")
    descriptions = descriptions if detailed else descriptions[:2]
    regular_line = (invoice.subtotal / len(descriptions)).quantize(_CENT, rounding=ROUND_HALF_UP)
    for index, description in enumerate(descriptions):
        y -= 24
        amount = (
            invoice.subtotal - regular_line * index
            if index == len(descriptions) - 1
            else regular_line
        )
        _text(canvas, 48, y, description)
        _text(canvas, 365, y, "1")
        canvas.drawRightString(564, y, display_money(amount, invoice.grouping))
    return y - 35


def _totals(canvas: Canvas, invoice: Invoice, y: int) -> None:
    if invoice.hard_tag == "competing_totals":
        carried = Decimal("85.50")
        _text(canvas, 48, y + 8, "Account summary")
        for offset, (label, amount) in enumerate(
            (
                ("Total before tax", invoice.subtotal),
                ("Balance carried forward", carried),
                ("Amount due", invoice.total + carried),
            )
        ):
            _text(canvas, 48, y - 12 - offset * 19, label, size=9)
            canvas.drawRightString(
                240, y - 12 - offset * 19, display_money(amount, invoice.grouping)
            )

    _text(canvas, 333, y, "Subtotal")
    canvas.drawRightString(564, y, display_money(invoice.subtotal, invoice.grouping))
    tax = invoice.tax
    if tax is not None:
        y -= 22
        _text(canvas, 333, y, "Tax")
        canvas.drawRightString(564, y, display_money(tax, invoice.grouping))
    y -= 27
    canvas.setStrokeColorRGB(0.66, 0.72, 0.75)
    canvas.line(333, y + 16, 564, y + 16)
    _text(canvas, 333, y, "Invoice total", size=12, bold=True)
    canvas.drawRightString(564, y, display_money(invoice.total, invoice.grouping))


def _draw_invoice(canvas: Canvas, invoice: Invoice) -> None:
    match invoice.layout:
        case "A":
            _text(canvas, 48, 725, "Invoice", size=32, bold=True)
            _text(canvas, 48, 687, invoice.vendor, size=16, bold=True)
            _text(canvas, 48, 663, "Bill to: Silver Fern Demo Workshop")
            _details(canvas, invoice, 48, 622)
            _totals(canvas, invoice, _line_items(canvas, invoice, 537, detailed=False))
        case "B":
            canvas.setFillColorRGB(0.80, 0.88, 0.87)
            canvas.rect(48, 696, 516, 48, stroke=0, fill=1)
            _text(canvas, 64, 712, invoice.vendor, size=19, bold=True)
            _text(canvas, 48, 662, "FROM", size=9, bold=True)
            _text(canvas, 311, 662, "BILL TO", size=9, bold=True)
            _text(canvas, 48, 642, "18 Foundry Lane, Fixture District")
            _text(canvas, 311, 642, "Silver Fern Demo Workshop")
            _text(canvas, 311, 624, "24 Sample Row, Fixture District")
            _text(canvas, 48, 599, "Invoice", size=22, bold=True)
            _details(canvas, invoice, 48, 568)
            _totals(canvas, invoice, _line_items(canvas, invoice, 470, detailed=False))
        case "C":
            _text(canvas, 48, 727, "Itemized invoice", size=28, bold=True)
            _text(canvas, 48, 692, invoice.vendor, size=15, bold=True)
            _details(canvas, invoice, 48, 651)
            _totals(canvas, invoice, _line_items(canvas, invoice, 554, detailed=True))
        case "D":
            if invoice.hard_tag == "noisy_text_order":
                _totals(canvas, invoice, 486)
                _line_items(canvas, invoice, 580, detailed=False)
            _text(canvas, 48, 732, "Purchase invoice", size=19, bold=True)
            _text(canvas, 48, 707, invoice.vendor, size=13, bold=True)
            _details(canvas, invoice, 48, 680)
            if invoice.hard_tag != "noisy_text_order":
                _totals(canvas, invoice, _line_items(canvas, invoice, 580, detailed=False))
        case "E":
            _text(canvas, 48, 725, "Invoice details", size=28, bold=True)
            _text(canvas, 48, 689, invoice.vendor, size=15, bold=True)
            _details(canvas, invoice, 48, 651)
            _line_items(canvas, invoice, 552, detailed=True)
            _text(canvas, 48, 412, "Invoice totals continue on page 2.", size=10)
            _footer(canvas, 1)
            canvas.showPage()

            _text(canvas, 48, 725, "Invoice totals", size=28, bold=True)
            _text(canvas, 48, 689, invoice.vendor, size=15, bold=True)
            _text(canvas, 48, 655, f"Invoice number: {invoice.number}")
            _totals(canvas, invoice, 590)

    _footer(canvas, 2 if invoice.layout == "E" else 1)


def _write_pdf(path: Path, invoice: Invoice) -> None:
    source = BytesIO()
    canvas = Canvas(source, pagesize=letter, invariant=1)
    _draw_invoice(canvas, invoice)
    canvas.save()
    source.seek(0)

    # Carry over the drawn pages without ReportLab's date and document-ID metadata.
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(source))
    writer.add_metadata({"/Title": f"Synthetic invoice {invoice.number}"})
    with path.open("wb") as stream:
        writer.write(stream)


def generate_invoices(out: Path) -> None:
    pdfs = out / "pdfs"
    pdfs.mkdir(parents=True, exist_ok=True)
    cases = []
    for invoice in invoice_cases():
        _write_pdf(pdfs / f"{invoice.name}.pdf", invoice)
        tags = ["normal"] if invoice.hard_tag is None else ["hard", invoice.hard_tag]
        if invoice.tax is None:
            tags.append("tax_free")
        cases.append(
            {
                "name": invoice.name,
                "file": f"pdfs/{invoice.name}.pdf",
                "layout": invoice.layout,
                "tags": tags,
                "expected": {
                    "invoice_number": invoice.number,
                    "vendor_name": invoice.vendor,
                    "invoice_date": invoice.invoice_date.isoformat(),
                    "currency": invoice.currency,
                    "subtotal": f"{invoice.subtotal:.2f}",
                    "tax_amount": None if invoice.tax is None else f"{invoice.tax:.2f}",
                    "total_amount": f"{invoice.total:.2f}",
                },
            }
        )
    payload = {
        "dataset": {
            "synthetic": True,
            "seed": SEED,
            "generator": "backend/sample_data/generate_invoices.py",
            "case_count": len(cases),
        },
        "cases": cases,
    }
    (out / "ground_truth.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    generate_invoices(parser.parse_args().out)


if __name__ == "__main__":
    main()
