"""Deterministic checks on a case's complete normalized output."""

from collections.abc import Mapping
from decimal import Decimal, localcontext

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError

from app.core.normalizers import NumericParseError, parse_decimal
from app.core.types import EvaluatorType, FailureReason, FieldResult, RuleSpec, Severity, ValueState

SCHEMA_FIELD_PATH = "$"
RULE_FIELD_PREFIX = "$rule:"


def _check_local_refs(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in ("$ref", "$dynamicRef") and (
                not isinstance(child, str) or not child.startswith("#")
            ):
                raise ValueError(f"schema {key} must be a local fragment")
            _check_local_refs(child)
    elif isinstance(value, list | tuple):
        for child in value:
            _check_local_refs(child)


def validate_schema(
    output: Mapping[str, object],
    schema: Mapping[str, object],
    *,
    severity: Severity,
) -> FieldResult:
    if not isinstance(output, Mapping):
        raise TypeError("output must be a Mapping")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError(f"invalid JSON schema: {exc.message}") from exc
    _check_local_refs(schema)

    # Use the bundled registry without the validator's default remote retrieval.
    validator = Draft202012Validator(schema, registry=validators.SPECIFICATIONS)
    errors = sorted(
        validator.iter_errors(dict(output)),
        key=lambda error: (tuple(map(str, error.absolute_path)), error.message),
    )
    return FieldResult(
        field_path=SCHEMA_FIELD_PATH,
        expected=None,
        actual=None,
        evaluator_type=EvaluatorType.JSON_SCHEMA,
        passed=not errors,
        actual_state=ValueState.ABSENT,
        failure_reason=FailureReason.SCHEMA_INVALID if errors else None,
        severity=severity,
        detail="; ".join(f"{error.json_path}: {error.message}" for error in errors[:5])
        if errors
        else None,
    )


def check_rule(output: Mapping[str, object], rule: RuleSpec) -> FieldResult:
    if rule.rule != "subtotal_plus_tax_equals_total":
        raise ValueError(f"unknown business rule: {rule.rule}")

    failure_reason = None
    detail = None
    amounts: dict[str, Decimal] = {}
    for name in ("subtotal", "tax_amount", "total_amount"):
        value = output.get(name)
        if name == "tax_amount" and value is None:
            value = 0
        try:
            amounts[name] = parse_decimal(value)
        except NumericParseError:
            failure_reason = FailureReason.INPUTS_UNAVAILABLE
            detail = f"{name} is missing or unparseable"
            break
    else:
        with localcontext() as context:
            context.prec = 60
            difference = abs(amounts["subtotal"] + amounts["tax_amount"] - amounts["total_amount"])
        if difference > rule.tolerance:
            failure_reason = FailureReason.RULE_FAILED
            detail = f"subtotal + tax != total (difference {difference})"

    return FieldResult(
        field_path=f"{RULE_FIELD_PREFIX}{rule.rule}",
        expected=None,
        actual=None,
        evaluator_type=EvaluatorType.CUSTOM_RULE,
        passed=failure_reason is None,
        actual_state=ValueState.ABSENT,
        failure_reason=failure_reason,
        severity=rule.severity,
        detail=detail,
    )
