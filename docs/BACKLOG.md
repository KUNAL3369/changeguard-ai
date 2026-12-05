# Backlog (each ticket ≈ 2 hours). Mark done only with evidence in PROGRESS.md.

## M1 Foundation (~4 days)
- [x] T01 Repo layout, uv project, FastAPI app, `/health`. Done when: `uv sync` ok, curl /health 200.
- [x] T02 Docker Compose Postgres, SQLAlchemy session, Alembic init + empty baseline revision, `/ready`. Done when: upgrade/downgrade/upgrade ok; /ready 200, and 503 after `docker compose stop db`.
- [x] T03 Typed settings (pydantic-settings), `.env.example`, secret-redaction in logging. Done when: no URL/password in logs (test).
- [x] T04 Pytest setup with separate test DB fixture. Done: health/ready tests pass against real Postgres; 18 tests passed on 2026-11-25; CI green.
- [x] T05 GitHub Actions: lint + tests on PR. Done: PR #1 green check (`Lint and test` SUCCESS, 27s) on 2026-11-25.
- [x] T05b Local verification container and Compose Watch. The original verification run passed 173 tests on 2026-11-27. This is historical evidence. The current profiles use frozen dependencies and disposable PostgreSQL. See PROGRESS.md for the integration gate.
**M1 verification (owner approved M1 only; PR #1 MERGED as true merge commit `36ab80b`):** clean clone → compose up → alembic upgrade → uvicorn → curl.exe health/ready → pytest → CI green.

## M2 Evaluation core — pure Python (~8 days)
- [x] T07 Core types (FieldSpec, FieldResult, Severity) + import-boundary test. Done: ruff clean; 28 tests passed (10 new) on 2026-11-26; committed as `6b994dc` (not pushed).
- [x] T08 exact + required evaluators + tests. Done: `evaluate_field(expected, actual, spec, *, actual_state)` in `backend/app/core/evaluators.py`; `ValueState`, `UNEXPECTED_VALUE`, `VALUE_MISMATCH`, `actual_state` added to core types; 69 tests passed + ruff clean on 2026-11-26 (evidence in PROGRESS.md); committed, not pushed.
- [x] T09 normalized_string evaluator + tests. Done: `app/core/normalizers.py` (`normalize_text`: NFC → whitespace collapse → optional casefold) + type-strict `normalized_string` dispatch in `evaluate_field`; `FieldSpec.case_sensitive`, `FieldResult.normalized_expected/normalized_actual`; `107 passed` + `All checks passed!` (ruff) on 2026-11-26 (evidence in PROGRESS.md); committed, not pushed.
- [x] T10 numeric evaluator (Decimal, tolerance) + boundary tests. Done: `parse_decimal` + `numeric` dispatch, `FieldSpec.tolerance`, `TOLERANCE_EXCEEDED`; ADR-041..043 close the numeric part of O8; `173 passed` + ruff clean on 2026-11-26 (evidence in PROGRESS.md); committed, not pushed.
- [x] T10b Numeric hardening and tolerance guard coverage. Commit `9b43a3c`. 185 tests passed, Ruff clean.
- [x] T11 Date evaluator and ambiguity coverage. Commit `1cd5ada`. 234 tests passed, Ruff clean.
- [x] T12 JSON Schema and subtotal/tax/total case-level validation. Commit `43cb25c`. 261 tests passed, Ruff clean.
- [x] T13 Ordered case evaluation with field, schema, and rule results. Commit `aa3ed77`. 274 tests passed, Ruff clean.
- [x] T14 Case and field regression classification with precedence coverage. Commit `dd8f41b`. 294 tests passed, Ruff clean.
- [x] T15 Release policy and exact Decimal thresholds. Commit `37b373c`. 314 tests passed, Ruff clean.
- [x] T16 Deterministic Markdown and JSON reports with reviewed golden files. Commit `0e730cd`. 321 tests passed, Ruff clean.
- [x] T17 Reproducible 25-invoice dataset and binary checkout verification. Commit `47ac3c0`. 325 tests passed, Ruff clean.

## M3 Projects and datasets (~6 days)

Verification evidence is in [PROGRESS.md](PROGRESS.md). The optional live Supabase smoke is pending.

- [x] T06 `get_current_user` dependency (Supabase JWT; check docs for verification mode, O3) + test override. Done when: protected route 401 without token, 200 with a valid test token. (Moved from M1; starts only after M1/M2 review.)
- [x] T18 Models + migration: projects, documents, test_cases, expected_outputs.
- [x] T19 Project CRUD with ownership checks + tests (other user → 404).
- [x] T20 Storage adapter (private) + PDF upload validation (magic bytes, size, sha256 dedupe).
- [x] T21 Test-case + expected-output versioning (PUT creates new version).
- [x] T22 Dataset version creation + immutability tests.
- [x] T23 Import script loading the synthetic dataset through the API.

## M4 Workflows and execution (~6 days)
- [x] T24 Workflow version model + API (prompt hash, no secrets). Migration `52e4b1957a20`; 53 new tests; 461 passed in frozen Docker suite + ruff clean.
- [x] T25 Provider adapter interface + `mock` + `replay` providers + `gemini` REST adapter + extraction-contract parsing (`3dbf39d`).
- [x] T26 PDF text extraction adapter (`PypdfTextExtractor`) + `verify_evidence` + `Storage.read_bytes` (`ef646be`).
- [x] T27 Case runner: one case → raw + normalized output + evidence + error capture (`d143a9b`).
- [x] T28 Run + case_results models (`63f5c2a68b31`); `POST evaluation-runs` (`202 PENDING`) (`44d2307`).
- [x] T29 Worker loop (`python -m app.worker`, `SKIP LOCKED`, heartbeat, bounded concurrency 3, O5 fail-closed stale recovery) (`fe7a599`).
- [x] T30 Persist `field_evaluations` (`74a6d3b79c42`); terminal transitions `COMPLETED`/`PARTIAL`/`FAILED` (`19d2852`).

## M5 Comparison and release (~5 days)
- [x] T31 Comparison service on persisted runs (same-dataset check) + regression_results (`85b7e4c80d53`, commit `3208ed4`).
- [x] T32 Policy CRUD + release decision with policy snapshot + baseline execution-error safety gate (`96c8f5d91e64`, commit `b8c8f5d`).
- [x] T33 Report endpoint (md/json) (`GET /comparisons/{id}/report?format=md|json`, commit `514296d`).
- [x] T34 Controlled-regression integration test using replay recordings: `v1` vs `v2` → `FAIL` with critical `total_amount` regressions; `v1` vs `v3` → `PASS` improvement; `sample_data/recordings/{v1,v2,v3}.json` + `generate_recordings.py` (commit `443f7a3`).

## M6 CLI + CI (~4 days)
- [x] T35 API tokens (hashed) + auth for CLI (`a7b8c9d0e1f2`, commit `c0521fa`).
- [x] T36 `changeguard evaluate` with polling, readable summary, exit codes 0/1/2/3 (`cli/`, commit `9f6f6a9`).
- [x] T37 Sample GitHub Actions workflow + docs (`.github/workflows/changeguard-example.yml`, `backend/sample_data/ci_demo.py`, commit `cb47adc`; local deterministic CLI exit-1/exit-0 verified; hosted failing check run pending publication).

## M7 UI (~6 days)
- [x] T38 Frontend scaffold + OpenAPI client + Supabase auth (`frontend/`, commit `842b17d`).
- [x] T39 Project list/detail + archive + private PDF upload (`e0fca0a`).
- [x] T40 Test cases + 7-field expected values + immutable datasets (`38c0b2f`).
- [x] T41 Workflow versions + baseline selection + bounded run polling (`830da35`).
- [x] T42 Comparison dashboard + URL-synced regression filters (`7fb3210`).
- [x] T43 Failure detail + evidence triad + release decisions + escaped reports (`059fdee`).

## M8 Ship (~5 days)
- T44 Dockerfiles (API, worker, frontend). T45 Deploy + env config. T46 Security review against ARCHITECTURE checklist.
- T47 Optional live verification with a real provider (manual, documented, measured results only). T48 README (architecture + limitations), diagram, demo video, case study.

## Ticket prompt template
Context · Objective · Docs to read · Existing files to inspect · Required changes · Constraints ·
Acceptance criteria · Required tests · Verification commands · Expected final report (CLAUDE.md format).
