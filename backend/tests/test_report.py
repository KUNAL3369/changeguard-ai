import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.policy import OnFail, Policy, PolicyRule, RuleType, evaluate_policy
from app.core.regression import CaseStatus, Classification, RunCaseResult, compare_runs
from app.core.report import ReportInput, render_json, render_markdown
from app.core.types import EvaluatorType, FailureReason, FieldResult, Severity

_GOLDEN = Path(__file__).with_name("golden")


def _field(
    path: str, expected: object, actual: object, severity: Severity = Severity.HIGH
) -> FieldResult:
    passed = expected == actual
    return FieldResult(
        path,
        expected,
        actual,
        EvaluatorType.EXACT,
        passed,
        failure_reason=None if passed else FailureReason.VALUE_MISMATCH,
        severity=severity,
    )


def _case(*results: FieldResult) -> RunCaseResult:
    return RunCaseResult(CaseStatus.SUCCEEDED, {result.field_path: result for result in results})


def _report(*, failed: bool) -> ReportInput:
    total = _field("total_amount", Decimal("1180.00"), Decimal("1180.00"), Severity.CRITICAL)
    vendor = _field("vendor_name", "Northstar Supplies", "Northstar Supplies")
    baseline = {"z-critical": _case(total), "a-high": _case(vendor)}
    candidate = dict(baseline)
    if failed:
        candidate["z-critical"] = _case(
            _field("total_amount", Decimal("1180.00"), Decimal("1200.00"), Severity.CRITICAL)
        )
        candidate["a-high"] = _case(_field("vendor_name", "Northstar Supplies", "Northstar"))
        baseline["b-improved"] = _case(_field("currency", "USD", "GBP"))
        candidate["b-improved"] = _case(_field("currency", "USD", "USD"))
        baseline["c-existing"] = candidate["c-existing"] = _case(
            _field("invoice_number", "INV-001", "REF-001")
        )
        baseline["d-execution"] = _case(vendor)
        candidate["d-execution"] = RunCaseResult(CaseStatus.EXECUTION_ERROR, {})
        baseline["e-missing"] = _case(vendor)

    comparison = compare_runs(baseline, candidate)
    policy = Policy((PolicyRule(RuleType.NO_CRITICAL_REGRESSION, OnFail.FAIL),))
    return ReportInput(
        "Invoice Extraction",
        "Invoices v1",
        "baseline v1",
        "candidate v2",
        comparison,
        evaluate_policy(comparison, policy),
        candidate_total_latency_ms=1400 if failed else None,
        candidate_estimated_cost=Decimal("0.0140") if failed else None,
        dataset_is_synthetic=failed,
    )


def _json_text(report: ReportInput) -> str:
    return json.dumps(render_json(report), ensure_ascii=False, indent=2) + "\n"


@pytest.mark.parametrize("name", ["fail", "pass"])
def test_reports_match_reviewed_goldens(name: str) -> None:
    report = _report(failed=name == "fail")
    markdown = render_markdown(report)
    serialized = _json_text(report)

    assert markdown == render_markdown(report)
    assert serialized == _json_text(report)
    assert markdown == (_GOLDEN / f"report_{name}.md").read_text(encoding="utf-8")
    assert serialized == (_GOLDEN / f"report_{name}.json").read_text(encoding="utf-8")


def test_report_regressions_sort_by_severity_case_and_field() -> None:
    report = _report(failed=True)
    rows = report.comparison.rows
    critical = next(row for row in rows if row.case_id == "z-critical")
    comparison = replace(
        report.comparison,
        rows=(
            replace(critical, case_id="y-critical", field_path="z"),
            *reversed(rows),
            replace(critical, case_id="y-critical", field_path="a"),
        ),
    )
    rendered = render_markdown(replace(report, comparison=comparison))
    entries = [line.split(" | ")[:2] for line in rendered.splitlines() if " | critical | " in line]
    assert entries == [["| y-critical", "a"], ["| y-critical", "z"], ["| z-critical", "total_amount"]]
    assert rendered.index("| z-critical |") < rendered.index("| a-high |")


def test_markdown_escapes_table_pipes_and_newlines_and_truncates_long_values() -> None:
    report = _report(failed=True)
    updated = tuple(
        replace(row, expected="line|one\nline|two", candidate_actual="x" * 201)
        if row.classification is Classification.REGRESSION
        else row
        for row in report.comparison.rows
    )
    rendered = render_markdown(replace(report, comparison=replace(report.comparison, rows=updated)))

    assert r"line\|one line\|two" in rendered
    assert f"| {'x' * 200}… |" in rendered
    assert "x" * 201 not in rendered


def test_synthetic_latency_and_cost_display_only_when_provided() -> None:
    with_metadata = render_markdown(_report(failed=True))
    without_metadata = render_markdown(_report(failed=False))
    for line in (
        "Dataset: synthetic (generated sample data)",
        "Candidate latency: 1400 ms",
        "Candidate estimated cost: 0.0140",
    ):
        assert line in with_metadata
        assert line not in without_metadata


def test_json_report_is_serializable_with_decimal_strings_and_version() -> None:
    report = render_json(_report(failed=True))
    assert json.loads(json.dumps(report)) == report
    assert report["schema_version"] == 1
    assert report["decision"] == "FAIL"
    assert report["rules"][0]["on_fail"] == "fail"
    assert report["summary"]["case_count"] == 6
    assert report["regressions"][0]["expected"] == "1180.00"
    assert report["regressions"][0]["candidate_actual"] == "1200.00"
    assert report["candidate_estimated_cost"] == "0.0140"


def test_empty_comparison_renders_all_sections() -> None:
    comparison = compare_runs({}, {})
    report = replace(
        _report(failed=False),
        comparison=comparison,
        decision=evaluate_policy(comparison, Policy(())),
    )
    markdown = render_markdown(report)
    assert "**Decision: FAIL**" in markdown
    for heading in (
        "Regressions", "Improvements", "Existing failures", "Execution errors and missing results"
    ):
        assert f"## {heading}\n\nNone." in markdown
    assert render_json(report)["regressions"] == []
