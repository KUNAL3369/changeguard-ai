# Decisions Log

## Settled (ADR-lite)
| # | Decision | Why |
|---|---|---|
| 001 | Modular monolith | One developer, 2h/day; microservices add cost with no benefit |
| 002 | `app/core` pure Python, boundary-tested | Portfolio centerpiece; unit-testable; independent of Supabase/DB |
| 003 | Postgres-backed worker (SKIP LOCKED), no Redis/Celery | Survives restarts; minimal infra; revisit only with evidence |
| 004 | Immutable versions (expected outputs, datasets, workflows); runs are immutable | Reproducibility; history never rewritten |
| 005 | `field_specs` (evaluators, tolerances, severities) live on the dataset version | Old comparisons stay reproducible |
| 006 | Supabase Auth + private Storage; engine independent of Supabase | Reuses known tools; no custom crypto |
| 007 | Sync SQLAlchemy 2.x + psycopg 3 | Simpler to test/debug at this pace |
| 008 | Decimal for money; strings in JSON | Float rounding errors |
| 009 | Evidence = model quote + page, verified against extracted text; no bounding boxes | Honest evidence without OCR/layout complexity |
| 010 | Build order: foundation → core engine → datasets → execution → comparison → CLI/CI → UI → ship | Core demo works by ~week 4; UI can't block it |
| 011 | Synthetic generated dataset | Free ground truth; no confidentiality risk |
| 012 | Reruns create new runs; transient provider retries (max 2) inside a run | Retry cannot corrupt history |
| 013 | Health endpoints at root, API under `/api/v1` | Probe convention |
| 014 | `replay` provider (recorded outputs) powers the reproducible demo; real provider optional/manual | PROJECT_UPDATE: regression must be reproducible |
| 015 | Authentication starts at M3, after M1/M2 are reviewed | PROJECT_UPDATE execution rules |
| 016 | MVP fields exclude po_number; RAG is post-MVP | PROJECT_UPDATE |
| 017 | Python 3.12 (pinned in pyproject.toml) | psycopg-binary wheel unavailable for Python 3.14; 3.12 is stable and supported by all deps |
| 018 | PostgreSQL 16 (Docker Compose) | Mature, stable, matches production intent; pg_isready healthcheck |
| 019 | Port 8001 for uvicorn (not 8000) | Port 8000 conflicts on Windows; documented in CLAUDE.md Commands |
| 020 | Ruff for linting (configured in pyproject.toml) | Fast, replaces flake8+isort+black; enforced in CI |
| 021 | Pydantic v2 + pydantic-settings for config | Type-safe settings with .env discovery in parent dirs |
| 022 | Secret-redacting logging filter (SecretRedactingFilter) | Redacts DB URLs, passwords, secrets, Bearer tokens from all logs |
| 023 | POSTGRES_PORT default 5433 | Host port 5432 often owned by native PostgreSQL on Windows; avoids port collision |
| 024 | Dev dependency group via PEP 735 | [dependency-groups] dev in pyproject.toml ensures plain `uv sync` keeps dev tools installed |
| 025 | API error envelope format | `{"error":{"code":"string","message":"string","details":{}}}` per bundle API specification |
| 026 | Port 8001 for FastAPI server | Port 8000 conflicts on Windows development environments; README and CLAUDE.md aligned |
| 027 | `Severity`, `EvaluatorType`, `FailureReason` use Python 3.12 `StrEnum` | Ruff rule `UP042` rejects `str, Enum`; string-valued enums are simpler |
| 028 | `EVALUATOR_VERSION = "0.1.0"` in `app/core/types.py` | EVALUATION_ENGINE.md requires a version constant stored with runs |
| 029 | `FieldResult` rejects `passed=False` without `failure_reason` | Every failure must be explainable; `__post_init__` enforces it |
| 030 | Core boundary-test forbidden list: app layers `app.api`, `app.adapters`, `app.config`, `app.db`, `app.main`, `app.services`, `app.worker`; dependencies `fastapi`, `httpx`, `logging`, `pydantic`, `requests`, `sqlalchemy`, `boto3`, `supabase`; stdlib I/O `os`, `pathlib`, `socket`, `subprocess`, `sys`; clock calls `datetime.now(`, `datetime.today(`, `datetime.utcnow(`, `time.time(` | Makes the pure-Python `app/core` boundary explicit and enforceable |
| 031 | `ValueState` (`present`/`absent`/`null`) on `FieldResult`; `evaluate_field(..., actual_state=...)` is a required keyword-only argument (T08) | A missing key and an explicit JSON null must be distinguishable; raw-output mapping is owned by T13/T27 |
| 032 | D2 strict: a value present where the expected value is null fails with new `FailureReason.UNEXPECTED_VALUE` (not `TYPE_MISMATCH`) | Keeps `TYPE_MISMATCH` for type errors only; every failure stays explainable (EVALUATION_ENGINE principle 4) |
| 033 | D1: `required: true` beats the expected-null pass rule — expected null + actual absent/null fails `missing` | A required promise never silently passes; T22 additionally rejects such specs at creation time |
| 034 | D3: the `required` evaluator checks presence and non-empty only, never the value | Matches the EVALUATION_ENGINE definition; value correctness belongs to `exact` |
| 035 | D4: `score = None` for exact/required | No invented partial-credit semantics; numeric (T10) defines score |
| 036 | D5: `EVALUATOR_VERSION` stays `"0.1.0"`; bump at the first persisted run and on any later evaluator behavior change | No runs exist yet; the version exists so stored run results stay attributable |
| 037 | `normalized_string` normalizes with **NFC**, not NFKC (T09, O8) | NFKC compatibility folding can change meaning (full-width, ligatures); the dataset must control what counts as equivalent. NFC alone fixes composed-vs-decomposed input |
| 038 | Whitespace step = `" ".join(value.split())` (trims and collapses all Unicode whitespace incl. tabs, newlines, NBSP); punctuation, dash variants and zero-width characters are NOT normalized | Collapsing whitespace fixes LLM formatting noise; keeping punctuation/dashes/zero-width strict keeps normalization honest and explainable (documented known limits) |
| 039 | `casefold()` runs last, only when `FieldSpec.case_sensitive` is `false` (default `true`); non-`str` on either side fails `type_mismatch` with no `str()` coercion | Casefold after NFC is deterministic (`Straße` == `STRASSE`); silent coercion would hide a real extraction type bug |
| 040 | `FieldSpec.case_sensitive: bool = True` (default keeps existing constructions valid); `FieldResult.normalized_expected`/`normalized_actual` default `None` and are recorded on pass and on value mismatch | Principle 3: normalize transparently and show what was normalized; type mismatch records nothing because nothing was normalized |
| 041 | `numeric` accepts `int`, finite `Decimal` or `str` only; `bool` and `float` fail `type_mismatch` (T10, O8) | `True` is an `int` in Python; a `float` means the model JSON was not parsed with `parse_float=Decimal`, which is a bug to surface, not to silently accept |
| 042 | String amount format is US-only (sign, digits, `,XXX` grouping, `.` decimal point); currency symbols/codes, exponent notation, European grouping, accounting negatives, percent, `NaN`/`Infinity` and bad grouping are rejected by `NumericParseError` (`unparseable` for actual, `ValueError` for expected) | Wrong guesses silently misgrade money; the dataset expected value is a dataset bug so it must not be swallowed as a model failure. T22 validates expected numeric values at dataset creation; T25/T27 parse model JSON with `parse_float=Decimal` |
| 043 | `FieldSpec.tolerance: Decimal = Decimal("0")`; negative/non-finite tolerance → `ValueError`; pass when `abs(actual-expected) <= tolerance` (inclusive) inside `decimal.localcontext(prec=60)`; new `FailureReason.TOLERANCE_EXCEEDED`; score stays `None`, Decimals recorded in `normalized_expected`/`normalized_actual` | Inclusive boundary is the standard money rule; 60-digit precision prevents silent rounding of large amounts; no invented score semantics (D4) |
| 044 | Documented known limit, no code change: `normalize_text` applies `casefold()` after NFC, so a few rare characters may leave the folded string non-NFC | Reported as plausible but unverified and low risk; recording it beats pretending the pipeline is perfectly canonical |
| 045 | T10b: trailing decimal point rejected (`5.` and `.5` are `unparseable`); both `FieldSpec` tolerance hardenings kept (non-`Decimal` and non-finite tolerance now covered by tests); empty-string routing confirmed (`required` → `EMPTY`, optional → `UNPARSEABLE`) | A trailing or bare decimal point is ambiguous formatting, not a valid amount, and accepting it would let `5.` compare equal to `5.0`; the tolerance guards are now tested so a refactor cannot drop them silently; the empty-string split follows the existing presence gate (ADR-034 ordering) |
| 046 | T11 date parsing uses F1–F4, a fixed English month table, explicit DMY/MDY for numeric dates, and years 1900–2100. Expected dates are canonical ISO. | Makes ambiguous input deterministic and closes O8. The obsolete dispatch test moved from DATE to JSON_SCHEMA in T11 and now checks both cases of case-level rejection at the field entry point. |
| 047 | Case-level checks reserve $ and $rule: paths. Results carry null expected and actual values with ABSENT state and optional detail. A missing expected key for a field spec raises ValueError. | Preserves the distinction between an omitted expected key and explicit null. |
| 048 | jsonschema 4.26.0 is a runtime dependency for Draft 2020-12. The validator uses bundled resources, permits local fragments, and rejects remote $ref and $dynamicRef values. | Keeps validation deterministic and offline. |
| 049 | Case-level $case rows classify missing cases before execution errors and carry no field result values. Succeeded pairs use field-level precedence, where a missing succeeded-side field precedes an execution error. | Prevents intentionally empty case-row fields from being classified as missing fields. |
| 050 | Release policy always fails for zero candidate fields or missing results. Rate thresholds use exact Decimal multiplication. Baseline execution errors are visible and have no M2 policy gate. | Avoids vacuous passes. Baseline gating is deferred to M5. |
| 051 | Synthetic fixtures live in backend/sample_data. ReportLab 5.1.2 and pypdf 7.2.0 are development dependencies. ReportLab invariant mode draws pages and pypdf writes them without date and document-ID metadata. | Docker verification and CI both see backend. SHA-256 comparisons verify the generated bytes. |
| 052 | The approved scoped backend/sample_data/pdfs/.gitattributes declares PDFs binary. | Prevents Git text filters from rewriting PDF cross-reference offsets on checkout. |

| 053 | O3: explicit Supabase JWT mode. Prefer HTTPS JWKS with ES256/RS256 for asymmetric projects. Use HS256 only for an explicitly configured legacy project. | Prevents permissive fallback and algorithm confusion. Both modes were tested locally. Actual project configuration and live smoke remain pending. |
| 054 | O6: limit streamed PDFs to 10 MiB by default. Validate media type, PDF signature and readable unencrypted metadata. | Enforces the byte limit regardless of Content-Length. pypdf 7.2.0 is now a runtime dependency for upload metadata. T26 still owns O7. |
| 055 | Archive projects without deleting related rows or objects. Allow owner history reads, and reject archived writes with 404. | Protects history and keeps owner-only access consistent. |
| 056 | Store private PDF objects under generated keys. Issue signed download URLs for 300 seconds, with opaque local capabilities and a private Supabase bucket. | Restricts access to owner-authorized downloads and keeps server credentials out of clients. |
| 057 | Append expected outputs and dataset versions. Pin expected-output IDs and field specs atomically using project and case locks and composite foreign keys. | Preserves historical evaluation inputs across edits and concurrent writes. Case names and tags can change. |
| 058 | `workflow_versions` (T24) is immutable except `is_baseline` via `POST /workflow-versions/{id}/mark-baseline`; `prompt_hash` is server-computed SHA-256 of exact UTF-8 `prompt_template` bytes; `config` enforces a strict non-secret allowlist (`temperature`, `max_output_tokens`, `timeout_seconds`, `max_retries`) and recursive credential-key rejection. | Preserves evaluation reproducibility, prevents silent baseline conflicts via `uq_workflow_versions_project_baseline` and project row locking, and keeps secrets out of workflow records. |
| 059 | O1 (M4 Technical Lead authorization): adopt **Gemini** (`generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` via `httpx` with `x-goog-api-key` from `GEMINI_API_KEY`) alongside `mock` and `replay` providers; permit `recording` in `config` only for `provider="replay"` under `sample_data/recordings/*.json`. | Avoids unverified dependencies, keeps mock/replay/CI keyless, and isolates replay fixtures from traversal/symlinks. |
| 060 | O7: use `pypdf` (`PypdfTextExtractor`) for page-preserving selectable-text extraction with byte/page/char budgets and no OCR; scanned/image-only PDFs fail explicitly with `no_text_layer`. | Reuses existing audited dependency; avoids OCR complexity and hallucinated text. |
| 061 | O5: fail-closed stale-run recovery (`recover_stale_runs`) transitions `RUNNING` runs with expired `heartbeat_at` to `FAILED` while clearing `lease_token` and preserving completed `case_results`; workers fence all writes on `(id, status='RUNNING', lease_token)`. | Prevents double-charging and stale-worker overwrites; reruns create a new `EvaluationRun`. |
| 062 | Terminal status rule: `COMPLETED` when all pinned cases settle as `SUCCEEDED` (field/schema quality failures allowed); `PARTIAL` when all cases settle and one or more (including all) are case-level `EXECUTION_ERROR`; `FAILED` reserved for run-level fatal errors or stale lease expiration. | Separates case-level execution failures from run-level infrastructure failures while never masking missing results. |
| 063 | M5 comparisons (`POST /projects/{id}/comparisons`) require both runs to belong to the project, share `dataset_version_id`, be terminal (`COMPLETED` or `PARTIAL`), and differ (`baseline_run_id != candidate_run_id`); duplicate pairs return the existing comparison idempotently (`200 OK`) via `UNIQUE(project_id, baseline_run_id, candidate_run_id)`. | Prevents meaningless cross-dataset or incomplete-run comparisons while avoiding duplicate comparison rows on retries. |
| 064 | M5 comparison reconstruction (`reconstruct_comparison_result`) replays M2 `compare_runs` strictly from persisted `CaseResult` and `FieldEvaluation` rows without reading live `expected_outputs` or calling `evaluate_case`. | Preserves historical evaluation semantics and keeps M2 core logic as the single source of truth for regression classification. |
| 065 | M5 release policies (`release_policies`) store canonicalized `{"rules": [...]}` JSONB with Decimal string thresholds in `[0, 1]`; `release_decisions` enforce one immutable decision per comparison (`UNIQUE(comparison_id)`), returning `200 OK` on same-policy retry and `409` on conflicting `policy_id`, and freezing `policy_snapshot` at decision time. | Ensures auditability even if policies are later toggled or replaced, and keeps decision application idempotent. |
| 066 | M5 baseline execution-error safety gate: when `ComparisonResult.baseline_stats.execution_error_cases > 0`, `apply_release_decision` downgrades a `PASS` policy outcome to `REVIEW_REQUIRED` with a structured `baseline_execution_errors` reason, while preserving `FAIL` precedence if any rule already failed. | Closes the M2 follow-up item (ADR-050): broken baseline runs never silently approve a candidate release, yet hard failures remain `FAIL`. |
| 067 | M5 comparison reports (`GET /comparisons/{id}/report?format=json\|md`) render exclusively from persisted `Comparison`, `RegressionResult`, optional `ReleaseDecision`, and `EvaluationRun`/`WorkflowVersion` metadata via M2 `render_json`/`render_markdown`, without mutating DB state or re-running evaluation. | Guarantees deterministic, repeatable report output across requests. |
| 068 | T34 comparative regression demo uses `backend/sample_data/generate_recordings.py` to generate deterministic `v1.json`, `v2.json` (`meta.injected_fault: true` — swapped `total_amount` / `amount_due` distractor on 3 cases), and `v3.json` (`hand_authored: true`) keyed by the 25 committed PDF SHA-256 hashes. | Satisfies the reproducible demo requirement without live LLM flakiness while transparently disclosing synthetic fault injection. |

## OPEN — ask the developer, do not decide silently
| # | Question | Notes |
|---|---|---|
| O1 | LLM provider and model (for the real provider adapter) | **Resolved for M4 (ADR-059):** Gemini via Technical Lead authorization (`mock`/`replay` in CI; live Gemini smoke manual/optional). |
| O2 | Hosting platform for API/worker/frontend | Decide before M8 |
| O3 | Deployment verification for the configured Supabase JWT mode | ADR-053 settled application support. Confirm the real project signing mode and run live auth and storage smoke before deployment. |
| O5 | Stale-run recovery rule (re-queue vs fail) | **Closed (ADR-061):** Fail-closed (`RUNNING` → `FAILED` on expired heartbeat lease). |
| O6 | Max upload size | **Closed.** Default 10 MiB, configurable per ADR-054. |
| O7 | PDF text library (pdfplumber vs pypdf; PyMuPDF license) | **Closed (ADR-060):** `pypdf` (`PypdfTextExtractor`, no OCR). |
| O8 | Evaluator normalization rules | **Closed.** Normalized string in ADR-037–040, numeric in ADR-041–045, and dates in ADR-046. |

## Follow-up ownership

- T22 validates required expected values and uses the M2 numeric and date normalizers at dataset creation. Optional expected null is preserved.
- T25 and T27 must parse model output JSON with `parse_float=Decimal`. T27 maps an omitted key to `ABSENT` and explicit null to `NULL`.
- M5 owns the decision on gating baseline execution errors. M2 reports them in `EXECUTION_ERROR` rows and baseline run statistics.
