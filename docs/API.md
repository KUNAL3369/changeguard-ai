# API Contracts

Base path `/api/v1` (except `/health`, `/ready` at root). JSON; uploads are multipart.
Auth: `Authorization: Bearer <JWT>`. Timestamps ISO 8601 UTC. IDs are UUIDs.
Pagination: `?limit=50&offset=0` → `{"items":[...],"total":N}` (limit max 200).
Errors: `{"error":{"code":"string","message":"string","details":{}}}`
Status codes: 401 unauthenticated; 404 for missing OR other user's resource; 409 conflict;
413 too large; 415 wrong type; 422 validation; 503 database or private storage unavailable.
Error responses omit request values, credentials, and internal exceptions.

## Phase 1 — Health (no auth)
- `GET /health` → 200 `{"status":"ok"}` (no DB access)
- `GET /ready` → 200 `{"status":"ready","checks":{"database":"ok"}}`;
  503 `{"status":"not_ready","checks":{"database":"failed"}}` (short connect timeout; no details)

## Phase 2 — Projects, documents, test cases, datasets

All listed resource routes require an authenticated Supabase user JWT. A valid UUID for a
foreign resource returns 404. Paginated lists count only the current owner's visible resources.
Owners can still read and download from archived projects. Writes under archived projects and a
repeat archive return 404. Archive preserves all records and documents.

### Projects
- `POST /projects` `{"name":"Invoice Extraction","description":"...","document_type":"invoice"}` → 201
  `{id,name,description,document_type,created_at,updated_at,archived_at:null}` (name 1–120 chars)
- `GET /projects` (excludes archived unless `?include_archived=true`) · `GET /projects/{id}`
- `PATCH /projects/{id}` (name, description) · `DELETE /projects/{id}` → 204 (soft archive)

### Documents
- `POST /projects/{id}/documents` multipart `file`: application/pdf only, magic bytes `%PDF`,
  max 10 MiB by default (configurable using `MAX_UPLOAD_MB`) → 201 `{id,original_filename,size_bytes,sha256,page_count,created_at}`.
  Encrypted, malformed, empty, and unreadable PDFs return 422. Duplicate SHA-256 within this
  project returns 409 with `details.existing_document_id`.
- `GET /projects/{id}/documents` · `GET /documents/{id}`
- `GET /documents/{id}/download` → `{"url":"...","expires_in":300}` (signed and usable for five minutes).
  Treat the URL as a bearer credential. Resolve local relative URLs against the API origin.

### Test cases
- `POST /projects/{id}/test-cases`
```json
{"name":"acme-inv-001","document_id":"uuid","tags":["simple"],
 "expected":{"invoice_number":"INV-1042","vendor_name":"Northstar Supplies","invoice_date":"2026-01-15",
 "currency":"USD","subtotal":"1000.00","tax_amount":"180.00","total_amount":"1180.00"}}
```
  → 201 `{id,name,document_id,tags,current_expected:{version:1,expected_json:{...},created_at},created_at}`
- `GET /projects/{id}/test-cases` · `GET /test-cases/{id}` · `PATCH /test-cases/{id}` (name, tags only)
- `PUT /test-cases/{id}/expected` `{"expected":{...}}` → 201 `{version,expected_json,created_at}`.
  Each edit appends a version. Explicit null and a missing key remain distinct. Invoice monetary
  values use strings or integers.

### Datasets
- `POST /projects/{id}/datasets` `{"name":"baseline-set","description":"...","test_case_ids":["uuid"],"field_specs":{...}}`
  → 201 `{id,version_number,name,description,case_count,field_specs,created_at}`; version_number auto-increments;
  pins each case's current expected output and stores the submitted field specs. Every selected
  case must belong to the project and have an expected value for every configured field. Optional
  fields may use explicit null. Invalid specs or expected values return 422.
  [Field specs](DATA_MODEL.md#field_specs-stored-on-dataset_versions)
- `GET /projects/{id}/datasets` · `GET /datasets/{id}`
- `GET /datasets/{id}/cases` → `[{test_case_id,name,document_id,expected_output_id,expected_json}]`.
  The case name is live metadata. Expected JSON and field specs remain pinned.

### Workflow versions (T24)

- `POST /projects/{id}/workflow-versions` → 201
```json
{
  "name": "Invoice Extraction v1",
  "provider": "mock",
  "model_identifier": "deterministic-test-model",
  "prompt_template": "Extract the requested invoice fields and return JSON.",
  "extraction_schema": {
    "type": "object",
    "properties": {"fields": {"type": "object"}},
    "required": ["fields"]
  },
  "config": {"temperature": 0, "max_output_tokens": 2048},
  "notes": "Initial extraction workflow"
}
```
  → `{id,project_id,version_number,name,provider,model_identifier,prompt_template,prompt_hash,extraction_schema,config,notes,is_baseline,created_at}`.
  `version_number` auto-increments per project (starting at 1), `prompt_hash` is server-computed SHA-256 hex of UTF-8 `prompt_template` bytes, and `is_baseline` initializes to `false`.
  `config` uses a strict non-secret allowlist (`temperature` 0–2, `max_output_tokens` 1–1000000, `timeout_seconds` (0, 600], `max_retries` 0–5); credential-bearing keys, extra fields, and explicit nulls return 422.
  `extraction_schema` must be a valid offline Draft 2020-12 JSON Schema object without remote `$ref`/`$dynamicRef`.
  Archived or foreign projects return 404 on creation; missing/invalid auth returns 401; DB unavailability returns 503.
- `GET /projects/{id}/workflow-versions` → 200 `{"items":[...],"total":N}` (paginated `limit=50` max 200, `offset=0`, ordered by `version_number`; archived projects remain readable by owner; foreign returns 404).
- `GET /workflow-versions/{id}` → 200 (same schema; missing/foreign returns 404; archived project readable by owner).
- `POST /workflow-versions/{id}/mark-baseline` → 200 (locks parent project row, clears any previous baseline for that project, marks target `is_baseline=true` idempotently, preserves all immutable fields; archived/foreign returns 404).
- No generic `PATCH` or `DELETE` endpoints exist for workflow versions (returns 405).

### Evaluation runs and results (T28 / T30)

- `POST /projects/{id}/evaluation-runs` `{"dataset_version_id":"uuid","workflow_version_id":"uuid"}` → `202 Accepted`
  `{id,project_id,dataset_version_id,workflow_version_id,status:"PENDING",total_cases,completed_cases:0,failed_cases:0,claimed_at,heartbeat_at,started_at,completed_at,total_latency_ms,total_tokens,estimated_cost,error_summary,evaluator_version,app_version,created_at}`.
  Creates `PENDING` run and `PENDING` `case_results` placeholders atomically without running inference on the request thread.
- `GET /projects/{id}/evaluation-runs` → `200 OK` `{"items":[...],"total":N}` (paginated 50/200, newest first).
- `GET /evaluation-runs/{id}` → `200 OK` (owner-scoped; foreign/missing → 404; archived project readable by owner).
- `GET /evaluation-runs/{id}/results` → `200 OK` `{"items":[...],"total":N}` (paginated 50/200; each `CaseResultView` includes `raw_output`, `normalized_output`, `execution_error`, `attempts`, `attempt_logs`, `schema_errors`, `evidence`, `latency_ms`, `token_usage`, `estimated_cost`, `provider_used`, `model_used`, and `field_evaluations`).
- `GET /evaluation-runs/{id}/results/{result_id}` → `200 OK` (`CaseResultView`).
- `recording` in workflow `config` is permitted only when `provider == "replay"` and must resolve inside `sample_data/recordings/*.json`.

### Comparisons & regressions (T31)

- `POST /projects/{id}/comparisons` `{"baseline_run_id":"uuid","candidate_run_id":"uuid"}` → `201 Created` (or `200 OK` if that `(project_id, baseline_run_id, candidate_run_id)` comparison already exists).
  Returns `ComparisonView`: `{id,project_id,baseline_run_id,candidate_run_id,dataset_version_id,status,evaluator_version,summary,created_at}`.
  Both runs must belong to the project, share the same `dataset_version_id`, and be terminal (`COMPLETED` or `PARTIAL`; non-terminal or `FAILED` returns 422, mismatched dataset returns 422, self-comparison `baseline_run_id == candidate_run_id` returns 422, archived/foreign project returns 404).
- `GET /comparisons/{id}` → `200 OK` (`ComparisonView`; owner-scoped; archived project readable by owner).
- `GET /comparisons/{id}/regressions` → `200 OK` `{"items":[...],"total":N}` (paginated `limit=50` max 200, `offset=0`; optional filters `severity`, `field`, `classification`, `test_case`).

### Release policies & decisions (T32)

- `POST /projects/{id}/release-policies` `{"name":"default","rules":[{"type":"no_critical_regression","on_fail":"fail"},{"type":"min_pass_rate","value":"0.95","on_fail":"fail"}],"enabled":true}` → `201 Created` (`ReleasePolicyView`).
  Rate rules (`min_pass_rate`, `max_execution_error_rate`) require a finite Decimal string `value` in `[0, 1]`; non-rate rules reject `value` with 422. Archived/foreign project returns 404.
- `GET /projects/{id}/release-policies` → `200 OK` `{"items":[...],"total":N}` (paginated 50/200).
- `GET /release-policies/{id}` → `200 OK` (`ReleasePolicyView`).
- `POST /comparisons/{id}/release-decision` `{"policy_id":"uuid"}` → `201 Created` (or `200 OK` idempotently when `(comparison_id, policy_id)` already has a persisted decision; conflicting `policy_id` for an already-decided comparison returns 409).
  Evaluates M2 `evaluate_policy` plus the M5 baseline execution-error safety gate (any baseline `EXECUTION_ERROR` downgrades `PASS` to `REVIEW_REQUIRED` while preserving `FAIL` precedence) and freezes `policy_snapshot`.
- `GET /comparisons/{id}/release-decision` → `200 OK` (`ReleaseDecisionView`; 404 if not yet evaluated or foreign).

### Comparison reports (T33)

- `GET /comparisons/{id}/report?format=json|md` → `200 OK` (`application/json` when `format=json` [default], `text/markdown; charset=utf-8` when `format=md`; invalid format returns 422).
  Rendered deterministically via M2 `render_json` / `render_markdown` from persisted `Comparison`, `RegressionResult`, `ReleaseDecision` (if present), and `EvaluationRun`/`WorkflowVersion` metadata.

## Phase 3+ (OUTLINE — finalize exact payloads at the start of each phase)
All M3–M5 API endpoints above are implemented. See M6 CLI below.

### Personal API tokens (T35)

- `POST /api-tokens` `{"name":"ci-runner"}` → `201 Created` `{id,name,token,created_at}` (requires a verified Supabase JWT; PATs return `403 jwt_required`; plaintext `cg_pat_...` returned once only; max 50 active tokens per owner).
- `GET /api-tokens` → `200 OK` `{"items":[{id,name,created_at,last_used_at,revoked_at}],"total":N}` (paginated 50/200; requires JWT; metadata only).
- `DELETE /api-tokens/{id}` → `204 No Content` (requires JWT; owner-scoped; foreign/missing returns `404`; idempotent revocation takes effect immediately).

## CLI (M6) — `changeguard evaluate` (T36)
Installed from `cli/` (`uv sync --frozen`):
`changeguard evaluate --api-url <url> --project <uuid> --dataset <uuid> --candidate <uuid> [--baseline <uuid>] --policy <uuid> [--wait/--no-wait] [--poll-interval 2.0] [--timeout 600.0] [--fail-on-review]`

- UUID-only selectors in M6; absent `--baseline` selects the project's sole `is_baseline=true` workflow (exits `2` if none).
- `CHANGEGUARD_TOKEN` env var supplies the bearer PAT (never printed or echoed; redirects disabled; plain HTTP restricted to loopback).
- `--no-wait` submits both runs, prints `NOT_EVALUATED`, and exits `2` (never `0` without a release decision).
- Exit codes (stable): **0** release `PASS` · **1** release `FAIL` · **2** execution/config/network/timeout/`--no-wait` error · **3** `REVIEW_REQUIRED` (unless `--fail-on-review`, then **1**).

## Frontend calling patterns (M7 — `frontend/`)
- Types generated directly from FastAPI OpenAPI (`frontend/openapi.json` → `frontend/src/api/schema.d.ts` via `npm run generate:api`).
- Calls `/api/v1/*` via `ChangeGuardApiClient` (`frontend/src/api/client.ts`) using `Authorization: Bearer <Supabase JWT>`, `redirect: "manual"`, error-envelope parsing, secret redaction, and `401` sign-out callback.
- On-demand PDF capabilities (`GET /documents/{id}/download`) resolve relative URLs against `VITE_API_BASE_URL` (or window origin) and are never persisted in browser storage.

## Proposed Endpoints (PROPOSED, needs approval)
- `POST /evaluation-runs/{id}/cancel` — Cancel run (if PENDING/RUNNING) [PROPOSED, needs approval]
- `DELETE /documents/{id}` — Delete document (soft) [PROPOSED, needs approval]
- `PATCH /workflow-versions/{id}` — Toggle is_baseline (or update metadata) [PROPOSED, not implemented in T24; T24 uses `POST /workflow-versions/{id}/mark-baseline` and enforces immutability]
