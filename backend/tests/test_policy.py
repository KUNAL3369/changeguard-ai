from dataclasses import replace
from decimal import Decimal, localcontext

import pytest

from app.core.policy import Decision, OnFail, Policy, PolicyRule, RuleType, evaluate_policy
from app.core.regression import Classification, ComparisonResult, RunStats
from app.core.types import Severity


def _comparison(
    *,
    candidate: RunStats = RunStats(20, 19, 1, 20, 19),
    critical: int = 0,
    high: int = 0,
    schema_failures: int = 0,
    missing: int = 0,
) -> ComparisonResult:
    counts = dict.fromkeys(Classification, 0)
    counts[Classification.MISSING_RESULT] = missing
    severities = dict.fromkeys(Severity, 0)
    severities.update({Severity.CRITICAL: critical, Severity.HIGH: high})
    return ComparisonResult(
        (),
        RunStats(20, 20, 0, 20, 20),
        candidate,
        counts,
        severities,
        schema_failures,
        (),
    )


def test_policy_evaluates_built_ins_then_rules_in_order_including_duplicates() -> None:
    rules = (
        PolicyRule(RuleType.NO_CRITICAL_REGRESSION, OnFail.FAIL),
        PolicyRule(RuleType.NO_HIGH_REGRESSION, OnFail.REVIEW),
        PolicyRule(RuleType.MIN_PASS_RATE, OnFail.FAIL, Decimal("0.95")),
        PolicyRule(RuleType.MAX_EXECUTION_ERROR_RATE, OnFail.FAIL, Decimal("0.05")),
        PolicyRule(RuleType.SCHEMA_VALID, OnFail.FAIL),
        PolicyRule(RuleType.NO_HIGH_REGRESSION, OnFail.FAIL),
    )
    policy = Policy(rules)
    result = evaluate_policy(_comparison(), policy)

    assert result == evaluate_policy(_comparison(), policy)
    assert result.decision is Decision.PASS
    assert [rule.name for rule in result.rule_results] == [
        "evaluated_fields_present",
        "no_missing_results",
        *(rule.rule_type.value for rule in rules),
    ]
    assert all(item.passed and item.observed and item.message for item in result.rule_results)


@pytest.mark.parametrize(
    ("action", "decision"),
    [(OnFail.FAIL, Decision.FAIL), (OnFail.REVIEW, Decision.REVIEW_REQUIRED)],
)
@pytest.mark.parametrize(
    ("rule_type", "threshold", "comparison"),
    [
        (RuleType.NO_CRITICAL_REGRESSION, None, _comparison(critical=1)),
        (RuleType.NO_HIGH_REGRESSION, None, _comparison(high=1)),
        (RuleType.MIN_PASS_RATE, Decimal("0.95"), _comparison(candidate=RunStats(20, 19, 1, 20, 18))),
        (RuleType.MAX_EXECUTION_ERROR_RATE, Decimal("0.04"), _comparison()),
        (RuleType.SCHEMA_VALID, None, _comparison(schema_failures=1)),
    ],
)
def test_each_policy_rule_can_fail_or_require_review(
    rule_type: RuleType,
    threshold: Decimal | None,
    comparison: ComparisonResult,
    action: OnFail,
    decision: Decision,
) -> None:
    result = evaluate_policy(comparison, Policy((PolicyRule(rule_type, action, threshold),)))

    assert result.decision is decision
    assert [rule.passed for rule in result.rule_results] == [True, True, False]
    assert result.rule_results[-1].message and result.rule_results[-1].observed


def test_fail_action_takes_precedence_over_review() -> None:
    policy = Policy(
        (
            PolicyRule(RuleType.NO_HIGH_REGRESSION, OnFail.REVIEW),
            PolicyRule(RuleType.NO_CRITICAL_REGRESSION, OnFail.FAIL),
        )
    )
    result = evaluate_policy(_comparison(critical=1, high=1), policy)

    assert result.decision is Decision.FAIL
    assert [item.passed for item in result.rule_results] == [True, True, False, False]


def test_empty_policy_passes_clean_comparison_and_blocks_missing_or_zero_fields() -> None:
    empty = Policy(())
    clean = _comparison()
    zero_fields = replace(clean, candidate=replace(clean.candidate, fields_total=0, fields_passed=0))

    assert evaluate_policy(clean, empty).decision is Decision.PASS
    assert evaluate_policy(_comparison(missing=1), empty).decision is Decision.FAIL
    assert evaluate_policy(zero_fields, empty).decision is Decision.FAIL
    assert evaluate_policy(_comparison(missing=1), empty).rule_results[1].on_fail is OnFail.FAIL
    assert evaluate_policy(zero_fields, empty).rule_results[0].on_fail is OnFail.FAIL


def test_error_rate_rejects_zero_cases_and_does_not_round_threshold() -> None:
    rule = PolicyRule(RuleType.MAX_EXECUTION_ERROR_RATE, OnFail.FAIL, Decimal("0.05"))
    result = evaluate_policy(_comparison(candidate=RunStats(0, 0, 0, 0, 0)), Policy((rule,)))
    assert not result.rule_results[-1].passed

    with localcontext(prec=1):
        just_below = replace(rule, value=Decimal("0.0499999999999999999"))
        result = evaluate_policy(_comparison(), Policy((just_below,)))
    assert result.decision is Decision.FAIL


@pytest.mark.parametrize(
    ("rule_type", "value"),
    [
        (RuleType.MIN_PASS_RATE, Decimal("1.5")),
        (RuleType.MAX_EXECUTION_ERROR_RATE, Decimal("-0.1")),
        (RuleType.MIN_PASS_RATE, Decimal("NaN")),
        (RuleType.MAX_EXECUTION_ERROR_RATE, 0.2),
        (RuleType.NO_CRITICAL_REGRESSION, Decimal("0")),
        (RuleType.MIN_PASS_RATE, None),
    ],
)
def test_policy_rule_rejects_invalid_values(rule_type: RuleType, value: object) -> None:
    with pytest.raises(ValueError, match="value|Decimal"):
        PolicyRule(rule_type, OnFail.FAIL, value)
