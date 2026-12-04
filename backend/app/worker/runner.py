"""PostgreSQL evaluation worker with SKIP LOCKED claiming, heartbeats, and O5 stale recovery."""

import logging
import signal
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.llm import LLMProvider, create_provider
from app.adapters.pdf import PdfTextExtractor, PypdfTextExtractor
from app.adapters.storage import LocalStorage, Storage, SupabaseStorage
from app.config import Settings, get_settings
from app.db.session import SessionLocal
from app.logging_config import setup_logging
from app.models.records import CaseResult, DatasetVersion, EvaluationRun, WorkflowVersion
from app.services.case_runner import (
    CaseExecutionInput,
    CaseRunOutcome,
    load_case_execution_input,
    run_single_case,
)
from app.services.evaluation_persistence import persist_case_field_evaluations
from app.services.workflows import validate_extraction_schema, validate_workflow_config

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENCY = 3
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 5.0
DEFAULT_STALE_LEASE_SECONDS = 60.0
DEFAULT_BASE_POLL_SECONDS = 0.5
DEFAULT_MAX_POLL_SECONDS = 8.0


def utc_now() -> datetime:
    return datetime.now(UTC)


def build_storage_from_settings(settings: Settings) -> Storage:
    if settings.storage_mode == "local":
        return LocalStorage(Path(settings.storage_local_root), settings.secret_key)
    if settings.storage_mode == "supabase":
        key = settings.supabase_storage_key.get_secret_value() if settings.supabase_storage_key else ""
        return SupabaseStorage(settings.supabase_url, settings.supabase_storage_bucket, key)
    raise ValueError("Unsupported STORAGE_MODE for worker")


class WorkerRunner:
    """Bounded-concurrency PostgreSQL evaluation worker."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] = SessionLocal,
        storage: Storage,
        pdf_extractor: PdfTextExtractor | None = None,
        provider_factory: Callable[[str, str], LLMProvider] | None = None,
        pricing: Mapping[tuple[str, str], tuple[Decimal, Decimal]] | None = None,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        stale_lease_seconds: float = DEFAULT_STALE_LEASE_SECONDS,
        base_poll_seconds: float = DEFAULT_BASE_POLL_SECONDS,
        max_poll_seconds: float = DEFAULT_MAX_POLL_SECONDS,
        clock: Callable[[], datetime] = utc_now,
        sleeper: Callable[[float], None] = time.sleep,
        on_case_settled: Callable[[Session, EvaluationRun, CaseResult, CaseExecutionInput, CaseRunOutcome], None] | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if heartbeat_interval_seconds <= 0 or stale_lease_seconds <= 0:
            raise ValueError("heartbeat_interval_seconds and stale_lease_seconds must be > 0")
        if base_poll_seconds <= 0 or max_poll_seconds < base_poll_seconds:
            raise ValueError("Invalid poll interval bounds")

        self.session_factory = session_factory
        self.storage = storage
        self.pdf_extractor = pdf_extractor or PypdfTextExtractor()
        self.provider_factory = provider_factory
        self.pricing = pricing
        self.max_concurrency = max_concurrency
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.stale_lease_seconds = stale_lease_seconds
        self.base_poll_seconds = base_poll_seconds
        self.max_poll_seconds = max_poll_seconds
        self.clock = clock
        self.sleeper = sleeper
        self.on_case_settled = (
            on_case_settled if on_case_settled is not None else persist_case_field_evaluations
        )
        self.stop_event = threading.Event()

    def request_stop(self) -> None:
        self.stop_event.set()

    def recover_stale_runs(self) -> int:
        """O5 fail-closed recovery: transition expired RUNNING runs to FAILED, preserving progress."""
        now = self.clock()
        cutoff = now - timedelta(seconds=self.stale_lease_seconds)
        recovered = 0
        with self.session_factory() as db:
            stale_runs = list(
                db.scalars(
                    select(EvaluationRun)
                    .where(
                        EvaluationRun.status == "RUNNING",
                        EvaluationRun.heartbeat_at.is_not(None),
                        EvaluationRun.heartbeat_at < cutoff,
                    )
                    .order_by(EvaluationRun.heartbeat_at, EvaluationRun.id)
                    .with_for_update(skip_locked=True)
                )
            )
            for run in stale_runs:
                run.status = "FAILED"
                run.completed_at = now
                run.lease_token = None
                run.error_summary = "Run lease expired without heartbeat"
                recovered += 1
            if recovered:
                db.commit()
        return recovered

    def claim_next_run(self) -> tuple[UUID, UUID] | None:
        """Atomically claim the oldest PENDING run using FOR UPDATE SKIP LOCKED."""
        now = self.clock()
        lease_token = uuid4()
        with self.session_factory() as db:
            run = db.scalar(
                select(EvaluationRun)
                .where(EvaluationRun.status == "PENDING")
                .order_by(EvaluationRun.created_at, EvaluationRun.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if run is None:
                return None
            run.status = "RUNNING"
            run.claimed_at = now
            if run.started_at is None:
                run.started_at = now
            run.heartbeat_at = now
            run.lease_token = lease_token
            run_id = run.id
            db.commit()
            return run_id, lease_token

    def _update_heartbeat(self, run_id: UUID, lease_token: UUID) -> bool:
        now = self.clock()
        with self.session_factory() as db:
            res = db.execute(
                update(EvaluationRun)
                .where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.status == "RUNNING",
                    EvaluationRun.lease_token == lease_token,
                )
                .values(heartbeat_at=now)
            )
            db.commit()
            return res.rowcount == 1

    def _fail_run_fenced(self, run_id: UUID, lease_token: UUID, error_summary: str) -> None:
        now = self.clock()
        with self.session_factory() as db:
            db.execute(
                update(EvaluationRun)
                .where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.status == "RUNNING",
                    EvaluationRun.lease_token == lease_token,
                )
                .values(
                    status="FAILED",
                    completed_at=now,
                    lease_token=None,
                    error_summary=error_summary,
                )
            )
            db.commit()

    def _execute_one_case(
        self,
        run_id: UUID,
        lease_token: UUID,
        project_id: UUID,
        dataset_version_id: UUID,
        workflow_version_id: UUID,
        test_case_id: UUID,
        provider: LLMProvider,
    ) -> None:
        if self.stop_event.is_set():
            return

        with self.session_factory() as db:
            active = db.scalar(
                select(EvaluationRun.id).where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.status == "RUNNING",
                    EvaluationRun.lease_token == lease_token,
                )
            )
            if active is None:
                return
            case_input = load_case_execution_input(
                db,
                project_id=project_id,
                dataset_version_id=dataset_version_id,
                workflow_version_id=workflow_version_id,
                test_case_id=test_case_id,
            )

        # Execute I/O outside any DB transaction
        outcome = run_single_case(
            case_input,
            storage=self.storage,
            pdf_extractor=self.pdf_extractor,
            provider=provider,
            pricing=self.pricing,
        )

        # Persist result fenced by active lease_token
        with self.session_factory() as db:
            run = db.scalar(
                select(EvaluationRun)
                .where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.status == "RUNNING",
                    EvaluationRun.lease_token == lease_token,
                )
                .with_for_update()
            )
            if run is None:
                return

            case_row = db.scalar(
                select(CaseResult)
                .where(
                    CaseResult.run_id == run_id,
                    CaseResult.test_case_id == test_case_id,
                )
                .with_for_update()
            )
            if case_row is None or case_row.status in ("SUCCEEDED", "EXECUTION_ERROR"):
                return

            case_row.status = outcome.status
            case_row.raw_output = outcome.raw_text
            case_row.normalized_output = outcome.normalized_fields
            case_row.execution_error = outcome.execution_error
            case_row.attempts = len(outcome.attempts)
            case_row.attempt_logs = [
                {
                    "attempt_number": a.attempt_number,
                    "succeeded": a.succeeded,
                    "error_category": a.error_category,
                    "error_message": a.error_message,
                    "latency_ms": a.latency_ms,
                    "token_usage": a.token_usage,
                }
                for a in outcome.attempts
            ]
            quality_errors: list[str] = []
            if outcome.parse_error:
                quality_errors.append(outcome.parse_error)
            quality_errors.extend(outcome.schema_errors)
            case_row.schema_errors = quality_errors or None
            case_row.evidence = (
                {
                    field: {
                        "page": ev.page,
                        "quote": ev.quote,
                        "verified": ev.verified,
                    }
                    for field, ev in outcome.evidence.items()
                }
                if outcome.evidence
                else None
            )
            case_row.latency_ms = outcome.latency_ms
            case_row.token_usage = outcome.token_usage
            case_row.estimated_cost = outcome.estimated_cost
            case_row.provider_used = outcome.provider_used
            case_row.model_used = outcome.model_used

            if self.on_case_settled is not None:
                self.on_case_settled(db, run, case_row, case_input, outcome)

            # Recompute counters from authoritative case_results rows
            settled = list(
                db.scalars(select(CaseResult).where(CaseResult.run_id == run_id))
            )
            run.completed_cases = sum(
                1 for r in settled if r.status in ("SUCCEEDED", "EXECUTION_ERROR")
            )
            run.failed_cases = sum(1 for r in settled if r.status == "EXECUTION_ERROR")
            run.heartbeat_at = self.clock()
            db.commit()

    def _finalize_run(self, run_id: UUID, lease_token: UUID) -> None:
        now = self.clock()
        with self.session_factory() as db:
            run = db.scalar(
                select(EvaluationRun)
                .where(
                    EvaluationRun.id == run_id,
                    EvaluationRun.status == "RUNNING",
                    EvaluationRun.lease_token == lease_token,
                )
                .with_for_update()
            )
            if run is None:
                return

            rows = list(db.scalars(select(CaseResult).where(CaseResult.run_id == run_id)))
            succeeded_count = sum(1 for r in rows if r.status == "SUCCEEDED")
            error_count = sum(1 for r in rows if r.status == "EXECUTION_ERROR")
            settled_count = succeeded_count + error_count

            run.completed_cases = settled_count
            run.failed_cases = error_count

            if settled_count < run.total_cases:
                # Never mark incomplete work COMPLETED
                return

            run.status = "COMPLETED" if error_count == 0 else "PARTIAL"
            run.completed_at = now
            run.lease_token = None

            latencies = [r.latency_ms for r in rows if r.latency_ms is not None]
            run.total_latency_ms = sum(latencies) if latencies else None

            token_totals = [
                r.token_usage["total_tokens"]
                for r in rows
                if isinstance(r.token_usage, dict)
                and isinstance(r.token_usage.get("total_tokens"), int)
            ]
            run.total_tokens = sum(token_totals) if token_totals else None

            costs = [r.estimated_cost for r in rows if r.estimated_cost is not None]
            run.estimated_cost = sum(costs, Decimal("0")) if len(costs) == len(rows) and costs else None
            db.commit()

    def process_claimed_run(self, run_id: UUID, lease_token: UUID) -> None:
        try:
            with self.session_factory() as db:
                run = db.scalar(
                    select(EvaluationRun).where(
                        EvaluationRun.id == run_id,
                        EvaluationRun.status == "RUNNING",
                        EvaluationRun.lease_token == lease_token,
                    )
                )
                if run is None:
                    return
                dataset = db.get(DatasetVersion, run.dataset_version_id)
                workflow = db.get(WorkflowVersion, run.workflow_version_id)
                if (
                    dataset is None
                    or workflow is None
                    or dataset.project_id != run.project_id
                    or workflow.project_id != run.project_id
                ):
                    self._fail_run_fenced(
                        run_id, lease_token, "Dataset or workflow does not belong to run project"
                    )
                    return
                try:
                    validate_extraction_schema(workflow.extraction_schema)
                    validate_workflow_config(workflow.config, provider=workflow.provider)
                except ValueError:
                    self._fail_run_fenced(
                        run_id, lease_token, "Workflow configuration is invalid or unsafe"
                    )
                    return

                project_id = run.project_id
                dataset_version_id = run.dataset_version_id
                workflow_version_id = run.workflow_version_id
                provider_name = workflow.provider
                model_identifier = workflow.model_identifier
                pending_case_ids = list(
                    db.scalars(
                        select(CaseResult.test_case_id)
                        .where(
                            CaseResult.run_id == run_id,
                            CaseResult.status.in_(("PENDING", "RUNNING")),
                        )
                        .order_by(CaseResult.created_at, CaseResult.id)
                    )
                )

            if self.provider_factory is not None:
                provider = self.provider_factory(provider_name, model_identifier)
            else:
                settings = get_settings()
                gemini_key = (
                    settings.gemini_api_key.get_secret_value()
                    if settings.gemini_api_key
                    else None
                )
                provider = create_provider(
                    provider_name,
                    model_identifier,
                    gemini_api_key=gemini_key,
                    gemini_base_url=settings.gemini_base_url,
                )

            heartbeat_stop = threading.Event()

            def heartbeat_loop() -> None:
                while not heartbeat_stop.wait(self.heartbeat_interval_seconds):
                    if self.stop_event.is_set():
                        break
                    if not self._update_heartbeat(run_id, lease_token):
                        break

            hb_thread = threading.Thread(target=heartbeat_loop, daemon=True)
            hb_thread.start()
            try:
                with ThreadPoolExecutor(max_workers=self.max_concurrency) as pool:
                    futures = [
                        pool.submit(
                            self._execute_one_case,
                            run_id,
                            lease_token,
                            project_id,
                            dataset_version_id,
                            workflow_version_id,
                            case_id,
                            provider,
                        )
                        for case_id in pending_case_ids
                    ]
                    for fut in futures:
                        fut.result()
            finally:
                heartbeat_stop.set()
                hb_thread.join(timeout=2.0)

            self._finalize_run(run_id, lease_token)
        except Exception:
            logger.exception("Fatal error executing evaluation run %s", run_id)
            self._fail_run_fenced(run_id, lease_token, "Worker execution failed")

    def run_once(self) -> bool:
        """Recover stale runs and claim/process at most one PENDING run."""
        self.recover_stale_runs()
        if self.stop_event.is_set():
            return False
        claimed = self.claim_next_run()
        if claimed is None:
            return False
        run_id, lease_token = claimed
        self.process_claimed_run(run_id, lease_token)
        return True

    def run_loop(self, *, max_runs: int | None = None) -> int:
        """Poll PostgreSQL with exponential idle backoff until stopped or max_runs reached."""
        processed = 0
        idle_delay = self.base_poll_seconds
        while not self.stop_event.is_set():
            if max_runs is not None and processed >= max_runs:
                break
            did_work = self.run_once()
            if did_work:
                processed += 1
                idle_delay = self.base_poll_seconds
            else:
                if max_runs is not None:
                    break
                self.sleeper(idle_delay)
                idle_delay = min(idle_delay * 2, self.max_poll_seconds)
        return processed


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    storage = build_storage_from_settings(settings)
    runner = WorkerRunner(storage=storage)

    def _handle_signal(_signum: int, _frame: object) -> None:
        runner.request_stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)
    runner.run_loop()
