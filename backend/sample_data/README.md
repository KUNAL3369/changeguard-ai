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

## Import through the M3 API

Start a migrated development API with configured JWT verification and private storage. Set `CHANGEGUARD_TOKEN` in the process environment to an authenticated user's unexpired access token. From the backend directory, run:

```powershell
uv run --frozen python sample_data/import_dataset.py --api-url http://127.0.0.1:8001
```

Use HTTPS for remote APIs. The importer creates a new project on each run, uploads 25 PDFs, creates their cases, and verifies the dataset's pinned expected values. Success prints the project ID, dataset ID, and case count. A failure exits nonzero and reports the new project and completed case count when available. Partial imports remain available to their owner for inspection or archival.

## Deterministic replay recordings (T34)

`backend/sample_data/generate_recordings.py` deterministically generates `recordings/v1.json`, `recordings/v2.json`, and `recordings/v3.json` keyed by the SHA-256 hashes of the 25 committed PDFs:

- `v1.json` (`hand_authored: true`, `injected_fault: false`): baseline with all critical fields passing and 2 non-critical/high failures (`inv-003` `vendor_name`, `inv-007` `invoice_date`).
- `v2.json` (`hand_authored: true`, `injected_fault: true`): intentionally injects critical `total_amount` regressions on 3 cases (`inv-004`, `inv-014`, `inv-022`) while fixing `inv-003` `vendor_name`.
- `v3.json` (`hand_authored: true`, `injected_fault: false`): fixes both `inv-003` `vendor_name` and `inv-007` `invoice_date` with no regressions.

These recordings are synthetic test fixtures for reproducible CI/demo verification, not measurements of live LLM accuracy.
