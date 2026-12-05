"""Unit tests for ChangeGuard CLI (T36)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from uuid import uuid4

import httpx
from typer.testing import CliRunner

from changeguard_cli.main import (
    EXIT_ERROR,
    EXIT_FAIL,
    EXIT_PASS,
    EXIT_REVIEW_REQUIRED,
    app,
    run_evaluate,
)

PROJECT_ID = str(uuid4())
DATASET_ID = str(uuid4())
BASELINE_ID = str(uuid4())
CANDIDATE_ID = str(uuid4())
POLICY_ID = str(uuid4())
BASE_RUN_ID = str(uuid4())
CAND_RUN_ID = str(uuid4())
COMPARISON_ID = str(uuid4())
DECISION_ID = str(uuid4())
SECRET_PAT = "cg_pat_supersecret_token_value_1234567890abcdef"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _make_transport(
    *,
    workflows: list[dict[str, object]] | None = None,
    run_statuses: dict[str, list[str]] | None = None,
    decision: str = "PASS",
    decision_status: int = 201,
    decision_policy_id: str = POLICY_ID,
    critical_count: int = 0,
    override_routes: dict[tuple[str, str], httpx.Response] | None = None,
) -> tuple[httpx.MockTransport, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []
    wf_list = workflows if workflows is not None else [
        {"id": BASELINE_ID, "project_id": PROJECT_ID, "is_baseline": True},
        {"id": CANDIDATE_ID, "project_id": PROJECT_ID, "is_baseline": False},
    ]
    statuses = run_statuses or {
        BASE_RUN_ID: ["PENDING", "COMPLETED"],
        CAND_RUN_ID: ["RUNNING", "COMPLETED"],
    }
    create_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers.get("Authorization") == f"Bearer {SECRET_PAT}"

        if override_routes and (request.method, request.url.path) in override_routes:
            return override_routes[(request.method, request.url.path)]

        path = request.url.path
        if request.method == "GET" and path == f"/api/v1/projects/{PROJECT_ID}":
            return httpx.Response(200, json={"id": PROJECT_ID})
        if request.method == "GET" and path == f"/api/v1/datasets/{DATASET_ID}":
            return httpx.Response(200, json={"id": DATASET_ID, "project_id": PROJECT_ID})
        if request.method == "GET" and path == f"/api/v1/release-policies/{POLICY_ID}":
            return httpx.Response(200, json={"id": POLICY_ID, "project_id": PROJECT_ID})
        if request.method == "GET" and path == f"/api/v1/projects/{PROJECT_ID}/workflow-versions":
            return httpx.Response(200, json={"items": wf_list, "total": len(wf_list)})
        if request.method == "GET" and path.startswith("/api/v1/workflow-versions/"):
            wf_id = path.rsplit("/", 1)[-1]
            for wf in wf_list:
                if wf["id"] == wf_id:
                    return httpx.Response(200, json=wf)
            return httpx.Response(404, json={"error": {"code": "not_found", "message": "missing"}})
        if request.method == "POST" and path == f"/api/v1/projects/{PROJECT_ID}/evaluation-runs":
            payload = json.loads(request.content.decode())
            assert payload["dataset_version_id"] == DATASET_ID
            create_count["n"] += 1
            run_id = BASE_RUN_ID if payload["workflow_version_id"] == BASELINE_ID else CAND_RUN_ID
            return httpx.Response(202, json={"id": run_id, "status": "PENDING"})
        if request.method == "GET" and path.startswith("/api/v1/evaluation-runs/"):
            run_id = path.rsplit("/", 1)[-1]
            seq = statuses[run_id]
            current = seq.pop(0) if len(seq) > 1 else seq[0]
            return httpx.Response(200, json={"id": run_id, "status": current})
        if request.method == "POST" and path == f"/api/v1/projects/{PROJECT_ID}/comparisons":
            return httpx.Response(
                201,
                json={
                    "id": COMPARISON_ID,
                    "summary": {"regressions_by_severity": {"critical": critical_count}},
                },
            )
        if request.method == "POST" and path == f"/api/v1/comparisons/{COMPARISON_ID}/release-decision":
            if decision_status == 409:
                return httpx.Response(409, json={"error": {"code": "decision_exists"}})
            return httpx.Response(
                decision_status,
                json={"id": DECISION_ID, "policy_id": decision_policy_id, "decision": decision},
            )
        if request.method == "GET" and path == f"/api/v1/comparisons/{COMPARISON_ID}/release-decision":
            return httpx.Response(
                200,
                json={"id": DECISION_ID, "policy_id": decision_policy_id, "decision": decision},
            )
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "unknown"}})

    return httpx.MockTransport(handler), calls


def test_cli_help_and_missing_token(monkeypatch) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["--help"]).exit_code == 0
    eval_help = runner.invoke(app, ["evaluate", "--help"])
    assert eval_help.exit_code == 0
    plain_help = re.sub(r"\x1b\[[0-9;]*m", "", eval_help.stdout)
    assert "--api-url" in plain_help

    monkeypatch.delenv("CHANGEGUARD_TOKEN", raising=False)
    res = runner.invoke(
        app,
        [
            "evaluate",
            "--api-url",
            "http://127.0.0.1:8000",
            "--project",
            PROJECT_ID,
            "--dataset",
            DATASET_ID,
            "--candidate",
            CANDIDATE_ID,
            "--policy",
            POLICY_ID,
        ],
    )
    assert res.exit_code == EXIT_ERROR


def test_url_uuid_bounds_redirect_and_secret_redaction() -> None:
    bad_urls = [
        "http://api.example.com",
        "https://user:pass@api.example.com",
        "https://api.example.com?foo=bar",
        "https://api.example.com#frag",
        "https://api.example.com/v1",
        "ftp://127.0.0.1:8000",
    ]
    for url in bad_urls:
        out_lines: list[str] = []
        err_lines: list[str] = []
        code = run_evaluate(
            api_url=url,
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            out=out_lines.append,
            err=err_lines.append,
        )
        assert code == EXIT_ERROR
        assert SECRET_PAT not in "\n".join(out_lines + err_lines)

    # Invalid UUID and poll bounds
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project="not-a-uuid",
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
        )
        == EXIT_ERROR
    )
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            poll_interval=0,
            token=SECRET_PAT,
        )
        == EXIT_ERROR
    )

    # Redirects are never followed; malicious error payloads are redacted
    transport, _ = _make_transport(
        override_routes={
            ("GET", f"/api/v1/projects/{PROJECT_ID}"): httpx.Response(
                302, headers={"Location": "https://evil.example.com"}
            )
        }
    )
    err_lines = []
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=transport,
            err=err_lines.append,
        )
        == EXIT_ERROR
    )

    signed_leak = "/api/v1/documents/11111111-1111-1111-1111-111111111111/content?sig=secret123"
    transport2, _ = _make_transport(
        override_routes={
            ("GET", f"/api/v1/projects/{PROJECT_ID}"): httpx.Response(
                503,
                json={"error": {"code": "leak", "message": f"Bearer {SECRET_PAT} {signed_leak}"}},
            )
        }
    )
    err_lines2: list[str] = []
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=transport2,
            err=err_lines2.append,
        )
        == EXIT_ERROR
    )
    combined = "\n".join(err_lines2)
    assert SECRET_PAT not in combined
    assert "sig=secret123" not in combined


def test_decision_exit_codes_and_baseline_resolution() -> None:
    clock = FakeClock()

    # PASS -> 0 (auto-selects baseline)
    t_pass, calls = _make_transport(decision="PASS")
    out: list[str] = []
    code = run_evaluate(
        api_url="https://api.example.com",
        project=PROJECT_ID,
        dataset=DATASET_ID,
        candidate=CANDIDATE_ID,
        baseline=None,
        policy=POLICY_ID,
        token=SECRET_PAT,
        transport=t_pass,
        clock=clock,
        sleeper=clock.sleep,
        out=out.append,
    )
    assert code == EXIT_PASS
    assert any("Decision:" in line and "PASS" in line for line in out)
    assert ("GET", f"/api/v1/projects/{PROJECT_ID}/workflow-versions") in calls

    # FAIL -> 1
    t_fail, _ = _make_transport(decision="FAIL", critical_count=3)
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_fail,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_FAIL
    )

    # REVIEW_REQUIRED -> 3, and --fail-on-review -> 1
    t_rev, _ = _make_transport(decision="REVIEW_REQUIRED")
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_rev,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_REVIEW_REQUIRED
    )
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            fail_on_review=True,
            token=SECRET_PAT,
            transport=t_rev,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_FAIL
    )

    # 409 idempotent decision fetch with matching policy succeeds; mismatched policy -> 2
    t_409, _ = _make_transport(decision="PASS", decision_status=409)
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_409,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_PASS
    )
    t_409_mismatch, _ = _make_transport(
        decision="PASS", decision_status=409, decision_policy_id=str(uuid4())
    )
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_409_mismatch,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_ERROR
    )


def test_no_wait_timeout_failed_run_and_bad_server_responses() -> None:
    clock = FakeClock()

    # --no-wait submits only, prints NOT_EVALUATED, exits 2
    t_nowait, calls = _make_transport()
    out: list[str] = []
    code = run_evaluate(
        api_url="http://127.0.0.1:8000",
        project=PROJECT_ID,
        dataset=DATASET_ID,
        candidate=CANDIDATE_ID,
        baseline=BASELINE_ID,
        policy=POLICY_ID,
        wait=False,
        token=SECRET_PAT,
        transport=t_nowait,
        out=out.append,
    )
    assert code == EXIT_ERROR
    assert any("NOT_EVALUATED" in line for line in out)
    assert not any(path.endswith("/comparisons") for _, path in calls)

    # Timeout -> 2
    t_timeout, _ = _make_transport(
        run_statuses={BASE_RUN_ID: ["RUNNING"], CAND_RUN_ID: ["RUNNING"]}
    )
    assert (
        run_evaluate(
            api_url="http://localhost:8000",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            poll_interval=5,
            timeout=10,
            token=SECRET_PAT,
            transport=t_timeout,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_ERROR
    )

    # FAILED / CANCELLED / unknown decision -> 2
    t_failed, _ = _make_transport(
        run_statuses={BASE_RUN_ID: ["FAILED"], CAND_RUN_ID: ["COMPLETED"]}
    )
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_failed,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_ERROR
    )

    t_unknown_dec, _ = _make_transport(decision="MAYBE")
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=BASELINE_ID,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_unknown_dec,
            clock=clock,
            sleeper=clock.sleep,
        )
        == EXIT_ERROR
    )

    # No baseline flagged -> 2
    t_nobase, _ = _make_transport(
        workflows=[{"id": CANDIDATE_ID, "project_id": PROJECT_ID, "is_baseline": False}]
    )
    assert (
        run_evaluate(
            api_url="https://api.example.com",
            project=PROJECT_ID,
            dataset=DATASET_ID,
            candidate=CANDIDATE_ID,
            baseline=None,
            policy=POLICY_ID,
            token=SECRET_PAT,
            transport=t_nobase,
        )
        == EXIT_ERROR
    )


def test_github_workflows_safety() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    example_text = (repo_root / ".github" / "workflows" / "changeguard-example.yml").read_text(
        encoding="utf-8"
    )
    assert "workflow_dispatch:" in example_text
    assert "\n  push:" not in example_text
    assert "\n  pull_request:" not in example_text
    assert 'default: "demo-assert-both"' in example_text
    assert "permissions:\n  contents: read" in example_text
    assert "secrets.CHANGEGUARD_TOKEN" in example_text
    assert "cg_pat_" not in example_text

    ci_text = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "lint-and-test:" in ci_text
    assert "cli-lint-and-test:" in ci_text
    assert "cg_pat_" not in ci_text
