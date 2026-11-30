# Synthetic invoice fixtures

These 25 invoices are synthetic. Their vendor names, addresses, identifiers, and amounts were invented for testing. Each page carries the synthetic sample footer and has selectable text. The seven expected values for each invoice are in [ground_truth.json](ground_truth.json).

Regenerate the dataset from the backend directory using the locked development dependencies.

```powershell
uv run python sample_data/generate_invoices.py
uv run python sample_data/generate_invoices.py --out path/to/another-directory
```

The generator uses seed `20260101` and rounds taxes half-up with Decimal. It renders with ReportLab invariant mode, then writes the pages with pypdf to omit creation dates and document IDs.

| Layout | Description |
|---|---|
| A | Classic single-column invoice |
| B | Logo-style header and two-column address block |
| C | Itemized table with four line items |
| D | Compact purchase-order invoice |
| E | Two pages with invoice totals on page 2 |

Each layout has five invoices. Visible dates use ISO, abbreviated English month, full English month, and day-first slash formats. The PDFs show USD, EUR, GBP, and INR using codes and symbols, including selectable `Rs.` next to the drawn rupee symbol. Amounts include plain numbers, western thousands separators, and Indian grouping. Some invoices omit tax, round fractional tax to cents, or include a purchase order as a distractor.

Five invoices are tagged `hard`. Two include competing totals, one includes look-alike identifiers, one is tagged for totals on page 2, and one draws the text in a different order from its visual layout.
