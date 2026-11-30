"""Render deterministic release reports from completed evaluation data."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from decimal import Decimal
from enum import Enum

from app.core.policy import PolicyDecision
from app.core.regression import Classification, ComparisonResult, ComparisonRow
from app.core.types import SEVERITY_ORDER

_LIMITATIONS = (
    "This report comes from deterministic field checks on the stated dataset. "
    "It does not guarantee correctness on documents outside the dataset."
)


@dataclass(frozen=True, slots=True)
class ReportInput:
    project_name: str
    dataset_label: str
    baseline_label: str
    candidate_label: str
    comparison: ComparisonResult
    decision: PolicyDecision
    candidate_total_latency_ms: int | None = None
    candidate_estimated_cost: Decimal | None = None
    dataset_is_synthetic: bool = False


def _select_rows(comparison: ComparisonResult, *categories: Classification) -> list[ComparisonRow]:
    return sorted(
        (row for row in comparison.rows if row.classification in categories),
        key=lambda row: (row.case_id, row.field_path),
    )


def _regressions(comparison: ComparisonResult) -> list[ComparisonRow]:
    rows = _select_rows(comparison, Classification.REGRESSION)
    order = {severity: index for index, severity in enumerate(SEVERITY_ORDER)}
    return sorted(rows, key=lambda row: order.get(row.severity, len(order)))


def _json_value(value: object) -> object:
    if isinstance(value, Enum):
        return _json_value(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    return value


def _json_row(row: ComparisonRow) -> dict[str, object]:
    return {field.name: _json_value(getattr(row, field.name)) for field in fields(row)}


def render_json(report: ReportInput) -> dict[str, object]:
    comparison = report.comparison
    rendered: dict[str, object] = {
        "schema_version": 1,
        "project_name": report.project_name,
        "dataset_label": report.dataset_label,
        "baseline_label": report.baseline_label,
        "candidate_label": report.candidate_label,
        "dataset_is_synthetic": report.dataset_is_synthetic,
        "decision": report.decision.decision.value,
        "rules": [_json_value(asdict(rule)) for rule in report.decision.rule_results],
        "summary": {
            "case_count": len(comparison.case_ids),
            "baseline": asdict(comparison.baseline),
            "candidate": asdict(comparison.candidate),
            "counts": {kind.value: comparison.counts[kind] for kind in Classification},
            "regressions_by_severity": {
                severity.value: comparison.regressions_by_severity[severity]
                for severity in SEVERITY_ORDER
            },
            "candidate_schema_failures": comparison.candidate_schema_failures,
        },
        "regressions": [_json_row(row) for row in _regressions(comparison)],
        "improvements": [
            _json_row(row) for row in _select_rows(comparison, Classification.IMPROVED)
        ],
        "existing_failures": comparison.counts[Classification.UNCHANGED_FAIL],
        "execution_errors_and_missing_results": [
            _json_row(row)
            for row in _select_rows(
                comparison, Classification.EXECUTION_ERROR, Classification.MISSING_RESULT
            )
        ],
        "limitations": _LIMITATIONS,
    }
    if report.candidate_total_latency_ms is not None:
        rendered["candidate_total_latency_ms"] = report.candidate_total_latency_ms
    if report.candidate_estimated_cost is not None:
        rendered["candidate_estimated_cost"] = str(report.candidate_estimated_cost)
    return rendered


def _display(value: object, *, table: bool = False) -> str:
    value = _json_value(value)
    if value is None:
        text = "null"
    elif isinstance(value, dict | list | bool):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    if len(text) > 200:
        text = text[:200] + "…"
    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    if table:
        return text.replace("\\", "\\\\").replace("|", "\\|")
    return text


def _table_row(*values: object) -> str:
    return "| " + " | ".join(_display(value, table=True) for value in values) + " |"


def render_markdown(report: ReportInput) -> str:
    comparison = report.comparison
    baseline, candidate = comparison.baseline, comparison.candidate
    lines = [
        "# ChangeGuard Release Report",
        "",
        f"**Decision: {report.decision.decision.value}**",
        "",
        f"- Project: {_display(report.project_name)}",
        f"- Dataset: {_display(report.dataset_label)}",
        f"- Baseline: {_display(report.baseline_label)}",
        f"- Candidate: {_display(report.candidate_label)}",
    ]
    if report.dataset_is_synthetic:
        lines.append("- Dataset: synthetic (generated sample data)")
    if report.candidate_total_latency_ms is not None:
        lines.append(f"- Candidate latency: {report.candidate_total_latency_ms} ms")
    if report.candidate_estimated_cost is not None:
        lines.append(f"- Candidate estimated cost: {_display(report.candidate_estimated_cost)}")

    lines.extend(
        [
            "",
            "## Summary",
            "",
            f"- Cases: {len(comparison.case_ids)}",
            f"- Baseline cases: {baseline.cases_succeeded} succeeded, {baseline.cases_problem} with problems",
            f"- Candidate cases: {candidate.cases_succeeded} succeeded, {candidate.cases_problem} with problems",
            f"- Baseline field pass rate: {baseline.fields_passed}/{baseline.fields_total}",
            f"- Candidate field pass rate: {candidate.fields_passed}/{candidate.fields_total}",
            "- Classifications: " + ", ".join(
                f"{kind.value} {comparison.counts[kind]}" for kind in Classification
            ),
            "- Regressions by severity: " + ", ".join(
                f"{severity.value} {comparison.regressions_by_severity[severity]}"
                for severity in SEVERITY_ORDER
            ),
            "",
            "## Policy rules",
            "",
        ]
    )
    if report.decision.rule_results:
        lines.extend(
            [
                "| Rule | Result | Observed | Threshold | On fail |",
                "| --- | --- | --- | --- | --- |",
                *(
                    _table_row(
                        rule.name,
                        "PASS" if rule.passed else "FAIL",
                        rule.observed,
                        rule.threshold,
                        rule.on_fail,
                    )
                    for rule in report.decision.rule_results
                ),
            ]
        )
    else:
        lines.append("None.")

    lines.extend(["", "## Regressions", ""])
    regressions = _regressions(comparison)
    if regressions:
        lines.extend(
            [
                "| Case | Field | Severity | Expected | Baseline | Candidate | Reason |",
                "| --- | --- | --- | --- | --- | --- | --- |",
                *(
                    _table_row(
                        row.case_id,
                        row.field_path,
                        row.severity,
                        row.expected,
                        row.baseline_actual,
                        row.candidate_actual,
                        row.candidate_detail or row.candidate_reason,
                    )
                    for row in regressions
                ),
            ]
        )
    else:
        lines.append("None.")

    lines.extend(["", "## Improvements", ""])
    improvements = _select_rows(comparison, Classification.IMPROVED)
    lines.extend(
        f"- {_display(row.case_id)} / {_display(row.field_path)}: {_display(row.explanation)}"
        for row in improvements
    )
    if not improvements:
        lines.append("None.")

    existing_failures = comparison.counts[Classification.UNCHANGED_FAIL]
    lines.extend(
        ["", "## Existing failures", "", f"Count: {existing_failures}" if existing_failures else "None."]
    )
    lines.extend(["", "## Execution errors and missing results", ""])
    problems = _select_rows(comparison, Classification.EXECUTION_ERROR, Classification.MISSING_RESULT)
    for row in problems:
        identifier = _display(row.case_id)
        if row.field_path != "$case":
            identifier += f" / {_display(row.field_path)}"
        lines.append(f"- {identifier}: {_display(row.explanation)}")
    if not problems:
        lines.append("None.")
    lines.extend(["", "## Limitations", "", _LIMITATIONS, ""])
    return "\n".join(lines)
