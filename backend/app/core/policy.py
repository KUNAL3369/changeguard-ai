"""Apply deterministic release rules to a comparison."""

from dataclasses import dataclass
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, localcontext
from enum import StrEnum

from app.core.regression import Classification, ComparisonResult
from app.core.types import Severity


class RuleType(StrEnum):
    NO_CRITICAL_REGRESSION = "no_critical_regression"
    NO_HIGH_REGRESSION = "no_high_regression"
    MIN_PASS_RATE = "min_pass_rate"
    MAX_EXECUTION_ERROR_RATE = "max_execution_error_rate"
    SCHEMA_VALID = "schema_valid"


class OnFail(StrEnum):
    FAIL = "fail"
    REVIEW = "review"


class Decision(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True, slots=True)
class PolicyRule:
    rule_type: RuleType
    on_fail: OnFail
    value: Decimal | None = None

    def __post_init__(self) -> None:
        if self.rule_type in (RuleType.MIN_PASS_RATE, RuleType.MAX_EXECUTION_ERROR_RATE):
            if (
                not isinstance(self.value, Decimal)
                or not self.value.is_finite()
                or not Decimal("0") <= self.value <= Decimal("1")
            ):
                raise ValueError("rate rule requires a finite Decimal between 0 and 1")
        elif self.value is not None:
            raise ValueError("this rule does not accept a value")


@dataclass(frozen=True, slots=True)
class Policy:
    rules: tuple[PolicyRule, ...]


@dataclass(frozen=True, slots=True)
class RuleResult:
    name: str
    passed: bool
    on_fail: OnFail
    observed: str
    threshold: str | None
    message: str


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    decision: Decision
    rule_results: tuple[RuleResult, ...]


def _evaluate_rule(comparison: ComparisonResult, rule: PolicyRule) -> RuleResult:
    candidate = comparison.candidate
    match rule.rule_type:
        case RuleType.NO_CRITICAL_REGRESSION | RuleType.NO_HIGH_REGRESSION:
            severity = (
                Severity.CRITICAL
                if rule.rule_type is RuleType.NO_CRITICAL_REGRESSION
                else Severity.HIGH
            )
            count = comparison.regressions_by_severity[severity]
            passed = count == 0
            observed = f"{count} {severity.value} regressions"
            threshold = "0"
            message = (
                f"No {severity.value} regressions were found."
                if passed
                else f"The comparison contains {severity.value} regressions."
            )
        case RuleType.MIN_PASS_RATE:
            value = rule.value
            assert value is not None
            passed = candidate.pass_rate_meets(value)
            observed = f"{candidate.fields_passed}/{candidate.fields_total} fields passed"
            threshold = str(value)
            message = (
                "The candidate meets the minimum field pass rate."
                if passed
                else "The candidate falls below the minimum field pass rate."
            )
        case RuleType.MAX_EXECUTION_ERROR_RATE:
            value = rule.value
            assert value is not None
            total = Decimal(candidate.cases_total)
            precision = len(value.as_tuple().digits) + len(total.as_tuple().digits)
            with localcontext(Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX)):
                passed = total > 0 and Decimal(candidate.cases_problem) <= value * total
            observed = f"{candidate.cases_problem}/{candidate.cases_total} cases with problems"
            threshold = str(value)
            if not total:
                message = "The candidate has no cases for the execution error rate."
            elif passed:
                message = "The candidate is within the maximum execution error rate."
            else:
                message = "The candidate exceeds the maximum execution error rate."
        case RuleType.SCHEMA_VALID:
            count = comparison.candidate_schema_failures
            passed = count == 0
            observed = f"{count} schema failures"
            threshold = "0"
            message = (
                "No candidate schema failures were found."
                if passed
                else "The candidate has schema failures."
            )
        case _:
            raise ValueError(f"unknown policy rule: {rule.rule_type}")

    return RuleResult(rule.rule_type.value, passed, rule.on_fail, observed, threshold, message)


def evaluate_policy(comparison: ComparisonResult, policy: Policy) -> PolicyDecision:
    fields_total = comparison.candidate.fields_total
    missing = comparison.counts[Classification.MISSING_RESULT]
    results = (
        RuleResult(
            "evaluated_fields_present",
            fields_total > 0,
            OnFail.FAIL,
            f"{fields_total} evaluated fields",
            "1",
            "The candidate has evaluated fields."
            if fields_total > 0
            else "no evaluated fields; a release cannot pass vacuously",
        ),
        RuleResult(
            "no_missing_results",
            missing == 0,
            OnFail.FAIL,
            f"{missing} missing results",
            "0",
            "No results are missing." if missing == 0 else "The comparison has missing results.",
        ),
        *(_evaluate_rule(comparison, rule) for rule in policy.rules),
    )
    failed_actions = {result.on_fail for result in results if not result.passed}
    if OnFail.FAIL in failed_actions:
        decision = Decision.FAIL
    elif OnFail.REVIEW in failed_actions:
        decision = Decision.REVIEW_REQUIRED
    else:
        decision = Decision.PASS
    return PolicyDecision(decision, results)
