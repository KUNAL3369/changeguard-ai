"""HTTP-only API client for ChangeGuard AI CLI (T36)."""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

_PAT_RE = re.compile(r"(cg_pat_)[A-Za-z0-9_-]+")
_JWT_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+")
_SIGNED_URL_RE = re.compile(r"(/api/v1/documents/[0-9a-f-]+/content\?)[^\s]+", re.IGNORECASE)


class CliExecutionError(Exception):
    """Sanitized CLI execution, validation, or HTTP communication error."""


def redact_secrets(text: str, token: str | None = None) -> str:
    """Remove bearer tokens, PATs, JWTs, and signed download query strings."""
    cleaned = text
    if token:
        cleaned = cleaned.replace(token, "***REDACTED***")
    cleaned = _PAT_RE.sub(r"\1***REDACTED***", cleaned)
    cleaned = _JWT_RE.sub(r"\1***REDACTED***", cleaned)
    cleaned = _SIGNED_URL_RE.sub(r"\1***REDACTED***", cleaned)
    return cleaned


def _is_loopback(hostname: str) -> bool:
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_api_url(raw_url: str) -> str:
    """Validate API base URL: HTTPS, or HTTP for loopback only; no userinfo/query/fragment."""
    url = urlsplit(raw_url.strip())
    if url.scheme not in ("http", "https") or not url.hostname:
        raise CliExecutionError("API URL must be a valid http(s) URL")
    if url.username is not None or url.password is not None:
        raise CliExecutionError("API URL must not contain credentials")
    if url.query or url.fragment:
        raise CliExecutionError("API URL must not contain query parameters or fragments")
    if url.path not in ("", "/"):
        raise CliExecutionError("API URL must be a base origin without a path")
    if url.scheme == "http" and not _is_loopback(url.hostname):
        raise CliExecutionError("Plain HTTP is permitted only for loopback hosts; use HTTPS")
    return f"{url.scheme}://{url.netloc}"


class ChangeGuardClient:
    """Thin HTTP client talking exclusively to public ChangeGuard REST endpoints."""

    def __init__(
        self,
        api_url: str,
        token: str,
        *,
        request_timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token = token
        self._client = httpx.Client(
            base_url=validate_api_url(api_url),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
            timeout=request_timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ChangeGuardClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        expected_statuses: tuple[int, ...] = (200,),
    ) -> tuple[int, dict[str, Any]]:
        try:
            resp = self._client.request(method, path, json=json_body, params=params)
        except httpx.HTTPError as exc:
            raise CliExecutionError(
                f"HTTP transport error during {method} {path}: "
                f"{redact_secrets(str(exc), self._token)}"
            ) from None

        if 300 <= resp.status_code < 400:
            raise CliExecutionError(
                f"Unexpected redirect ({resp.status_code}) on {method} {path}; redirects are disabled"
            )

        if resp.status_code not in expected_statuses:
            detail = self._safe_error_detail(resp)
            raise CliExecutionError(
                f"API request {method} {path} failed with HTTP {resp.status_code}: {detail}"
            )

        try:
            data = resp.json()
        except ValueError:
            raise CliExecutionError(
                f"Malformed JSON response from {method} {path}"
            ) from None

        if not isinstance(data, dict):
            raise CliExecutionError(
                f"Unexpected JSON payload type from {method} {path}"
            )
        return resp.status_code, data

    def _safe_error_detail(self, resp: httpx.Response) -> str:
        try:
            payload = resp.json()
        except ValueError:
            return redact_secrets(resp.text[:200], self._token)
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                code = str(err.get("code", "error"))
                msg = str(err.get("message", ""))
                return redact_secrets(f"{code}: {msg}", self._token)[:200]
            if "detail" in payload:
                return redact_secrets(str(payload["detail"]), self._token)[:200]
        return redact_secrets(resp.text[:200], self._token)

    def get_project(self, project_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/projects/{project_id}")
        return data

    def get_dataset(self, dataset_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/datasets/{dataset_id}")
        return data

    def list_workflows(self, project_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        offset = 0
        limit = 200
        while True:
            _, data = self._request(
                "GET",
                f"/api/v1/projects/{project_id}/workflow-versions",
                params={"limit": limit, "offset": offset},
            )
            page_items = data.get("items")
            total = data.get("total")
            if not isinstance(page_items, list) or not isinstance(total, int):
                raise CliExecutionError("Malformed workflow list response")
            items.extend(page_items)
            if len(items) >= total or not page_items:
                break
            offset += len(page_items)
        return items

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/workflow-versions/{workflow_id}")
        return data

    def get_policy(self, policy_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/release-policies/{policy_id}")
        return data

    def create_evaluation_run(
        self, project_id: str, dataset_version_id: str, workflow_version_id: str
    ) -> dict[str, Any]:
        _, data = self._request(
            "POST",
            f"/api/v1/projects/{project_id}/evaluation-runs",
            json_body={
                "dataset_version_id": dataset_version_id,
                "workflow_version_id": workflow_version_id,
            },
            expected_statuses=(202,),
        )
        return data

    def get_evaluation_run(self, run_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/evaluation-runs/{run_id}")
        return data

    def create_comparison(
        self, project_id: str, baseline_run_id: str, candidate_run_id: str
    ) -> dict[str, Any]:
        _, data = self._request(
            "POST",
            f"/api/v1/projects/{project_id}/comparisons",
            json_body={
                "baseline_run_id": baseline_run_id,
                "candidate_run_id": candidate_run_id,
            },
            expected_statuses=(200, 201),
        )
        return data

    def apply_release_decision(self, comparison_id: str, policy_id: str) -> tuple[int, dict[str, Any]]:
        return self._request(
            "POST",
            f"/api/v1/comparisons/{comparison_id}/release-decision",
            json_body={"policy_id": policy_id},
            expected_statuses=(200, 201, 409),
        )

    def get_release_decision(self, comparison_id: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/api/v1/comparisons/{comparison_id}/release-decision")
        return data
