"""Deterministic field evaluators (docs/EVALUATION_ENGINE.md).

Pure Python only: no DB/HTTP/env/clock, no float, no logging.
State and presence rules run before evaluator dispatch; an evaluator type
that is not implemented yet raises ``NotImplementedError`` instead of
silently passing.
"""

import decimal

from app.core.normalizers import (
    DateParseError,
    NumericParseError,
    normalize_text,
    parse_date,
    parse_decimal,
)
from app.core.types import (
    EvaluatorType,
    FailureReason,
    FieldResult,
    FieldSpec,
    ValueState,
)


def evaluate_field(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    *,
    actual_state: ValueState,
) -> FieldResult:
    """Evaluate one field deterministically.

    Presence and state rules (docs/EVALUATION_ENGINE.md, decisions D1-D3):
    - expected null + actual ABSENT/NULL -> pass, unless ``spec.required``,
      which fails ``missing`` (D1: a required promise never silently passes).
    - expected null + actual PRESENT -> fail ``unexpected_value`` (D2),
      except the ``required`` evaluator, which passes when the value is
      present and non-empty (D3: required checks presence only).
    - expected non-null + actual ABSENT/NULL -> fail ``missing``.
    - ``spec.required`` + empty/whitespace-only actual -> fail ``empty``
      (evaluated for non-``required`` evaluators; the ``required``
      evaluator always applies the non-empty gate itself).

    Raises ValueError when ``actual`` contradicts ``actual_state``.
    """
    if actual_state is ValueState.PRESENT and actual is None:
        raise ValueError(
            "actual_state=PRESENT requires a non-None actual; "
            "use ABSENT for a missing key or NULL for an explicit null"
        )
    if actual_state in (ValueState.ABSENT, ValueState.NULL) and actual is not None:
        raise ValueError(
            f"actual_state={actual_state.value} requires actual=None; "
            "an absent or null state cannot carry a value"
        )

    if spec.evaluator_type in (EvaluatorType.JSON_SCHEMA, EvaluatorType.CUSTOM_RULE):
        raise ValueError("case-level evaluator; use app.core.case_checks")

    if expected is None:
        if actual_state in (ValueState.ABSENT, ValueState.NULL):
            if spec.required:
                # D1: required wins over the expected-null pass rule.
                return _build_result(
                    spec,
                    expected,
                    actual,
                    actual_state,
                    passed=False,
                    failure_reason=FailureReason.MISSING,
                )
            return _build_result(spec, expected, actual, actual_state, passed=True)
        if spec.evaluator_type is EvaluatorType.REQUIRED:
            return _evaluate_required(expected, actual, spec, actual_state)
        # D2: a value appeared where the dataset says null.
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.UNEXPECTED_VALUE,
        )

    if actual_state in (ValueState.ABSENT, ValueState.NULL):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.MISSING,
        )

    if (
        spec.required
        and spec.evaluator_type is not EvaluatorType.REQUIRED
        and _is_empty(actual)
    ):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.EMPTY,
        )

    match spec.evaluator_type:
        case EvaluatorType.EXACT:
            return _evaluate_exact(expected, actual, spec, actual_state)
        case EvaluatorType.REQUIRED:
            return _evaluate_required(expected, actual, spec, actual_state)
        case EvaluatorType.NORMALIZED_STRING:
            return _evaluate_normalized_string(expected, actual, spec, actual_state)
        case EvaluatorType.NUMERIC:
            return _evaluate_numeric(expected, actual, spec, actual_state)
        case EvaluatorType.DATE:
            return _evaluate_date(expected, actual, spec, actual_state)
        case _:
            raise NotImplementedError(
                f"evaluator not implemented: {spec.evaluator_type.value}"
            )


def _build_result(
    spec: FieldSpec,
    expected: object | None,
    actual: object | None,
    actual_state: ValueState,
    *,
    passed: bool,
    failure_reason: FailureReason | None = None,
    normalized_expected: object | None = None,
    normalized_actual: object | None = None,
) -> FieldResult:
    """Stamp field_path, evaluator_type and severity from the spec (D4: score stays None)."""
    return FieldResult(
        field_path=spec.field_path,
        expected=expected,
        actual=actual,
        evaluator_type=spec.evaluator_type,
        passed=passed,
        actual_state=actual_state,
        failure_reason=failure_reason,
        severity=spec.severity,
        normalized_expected=normalized_expected,
        normalized_actual=normalized_actual,
    )


def _is_empty(value: object) -> bool:
    """True only for None and empty/whitespace-only strings.

    Deliberately not truthiness: ``0`` and ``False`` are present values.
    """
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    return False


def _evaluate_exact(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    actual_state: ValueState,
) -> FieldResult:
    """Strict equality after an exact type check; no normalization (EVALUATION_ENGINE)."""
    if type(actual) is not type(expected):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.TYPE_MISMATCH,
        )
    if actual != expected:
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.VALUE_MISMATCH,
        )
    return _build_result(spec, expected, actual, actual_state, passed=True)


def _evaluate_required(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    actual_state: ValueState,
) -> FieldResult:
    """Present and non-empty only; never compares against expected (D3)."""
    if _is_empty(actual):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.EMPTY,
        )
    return _build_result(spec, expected, actual, actual_state, passed=True)


def _evaluate_normalized_string(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    actual_state: ValueState,
) -> FieldResult:
    """Normalize both sides (NFC, whitespace collapse, optional casefold) then compare.

    No ``str()`` coercion: a non-str on either side is a type error. The
    normalized forms are recorded on pass and on value mismatch so the
    report can show what was normalized (EVALUATION_ENGINE principle 3).
    """
    if not isinstance(expected, str) or not isinstance(actual, str):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.TYPE_MISMATCH,
        )
    normalized_expected = normalize_text(expected, case_sensitive=spec.case_sensitive)
    normalized_actual = normalize_text(actual, case_sensitive=spec.case_sensitive)
    passed = normalized_expected == normalized_actual
    return _build_result(
        spec,
        expected,
        actual,
        actual_state,
        passed=passed,
        failure_reason=None if passed else FailureReason.VALUE_MISMATCH,
        normalized_expected=normalized_expected,
        normalized_actual=normalized_actual,
    )


def _evaluate_numeric(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    actual_state: ValueState,
) -> FieldResult:
    """Compare amounts as ``Decimal`` with an inclusive tolerance (never float).

    The expected value comes from the dataset: if it cannot be parsed the
    dataset itself is wrong, so this raises ``ValueError`` (T22 must reject
    such specs at dataset creation). The actual value comes from the model
    output: bad types fail ``type_mismatch``, unparseable strings fail
    ``unparseable``. Parsed Decimals are recorded on pass and on tolerance
    failure; score stays ``None`` (D4).
    """
    try:
        expected_decimal = parse_decimal(expected)
    except NumericParseError as exc:
        raise ValueError(
            f"invalid numeric expected value for field {spec.field_path!r}: {exc}"
        ) from exc

    if (
        isinstance(actual, bool)
        or isinstance(actual, float)
        or not isinstance(actual, int | decimal.Decimal | str)
    ):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.TYPE_MISMATCH,
        )
    try:
        actual_decimal = parse_decimal(actual)
    except NumericParseError:
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.UNPARSEABLE,
        )

    with decimal.localcontext() as ctx:
        ctx.prec = 60  # large amounts must not round silently
        difference = abs(actual_decimal - expected_decimal)
        passed = difference <= spec.tolerance

    return _build_result(
        spec,
        expected,
        actual,
        actual_state,
        passed=passed,
        failure_reason=None if passed else FailureReason.TOLERANCE_EXCEEDED,
        normalized_expected=expected_decimal,
        normalized_actual=actual_decimal,
    )


def _evaluate_date(
    expected: object | None,
    actual: object | None,
    spec: FieldSpec,
    actual_state: ValueState,
) -> FieldResult:
    expected_error = f"invalid date expected value for field {spec.field_path!r}"
    if not isinstance(expected, str):
        raise ValueError(expected_error)
    try:
        expected_iso = parse_date(expected, date_order=None)
    except DateParseError as exc:
        raise ValueError(expected_error) from exc
    if expected != expected_iso:
        raise ValueError(expected_error)

    if not isinstance(actual, str):
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason.TYPE_MISMATCH,
        )
    try:
        actual_iso = parse_date(actual, date_order=spec.date_order)
    except DateParseError as exc:
        return _build_result(
            spec,
            expected,
            actual,
            actual_state,
            passed=False,
            failure_reason=FailureReason(exc.kind),
        )

    passed = expected_iso == actual_iso
    return _build_result(
        spec,
        expected,
        actual,
        actual_state,
        passed=passed,
        failure_reason=None if passed else FailureReason.VALUE_MISMATCH,
        normalized_expected=expected_iso,
        normalized_actual=actual_iso,
    )
