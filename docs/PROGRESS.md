# Progress Log (update at the end of every session)

## Current state

- M4 workflow execution (T24–T30) implemented and verified. Technical Lead review pending before starting M5.
- Last completed ticket: T30 + M4 integration suite (`19d2852`, `b3e08e2`).
- Migration head: `74a6d3b79c42`.
- Release verification uses a frozen Docker image and disposable PostgreSQL 16. Rebuild after changing source or dependencies.
- Live Supabase auth/storage and live Gemini API smoke remain unexecuted (no live credentials configured in CI/local).

## Verified facts (only things actually run and seen on 2026-11-24)
- `docker info` → Docker Desktop Server 29.7.2 active and healthy
- `docker compose config` fails with exit code 1 when `POSTGRES_PASSWORD` is UNSET or EMPTY (`set POSTGRES_PASSWORD in .env`), and succeeds when set
- `docker compose up -d db` → healthy (PostgreSQL 16, container `changeguard-db` bound to `127.0.0.1:5433:5432`)
- `uv sync` and `uv sync --frozen` succeed; dev tools (`pytest`, `ruff`) placed in `[dependency-groups] dev` remain installed
- `alembic upgrade head` works on empty DB; `downgrade base` then `upgrade head` also works cleanly against port 5433
- `uv run pytest -v` → 18 passed (11 unit tests pass even when DB is stopped; 7 DB/health integration tests pass)
- `uv run ruff check .` passes with zero warnings (`[tool.ruff.lint]` format)
- `curl http://localhost:8001/health` → 200 `{"status":"ok"}`
- `curl http://localhost:8001/ready` → 200 `{"status":"ready","checks":{"database":"ok"}}`
- After `docker compose stop db`, `curl http://localhost:8001/ready` → 503 `{"status":"not_ready","checks":{"database":"failed"}}` (clean top-level JSON, no credentials leaked) in ~4.18s
- After `docker compose start db`, `curl http://localhost:8001/ready` → 200 `{"status":"ready","checks":{"database":"ok"}}`
- Safety assertions in `conftest.py` verify test DB name ends with `_test` and differs from dev DB before create/drop
- Naming conventions test verifies constraint compilation on PostgreSQL dialect
- Context folders (`changeguard-claude-code-context/`, `KICKOFF_PROMPT.md`, `changeguard-reference-research.md`) moved out of repo into parent directory on 2026-11-26

## Verified facts added 2026-11-25 (T05)
- Public GitHub remote created: `https://github.com/KUNAL3369/changeguard-ai`; default branch is `main`
- Both `main` and `m1-foundation` pushed at `ce65d1f` before the CI commit, then `m1-foundation` advanced to `af42de3`
- PR #1 opened: `https://github.com/KUNAL3369/changeguard-ai/pull/1` (`m1-foundation` → `main`)
- CI check `Lint and test` → SUCCESS in 27s; GitGuardian Security Checks → SUCCESS
- Local `uv run ruff check .` → `All checks passed!`
- Local `uv run pytest -v` → `18 passed, 2 warnings in 21.32s`
- PR #1 was merged on GitHub as a true merge commit `36ab80b`; local `main` was stale until the 2026-11-26 sync

## Verified facts added 2026-11-26 (T07)
- Owner approved M1 only; T04 was reconciled as done in `docs/BACKLOG.md`.
- Created `backend/app/core/types.py` with immutable `FieldSpec`, `FieldResult`, `Evidence`, `Severity`, `EvaluatorType`, `FailureReason`, `SEVERITY_ORDER`, and `EVALUATOR_VERSION` using Python 3.12 stdlib only.
- Created `backend/tests/test_core_types.py` and `backend/tests/test_core_boundary.py`; 10 new tests pass.
- `uv run ruff check .` → `All checks passed!`
- `uv run python -m pytest tests/test_core_types.py tests/test_core_boundary.py -v` → `10 passed, 2 warnings in 0.54s`
- `uv run pytest -v` → `28 passed, 2 warnings in 22.40s` against healthy `changeguard-db` on port 5433 in the fresh 2026-11-26 audit.
- Initial `uv run pytest` failed with `uv trampoline failed to canonicalize script path`; `uv sync --reinstall` regenerated Python entry-point launchers, after which the canonical command passed. No dependency or source changes were needed for that repair.
- Ruff required Python 3.12 `StrEnum` instead of `str, Enum` (rule `UP042`); implementation was adjusted before green.
- Core boundary test verifies no forbidden app-layer, framework, I/O, or clock-call imports in `app/core`.
- PR #1 is MERGED on GitHub. At audit time T07 was uncommitted; no push was performed.

## Verified facts added 2026-11-26 (T08)
- `uv run pytest -v` → `69 passed, 2 warnings in 18.91s` (28 existing + 41 new/changed).
- `uv run ruff check .` → `All checks passed!`
- `backend/app/core/evaluators.py` created: `evaluate_field(expected, actual, spec, *, actual_state)`; state/value contradiction raises `ValueError`; unimplemented evaluator type raises `NotImplementedError` (never a silent pass).
- `backend/app/core/types.py` extended: `ValueState` StrEnum (`present`/`absent`/`null`), `FailureReason.UNEXPECTED_VALUE` + `VALUE_MISMATCH`, `FieldResult.actual_state` (default `PRESENT`) with `__post_init__` state/value consistency guards, `expected`/`actual` widened to `object | None`.
- Boundary test extended with an AST float guard (float literals, `float()` calls, float annotations; `isinstance(x, float)` allowed per D7) plus a synthetic-violation self-test.
- `_is_empty` is not truthiness: `0` and `False` pass `required`; `""` and whitespace-only strings fail `empty`.
- `EVALUATOR_VERSION` remains `"0.1.0"` (D5); no float, no I/O, no clock in `app/core`.
- No push; one local commit for T08 only.

## Verified facts added 2026-11-26 (T09)
- `uv run pytest -v` → `107 passed, 2 warnings in 27.38s` (was 69 after T08; +38 tests).
- `uv run pytest --collect-only -q` → per-file (CORRECTED 2026-11-26 by re-running the collector; the T09 report's "test_evaluators 62 / test_logging_redaction 10" were both miscounts): `test_core_boundary` 4, `test_core_types` 9, `test_db` 2, `test_evaluators` 61, `test_health` 5, `test_logging_redaction` 11, `test_normalizers` 15 (sum 107).
- `uv run ruff check .` → `All checks passed!`
- New `backend/app/core/normalizers.py`: `normalize_text(value, *, case_sensitive)` = NFC → `" ".join(value.split())` → optional `casefold()`; raises `TypeError` on non-`str`; idempotent (test).
- `evaluate_field` dispatches `normalized_string` after the unchanged S0–S3 rules: non-`str` on either side → `type_mismatch` (no `str()` coercion); otherwise normalize both and compare → pass or `value_mismatch`.
- `FieldSpec.case_sensitive: bool = True` (existing constructions unchanged); `FieldResult.normalized_expected` / `normalized_actual` default `None` and are recorded on pass and on value mismatch; `EVALUATOR_VERSION` still `"0.1.0"`.
- Non-ASCII test input written as `\u` escapes (e.g. `"Cafe\u0301"`), so source stays ASCII-safe.
- Known limits documented in `docs/EVALUATION_ENGINE.md`: punctuation/dash variants are significant; zero-width characters are not removed.

## Verified facts added 2026-11-26 (STEP 0 count investigation)
- **No test was ever lost.** `git log --oneline --follow -- backend/tests/test_logging_redaction.py` shows the file last changed in
  `2380aed` (T03, an ancestor of `ce65d1f`); `git diff ce65d1f HEAD --stat -- backend/tests/test_logging_redaction.py` is empty.
  The file currently has **11** test functions (the audit's 11), and they all pass.
- Correct per-file counts at the 107-test state: boundary 4, types 9, db 2, **evaluators 61**, health 5, **logging 11**, normalizers 15.
- T08 reconciliation: the T08 report's "41 tests" was the *total* new tests (`69 − 28`), split as 38 in `test_evaluators.py`,
  1 in `test_core_types.py` (actual_state default) and 2 in `test_core_boundary.py` (float guard + its synthetic self-test).
  The T09 report then wrote "39 T08 evaluator tests" and a "62/10" table — both were my arithmetic errors, not lost tests.
  Baseline check: 28 = boundary 2 + types 8 + db 2 + health 5 + logging 11.
- `git config user.email` set to `kunal.prabhakar3369@gmail.com` (commits before this still show `kunal@example.com`; left as-is).
- PR #2 (`m2-evaluation-core` → `main`) is **MERGED** (merge commit `87804f8`, 2026-11-26T12:48Z); CI run `45822928737` on that PR **succeeded in 40s**.
- T09 was pushed to origin (`2848add..d37baf2`) after the verification run, as instructed by the owner.

## Verified facts added 2026-11-26 (T10)
- `uv run pytest -v` → **173 passed**, 2 warnings (T09 state was 107; T10 adds 66 tests: 39 in `test_evaluators.py`, 27 in `test_normalizers.py`).
- `uv run pytest --collect-only -q` → per-file: `test_core_boundary` 4, `test_core_types` 9, `test_db` 2, `test_evaluators` 100, `test_health` 5, `test_logging_redaction` 11, `test_normalizers` 42 (sum 173).
- `uv run ruff check .` → `All checks passed!`
- New in `normalizers.py`: `NumericParseError(ValueError)` with `.reason`, and `parse_decimal(value)` accepting `int`/finite `Decimal`/`str` (US format) only; `bool` and `float` rejected; never returns NaN/Infinity.
- `FieldSpec.tolerance: Decimal = Decimal("0")` with `__post_init__` rejecting non-Decimal, non-finite and negative tolerances; `FailureReason.TOLERANCE_EXCEEDED` added; `EVALUATOR_VERSION` unchanged (`0.1.0`).
- `evaluate_field` dispatches `numeric` after the unchanged S0–S3 rules: actual `bool`/`float`/other non-scalar → `type_mismatch`, unparseable actual → `unparseable`, unparseable/`float`/`bool` expected → `ValueError` (dataset bug; T22 validates at creation), comparison `abs(a-e) <= tolerance` (inclusive) inside `decimal.localcontext(prec=60)`; Decimals recorded in `normalized_*`, `score=None`.
- The old T08 test expecting `NotImplementedError` for `numeric` now uses `DATE` (still unimplemented before T11) so "unimplemented never silently passes" stays covered.
- A `""` actual reaches `unparseable` only with `required=False`; with `required=True` the empty gate returns `empty` first (both cases tested).

## Open questions / blockers
- See OPEN items in docs/DECISIONS.md
- Python version: 3.12 (decided for O4)
- PDF text library (O7): pdfplumber vs pypdf; PyMuPDF license - need to decide in T26
- Stale-run recovery rule (O5): re-queue vs fail - decide in T29
- O3: application modes are implemented. Confirm the real project's signing mode in the live smoke.
- LLM provider (O1): OpenAI, Claude, Gemini, Groq - choose after M1
- Hosting platform (O2): decide before M8
- O6: default upload cap is 10 MiB, configurable.
- Context/research files were moved out of repo to the parent folder on 2026-11-26.

## Session log
### 2026-11-24 (Foundation Fixes & New Machine Audit)
- Fixed port collision by introducing `POSTGRES_PORT` (default 5433) in docker-compose.yml, config.py, .env.example, and tests
- Made `POSTGRES_PASSWORD` required in docker-compose.yml with `${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}`
- Switched dev dependencies to uv `[dependency-groups] dev` and updated ruff settings to `[tool.ruff.lint]`
- Tracked `backend/uv.lock` and untracked `.env`
- Made `setup_test_database` fixture in `conftest.py` non-autouse, allowing logging redaction unit tests to run with DB down
- Added safety assertions in `conftest.py` checking `_test` suffix before create/drop
- Updated `/ready` failure response to top-level `JSONResponse(status_code=503)`
- Added test for constraint naming convention compilation in `test_db.py`
- Aligned `README.md` and `CLAUDE.md` port documentation (API: 8001, DB host: 5433)
- Replaced `docs/API.md` with bundle contract and marked proposed endpoints
- Moved `changeguard-claude-code-context/` and `KICKOFF_PROMPT.md` to parent directory
- All 18 tests passing, ruff clean, health/ready probes verified live.

### 2026-11-25 (T05 CI)
- Added `.github/workflows/ci.yml`: Python 3.12 + uv, PostgreSQL 16 service, `ruff check .`, `pytest -v`.
- Verified locally: ruff clean; 18 tests passed.
- Created public remote `KUNAL3369/changeguard-ai`, pushed `main` and `m1-foundation`, opened PR #1.
- CI check `Lint and test` SUCCESS in 27s; GitGuardian Security Checks SUCCESS.
- PR #1 was merged on GitHub as a true merge commit `36ab80b`.

### 2026-11-26 (M1 approval + T07)
- Owner approved M1 only; reconciled T04 from pending audit to done with prior evidence.
- Implemented pure-Python core types and an AST-based import-boundary test.
- Fixed ruff `UP042` by using `StrEnum`; added `__post_init__` guard so a failed `FieldResult` always has a `failure_reason`.
- Repaired local uv Python entry-point launchers with `uv sync --reinstall` after a Windows trampoline error.
- Verified: ruff clean; 10 new tests pass; full suite 28 passed against real Postgres.
- At audit time T07 was uncommitted; PR #1 was already merged on GitHub. No push was performed.

### 2026-11-26 (T08 evaluators)
- Implemented `evaluate_field` with the approved evaluation order: state invariant → expected-null rules (D1 required-fails-missing, D2 `unexpected_value`, D3 required evaluator presence-only) → non-null expected + absent/null → `missing` → required empty/whitespace gate → dispatch (`exact` type-identity then `value_mismatch`; `required` presence-only; others `NotImplementedError`).
- Widened `FieldResult.expected`/`actual` to `object | None`; added `actual_state` and its `__post_init__` guards; added `ValueState`, `UNEXPECTED_VALUE`, `VALUE_MISMATCH`.
- Adjusted existing tests: fixture now sets `actual_state=ABSENT` where `actual=None`; added default-state assertion; narrowed the AST float guard (D7) and added its synthetic self-test.
- Documented signature and D1/D2 rules in `docs/EVALUATION_ENGINE.md`, decisions 031–036 in `docs/DECISIONS.md`, plus ownership notes for T13/T22/T25/T27 (absent-vs-null mapping, reject `required` + null expected, `parse_float=Decimal`, empty-string-to-null mapping must be explicit).
- Verified: 69 passed; ruff clean. One local commit; no push.

### 2026-11-26 (T09 normalized_string)
- Added `app/core/normalizers.py` (`normalize_text`) with the approved O8 defaults: NFC, whitespace trim/collapse, optional `casefold()`; NFKC explicitly rejected (ADR-037).
- Extended `evaluate_field` with a `normalized_string` case after the unchanged S0–S3 rules; type-strict (no `str()` coercion), records `normalized_expected`/`normalized_actual` on pass and value mismatch.
- Added `FieldSpec.case_sensitive: bool = True`; kept `EVALUATOR_VERSION` at `0.1.0`.
- New `tests/test_normalizers.py` (15) and 23 `normalized_*` tests in `tests/test_evaluators.py`; all non-ASCII written as `\u` escapes.
- Updated `docs/EVALUATION_ENGINE.md` (rules, NFC rationale, known limits), `docs/DECISIONS.md` (ADR-037..040, O8 normalized_string closed), `docs/PROGRESS.md`, `docs/BACKLOG.md`.
- Verified: 107 passed, ruff clean, collect-only per-file counts recorded above. One local commit; no push (the owner had already pushed T08 themselves).

### 2026-11-26 (STEP 0 count investigation + T10 numeric)
- STEP 0 (no code changes): `test_logging_redaction.py` still has its original **11** tests — `git log --follow` shows its last change was `2380aed` (T03) and `git diff ce65d1f HEAD --stat -- <file>` is empty. Nothing was deleted or renamed, so no restore commit was needed. The T08/T09 count discrepancies were reporting arithmetic errors on my side (documented in the verified-facts section), now corrected in this file.
- Set `git config user.email` to `kunal.prabhakar3369@gmail.com` (old commits keep `kunal@example.com`); pushed T09 as instructed (`2848add..d37baf2`); PR #2 merged as `87804f8` with a green CI run.
- Implemented `parse_decimal`/`NumericParseError` in `app/core/normalizers.py` (US format only, no NaN/Infinity) and the `numeric` dispatch in `evaluate_field` with inclusive tolerance in a 60-digit local Decimal context.
- Added `FieldSpec.tolerance` (rejects non-Decimal/non-finite/negative) and `FailureReason.TOLERANCE_EXCEEDED`; score stays `None`; Decimals recorded in `normalized_*`.
- Retargeted the old `NotImplementedError` test from `numeric` to `date` (T11) so "unimplemented never silently passes" stays covered.
- Updated `EVALUATION_ENGINE.md` (numeric rules + rejected formats + casefold known limit), `DECISIONS.md` (ADR-041..044, O8 numeric closed), `PROGRESS.md`, `BACKLOG.md`.
- Verified: 173 passed; ruff clean; per-file counts 4/9/2/100/5/11/42 = 173. One local commit for T10; not pushed; T11 not started.

### 2026-11-27 (T05b local verification container, historical)
- Added `backend/Dockerfile` (`python:3.12-slim` + `uv 0.11.26` copied from `ghcr.io/astral-sh/uv`; `uv sync --frozen` in two layers so dependencies are cached separately from source) and `backend/.dockerignore` (excludes `.venv`, caches, `*.egg-info`, `.env`).
- Image env: `UV_PROJECT_ENVIRONMENT=/opt/venv` (venv outside `/app`, so the bind mount cannot hide it and the host `.venv` is never used), `PATH=/opt/venv/bin:$PATH` (so `alembic`/`ruff`/`pytest` resolve), `UV_FROZEN=1` (the `uv run alembic` call inside `tests/conftest.py` cannot rewrite `uv.lock`).
- Added a profile-gated `verify` service to `docker-compose.yml`: builds `./backend`, `depends_on` `db` healthy, `POSTGRES_HOST=db`, `POSTGRES_PORT=5432`, DB credentials from `.env`, shared fake `SECRET_KEY` (see `x-backend-env`, not a secret), bind mount `./backend:/app`, command `alembic upgrade head && ruff check . && pytest -v`.
- First run failed with `sh: 1: alembic: not found` (exit 127) because `/opt/venv/bin` was not on `PATH`; fixed by adding it to `ENV PATH` and rebuilding.
- Verified with `db` stopped beforehand: `docker compose --profile verify run --rm verify` started `changeguard-db`, waited for healthy, ran alembic, printed `All checks passed!`, then `173 passed, 2 warnings in 7.54s` — exit code 0.
- Bind-mount proof: a file created on the host was readable at `/app/...` in the container, and `import app.core.types` resolved to `/app/app/core/types.py` (the mount, not site-packages).
- Documented in `README.md` (one command, rebuild note, single-file test form), `docs/BACKLOG.md` (T05b), and the current-state block above. No application code changed; `173` tests and ruff results are unchanged.

### 2026-11-28 (dev service: code updates inside Docker, historical)
- Added a profile-gated `dev` service to `docker-compose.yml` so the API runs in Docker and host code edits take effect there without a rebuild.
- Attempt 1 — bind mount + `uvicorn --reload`: the container saw host edits immediately (`tail -2 /app/app/main.py` showed the new line) but uvicorn never reloaded; Windows bind mounts do not deliver inotify events, so `--reload` is inert here. Reverted that file with `git checkout --`.
- Attempt 2 — `develop.watch` with `action: sync+restart` alongside the bind mount: `docker compose watch` refused to start with `path 'D:\changeguard-ai\backend' also declared by a bind mount volume, this path won't be monitored!` and `none of the selected services is configured for watch` (exit 1).
- Final — `dev` has no bind mount; `develop.watch: action: sync` copies `./backend` into `/app`, and uvicorn runs `--reload --reload-dir /app`. Writes into the container filesystem do raise inotify events.
- Verified: `docker compose --profile dev watch` → `Watch enabled`; `/health` and `/ready` both 200. Appending a comment to `app/main.py` produced `Syncing service "dev" after 1 changes were detected` and `WARNING: WatchFiles detected changes in 'app/main.py'. Reloading...`, a new server process started, and the line was visible inside the container; `/health` stayed 200. Reverting the file produced the same sync + reload and `git status --short backend/app/main.py` was empty.
- Consolidated the duplicated service environment into a top-level `x-backend-env` anchor (`SECRET_KEY: local-docker-not-a-secret`, fake local value) shared by `verify` and `dev`; `docker compose --profile dev --profile verify config --services` → `db`, `dev`, `verify`.
- Cleanup: watch process stopped, `changeguard-dev-1` removed, `changeguard-db` left running and healthy. No application code changed; the 173-test suite is untouched.
- Documented in `README.md` (watch command, why not a bind mount, rebuild rule) and `docs/BACKLOG.md` (T05b scope).

### 2026-11-29 (T10b numeric hardening)
- Both pending `FieldSpec` tolerance hardenings are **kept** and are now covered by tests: `test_field_spec_tolerance_rejects_str`, `..._rejects_float` (both expect `ValueError` matching `decimal.Decimal`), `..._rejects_nan`, `..._rejects_infinity` (both expect `ValueError` matching `finite`). Previously only the negative-tolerance guard had a test, so a refactor could have dropped the type/finiteness guards silently.
- Rejected trailing and bare decimal points: `_AMOUNT_RE` fraction group changed from `(?:\\.(?P<frac>[0-9]*))?` to `(?:\\.(?P<frac>[0-9]+))?`. `"5."` and `".5"` are now `unparseable` instead of parsing as `5` / `0.5`. Added both strings to the `test_parse_decimal_rejects_bad_strings` parametrization and added evaluator-level coverage (`test_numeric_trailing_dot_actual_fails_unparseable_when_optional`).
- Empty-string routing was verified, not changed: `required=True` routes `""` to `EMPTY` (presence gate runs before the numeric parser), optional routes it to `UNPARSEABLE`. This follows the ADR-034 ordering and is now recorded as ADR-045 instead of being implicit.
- Added `test_numeric_nan_decimal_actual_fails_unparseable`, `test_numeric_infinity_decimal_actual_fails_unparseable` and `test_numeric_nan_expected_raises_value_error` (a `Decimal("NaN")` in the dataset is a `ValueError`, not a silently-passing comparison), plus `test_numeric_sub_cent_difference_above_tolerance_fails` (`1200.020000001` vs `1200.00` at tolerance `0.02`) and `test_numeric_decimal_expected_with_grouped_string_actual_passes`.
- Docs: ADR-045 in `docs/DECISIONS.md`, the decimal-point rule in `docs/EVALUATION_ENGINE.md`, this entry and the current-state block.
- Verified: `uv run pytest -q` → `185 passed, 2 warnings in 24.16s` (173 + 12 new); `uv run ruff check .` → `All checks passed!`. Per-file: boundary 4, types 13, db 2, evaluators 106, health 5, logging 11, normalizers 44 (sum 185). No application behavior changed beyond the decimal-point rule. Not committed.

### 2026-11-30 (M2 evaluation core)

| Ticket | Commit | Tests passed | Change |
|---|---|---:|---|
| T10b | `9b43a3c` | 185 | Numeric hardening and tolerance guard coverage |
| T11 | `1cd5ada` | 234 | Date evaluator and ambiguity coverage |
| T12 | `43cb25c` | 261 | JSON Schema and subtotal/tax/total case-level validation |
| T13 | `aa3ed77` | 274 | Ordered case evaluation with field, schema, and rule results |
| T14 | `dd8f41b` | 294 | Case and field regression classification with precedence coverage |
| T15 | `37b373c` | 314 | Release policy and exact Decimal thresholds |
| T16 | `0e730cd` | 321 | Deterministic Markdown and JSON reports with reviewed golden files |
| T17 | `47ac3c0` | 325 | Reproducible 25-invoice dataset and binary checkout verification |

The T17 Docker gate passed with 325 tests, zero failures, zero skips, and two dependency deprecation
warnings. Ruff passed. The boundary suite and float guard passed with the full suite. Locked
dependencies are jsonschema 4.26.0 (MIT, runtime), ReportLab 5.1.2 (BSD, dev), and pypdf 7.2.0
(BSD-3-Clause, dev).

Two independent generations matched the SHA-256 hashes of the 25 fixtures and ground truth.
All 25 originals, staged blobs, checkout-filter outputs, and isolated checkout files matched after
the approved scoped Git binary attribute. Visual review covered all 30 pages and every hard case.
Poppler's local ArialUnicode and Symbol display-font warnings had no observed effect on rendering
or text extraction. Starlette 0.37.2 still uses the deprecated multipart import and AnyIO
BlockingPortal alias. The Technical Lead accepted these warnings as non-blocking.

Final milestone verification on the Docker verification service collected 325 tests in 13 files. The verbose run passed all 325 tests in 10.38 seconds, with zero failures, zero skips, and the two warnings above. Ruff reported `All checks passed!`.

### M2 integration infrastructure

The optional Docker profiles now use a private, temporary PostgreSQL service with a dedicated local password. Verification runs from the built source snapshot without a host bind mount. Git, the build context, and Compose Watch exclude local environment files while retaining the example template. The original 173-test run above describes the earlier container configuration.

### 2026-12-01 (M3 authenticated projects and immutable datasets)

| Ticket | Commit | Focused tests passed | Full suite passed |
|---|---|---:|---:|
| T06 | `7f0b6bc` | 18 | 343 |
| T18 | `076f7e6` | 5 | 348 |
| T19 | `1401584` | 11 | 359 |
| T20 | `7267d9b` | 10 | 369 |
| T21 | `563bee5` | 8 | 377 |
| T22 | `3583836` | 22 | 394 |
| T23 | `c75df74` | 3 | 397 |
| Security hardening | `e48c84c` | 84 | 403 |

Frozen Python 3.12 checks used disposable PostgreSQL 16. The integration gate passed 91 tests
and the full suite passed all 403 in 20.25 seconds with zero failures and skips. Ruff passed.
Alembic upgraded from `22c2abd61d28` through `31d3a0846f10` to `41d3a0846f10`, then
downgraded to M2 and re-upgraded to the same single head. A Windows checkout had converted the
manifest to CRLF. Restoring the committed LF bytes allowed the untouched M2 reproducibility test
to run. All 25 PDFs and the ground-truth JSON matched their M2 hashes.

The import used actual HTTP routes, signed test identities, local storage, and PostgreSQL.
It checked all 25 hashes and exact expected values, tags and owner isolation. After an expected
value edit, dataset v1 kept its original pins and field specs. Dataset v2 used the new version.
Representative pinned values passed through the existing M2 evaluator. Separate DB sessions
exercised concurrent duplicate uploads and version allocation. Injected write errors verified rollback.

M3 verifies configured JWKS and legacy HS256 and signs private downloads. Supabase JWKS and
Storage responses were mocked. Live Supabase smoke is pending test-project configuration.
Starlette 0.37.2 still emits the two M2 dependency warnings for the multipart import and AnyIO
BlockingPortal alias. O6 is resolved at a configurable 10 MiB. T26 owns extraction and O7. M5
owns baseline execution-error release policy.

### 2026-12-04 (M4.1 — T24 workflow versions and baseline API)
- Added `WorkflowVersion` model (`backend/app/models/records.py`) and Alembic migration `52e4b1957a20` (`workflow_versions` table with `UNIQUE(project_id, version_number)`, `CHECK(version_number > 0)`, `ix_workflow_versions_project_id`, and partial unique index `uq_workflow_versions_project_baseline` on `project_id WHERE is_baseline IS TRUE`).
- Implemented `backend/app/services/workflows.py` and `backend/app/api/routes/workflows.py` (`POST /projects/{id}/workflow-versions`, `GET /projects/{id}/workflow-versions`, `GET /workflow-versions/{id}`, `POST /workflow-versions/{id}/mark-baseline`; no generic `PATCH`/`DELETE`).
- Server computes deterministic SHA-256 `prompt_hash` over UTF-8 `prompt_template` bytes, enforces strict non-secret `config` allowlist + recursive credential-key rejection, validates offline Draft 2020-12 `extraction_schema` without remote `$ref`/`$dynamicRef`, and serializes version allocation and baseline switching with parent project `FOR UPDATE` row locks.
- Added 53 tests in `backend/tests/test_workflows.py` covering DB constraints, creation, hashing, auth/ownership, archived projects, baseline switching, immutability, concurrency/rollbacks, and security.
- Verified: frozen Python 3.12 Docker image (`changeguard-m3-final-898fbdc546-verify:latest`) against disposable PostgreSQL 16 passed Alembic upgrade, `ruff check .` (`All checks passed!`), and `461 passed, 2 warnings in 32.31s` (0 failures, 0 skips). `gitleaks` found 0 leaks in T24 files.

### 2026-12-04 (M4.2 — T25–T30 workflow execution, worker, and field evaluations)
- **T25 (`3dbf39d`):** Added `backend/app/adapters/llm.py` (`MockLLMProvider`, `ReplayLLMProvider`, `GeminiLLMProvider` via `httpx`, `parse_extraction_output` with `parse_float=Decimal`, duplicate-key/non-finite rejection, max 2 transient retries), `GEMINI_API_KEY` settings/redaction, and provider-scoped `recording` validation under `sample_data/recordings/*.json`. Verified: 479 passed.
- **T26 (`ef646be`):** Added `Storage.read_bytes`, `backend/app/adapters/pdf.py` (`PypdfTextExtractor`, no OCR, byte/page/char budgets), and `backend/app/adapters/evidence.py` (`verify_evidence`). Verified against all 25 committed PDFs (30 pages). Verified: 486 passed.
- **T27 (`d143a9b`):** Added `backend/app/services/case_runner.py` (`load_case_execution_input` enforcing pinned `expected_output_id` and project boundaries, `run_single_case`, `estimate_cost`). Verified: 489 passed.
- **T28 (`44d2307`):** Added `EvaluationRun` and `CaseResult` (`63f5c2a68b31`), `backend/app/services/runs.py`, and `backend/app/api/routes/runs.py` (`POST /projects/{id}/evaluation-runs` → `202 PENDING`, `GET` run/results endpoints). Verified: 492 passed.
- **T29 (`fe7a599`):** Added `backend/app/worker/` (`python -m app.worker`, `SELECT ... FOR UPDATE SKIP LOCKED`, `lease_token` fencing, heartbeat thread, bounded concurrency 3, O5 fail-closed stale recovery). Verified: 496 passed.
- **T30 (`19d2852`) & Integration (`b3e08e2`):** Added `FieldEvaluation` (`74a6d3b79c42`), `backend/app/services/evaluation_persistence.py` (M2 `evaluate_case` + `$` schema row persistence), `CaseResultView.field_evaluations`, and `backend/tests/test_m4_integration.py`. Verified: 499+ passed, Ruff clean, `gitleaks` clean on all M4 files.

### 2026-12-04 (M5 — T31–T34 comparisons, release policies, reports, and demo)

| Ticket | Commit | Migration | Full suite passed | Summary |
|---|---|---|---:|---|
| T31 | `3208ed4` | `85b7e4c80d53` | 502 | Persisted `comparisons` & `regression_results`, idempotent `POST/GET` & filtered `regressions` |
| T32 | `b8c8f5d` | `96c8f5d91e64` | 504 | `release_policies` & immutable `release_decisions` with `policy_snapshot` and baseline safety gate |
| T33 | `514296d` | — | 505 | `GET /comparisons/{id}/report?format=json\|md` via M2 `render_json`/`render_markdown` |
| T34 | `443f7a3` | — | 507 | Deterministic `v1`/`v2`/`v3` replay recordings (`generate_recordings.py`) & 25-invoice HTTP+PG+worker integration tests |

- Verified in frozen Python 3.12.16 Docker image (`changeguard-m3-final-898fbdc546-verify:latest`) against disposable PostgreSQL 16: Alembic upgrade/downgrade/upgrade clean (`96c8f5d91e64` single head), `ruff check .` passed (`All checks passed!`), `507 passed, 2 warnings` (0 failures, 0 skips), and `gitleaks` clean on all M5 commits and `backend/app`.
- All 25 committed sample PDFs and `ground_truth.json` remained unmodified (`02d2af12592acf36571ecf68639c8ed577ccf9fdc06761b717cb51006b6a210b`).

### 2026-12-05 (M6 — T35–T37 personal API tokens, CLI, and CI regression gate)

| Ticket | Commit | Migration | Suite passed | Summary |
|---|---|---|---:|---|
| T35 | `c0521fa` | `a7b8c9d0e1f2` | 510 (backend) | Hashed `cg_pat_` `api_tokens`, JWT-only token CRUD, PAT auth coexistence, log redaction |
| T36 | `9f6f6a9` | — | 5 (CLI) | `cli/` Typer `changeguard evaluate` package, `uv.lock`, HTTP-only client, exit codes 0/1/2/3 |
| T37 | `cb47adc` | — | 512 (backend) + 5 (CLI) | `.github/workflows/changeguard-example.yml`, `ci.yml` CLI job, `ci_demo.py` deterministic harness |

- Local deterministic replay (`v1 -> v2` exit 1 FAIL, `v1 -> v3` exit 0 PASS) verified against disposable PostgreSQL 16; hosted failing GitHub Actions run remains pending publication.

### 2026-12-05 (M7 — T38–T43 React + TypeScript + Vite UI)

| Ticket | Commit | Frontend Vitest | Summary |
|---|---|---:|---|
| T38 | `842b17d` | 2 | Vite + React + TS strict scaffold, OpenAPI `schema.d.ts`, `ChangeGuardApiClient`, Supabase/mock auth |
| T39 | `e0fca0a` | 5 | Project CRUD, archived read-only enforcement, multipart PDF upload (409/413/415/422/503), 300s capability links |
| T40 | `38c0b2f` | 6 | 7-field invoice expectation editor (`value`/`null`/`absent`), `PUT /expected` append, immutable dataset pins |
| T41 | `830da35` | 7 | Immutable workflow versions, `mark-baseline`, `202 PENDING` run submission, bounded `AbortController` polling |
| T42 | `7fb3210` | 9 | Comparison dashboard with pass-rate denominators, URL-synced regression filters, deep links |
| T43 | `059fdee` | 11 | Failure drilldown, `VERIFIED`/`UNVERIFIED`/`NOT_PROVIDED` evidence triad, policy decisions, escaped reports |

- Verified in isolated committed tree (`npm ci`, `npm run generate:api`, `tsc --noEmit`, `eslint .`, `vitest run` 11 passed, `vite build`), alongside M1–M6 backend (`512 passed`) and CLI (`5 passed`) regression suites. Live Supabase browser login and Playwright browser E2E remain unexecuted.
