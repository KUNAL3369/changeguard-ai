"""Compose field and case-level checks without changing their semantics."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.core.case_checks import check_rule, validate_schema
from app.core.evaluators import evaluate_field
from app.core.types import EvaluatorType, FieldResult, FieldSpec, RuleSpec, Severity, ValueState


@dataclass(frozen=True, slots=True)
class CaseEvaluation:
    results: tuple[FieldResult, ...]

    @property
    def passed_count(self) -> int:
        return sum(result.passed for result in self.results)

    @property
    def failed_count(self) -> int:
        return len(self.results) - self.passed_count

    @property
    def all_passed(self) -> bool:
        return all(result.passed for result in self.results)


def evaluate_case(
    expected: Mapping[str, object],
    actual: Mapping[str, object],
    field_specs: Sequence[FieldSpec],
    *,
    schema: Mapping[str, object] | None = None,
    schema_severity: Severity = Severity.CRITICAL,
    rules: Sequence[RuleSpec] = (),
) -> CaseEvaluation:
    if not isinstance(expected, Mapping) or not isinstance(actual, Mapping):
        raise TypeError("expected and actual must be mappings")

    seen: set[str] = set()
    results: list[FieldResult] = []
    for spec in field_specs:
        path = spec.field_path
        if "." in path or path.startswith("$"):
            raise ValueError(f"unsupported field path: {path!r}")
        if path in seen:
            raise ValueError(f"duplicate field path: {path!r}")
        seen.add(path)
        if path not in expected:
            raise ValueError(f"no expected value for field {path!r}")
        if spec.evaluator_type in (EvaluatorType.JSON_SCHEMA, EvaluatorType.CUSTOM_RULE):
            raise ValueError("case-level checks belong in schema or rules")

        if path not in actual:
            value, state = None, ValueState.ABSENT
        else:
            value = actual[path]
            state = ValueState.NULL if value is None else ValueState.PRESENT
        results.append(evaluate_field(expected[path], value, spec, actual_state=state))

    if schema is not None:
        results.append(validate_schema(actual, schema, severity=schema_severity))
    results.extend(check_rule(actual, rule) for rule in rules)
    return CaseEvaluation(tuple(results))
