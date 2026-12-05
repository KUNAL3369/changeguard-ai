"""Persisted comparison report reconstruction and rendering service (T33)."""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import APIError
from app.core.report import ReportInput, render_json, render_markdown
from app.models.records import (
    Comparison,
    DatasetVersion,
    EvaluationRun,
    Project,
    RegressionResult,
    ReleaseDecision,
    WorkflowVersion,
)
from app.services.comparisons import reconstruct_comparison_result
from app.services.policies import reconstruct_policy_decision


def render_comparison_report(
    db: Session,
    owner: UUID,
    comparison_id: UUID,
    *,
    report_format: Literal["md", "json"],
) -> dict[str, object] | str:
    comparison = db.scalar(
        select(Comparison)
        .join(Project)
        .where(Comparison.id == comparison_id, Project.owner_id == owner)
    )
    if comparison is None:
        raise APIError(404, "not_found", "Comparison not found")

    decision_row = db.scalar(
        select(ReleaseDecision).where(ReleaseDecision.comparison_id == comparison.id)
    )
    if decision_row is None:
        raise APIError(
            409,
            "decision_required",
            "Comparison requires a release decision before generating a report",
        )

    project = db.get(Project, comparison.project_id)
    dataset = db.get(DatasetVersion, comparison.dataset_version_id)
    baseline_run = db.get(EvaluationRun, comparison.baseline_run_id)
    candidate_run = db.get(EvaluationRun, comparison.candidate_run_id)
    assert project and dataset and baseline_run and candidate_run

    baseline_wf = db.get(WorkflowVersion, baseline_run.workflow_version_id)
    candidate_wf = db.get(WorkflowVersion, candidate_run.workflow_version_id)
    assert baseline_wf and candidate_wf

    reg_rows = list(
        db.scalars(
            select(RegressionResult).where(RegressionResult.comparison_id == comparison.id)
        )
    )

    is_synthetic = "synthetic" in dataset.name.lower() or (
        dataset.description is not None and "synthetic" in dataset.description.lower()
    )

    report_input = ReportInput(
        project_name=project.name,
        dataset_label=f"{dataset.name} (v{dataset.version_number})",
        baseline_label=f"{baseline_wf.name} (v{baseline_wf.version_number})",
        candidate_label=f"{candidate_wf.name} (v{candidate_wf.version_number})",
        comparison=reconstruct_comparison_result(comparison, reg_rows),
        decision=reconstruct_policy_decision(decision_row),
        candidate_total_latency_ms=candidate_run.total_latency_ms,
        candidate_estimated_cost=candidate_run.estimated_cost,
        dataset_is_synthetic=is_synthetic,
    )
    if report_format == "md":
        return render_markdown(report_input)
    return render_json(report_input)
