# Sample Data and Demo Scenario

## Implemented fixture dataset

T17 ships 25 synthetic invoices under [backend/sample_data](../backend/sample_data/README.md).
Each PDF has selectable text and a synthetic-sample footer on every page. Ground truth is in
[backend/sample_data/ground_truth.json](../backend/sample_data/ground_truth.json). It records the
seed, generator path, case count, layout, tags, and exactly seven expected fields per case.
Amounts use two-decimal strings and tax is null when omitted from the PDF.

From `backend`, run `uv run python sample_data/generate_invoices.py` to regenerate the fixtures.
The generator uses seed `20260101` and Decimal with half-up tax rounding. ReportLab 5.1.2 draws the
pages in invariant mode and pypdf 7.2.0 writes them without creation dates, modification dates, or
document IDs. Two fresh generations matched all committed PDF hashes and the ground truth on the
verification machine. A scoped `.gitattributes` marks PDFs binary. All 25 matched their original
SHA-256 hashes through staged blobs, Git checkout filters, and an isolated checkout.

## Verified variation

| Dimension | Verified distribution |
|---|---|
| Layouts | Five each of A single-column, B two-column address block, C itemized table, D compact purchase-order style, and E totals on page 2 |
| Dates | Seven ISO and six each of abbreviated month, full month, and day-first slash |
| Currencies | Seven USD and six each of EUR, GBP, and INR. Each appears as a code and a symbol. |
| Amounts | 16 grouped totals, including two INR invoices with Indian grouping |
| Tax | 21 taxable cases with rounded tax, four tax-free cases |
| Purchase order distractors | Nine |
| Difficulty | 20 normal and five hard |

Hard cases cover competing totals (`inv-004`, `inv-014`), lookalike identifiers (`inv-008`),
noisy extraction order (`inv-019`), and totals on page 2 (`inv-022`). All 30 pages were rendered
and inspected across the five layouts. Currency symbols, tax rows, footers, and totals were
legible. Poppler warned about its local `ArialUnicode` and `Symbol` display fonts. The PDFs use
Helvetica and Helvetica-Bold, and visual review and pypdf text extraction passed.

## Import through the public API

From `backend`, set `CHANGEGUARD_TOKEN` in the process environment to a valid user access token.
Point the importer at a migrated API with configured auth and private storage.

```powershell
uv run --frozen python sample_data/import_dataset.py --api-url http://127.0.0.1:8001
```

Each run creates a new project and a dataset version pinned to the 25 initial expected outputs.
The importer validates paths and checks uploaded hashes, tags, expected values, and dataset pins.
On failure it reports partial progress and leaves created resources available to the owner.
See [fixture setup and importer details](../backend/sample_data/README.md).

## Demo scenario (must be reproducible)
Requirement from PROJECT_UPDATE.md: the regression must not depend on an LLM randomly failing.

**Mechanism: `replay` provider.** A provider adapter implementation that, instead of calling an LLM, returns recorded raw
model outputs from a fixture file keyed by document sha256:
`sample_data/recordings/<name>.json` = `{"meta": {...}, "outputs": {"<sha256>": <raw model output in extraction-contract format>}}`.
Everything downstream (parsing, normalization, evaluation, comparison, policy, report) runs for real on those outputs.
Workflow version config: `{"provider":"replay","model_identifier":"replay-v1","config":{"recording":"sample_data/recordings/v1.json"}}`.

- **v1 (baseline):** recording where all critical fields are correct on the dataset, except a small number of existing failures
  (so UNCHANGED_FAIL exists). Real extraction logic is not required to produce it.
- **v2 (broken candidate):** recording with vendor_name improved on some cases BUT incorrect `total_amount` on several cases
  (e.g. returns "amount due" / balance-forward figure). Expect REGRESSION (critical) → policy FAIL.
- **v3 (improvement):** fixes a v1 failure (e.g. a date format) with no new critical regression → PASS (or REVIEW_REQUIRED if a high-severity change).

Implemented in T34 via `backend/sample_data/generate_recordings.py`, producing `backend/sample_data/recordings/v1.json`, `v2.json` (`meta.injected_fault: true` — 3 cases return an injected distractor/balance-forward `total_amount` while improving `vendor_name`), and `v3.json` (`hand_authored: true`, `injected_fault: false`), all keyed by the 25 committed PDF SHA-256 hashes. Verified end-to-end through HTTP + PostgreSQL + worker + comparison + policy + report in `backend/tests/test_t34_demo.py`.

Note: `backend/sample_data/recordings/test_fixture.json` is a minimal T25 unit/integration test fixture (`hand_authored: true`, `injected_fault: false`).

Honesty rules:
- Recordings may be produced by (a) recording a real live-provider run, or (b) hand/script authoring. If any outputs are
  edited or injected to create the regression, set `meta.injected_fault=true` with a description, and say so in the README.
- The comparison engine must never contain demo-specific logic; it evaluates actual run data.
- Automated tests use the same replay/mock mechanism. An optional live-provider run is manual and its measured results
  (if any) are reported as measured, never assumed.
- Replay is a deterministic test fixture, not evidence of LLM accuracy. Do not present replay results as model performance.
