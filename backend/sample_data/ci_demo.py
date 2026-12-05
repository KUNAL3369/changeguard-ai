"""Deterministic end-to-end CI demonstration harness (T37).

Runs against a migrated PostgreSQL database, starts an ephemeral local FastAPI
server and worker, mints a T35 Personal API Token using an ephemeral test JWT,
imports the 25 synthetic invoices, registers replay v1/v2/v3 workflows, and
executes the real `changeguard evaluate` CLI subprocess.
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import jwt

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
CLI_DIR = REPO_ROOT / "cli"
RECORDINGS_DIR = Path("sample_data/recordings")

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

WORKFLOW_SCHEMA = {
    "type": "object",
    "properties": {"fields": {"type": "object"}},
    "required": ["fields"],
}


def _mint_ephemeral_test_jwt(secret: str, user_id: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "iss": "https://test.supabase.co/auth/v1",
        "aud": "authenticated",
        "sub": user_id,
        "role": "authenticated",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def _wait_ready(api_url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{api_url}/ready", timeout=2.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"API at {api_url} did not become ready within {timeout}s")


def _run_cli_evaluate(
    *,
    cli_cmd: list[str],
    api_url: str,
    project_id: str,
    dataset_id: str,
    candidate_id: str,
    policy_id: str,
    pat: str,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CHANGEGUARD_TOKEN"] = pat
    return subprocess.run(
        [
            *cli_cmd,
            "evaluate",
            "--api-url",
            api_url,
            "--project",
            project_id,
            "--dataset",
            dataset_id,
            "--candidate",
            candidate_id,
            "--policy",
            policy_id,
            "--poll-interval",
            "0.5",
            "--timeout",
            "120",
        ],
        cwd=str(CLI_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def run_demo(*, mode: str, port: int, cli_cmd: list[str]) -> int:
    from sample_data.import_dataset import FIELD_SPECS, import_fixtures, read_fixtures

    jwt_secret = secrets.token_hex(32)
    user_id = str(uuid4())
    test_jwt = _mint_ephemeral_test_jwt(jwt_secret, user_id)
    api_url = f"http://127.0.0.1:{port}"
    temp_storage_dir = tempfile.mkdtemp(prefix="changeguard_ci_demo_")

    proc_env = os.environ.copy()
    proc_env["SUPABASE_AUTH_MODE"] = "hs256"
    proc_env["SUPABASE_URL"] = "https://test.supabase.co"
    proc_env["SUPABASE_JWT_SECRET"] = jwt_secret
    proc_env["SUPABASE_JWT_AUDIENCE"] = "authenticated"
    proc_env["STORAGE_MODE"] = "local"
    proc_env.setdefault("STORAGE_LOCAL_ROOT", temp_storage_dir)
    if len(proc_env.get("SECRET_KEY", "")) < 32:
        proc_env["SECRET_KEY"] = secrets.token_hex(32)

    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR),
        env=proc_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    worker_proc = subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=str(BACKEND_DIR),
        env=proc_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    pat_id: str | None = None
    try:
        _wait_ready(api_url)
        jwt_headers = {"Authorization": f"Bearer {test_jwt}"}

        tok_resp = httpx.post(
            f"{api_url}/api/v1/api-tokens",
            json={"name": "t37-ci-demo"},
            headers=jwt_headers,
            timeout=10.0,
        )
        tok_resp.raise_for_status()
        tok_data = tok_resp.json()
        pat_id = str(tok_data["id"])
        pat = str(tok_data["token"])
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::add-mask::{pat}", flush=True)

        pat_headers = {"Authorization": f"Bearer {pat}"}
        fixtures = read_fixtures(BACKEND_DIR / "sample_data")
        with httpx.Client(base_url=api_url, timeout=30.0) as client:
            summary = import_fixtures(client, fixtures, pat)
        project_id = str(summary["project_id"])
        dataset_id = str(summary["dataset_id"])

        # Register v1 (baseline), v2 (injected critical regression), v3 (fix)
        def _reg_wf(name: str, model: str, rec: str, mark_baseline: bool = False) -> str:
            r = httpx.post(
                f"{api_url}/api/v1/projects/{project_id}/workflow-versions",
                json={
                    "name": name,
                    "provider": "replay",
                    "model_identifier": model,
                    "prompt_template": f"Extract invoice fields ({name})",
                    "extraction_schema": WORKFLOW_SCHEMA,
                    "config": {"recording": rec},
                },
                headers=pat_headers,
                timeout=10.0,
            )
            r.raise_for_status()
            wf_id = str(r.json()["id"])
            if mark_baseline:
                b = httpx.post(
                    f"{api_url}/api/v1/workflow-versions/{wf_id}/mark-baseline",
                    headers=pat_headers,
                    timeout=10.0,
                )
                b.raise_for_status()
            return wf_id

        _reg_wf("Replay v1", "replay-v1", f"{RECORDINGS_DIR.as_posix()}/v1.json", mark_baseline=True)
        v2_id = _reg_wf("Replay v2", "replay-v2", f"{RECORDINGS_DIR.as_posix()}/v2.json")
        v3_id = _reg_wf("Replay v3", "replay-v3", f"{RECORDINGS_DIR.as_posix()}/v3.json")

        pol_resp = httpx.post(
            f"{api_url}/api/v1/projects/{project_id}/release-policies",
            json={
                "name": "ci-gate-policy",
                "rules": [
                    {"type": "no_critical_regression", "on_fail": "fail"},
                    {"type": "min_pass_rate", "value": "0.90", "on_fail": "fail"},
                ],
                "enabled": True,
            },
            headers=pat_headers,
            timeout=10.0,
        )
        pol_resp.raise_for_status()
        policy_id = str(pol_resp.json()["id"])

        print(f"Running CLI v1 vs v2 (expected FAIL / exit 1) on {len(FIELD_SPECS)} fields...")
        res_v2 = _run_cli_evaluate(
            cli_cmd=cli_cmd,
            api_url=api_url,
            project_id=project_id,
            dataset_id=dataset_id,
            candidate_id=v2_id,
            policy_id=policy_id,
            pat=pat,
        )
        print(res_v2.stdout.strip())
        assert pat not in res_v2.stdout and pat not in res_v2.stderr
        if res_v2.returncode != 1:
            print(f"Expected exit 1 for v1 vs v2, got {res_v2.returncode}: {res_v2.stderr}", file=sys.stderr)
            return 2

        if mode == "demo-fail":
            print("demo-fail mode: intentionally returning CLI exit code 1 for v1 vs v2.")
            return 1

        print("Running CLI v1 vs v3 (expected PASS / exit 0)...")
        res_v3 = _run_cli_evaluate(
            cli_cmd=cli_cmd,
            api_url=api_url,
            project_id=project_id,
            dataset_id=dataset_id,
            candidate_id=v3_id,
            policy_id=policy_id,
            pat=pat,
        )
        print(res_v3.stdout.strip())
        assert pat not in res_v3.stdout and pat not in res_v3.stderr
        if res_v3.returncode != 0:
            print(f"Expected exit 0 for v1 vs v3, got {res_v3.returncode}: {res_v3.stderr}", file=sys.stderr)
            return 2

        print("T37 deterministic CI demo succeeded: v1->v2 exited 1 (FAIL), v1->v3 exited 0 (PASS).")
        return 0
    finally:
        if pat_id is not None:
            try:
                httpx.delete(
                    f"{api_url}/api/v1/api-tokens/{pat_id}",
                    headers={"Authorization": f"Bearer {test_jwt}"},
                    timeout=5.0,
                )
            except httpx.HTTPError:
                pass
        for proc in (worker_proc, api_proc):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(temp_storage_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run T37 deterministic ChangeGuard CI demo.")
    parser.add_argument(
        "--mode",
        choices=["demo-assert-both", "demo-fail"],
        default="demo-assert-both",
    )
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument(
        "--cli-cmd",
        nargs="+",
        default=["uv", "run", "--frozen", "changeguard"],
        help="Command prefix used to invoke changeguard CLI from cli/.",
    )
    args = parser.parse_args()
    return run_demo(mode=args.mode, port=args.port, cli_cmd=args.cli_cmd)


if __name__ == "__main__":
    raise SystemExit(main())
