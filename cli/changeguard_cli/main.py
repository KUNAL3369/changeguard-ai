"""Typer CLI entrypoint for ChangeGuard AI (T36)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from uuid import UUID

import httpx
import typer

from changeguard_cli.client import ChangeGuardClient, CliExecutionError, redact_secrets

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_REVIEW_REQUIRED = 3

COMPARABLE_STATUSES = frozenset({"COMPLETED", "PARTIAL"})
TERMINAL_FAILURE_STATUSES = frozenset({"FAILED", "CANCELLED"})
ACTIVE_STATUSES = frozenset({"PENDING", "RUNNING"})

app = typer.Typer(
    name="changeguard",
    help="ChangeGuard AI CLI for deterministic AI workflow regression gating.",
    no_args_is_help=True,
)


@app.callback()
def main_callback() -> None:
    """ChangeGuard AI command-line interface."""


def _validate_uuid(value: str, flag_name: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise CliExecutionError(f"Invalid UUID for {flag_name}: {value}") from None


def _resolve_baseline_id(
    client: ChangeGuardClient, project_id: str, baseline: str | None
) -> str:
    if baseline is not None:
        baseline_id = _validate_uuid(baseline, "--baseline")
        wf = client.get_workflow(baseline_id)
        if wf.get("project_id") != project_id:
            raise CliExecutionError("Baseline workflow does not belong to the specified project")
        return baseline_id

    workflows = client.list_workflows(project_id)
    flagged = [w for w in workflows if w.get("is_baseline") is True]
    if len(flagged) != 1:
        raise CliExecutionError(
            f"Expected exactly 1 baseline workflow for project {project_id}, found {len(flagged)}"
        )
    return str(flagged[0]["id"])


def _poll_runs(
    client: ChangeGuardClient,
    run_ids: tuple[str, str],
    *,
    poll_interval: float,
    timeout: float,
    clock: Callable[[], float],
    sleeper: Callable[[float], None],
) -> tuple[dict[str, object], dict[str, object]]:
    deadline = clock() + timeout
    latest: dict[str, dict[str, object]] = {}
    while True:
        for run_id in run_ids:
            run_data = client.get_evaluation_run(run_id)
            status = run_data.get("status")
            if status in TERMINAL_FAILURE_STATUSES:
                raise CliExecutionError(
                    f"Evaluation run {run_id} ended with status {status}"
                )
            if status not in COMPARABLE_STATUSES and status not in ACTIVE_STATUSES:
                raise CliExecutionError(
                    f"Evaluation run {run_id} returned unknown status {status!r}"
                )
            latest[run_id] = run_data

        if all(latest[rid].get("status") in COMPARABLE_STATUSES for rid in run_ids):
            return latest[run_ids[0]], latest[run_ids[1]]

        remaining = deadline - clock()
        if remaining <= 0:
            raise CliExecutionError(
                f"Timed out waiting for evaluation runs {run_ids[0]} and {run_ids[1]}"
            )
        sleeper(min(poll_interval, remaining))


def run_evaluate(
    *,
    api_url: str,
    project: str,
    dataset: str,
    candidate: str,
    baseline: str | None,
    policy: str,
    wait: bool = True,
    poll_interval: float = 2.0,
    timeout: float = 600.0,
    fail_on_review: bool = False,
    token: str | None = None,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    out: Callable[[str], None] = typer.echo,
    err: Callable[[str], None] = lambda m: typer.echo(m, err=True),
) -> int:
    """Execute the evaluate workflow and return a stable CI exit code (0/1/2/3)."""
    resolved_token = (token if token is not None else os.environ.get("CHANGEGUARD_TOKEN", "")).strip()
    if not resolved_token:
        err("Error: CHANGEGUARD_TOKEN environment variable is required")
        return EXIT_ERROR

    try:
        if poll_interval <= 0 or poll_interval > 60:
            raise CliExecutionError("--poll-interval must be > 0 and <= 60 seconds")
        if timeout <= 0 or timeout > 7200:
            raise CliExecutionError("--timeout must be > 0 and <= 7200 seconds")

        project_id = _validate_uuid(project, "--project")
        dataset_id = _validate_uuid(dataset, "--dataset")
        candidate_id = _validate_uuid(candidate, "--candidate")
        policy_id = _validate_uuid(policy, "--policy")

        with ChangeGuardClient(api_url, resolved_token, transport=transport) as client:
            client.get_project(project_id)

            ds = client.get_dataset(dataset_id)
            if "project_id" in ds and ds["project_id"] != project_id:
                raise CliExecutionError("Dataset version does not belong to the specified project")

            pol = client.get_policy(policy_id)
            if pol.get("project_id") != project_id:
                raise CliExecutionError("Release policy does not belong to the specified project")

            cand_wf = client.get_workflow(candidate_id)
            if cand_wf.get("project_id") != project_id:
                raise CliExecutionError("Candidate workflow does not belong to the specified project")

            baseline_id = _resolve_baseline_id(client, project_id, baseline)
            if baseline_id == candidate_id:
                raise CliExecutionError("Baseline and candidate workflow versions must be distinct")

            baseline_run = client.create_evaluation_run(project_id, dataset_id, baseline_id)
            candidate_run = client.create_evaluation_run(project_id, dataset_id, candidate_id)
            baseline_run_id = str(baseline_run["id"])
            candidate_run_id = str(candidate_run["id"])

            if not wait:
                out("Status: NOT_EVALUATED (--no-wait submission only)")
                out(f"Baseline Run:  {baseline_run_id}")
                out(f"Candidate Run: {candidate_run_id}")
                out(
                    "Poll runs via GET /api/v1/evaluation-runs/<id>; "
                    "exiting 2 because no release decision exists."
                )
                return EXIT_ERROR

            _poll_runs(
                client,
                (baseline_run_id, candidate_run_id),
                poll_interval=poll_interval,
                timeout=timeout,
                clock=clock,
                sleeper=sleeper,
            )

            comparison = client.create_comparison(project_id, baseline_run_id, candidate_run_id)
            comparison_id = str(comparison["id"])

            status_code, decision_data = client.apply_release_decision(comparison_id, policy_id)
            if status_code == 409:
                decision_data = client.get_release_decision(comparison_id)
                if decision_data.get("policy_id") != policy_id:
                    raise CliExecutionError(
                        f"Comparison {comparison_id} already has a decision under a different policy"
                    )

            decision = decision_data.get("decision")
            summary = comparison.get("summary") or {}
            sev_counts = (
                summary.get("regressions_by_severity", {})
                if isinstance(summary, dict)
                else {}
            )
            critical_regressions = (
                sev_counts.get("critical", 0) if isinstance(sev_counts, dict) else 0
            )

            out(f"Decision:            {decision}")
            out(f"Baseline Run:        {baseline_run_id}")
            out(f"Candidate Run:       {candidate_run_id}")
            out(f"Comparison:          {comparison_id}")
            out(f"Critical Regressions:{critical_regressions}")
            out(f"Report Path:         /api/v1/comparisons/{comparison_id}/report")

            if decision == "PASS":
                return EXIT_PASS
            if decision == "FAIL":
                return EXIT_FAIL
            if decision == "REVIEW_REQUIRED":
                return EXIT_FAIL if fail_on_review else EXIT_REVIEW_REQUIRED
            raise CliExecutionError(f"Unknown release decision returned by API: {decision!r}")
    except KeyboardInterrupt:
        err("Interrupted while waiting for evaluation")
        return EXIT_ERROR
    except CliExecutionError as exc:
        err(f"Error: {redact_secrets(str(exc), resolved_token)}")
        return EXIT_ERROR
    except Exception as exc:
        err(f"Unexpected CLI error: {redact_secrets(type(exc).__name__, resolved_token)}")
        return EXIT_ERROR


@app.command("evaluate")
def evaluate_command(
    api_url: str = typer.Option(..., "--api-url", help="Base ChangeGuard API URL."),
    project: str = typer.Option(..., "--project", help="Project UUID."),
    dataset: str = typer.Option(..., "--dataset", help="Dataset version UUID."),
    candidate: str = typer.Option(..., "--candidate", help="Candidate workflow version UUID."),
    policy: str = typer.Option(..., "--policy", help="Release policy UUID."),
    baseline: str | None = typer.Option(
        None, "--baseline", help="Baseline workflow version UUID (defaults to project baseline)."
    ),
    wait: bool = typer.Option(True, "--wait/--no-wait", help="Wait for runs and evaluate decision."),
    poll_interval: float = typer.Option(2.0, "--poll-interval", help="Polling interval in seconds."),
    timeout: float = typer.Option(600.0, "--timeout", help="Polling timeout in seconds."),
    fail_on_review: bool = typer.Option(
        False, "--fail-on-review", help="Exit 1 instead of 3 on REVIEW_REQUIRED."
    ),
) -> None:
    """Run baseline vs candidate evaluation and exit with release decision code."""
    code = run_evaluate(
        api_url=api_url,
        project=project,
        dataset=dataset,
        candidate=candidate,
        baseline=baseline,
        policy=policy,
        wait=wait,
        poll_interval=poll_interval,
        timeout=timeout,
        fail_on_review=fail_on_review,
    )
    raise typer.Exit(code=code)


if __name__ == "__main__":
    sys.exit(app())
