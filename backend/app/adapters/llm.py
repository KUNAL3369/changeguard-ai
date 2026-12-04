"""LLM provider adapters, retry orchestration, and extraction-contract parsing."""

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError

ALLOWED_PROVIDERS = frozenset({"mock", "replay", "gemini"})
DEFAULT_MAX_RETRIES = 2
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_RAW_OUTPUT_BYTES = 1_048_576
MAX_JSON_DEPTH = 32
MAX_QUOTE_LENGTH = 2000
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_RECORDINGS_ROOT = BACKEND_DIR / "sample_data" / "recordings"


class ProviderConfigError(ValueError):
    """Raised when provider or recording configuration is invalid."""


def validate_recording_path(recording: str, *, root: Path | None = None) -> Path:
    """Validate that a replay recording path stays strictly within sample_data/recordings/."""
    if not isinstance(recording, str) or not recording or chr(0) in recording:
        raise ProviderConfigError("Invalid recording path")
    if "://" in recording or recording.startswith(("/", "\\")):
        raise ProviderConfigError("Recording path must be repository-relative")
    if Path(recording).is_absolute():
        raise ProviderConfigError("Recording path must be relative")

    normalized = recording.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p]
    if ".." in parts or "." in parts:
        raise ProviderConfigError("Recording path traversal is not allowed")
    if len(parts) < 3 or parts[0] != "sample_data" or parts[1] != "recordings":
        raise ProviderConfigError("Recording path must reside under sample_data/recordings/")
    if not normalized.endswith(".json"):
        raise ProviderConfigError("Recording path must end with .json")

    recordings_root = (root or DEFAULT_RECORDINGS_ROOT).resolve()
    base_dir = recordings_root.parent.parent
    candidate = base_dir / Path(*parts)

    # Reject symlinks anywhere along the relative segment inside recordings_root
    current = recordings_root
    for segment in parts[2:]:
        current = current / segment
        if current.is_symlink():
            raise ProviderConfigError("Recording symlinks are not permitted")

    resolved = candidate.resolve()
    if not resolved.is_relative_to(recordings_root):
        raise ProviderConfigError("Recording path escapes recordings root")
    return resolved


def to_json_safe(value: object) -> object:
    """Convert Decimal values to canonical strings at JSON persistence boundaries."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): to_json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_json_safe(item) for item in value]
    return value


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _reject_non_finite(token: str) -> object:
    raise ValueError(f"Non-finite JSON numeric constant: {token}")


def _check_depth(value: object, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise ValueError("JSON nesting depth exceeded")
    if isinstance(value, Mapping):
        for child in value.values():
            _check_depth(child, depth + 1)
    elif isinstance(value, list | tuple):
        for child in value:
            _check_depth(child, depth + 1)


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


@dataclass(frozen=True, slots=True)
class ExtractedField:
    value: object
    page: int | None
    quote: str | None


@dataclass(frozen=True, slots=True)
class ParsedExtraction:
    fields: dict[str, ExtractedField]
    normalized_fields: dict[str, object]
    parse_error: str | None
    schema_errors: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return self.parse_error is None and not self.schema_errors


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt_number: int
    succeeded: bool
    error_category: str | None
    error_message: str | None
    latency_ms: int
    token_usage: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class ProviderResult:
    status: Literal["succeeded", "execution_error"]
    raw_text: str | None
    parsed: ParsedExtraction | None
    provider_used: str
    model_used: str
    latency_ms: int
    token_usage: dict[str, int] | None
    attempts: tuple[AttemptRecord, ...]
    error_category: str | None = None
    error_message: str | None = None


def parse_extraction_output(
    raw_text: str, extraction_schema: Mapping[str, object]
) -> ParsedExtraction:
    """Parse raw model text into the strict extraction contract and validate schema offline."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return ParsedExtraction(
            fields={},
            normalized_fields={},
            parse_error="Model output is empty",
            schema_errors=(),
        )
    if len(raw_text.encode("utf-8")) > MAX_RAW_OUTPUT_BYTES:
        return ParsedExtraction(
            fields={},
            normalized_fields={},
            parse_error="Model output exceeds maximum allowed size",
            schema_errors=(),
        )

    try:
        payload = json.loads(
            raw_text,
            parse_float=Decimal,
            parse_constant=_reject_non_finite,
            object_pairs_hook=_reject_duplicate_keys,
        )
        _check_depth(payload)
    except (ValueError, RecursionError) as exc:
        return ParsedExtraction(
            fields={},
            normalized_fields={},
            parse_error=f"Invalid JSON output: {exc}",
            schema_errors=(),
        )

    if not isinstance(payload, dict):
        return ParsedExtraction(
            fields={},
            normalized_fields={},
            parse_error="Model output must be a JSON object",
            schema_errors=(),
        )

    raw_fields = payload.get("fields")
    if not isinstance(raw_fields, dict):
        return ParsedExtraction(
            fields={},
            normalized_fields={},
            parse_error="Model output must contain a 'fields' object",
            schema_errors=(),
        )

    extracted: dict[str, ExtractedField] = {}
    normalized: dict[str, object] = {}
    for field_name, entry in raw_fields.items():
        if not isinstance(field_name, str) or not field_name:
            return ParsedExtraction(
                fields={},
                normalized_fields={},
                parse_error="Field names must be non-empty strings",
                schema_errors=(),
            )
        if not isinstance(entry, dict) or "value" not in entry:
            return ParsedExtraction(
                fields={},
                normalized_fields={},
                parse_error=f"Field '{field_name}' must be an object containing 'value'",
                schema_errors=(),
            )
        page = entry.get("page")
        if page is not None and (isinstance(page, bool) or not isinstance(page, int) or page < 1):
            return ParsedExtraction(
                fields={},
                normalized_fields={},
                parse_error=f"Field '{field_name}' has invalid 'page'",
                schema_errors=(),
            )
        quote = entry.get("quote")
        if quote is not None and (not isinstance(quote, str) or len(quote) > MAX_QUOTE_LENGTH):
            return ParsedExtraction(
                fields={},
                normalized_fields={},
                parse_error=f"Field '{field_name}' has invalid 'quote'",
                schema_errors=(),
            )
        value = entry["value"]
        extracted[field_name] = ExtractedField(value=value, page=page, quote=quote)
        normalized[field_name] = value

    # Validate against extraction_schema offline using bundled Draft 2020-12 registry
    schema_errors: list[str] = []
    try:
        _check_local_refs(extraction_schema)
        Draft202012Validator.check_schema(extraction_schema)
        validator = Draft202012Validator(extraction_schema, registry=validators.SPECIFICATIONS)
        json_safe_payload = to_json_safe(payload)
        errors = sorted(
            validator.iter_errors(json_safe_payload),
            key=lambda err: (tuple(map(str, err.absolute_path)), err.message),
        )
        schema_errors = [f"{err.json_path}: {err.message}" for err in errors[:5]]
    except (SchemaError, ValueError) as exc:
        schema_errors = [f"Invalid extraction schema: {exc}"]

    return ParsedExtraction(
        fields=extracted,
        normalized_fields=normalized,
        parse_error=None,
        schema_errors=tuple(schema_errors),
    )


def format_document_pages(pages: Sequence[object]) -> str:
    """Format ordered pages with 1-based [[PAGE n]] markers."""
    rendered: list[str] = []
    for idx, page in enumerate(pages, start=1):
        if hasattr(page, "page_number") and hasattr(page, "text"):
            page_num = int(page.page_number)
            text = str(page.text)
        elif isinstance(page, tuple) and len(page) == 2:
            page_num = int(page[0])
            text = str(page[1])
        else:
            page_num = idx
            text = str(page)
        rendered.append(f"[[PAGE {page_num}]]\n{text}")
    return "\n\n".join(rendered)


class LLMProvider(Protocol):
    def extract(
        self,
        document_text_pages: Sequence[object],
        prompt_template: str,
        extraction_schema: Mapping[str, object],
        config: Mapping[str, object],
        *,
        document_sha256: str | None = None,
    ) -> ProviderResult: ...


def _resolve_retry_limit(config: Mapping[str, object]) -> int:
    raw = config.get("max_retries", DEFAULT_MAX_RETRIES)
    if isinstance(raw, bool) or not isinstance(raw, int) or not (0 <= raw <= DEFAULT_MAX_RETRIES):
        return DEFAULT_MAX_RETRIES
    return raw


class MockLLMProvider:
    """Deterministic in-memory provider for automated unit and integration tests."""

    def __init__(
        self,
        *,
        model_identifier: str = "deterministic-test-model",
        outputs_by_sha: Mapping[str, str] | None = None,
        default_output: str | None = None,
        scripted_responses: Sequence[object] | None = None,
        token_usage: dict[str, int] | None = None,
        latency_ms: int = 5,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model_identifier = model_identifier
        self.outputs_by_sha = dict(outputs_by_sha or {})
        self.default_output = default_output
        self.scripted_responses = list(scripted_responses or [])
        self.token_usage = token_usage or {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
        self.latency_ms = latency_ms
        self.sleeper = sleeper
        self.call_count = 0

    def extract(
        self,
        document_text_pages: Sequence[object],
        prompt_template: str,
        extraction_schema: Mapping[str, object],
        config: Mapping[str, object],
        *,
        document_sha256: str | None = None,
    ) -> ProviderResult:
        max_retries = _resolve_retry_limit(config)
        attempts: list[AttemptRecord] = []

        for attempt_num in range(1, max_retries + 2):
            self.call_count += 1
            if self.scripted_responses:
                outcome = self.scripted_responses.pop(0)
                if isinstance(outcome, tuple) and len(outcome) == 3:
                    transient, category, message = outcome
                    attempts.append(
                        AttemptRecord(
                            attempt_number=attempt_num,
                            succeeded=False,
                            error_category=str(category),
                            error_message=str(message),
                            latency_ms=self.latency_ms,
                        )
                    )
                    if transient and attempt_num <= max_retries:
                        self.sleeper(0.5 * (2 ** (attempt_num - 1)))
                        continue
                    return ProviderResult(
                        status="execution_error",
                        raw_text=None,
                        parsed=None,
                        provider_used="mock",
                        model_used=self.model_identifier,
                        latency_ms=sum(a.latency_ms for a in attempts),
                        token_usage=None,
                        attempts=tuple(attempts),
                        error_category=str(category),
                        error_message=str(message),
                    )
                raw_text = str(outcome)
            elif document_sha256 and document_sha256 in self.outputs_by_sha:
                raw_text = self.outputs_by_sha[document_sha256]
            elif self.default_output is not None:
                raw_text = self.default_output
            else:
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="missing_mock_output",
                        error_message="No mock output configured for document",
                        latency_ms=self.latency_ms,
                    )
                )
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="mock",
                    model_used=self.model_identifier,
                    latency_ms=self.latency_ms,
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="missing_mock_output",
                    error_message="No mock output configured for document",
                )

            parsed = parse_extraction_output(raw_text, extraction_schema)
            attempts.append(
                AttemptRecord(
                    attempt_number=attempt_num,
                    succeeded=True,
                    error_category=None,
                    error_message=None,
                    latency_ms=self.latency_ms,
                    token_usage=dict(self.token_usage),
                )
            )
            return ProviderResult(
                status="succeeded",
                raw_text=raw_text,
                parsed=parsed,
                provider_used="mock",
                model_used=self.model_identifier,
                latency_ms=sum(a.latency_ms for a in attempts),
                token_usage=dict(self.token_usage),
                attempts=tuple(attempts),
            )

        raise AssertionError("Unreachable retry loop end")


class ReplayLLMProvider:
    """Deterministic replay provider reading validated repository-local JSON recordings."""

    def __init__(
        self,
        *,
        model_identifier: str = "replay-v1",
        recordings_root: Path | None = None,
    ) -> None:
        self.model_identifier = model_identifier
        self.recordings_root = recordings_root or DEFAULT_RECORDINGS_ROOT

    def _load_recording(self, recording_rel_path: str) -> dict[str, str]:
        resolved = validate_recording_path(recording_rel_path, root=self.recordings_root)
        if not resolved.is_file():
            raise ProviderConfigError("Recording file not found")
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ProviderConfigError("Invalid recording JSON") from exc

        if not isinstance(data, dict) or not isinstance(data.get("meta"), dict):
            raise ProviderConfigError("Recording must contain a 'meta' object")
        outputs = data.get("outputs")
        if not isinstance(outputs, dict):
            raise ProviderConfigError("Recording must contain an 'outputs' object")

        validated_outputs: dict[str, str] = {}
        for sha_key, raw_value in outputs.items():
            if not isinstance(sha_key, str) or not _SHA256_RE.fullmatch(sha_key):
                raise ProviderConfigError("Recording outputs must be keyed by 64-char SHA-256 hex")
            if not isinstance(raw_value, str):
                raise ProviderConfigError("Recording output values must be raw JSON strings")
            validated_outputs[sha_key] = raw_value
        return validated_outputs

    def extract(
        self,
        document_text_pages: Sequence[object],
        prompt_template: str,
        extraction_schema: Mapping[str, object],
        config: Mapping[str, object],
        *,
        document_sha256: str | None = None,
    ) -> ProviderResult:
        recording_path = config.get("recording")
        if not isinstance(recording_path, str):
            return ProviderResult(
                status="execution_error",
                raw_text=None,
                parsed=None,
                provider_used="replay",
                model_used=self.model_identifier,
                latency_ms=0,
                token_usage=None,
                attempts=(
                    AttemptRecord(
                        attempt_number=1,
                        succeeded=False,
                        error_category="invalid_recording",
                        error_message="Replay configuration requires a valid recording path",
                        latency_ms=0,
                    ),
                ),
                error_category="invalid_recording",
                error_message="Replay configuration requires a valid recording path",
            )

        try:
            outputs = self._load_recording(recording_path)
        except ProviderConfigError as exc:
            return ProviderResult(
                status="execution_error",
                raw_text=None,
                parsed=None,
                provider_used="replay",
                model_used=self.model_identifier,
                latency_ms=0,
                token_usage=None,
                attempts=(
                    AttemptRecord(
                        attempt_number=1,
                        succeeded=False,
                        error_category="invalid_recording",
                        error_message=str(exc),
                        latency_ms=0,
                    ),
                ),
                error_category="invalid_recording",
                error_message=str(exc),
            )

        if not document_sha256 or document_sha256 not in outputs:
            return ProviderResult(
                status="execution_error",
                raw_text=None,
                parsed=None,
                provider_used="replay",
                model_used=self.model_identifier,
                latency_ms=0,
                token_usage=None,
                attempts=(
                    AttemptRecord(
                        attempt_number=1,
                        succeeded=False,
                        error_category="missing_recording",
                        error_message="Document SHA-256 not present in replay recording",
                        latency_ms=0,
                    ),
                ),
                error_category="missing_recording",
                error_message="Document SHA-256 not present in replay recording",
            )

        raw_text = outputs[document_sha256]
        parsed = parse_extraction_output(raw_text, extraction_schema)
        return ProviderResult(
            status="succeeded",
            raw_text=raw_text,
            parsed=parsed,
            provider_used="replay",
            model_used=self.model_identifier,
            latency_ms=0,
            token_usage=None,
            attempts=(
                AttemptRecord(
                    attempt_number=1,
                    succeeded=True,
                    error_category=None,
                    error_message=None,
                    latency_ms=0,
                    token_usage=None,
                ),
            ),
        )


class GeminiLLMProvider:
    """Google Gemini REST API adapter with bounded retries and strict secret redaction."""

    def __init__(
        self,
        *,
        api_key: str,
        model_identifier: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ProviderConfigError("GEMINI_API_KEY is required for Gemini provider")
        if not _MODEL_RE.fullmatch(model_identifier):
            raise ProviderConfigError("Invalid Gemini model identifier")
        parsed_url = urlsplit(base_url)
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            raise ProviderConfigError("Gemini base URL must use HTTPS")

        self.api_key = api_key
        self.model_identifier = model_identifier
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.clock = clock
        self.sleeper = sleeper

    def _build_prompt(
        self,
        document_text_pages: Sequence[object],
        prompt_template: str,
        extraction_schema: Mapping[str, object],
    ) -> str:
        pages_block = format_document_pages(document_text_pages)
        schema_json = json.dumps(to_json_safe(extraction_schema), separators=(",", ":"))
        return (
            f"{prompt_template}\n\n"
            f"Return ONLY a valid JSON object matching this schema:\n{schema_json}\n\n"
            f"Document pages:\n{pages_block}"
        )

    def extract(
        self,
        document_text_pages: Sequence[object],
        prompt_template: str,
        extraction_schema: Mapping[str, object],
        config: Mapping[str, object],
        *,
        document_sha256: str | None = None,
    ) -> ProviderResult:
        max_retries = _resolve_retry_limit(config)
        timeout = float(config.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
        generation_config: dict[str, Any] = {"responseMimeType": "application/json"}
        if "temperature" in config:
            generation_config["temperature"] = config["temperature"]
        if "max_output_tokens" in config:
            generation_config["maxOutputTokens"] = config["max_output_tokens"]

        request_body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": self._build_prompt(
                                document_text_pages, prompt_template, extraction_schema
                            )
                        }
                    ],
                }
            ],
            "generationConfig": generation_config,
        }
        url = f"{self.base_url}/models/{self.model_identifier}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        attempts: list[AttemptRecord] = []
        for attempt_num in range(1, max_retries + 2):
            start = self.clock()
            try:
                with httpx.Client(
                    timeout=timeout,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.transport,
                ) as client:
                    response = client.post(url, headers=headers, json=request_body)
            except httpx.TimeoutException:
                elapsed = max(0, int((self.clock() - start) * 1000))
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="timeout",
                        error_message="Gemini request timed out",
                        latency_ms=elapsed,
                    )
                )
                if attempt_num <= max_retries:
                    self.sleeper(0.5 * (2 ** (attempt_num - 1)))
                    continue
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="timeout",
                    error_message="Gemini request timed out",
                )
            except httpx.HTTPError:
                elapsed = max(0, int((self.clock() - start) * 1000))
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="transport_error",
                        error_message="Gemini transport error",
                        latency_ms=elapsed,
                    )
                )
                if attempt_num <= max_retries:
                    self.sleeper(0.5 * (2 ** (attempt_num - 1)))
                    continue
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="transport_error",
                    error_message="Gemini transport error",
                )

            elapsed = max(0, int((self.clock() - start) * 1000))
            if response.status_code == 429 or 500 <= response.status_code < 600:
                category = "rate_limit" if response.status_code == 429 else "server_error"
                msg = f"Gemini transient HTTP {response.status_code}"
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category=category,
                        error_message=msg,
                        latency_ms=elapsed,
                    )
                )
                if attempt_num <= max_retries:
                    self.sleeper(0.5 * (2 ** (attempt_num - 1)))
                    continue
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category=category,
                    error_message=msg,
                )

            if response.status_code in (401, 403):
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="auth_error",
                        error_message=f"Gemini authentication failed (HTTP {response.status_code})",
                        latency_ms=elapsed,
                    )
                )
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="auth_error",
                    error_message=f"Gemini authentication failed (HTTP {response.status_code})",
                )

            if response.status_code != 200:
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="client_error",
                        error_message=f"Gemini rejected request (HTTP {response.status_code})",
                        latency_ms=elapsed,
                    )
                )
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="client_error",
                    error_message=f"Gemini rejected request (HTTP {response.status_code})",
                )

            try:
                body = response.json()
                candidates = body["candidates"]
                raw_text = candidates[0]["content"]["parts"][0]["text"]
                if not isinstance(raw_text, str):
                    raise TypeError("Candidate text must be a string")
            except (ValueError, KeyError, IndexError, TypeError):
                attempts.append(
                    AttemptRecord(
                        attempt_number=attempt_num,
                        succeeded=False,
                        error_category="invalid_provider_response",
                        error_message="Gemini response missing expected candidate text",
                        latency_ms=elapsed,
                    )
                )
                return ProviderResult(
                    status="execution_error",
                    raw_text=None,
                    parsed=None,
                    provider_used="gemini",
                    model_used=self.model_identifier,
                    latency_ms=sum(a.latency_ms for a in attempts),
                    token_usage=None,
                    attempts=tuple(attempts),
                    error_category="invalid_provider_response",
                    error_message="Gemini response missing expected candidate text",
                )

            usage_raw = body.get("usageMetadata") if isinstance(body, dict) else None
            token_usage: dict[str, int] | None = None
            if isinstance(usage_raw, dict):
                token_usage = {
                    k: int(v)
                    for k, v in (
                        ("prompt_tokens", usage_raw.get("promptTokenCount")),
                        ("completion_tokens", usage_raw.get("candidatesTokenCount")),
                        ("total_tokens", usage_raw.get("totalTokenCount")),
                    )
                    if isinstance(v, int) and not isinstance(v, bool)
                } or None

            model_used = (
                body["modelVersion"]
                if isinstance(body.get("modelVersion"), str) and body["modelVersion"]
                else self.model_identifier
            )
            parsed = parse_extraction_output(raw_text, extraction_schema)
            attempts.append(
                AttemptRecord(
                    attempt_number=attempt_num,
                    succeeded=True,
                    error_category=None,
                    error_message=None,
                    latency_ms=elapsed,
                    token_usage=token_usage,
                )
            )
            return ProviderResult(
                status="succeeded",
                raw_text=raw_text,
                parsed=parsed,
                provider_used="gemini",
                model_used=model_used,
                latency_ms=sum(a.latency_ms for a in attempts),
                token_usage=token_usage,
                attempts=tuple(attempts),
            )

        raise AssertionError("Unreachable retry loop end")


def create_provider(
    provider_name: str,
    model_identifier: str,
    *,
    gemini_api_key: str | None = None,
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    recordings_root: Path | None = None,
    mock_provider: MockLLMProvider | None = None,
) -> LLMProvider:
    """Closed-allowlist factory for LLM providers."""
    if provider_name not in ALLOWED_PROVIDERS:
        raise ProviderConfigError(f"Unsupported provider: {provider_name}")
    if provider_name == "mock":
        if mock_provider is not None:
            return mock_provider
        return MockLLMProvider(model_identifier=model_identifier)
    if provider_name == "replay":
        return ReplayLLMProvider(
            model_identifier=model_identifier,
            recordings_root=recordings_root,
        )
    if not gemini_api_key:
        raise ProviderConfigError("GEMINI_API_KEY is required for Gemini provider")
    return GeminiLLMProvider(
        api_key=gemini_api_key,
        model_identifier=model_identifier,
        base_url=gemini_base_url,
    )
