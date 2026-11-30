# Evaluation Engine (app/core) — the portfolio centerpiece

The evaluation core is deterministic Python. It performs no database, HTTP, filesystem, environment, or clock access.

## Principles
1. Deterministic over LLM judging. 2. Preserve raw outputs. 3. Normalize transparently (record what was normalized).
4. Explain every failure in `failure_reason`. 5. Missing execution is never a pass.
6. Thresholds are configurable. 7. Version the evaluator (`EVALUATOR_VERSION` constant stored with runs).

## Field evaluation
`evaluate_field(expected, actual, spec, *, actual_state) -> FieldResult{passed, evaluator_type, score|None, failure_reason|None, severity, expected, actual, actual_state, normalized_expected|None, normalized_actual|None}`

Presence/state rules (T08, decisions D1–D4 in docs/DECISIONS.md): actual values carry a `ValueState` —
`present` (key holds a value), `absent` (key missing), `null` (explicit JSON null) — passed as the required
keyword `actual_state` and echoed in `FieldResult.actual_state`.
- expected null + actual absent/null → pass, unless `required: true`, which fails `missing` (D1: a required promise never silently passes).
- expected null + actual present → fail `unexpected_value` (D2); the `required` evaluator passes when the value is present and non-empty (D3: required checks presence only).
- expected non-null + actual absent/null → fail `missing`.
- `required: true` + empty/whitespace-only actual → fail `empty` (never truthiness: `0` and `False` are present values).
- All current evaluators leave `score` as `None`. State/value contradictions raise `ValueError`.

Ownership notes for later tickets:
- T13 (`evaluate_case`) and T27 (case runner) own the raw-output mapping: missing key → `absent`, explicit null → `null`.
  Any empty-string-to-null mapping must be an explicit, documented normalization step, never implicit.
- T22 (dataset version) must reject field specs with `required: true` and a null expected value (D1/D3 contradiction).
- T25 (provider adapters) and T27 must parse model JSON with `parse_float=Decimal` — never float (ADR-008).

### Evaluators
- **exact**: strict equality after type check. No normalization.
- **normalized_string** (T09, confirmed in O8): runs after the presence/state rules above. Both expected and actual must be `str` —
  any other type fails `type_mismatch` with **no `str()` coercion**. Both sides are normalized with `normalize_text`
  (`backend/app/core/normalizers.py`) in this order: (1) Unicode **NFC** (canonical composition, so composed vs decomposed
  input compare equal — NFKC is deliberately NOT used because compatibility folding can change meaning); (2) trim and collapse
  every whitespace run (`" ".join(value.split())` — spaces, tabs, newlines, NBSP) to a single space; (3) if `case_sensitive: false`
  (spec default `true`), apply `casefold()` last, so `Straße` and `STRASSE` compare equal. Equal normalized values → pass,
  otherwise fail `value_mismatch`. The normalized forms are recorded on the result as `normalized_expected`/`normalized_actual`
  for both pass and value mismatch (normalization is transparent, principle 3). Score is `None`.
  **Known limits:** punctuation and dash variants are significant (`Acme Ltd.` ≠ `Acme Ltd`, en dash ≠ hyphen) and
  zero-width characters (e.g. U+200B) are NOT treated as whitespace and are NOT removed — both are expected differences until
  a future ticket decides otherwise. Also: `casefold()` runs after NFC, so for a small number of characters the folded string
  may no longer be in NFC form (unverified, low risk; no code change — document only, ADR-044).
- **numeric** (T10, confirmed in O8): runs after the presence/state rules above. Uses `parse_decimal` (`backend/app/core/normalizers.py`),
  which accepts `int` (never `bool`), finite `Decimal`, and `str` only; a `float` reaching this evaluator means the model JSON was not
  parsed with `parse_float=Decimal`, so it fails `type_mismatch` (as do `bool` and any other type). String format: surrounding whitespace
  trimmed, optional `+`/`-` sign, digits with optional **US** 3-digit thousands grouping (`1,180.50`), `.` as decimal separator
  that must be followed by at least one digit (T10b: a trailing or bare decimal point such as `5.` or `.5` is rejected).
  **Rejected as `unparseable`** (actual) / `ValueError` (expected — a dataset bug, validated by T22 at dataset creation): currency
  symbols/codes, exponent notation (`1e3`), European grouping (`1.180,50`), accounting negatives (`(100.00)`), `12%`, `NaN`,
  `Infinity`, empty string, and misplaced/mis-grouped commas (`1,18`, `1,000,000,0000`). `parse_decimal` never returns a
  non-finite value.
  Comparison: `abs(actual - expected) <= spec.tolerance`, **inclusive**, evaluated inside `decimal.localcontext()` with `prec=60`
  to preserve sub-cent comparisons for the supported invoice amounts; `FieldSpec.tolerance: Decimal = Decimal("0")` (negative or non-finite tolerance → `ValueError`).
  Failure reasons: `type_mismatch`, `unparseable`, or new `tolerance_exceeded`. Score stays `None` (D4); the parsed Decimals are
  recorded as `normalized_expected`/`normalized_actual` on pass and on tolerance failure. T25/T27 must parse model JSON with
  `parse_float=Decimal` so floats never reach this evaluator.
- **date**: normalize actual text by trimming and collapsing whitespace. Parse the first matching format.

  | Format | Pattern | Example |
  |---|---|---|
  | F1 | Four-digit year, two-digit month, two-digit day separated by hyphens | `2026-01-15` |
  | F2 | One- or two-digit day, English month name, four-digit year | `15 Jan 2026` |
  | F3 | English month name, one- or two-digit day, comma and space, four-digit year | `January 15, 2026` |
  | F4 | Two one- or two-digit components and a four-digit year, using the same slash, dot, or hyphen twice | `03/04/2026` |

  The case-insensitive month table accepts January/Jan, February/Feb, March/Mar, April/Apr, May,
  June/Jun, July/Jul, August/Aug, September/Sep, October/Oct, November/Nov, and December/Dec.
  F4 without `FieldSpec.date_order` is `ambiguous`, even when the first number exceeds 12.
  Set `DateOrder.DMY` or `DateOrder.MDY` to interpret F4. The year range is 1900–2100 inclusive.
  Invalid calendar dates, unknown month spellings such as `Sept` or `Sep.`, two-digit years, and
  timestamps are `unparseable`. A present non-string actual is `type_mismatch`. After presence
  handling, expected dates must be canonical F1 strings. An invalid expected date raises
  `ValueError`. Date matches and mismatches record the two ISO-normalized values.
- **required** checks presence and rejects empty or whitespace-only strings.

## Case evaluation

`evaluate_case(expected, actual, field_specs, *, schema=None, schema_severity=Severity.CRITICAL, rules=())`
returns `CaseEvaluation`, with an ordered result tuple and `passed_count`, `failed_count`, and `all_passed`.
Both inputs must be mappings. A field spec must refer to a key in the expected mapping, where a
missing key raises `ValueError` and an explicit null is valid input to the presence rules. Field
paths must be unique, flat, and outside the reserved `$` namespace. Extra keys are ignored by
field evaluation. Whole-output checks see the entire actual mapping.

- **JSON Schema** (`$`) evaluates the actual mapping with JSON Schema Draft 2020-12. Invalid schemas
  raise `ValueError`. Local fragment references work, and remote `$ref` and `$dynamicRef` values
  are rejected. The result records up to five `schema_invalid` errors, sorted by stringified
  path elements and message.
- **Custom rule** (`$rule:subtotal_plus_tax_equals_total`) compares actual subtotal plus tax to
  actual total using Decimal with an inclusive tolerance. Missing or null tax counts as zero.
  Missing, null, or unparseable subtotal or total, or an unparseable tax, yields
  `inputs_unavailable` with the field name. A difference above tolerance yields `rule_failed`
  with the difference.
- Results appear in field-spec order, then the schema result, then rules in input order. Case-level
  results carry null expected and actual values, `ValueState.ABSENT`, and optional detail. Calling
  `evaluate_field` with either case-level evaluator raises `ValueError`.

## Regression classification

`compare_runs` compares the sorted union of case IDs. For a missing case or execution error, it
emits a single `$case` row with null severity and field results. The explanation identifies the
affected sides. Case-level precedence is missing case, then execution error. Two successful
cases proceed to field comparison.

Field-level precedence, first match wins:

1. Missing case status, or a missing field result on a succeeded side → `MISSING_RESULT`
2. Either side has `EXECUTION_ERROR` → `EXECUTION_ERROR`
3. Both pass → `UNCHANGED_PASS`
4. Baseline passes and candidate fails → `REGRESSION`
5. Baseline fails and candidate passes → `IMPROVED`
6. Both fail → `UNCHANGED_FAIL`

Field rows use the candidate severity when present and the baseline severity otherwise. Results
are sorted by case ID and field path. Run statistics count each run's own succeeded cases and
checks. Missing cases and execution errors count as problems for that run. Field pass rates use
checks from succeeded cases, including evaluated schema and business rules. The comparison also
counts failed candidate schema checks. The caller owns run lifecycle and dataset-version checks.

## Release policy

`evaluate_policy(comparison, policy)` always runs `evaluated_fields_present` and
`no_missing_results` first. Zero candidate fields or any missing result causes `FAIL`, including
with an empty policy. Configured rules run in order and may repeat.

- `no_critical_regression` and `no_high_regression` require zero regressions of that severity.
- `min_pass_rate` compares candidate passed fields to the threshold times total candidate fields
  using exact Decimal multiplication. No evaluated fields fails the rule.
- `max_execution_error_rate` compares candidate cases with problems to the threshold times total
  cases. Zero cases fails the rule. Baseline execution errors are visible in rows and statistics.
  No M2 policy rule gates baseline execution errors.
- `schema_valid` requires zero failed candidate schema checks.

Rate thresholds are finite Decimals from zero to one inclusive. The result includes the decision,
ordered rule outcomes, observations, thresholds, and messages. A failed `fail` rule takes
precedence over failed `review` rules, yielding `FAIL`. Review-only failures yield
`REVIEW_REQUIRED`. Otherwise the decision is `PASS`.

## Reports

`render_markdown` and `render_json` consume supplied comparison and decision data. Markdown orders
its sections as summary, policy rules, regressions, improvements, existing failures, execution
errors and missing results, and limitations. Regression rows sort critical to low, then case ID
and field path. Markdown shows null as `null`, escapes table pipes, flattens newlines, and truncates
display values after 200 characters. Empty sections print `None.`. JSON has `schema_version: 1` and
serializes Decimals as strings and enums as values. Both formats include synthetic dataset status
and include latency and estimated cost when supplied. Reports use field values and exclude raw
document text. PASS and FAIL fixtures cover both formats.

## Test matrix (minimum)
Each evaluator: pass, fail, missing, null/optional, edge values (rounding at tolerance boundary, ambiguous date, comma/dot amounts).
Classifier: every field-precedence row and case-level presence/status combinations. Policy: PASS / REVIEW / FAIL paths, zero-case FAIL, boundary values for thresholds.
Boundary test: no forbidden imports inside app/core.
