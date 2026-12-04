"""Deterministic single-case execution runner (T27)."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.evidence import verify_evidence
from app.adapters.llm import AttemptRecord, LLMProvider, to_json_safe
from app.adapters.pdf import PdfExtractionError, PdfTextExtractor
from app.adapters.storage import Storage, StorageError
from app.models.records import (
    CaseRecord,
    DatasetCase,
    DatasetVersion,
    Document,
    ExpectedOutput,
    WorkflowVersion,
)


class CaseRunnerScopeError(ValueError):
    """Raised when case/dataset/workflow/document project boundaries do not match."""


@dataclass(frozen=True, slots=True)
class CaseExecutionInput:
    project_id: UUID
    dataset_version_id: UUID
    workflow_version_id: UUID
    test_case_id: UUID
    expected_output_id: UUID
    expected_json: dict[str, object]
    field_specs: dict[str, object]
    document_id: UUID
    storage_key: str
    document_sha256: str
    provider: str
    model_identifier: str
    prompt_template: str
    extraction_schema: dict[str, object]
    workflow_config: dict[str, object]


@dataclass(frozen=True, slots=True)
class FieldEvidenceResult:
    page: int | None
    quote: str | None
    verified: bool | None


@dataclass(frozen=True, slots=True)
class CaseRunOutcome:
    test_case_id: UUID
    expected_output_id: UUID
    status: Literal["SUCCEEDED", "EXECUTION_ERROR"]
    raw_text: str | None
    normalized_fields: dict[str, object] | None
    evidence: dict[str, FieldEvidenceResult]
    parse_error: str | None
    schema_errors: tuple[str, ...]
    execution_error: str | None
    attempts: tuple[AttemptRecord, ...]
    latency_ms: int
    token_usage: dict[str, int] | None
    estimated_cost: Decimal | None
    provider_used: str | None
    model_used: str | None


def load_case_execution_input(
    db: Session,
    *,
    project_id: UUID,
    dataset_version_id: UUID,
    workflow_version_id: UUID,
    test_case_id: UUID,
) -> CaseExecutionInput:
    """Load immutable pinned inputs for one case, enforcing strict project boundaries."""
    dataset = db.scalar(
        select(DatasetVersion).where(
            DatasetVersion.id == dataset_version_id,
            DatasetVersion.project_id == project_id,
        )
    )
    if dataset is None:
        raise CaseRunnerScopeError("Dataset version not found in project")

    workflow = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.id == workflow_version_id,
            WorkflowVersion.project_id == project_id,
        )
    )
    if workflow is None:
        raise CaseRunnerScopeError("Workflow version not found in project")

    row = db.execute(
        select(DatasetCase, CaseRecord, Document, ExpectedOutput)
        .join(CaseRecord, DatasetCase.test_case_id == CaseRecord.id)
        .join(Document, CaseRecord.document_id == Document.id)
        .join(ExpectedOutput, DatasetCase.expected_output_id == ExpectedOutput.id)
        .where(
            DatasetCase.dataset_version_id == dataset_version_id,
            DatasetCase.project_id == project_id,
            DatasetCase.test_case_id == test_case_id,
            CaseRecord.project_id == project_id,
            Document.project_id == project_id,
            ExpectedOutput.test_case_id == test_case_id,
        )
    ).first()
    if row is None:
        raise CaseRunnerScopeError("Pinned test case not found in project dataset")

    _, case_record, document, expected = row
    return CaseExecutionInput(
        project_id=project_id,
        dataset_version_id=dataset_version_id,
        workflow_version_id=workflow_version_id,
        test_case_id=case_record.id,
        expected_output_id=expected.id,
        expected_json=dict(expected.expected_json),
        field_specs=dict(dataset.field_specs),
        document_id=document.id,
        storage_key=document.storage_key,
        document_sha256=document.sha256,
        provider=workflow.provider,
        model_identifier=workflow.model_identifier,
        prompt_template=workflow.prompt_template,
        extraction_schema=dict(workflow.extraction_schema),
        workflow_config=dict(workflow.config),
    )


def estimate_cost(
    *,
    provider_used: str | None,
    model_used: str | None,
    token_usage: Mapping[str, int] | None,
    pricing: Mapping[tuple[str, str], tuple[Decimal, Decimal]] | None,
) -> Decimal | None:
    """Calculate exact Decimal cost only when pricing and token usage are both known."""
    if not pricing or not token_usage or not provider_used or not model_used:
        return None
    rates = pricing.get((provider_used, model_used))
    if rates is None:
        return None
    prompt_tokens = token_usage.get("prompt_tokens")
    completion_tokens = token_usage.get("completion_tokens")
    if prompt_tokens is None or completion_tokens is None:
        return None
    input_per_million, output_per_million = rates
    million = Decimal("1000000")
    return (
        Decimal(prompt_tokens) * input_per_million / million
        + Decimal(completion_tokens) * output_per_million / million
    )


def run_single_case(
    case_input: CaseExecutionInput,
    *,
    storage: Storage,
    pdf_extractor: PdfTextExtractor,
    provider: LLMProvider,
    pricing: Mapping[tuple[str, str], tuple[Decimal, Decimal]] | None = None,
) -> CaseRunOutcome:
    """Execute one pinned test case without holding any database transaction open."""
    try:
        pdf_bytes = storage.read_bytes(case_input.storage_key)
        extracted = pdf_extractor.extract_pages(pdf_bytes)
    except StorageError:
        return CaseRunOutcome(
            test_case_id=case_input.test_case_id,
            expected_output_id=case_input.expected_output_id,
            status="EXECUTION_ERROR",
            raw_text=None,
            normalized_fields=None,
            evidence={},
            parse_error=None,
            schema_errors=(),
            execution_error="storage_error: Unable to read document from private storage",
            attempts=(),
            latency_ms=0,
            token_usage=None,
            estimated_cost=None,
            provider_used=None,
            model_used=None,
        )
    except PdfExtractionError as exc:
        return CaseRunOutcome(
            test_case_id=case_input.test_case_id,
            expected_output_id=case_input.expected_output_id,
            status="EXECUTION_ERROR",
            raw_text=None,
            normalized_fields=None,
            evidence={},
            parse_error=None,
            schema_errors=(),
            execution_error=f"{exc.category}: {exc.message}",
            attempts=(),
            latency_ms=0,
            token_usage=None,
            estimated_cost=None,
            provider_used=None,
            model_used=None,
        )

    provider_result = provider.extract(
        extracted.pages,
        case_input.prompt_template,
        case_input.extraction_schema,
        case_input.workflow_config,
        document_sha256=case_input.document_sha256,
    )
    if provider_result.status == "execution_error":
        return CaseRunOutcome(
            test_case_id=case_input.test_case_id,
            expected_output_id=case_input.expected_output_id,
            status="EXECUTION_ERROR",
            raw_text=None,
            normalized_fields=None,
            evidence={},
            parse_error=None,
            schema_errors=(),
            execution_error=f"{provider_result.error_category}: {provider_result.error_message}",
            attempts=provider_result.attempts,
            latency_ms=provider_result.latency_ms,
            token_usage=provider_result.token_usage,
            estimated_cost=None,
            provider_used=provider_result.provider_used,
            model_used=provider_result.model_used,
        )

    parsed = provider_result.parsed
    assert parsed is not None
    evidence_map: dict[str, FieldEvidenceResult] = {}
    for field_name, extracted_field in parsed.fields.items():
        verified = verify_evidence(extracted_field.page, extracted_field.quote, extracted.pages)
        evidence_map[field_name] = FieldEvidenceResult(
            page=extracted_field.page,
            quote=extracted_field.quote,
            verified=verified,
        )

    normalized_json = (
        to_json_safe(parsed.normalized_fields) if parsed.parse_error is None else None
    )
    assert normalized_json is None or isinstance(normalized_json, dict)

    cost = estimate_cost(
        provider_used=provider_result.provider_used,
        model_used=provider_result.model_used,
        token_usage=provider_result.token_usage,
        pricing=pricing,
    )

    return CaseRunOutcome(
        test_case_id=case_input.test_case_id,
        expected_output_id=case_input.expected_output_id,
        status="SUCCEEDED",
        raw_text=provider_result.raw_text,
        normalized_fields=normalized_json,
        evidence=evidence_map,
        parse_error=parsed.parse_error,
        schema_errors=parsed.schema_errors,
        execution_error=None,
        attempts=provider_result.attempts,
        latency_ms=provider_result.latency_ms,
        token_usage=provider_result.token_usage,
        estimated_cost=cost,
        provider_used=provider_result.provider_used,
        model_used=provider_result.model_used,
    )
