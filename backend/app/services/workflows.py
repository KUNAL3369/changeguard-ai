import hashlib
import math
from collections.abc import Mapping
from uuid import UUID

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.adapters.llm import ProviderConfigError, validate_recording_path
from app.api.errors import APIError
from app.models.records import Project, WorkflowVersion
from app.services.projects import own_project

ALLOWED_CONFIG_KEYS = frozenset(
    {"temperature", "max_output_tokens", "timeout_seconds", "max_retries"}
)
REPLAY_ONLY_CONFIG_KEYS = frozenset({"recording"})

FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "secret",
        "token",
        "password",
        "passwd",
        "pwd",
        "authorization",
        "bearer_token",
        "access_key",
        "private_key",
        "credentials",
        "client_secret",
        "auth_token",
    }
)


def compute_prompt_hash(prompt_template: str) -> str:
    """Return the deterministic lowercase SHA-256 hex digest of UTF-8 prompt bytes."""
    return hashlib.sha256(prompt_template.encode("utf-8")).hexdigest()


def _normalize_key(key: str) -> str:
    return key.strip().lower().replace("-", "_")


def reject_credential_keys(value: object) -> None:
    """Recursively reject credential-bearing keys in structured configuration objects."""
    if isinstance(value, Mapping):
        for key, child in value.items():
            if isinstance(key, str) and _normalize_key(key) in FORBIDDEN_CREDENTIAL_KEYS:
                raise ValueError("Credential-bearing configuration keys are not permitted")
            reject_credential_keys(child)
    elif isinstance(value, list | tuple):
        for child in value:
            reject_credential_keys(child)


def validate_safe_json_strings(value: object) -> None:
    """Recursively verify JSON strings are valid UTF-8 without NUL bytes."""
    if isinstance(value, str):
        value.encode("utf-8")
        if chr(0) in value:
            raise ValueError("Invalid text")
    elif isinstance(value, Mapping):
        for key, child in value.items():
            validate_safe_json_strings(key)
            validate_safe_json_strings(child)
    elif isinstance(value, list | tuple):
        for child in value:
            validate_safe_json_strings(child)


def _check_local_refs(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in ("$ref", "$dynamicRef") and (
                not isinstance(child, str) or not child.startswith("#")
            ):
                raise ValueError(f"Schema {key} must be a local fragment")
            _check_local_refs(child)
    elif isinstance(value, list | tuple):
        for child in value:
            _check_local_refs(child)


def validate_extraction_schema(schema: object) -> dict[str, object]:
    """Validate an offline Draft 2020-12 JSON Schema object without remote refs."""
    if not isinstance(schema, dict):
        raise ValueError("Extraction schema must be a JSON object")
    validate_safe_json_strings(schema)
    _check_local_refs(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("Invalid JSON schema") from exc
    return schema


def validate_workflow_config(
    config: Mapping[str, object], *, provider: str | None = None
) -> dict[str, object]:
    """Validate workflow execution parameters against the strict non-secret allowlist."""
    if not isinstance(config, Mapping):
        raise ValueError("Workflow config must be a JSON object")
    reject_credential_keys(config)
    allowed_keys = (
        ALLOWED_CONFIG_KEYS | REPLAY_ONLY_CONFIG_KEYS
        if provider == "replay"
        else ALLOWED_CONFIG_KEYS
    )
    validated: dict[str, object] = {}
    for key, value in config.items():
        if key not in allowed_keys:
            raise ValueError("Unsupported workflow configuration parameter")
        if key == "recording":
            try:
                validate_recording_path(value)
            except ProviderConfigError as exc:
                raise ValueError(str(exc)) from None
            validated[key] = value
        elif key == "temperature":
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                or not (0 <= value <= 2)
            ):
                raise ValueError("Invalid temperature")
            validated[key] = value
        elif key == "max_output_tokens":
            if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 1_000_000):
                raise ValueError("Invalid max_output_tokens")
            validated[key] = value
        elif key == "timeout_seconds":
            if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                or not (0 < value <= 600)
            ):
                raise ValueError("Invalid timeout_seconds")
            validated[key] = value
        elif key == "max_retries":
            if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= 5):
                raise ValueError("Invalid max_retries")
            validated[key] = value
    return validated


def create(
    db: Session,
    owner: UUID,
    project_id: UUID,
    *,
    name: str,
    provider: str,
    model_identifier: str,
    prompt_template: str,
    extraction_schema: dict[str, object],
    config: dict[str, object],
    notes: str | None,
) -> WorkflowVersion:
    own_project(db, owner, project_id, writing=True)
    try:
        validated_schema = validate_extraction_schema(extraction_schema)
        validated_config = validate_workflow_config(config, provider=provider)
    except ValueError as exc:
        raise APIError(422, "invalid_workflow_config", str(exc)) from None

    prompt_hash = compute_prompt_hash(prompt_template)
    latest_version = db.scalar(
        select(func.max(WorkflowVersion.version_number)).where(
            WorkflowVersion.project_id == project_id
        )
    )
    row = WorkflowVersion(
        project_id=project_id,
        version_number=(latest_version or 0) + 1,
        name=name,
        provider=provider,
        model_identifier=model_identifier,
        prompt_template=prompt_template,
        prompt_hash=prompt_hash,
        extraction_schema=validated_schema,
        config=validated_config,
        notes=notes,
        is_baseline=False,
    )
    db.add(row)
    db.commit()
    return row


def list_owned(
    db: Session, owner: UUID, project_id: UUID, limit: int, offset: int
) -> tuple[list[WorkflowVersion], int]:
    own_project(db, owner, project_id)
    rows = list(
        db.scalars(
            select(WorkflowVersion)
            .where(WorkflowVersion.project_id == project_id)
            .order_by(WorkflowVersion.version_number, WorkflowVersion.id)
            .limit(limit)
            .offset(offset)
        )
    )
    total = db.scalar(
        select(func.count())
        .select_from(WorkflowVersion)
        .where(WorkflowVersion.project_id == project_id)
    )
    return rows, total


def retrieve(db: Session, owner: UUID, workflow_version_id: UUID) -> WorkflowVersion:
    row = db.scalar(
        select(WorkflowVersion)
        .join(Project)
        .where(WorkflowVersion.id == workflow_version_id, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Workflow version not found")
    return row


def mark_baseline(db: Session, owner: UUID, workflow_version_id: UUID) -> WorkflowVersion:
    existing = retrieve(db, owner, workflow_version_id)
    own_project(db, owner, existing.project_id, writing=True)
    row = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.id == workflow_version_id,
            WorkflowVersion.project_id == existing.project_id,
        )
    )
    if row is None:
        raise APIError(404, "not_found", "Workflow version not found")

    db.execute(
        update(WorkflowVersion)
        .where(
            WorkflowVersion.project_id == row.project_id,
            WorkflowVersion.is_baseline.is_(True),
            WorkflowVersion.id != row.id,
        )
        .values(is_baseline=False)
    )
    if not row.is_baseline:
        row.is_baseline = True
    db.commit()
    db.refresh(row)
    return row
