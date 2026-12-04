"""Release policy CRUD and immutable release decision service (T32)."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.core.normalizers import parse_decimal
from app.core.policy import (
    Decision,
    OnFail,
    Policy,
    PolicyDecision,
    PolicyRule,
    RuleResult,
    RuleType,
    evaluate_policy,
)
from app.core.regression import Classification
from app.models.records import (
    Comparison,
    Project,
    RegressionResult,
    ReleaseDecision,
    ReleasePolicy,
)
from app.services.comparisons import reconstruct_comparison_result
from app.services.projects import own_project


def parse_policy_rules(raw_rules: list[dict[str, object]]) -> tuple[list[dict[str, object]], Policy]:
    """Validate and normalize policy rules into canonical JSON and M2 Policy."""
    normalized_json: list[dict[str, object]] = []
    core_rules: list[PolicyRule] = []
    for entry in raw_rules:
        rule_type = RuleType(str(entry["type"]))
        on_fail = OnFail(str(entry["on_fail"]))
        raw_val = entry.get("value")
        if rule_type in (RuleType.MIN_PASS_RATE, RuleType.MAX_EXECUTION_ERROR_RATE):
            if not isinstance(raw_val, str):
                raise ValueError("Rate rule value must be a canonical decimal string")
            dec_val = parse_decimal(raw_val)
            if not (Decimal("0") <= dec_val <= Decimal("1")):
                raise ValueError("Rate rule value must be between 0 and 1")
            core_rule = PolicyRule(rule_type=rule_type, on_fail=on_fail, value=dec_val)
            normalized_json.append(
                {"type": rule_type.value, "on_fail": on_fail.value, "value": str(dec_val)}
            )
        else:
            if raw_val is not None:
                raise ValueError("Non-rate rule must not specify a value")
            core_rule = PolicyRule(rule_type=rule_type, on_fail=on_fail, value=None)
            normalized_json.append({"type": rule_type.value, "on_fail": on_fail.value})
        core_rules.append(core_rule)
    return normalized_json, Policy(tuple(core_rules))


def create_policy(
    db: Session,
    owner: UUID,
    project_id: UUID,
    *,
    name: str,
    raw_rules: list[dict[str, object]],
    enabled: bool,
) -> ReleasePolicy:
    own_project(db, owner, project_id, writing=True)
    try:
        normalized_rules, _ = parse_policy_rules(raw_rules)
    except (ValueError, TypeError) as exc:
        raise APIError(422, "invalid_policy", str(exc)) from None

    row = ReleasePolicy(
        project_id=project_id,
        name=name,
        rules={"rules": normalized_rules},
        enabled=enabled,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_policies(
    db: Session, owner: UUID, project_id: UUID, limit: int, offset: int
) -> tuple[list[ReleasePolicy], int]:
    own_project(db, owner, project_id)
    rows = list(
        db.scalars(
            select(ReleasePolicy)
            .where(ReleasePolicy.project_id == project_id)
            .order_by(ReleasePolicy.created_at, ReleasePolicy.id)
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count())
        .select_from(ReleasePolicy)
        .where(ReleasePolicy.project_id == project_id)
    )
    return rows, total


def retrieve_policy(db: Session, owner: UUID, policy_id: UUID) -> ReleasePolicy:
    row = db.scalar(
        select(ReleasePolicy)
        .join(Project)
        .where(ReleasePolicy.id == policy_id, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Release policy not found")
    return row


def reconstruct_policy_decision(decision_row: ReleaseDecision) -> PolicyDecision:
    """Reconstruct M2 PolicyDecision from persisted ReleaseDecision reasons snapshot."""
    rule_results = tuple(
        RuleResult(
            name=str(item["name"]),
            passed=bool(item["passed"]),
            on_fail=OnFail(str(item["on_fail"])),
            observed=str(item["observed"]),
            threshold=(str(item["threshold"]) if item.get("threshold") is not None else None),
            message=str(item["message"]),
        )
        for item in decision_row.reasons
    )
    return PolicyDecision(decision=Decision(decision_row.decision), rule_results=rule_results)


def apply_release_decision(
    db: Session,
    owner: UUID,
    comparison_id: UUID,
    *,
    policy_id: UUID,
) -> tuple[ReleaseDecision, bool]:
    comparison = db.scalar(
        select(Comparison)
        .join(Project)
        .where(Comparison.id == comparison_id, Project.owner_id == owner)
    )
    if comparison is None:
        raise APIError(404, "not_found", "Comparison not found")

    own_project(db, owner, comparison.project_id, writing=True)

    existing = db.scalar(
        select(ReleaseDecision).where(ReleaseDecision.comparison_id == comparison_id)
    )
    if existing is not None:
        if existing.policy_id == policy_id:
            return existing, False
        raise APIError(
            409,
            "decision_exists",
            "Comparison already has an authoritative release decision",
        )

    policy_row = db.scalar(
        select(ReleasePolicy).where(
            ReleasePolicy.id == policy_id,
            ReleasePolicy.project_id == comparison.project_id,
        )
    )
    if policy_row is None:
        raise APIError(404, "not_found", "Release policy not found")
    if not policy_row.enabled:
        raise APIError(422, "policy_disabled", "Disabled release policy cannot be applied")

    raw_rules = policy_row.rules.get("rules", [])
    assert isinstance(raw_rules, list)
    normalized_rules, core_policy = parse_policy_rules(raw_rules)

    reg_rows = list(
        db.scalars(
            select(RegressionResult).where(RegressionResult.comparison_id == comparison.id)
        )
    )
    core_comparison = reconstruct_comparison_result(comparison, reg_rows)
    core_decision = evaluate_policy(core_comparison, core_policy)

    reasons: list[dict[str, object]] = [
        {
            "name": r.name,
            "passed": r.passed,
            "on_fail": r.on_fail.value,
            "observed": r.observed,
            "threshold": r.threshold,
            "message": r.message,
        }
        for r in core_decision.rule_results
    ]
    final_decision = core_decision.decision

    # M5 service-level safety gate (D-M5-03): baseline execution errors cannot PASS
    baseline_exec_errors = sum(
        1
        for r in core_comparison.rows
        if r.classification is Classification.EXECUTION_ERROR
        and "baseline execution failed" in r.explanation
    )
    if baseline_exec_errors > 0:
        reasons.append(
            {
                "name": "baseline_no_execution_errors",
                "passed": False,
                "on_fail": OnFail.REVIEW.value,
                "observed": f"{baseline_exec_errors} baseline execution errors",
                "threshold": "0",
                "message": "M5 safety gate: baseline has execution errors; release cannot PASS.",
            }
        )
        if final_decision is Decision.PASS:
            final_decision = Decision.REVIEW_REQUIRED

    snapshot = {
        "id": str(policy_row.id),
        "name": policy_row.name,
        "rules": normalized_rules,
        "enabled": policy_row.enabled,
    }
    decision_row = ReleaseDecision(
        comparison_id=comparison.id,
        policy_id=policy_row.id,
        policy_snapshot=snapshot,
        decision=final_decision.value,
        reasons=reasons,
    )
    db.add(decision_row)
    db.commit()
    db.refresh(decision_row)
    return decision_row, True


def retrieve_release_decision(
    db: Session, owner: UUID, comparison_id: UUID
) -> ReleaseDecision:
    row = db.scalar(
        select(ReleaseDecision)
        .join(Comparison, ReleaseDecision.comparison_id == Comparison.id)
        .join(Project, Comparison.project_id == Project.id)
        .where(
            ReleaseDecision.comparison_id == comparison_id,
            Project.owner_id == owner,
        )
    )
    if row is None:
        raise APIError(404, "not_found", "Release decision not found")
    return row
