import json
import logging
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.adapters.llm import (
    MAX_RAW_OUTPUT_BYTES,
    GeminiLLMProvider,
    MockLLMProvider,
    ProviderConfigError,
    ReplayLLMProvider,
    create_provider,
    format_document_pages,
    parse_extraction_output,
    to_json_safe,
    validate_recording_path,
)
from app.logging_config import SecretRedactingFilter
from tests.test_projects import create as create_project
from tests.test_workflows import SAMPLE_SCHEMA, create_workflow

VALID_RAW = (
    '{"fields":{'
    '"invoice_number":{"value":"INV-1001","page":1,"quote":"Invoice No: INV-1001"},'
    '"total_amount":{"value":"1,180.10","page":1,"quote":"Total 1,180.10"},'
    '"tax_amount":{"value":null,"page":null,"quote":null}'
    "}}"
)


def test_provider_factory_closed_allowlist() -> None:
    assert isinstance(create_provider("mock", "deterministic-test-model"), MockLLMProvider)
    assert isinstance(create_provider("replay", "replay-v1"), ReplayLLMProvider)
    assert isinstance(
        create_provider("gemini", "gemini-2.5-flash", gemini_api_key="fake-test-key"),
        GeminiLLMProvider,
    )
    with pytest.raises(ProviderConfigError):
        create_provider("openai", "gpt-4o")
    with pytest.raises(ProviderConfigError):
        create_provider("gemini", "gemini-2.5-flash", gemini_api_key=None)


def test_format_document_pages_preserves_page_numbers() -> None:
    formatted = format_document_pages([(1, "Page one"), (2, "Page two")])
    assert formatted == "[[PAGE 1]]\nPage one\n\n[[PAGE 2]]\nPage two"


def test_mock_provider_deterministic_and_preserves_raw_text() -> None:
    provider = MockLLMProvider(default_output=VALID_RAW)
    r1 = provider.extract(["Page 1 text"], "Extract", SAMPLE_SCHEMA, {})
    r2 = provider.extract(["Page 1 text"], "Extract", SAMPLE_SCHEMA, {})

    assert r1.status == "succeeded"
    assert r1.raw_text == VALID_RAW
    assert r2.raw_text == VALID_RAW
    assert r1.provider_used == "mock"
    assert r1.model_used == "deterministic-test-model"
    assert r1.token_usage == {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
    assert len(r1.attempts) == 1
    assert r1.attempts[0].succeeded is True
    assert r1.parsed is not None and r1.parsed.is_valid


def test_replay_provider_deterministic_and_missing_sha_errors() -> None:
    provider = ReplayLLMProvider()
    sha = "a" * 64
    cfg = {"recording": "sample_data/recordings/test_fixture.json"}

    r1 = provider.extract(["Page 1"], "Extract", SAMPLE_SCHEMA, cfg, document_sha256=sha)
    r2 = provider.extract(["Page 1"], "Extract", SAMPLE_SCHEMA, cfg, document_sha256=sha)
    assert r1.status == "succeeded"
    assert r1.raw_text == r2.raw_text
    assert r1.parsed is not None and r1.parsed.is_valid
    assert r1.parsed.fields["total_amount"].value == "1180.10"

    missing = provider.extract(["Page 1"], "Extract", SAMPLE_SCHEMA, cfg, document_sha256="b" * 64)
    assert missing.status == "execution_error"
    assert missing.error_category == "missing_recording"
    assert len(missing.attempts) == 1
    assert missing.attempts[0].succeeded is False


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "../ground_truth.json",
        "sample_data/recordings/../ground_truth.json",
        "sample_data/ground_truth.json",
        "/etc/passwd",
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "https://example.com/v1.json",
        "sample_data/recordings/v1.txt",
        "sample_data/recordings/bad\x00.json",
    ],
)
def test_recording_path_validation_blocks_traversal_and_escapes(bad_path: str) -> None:
    with pytest.raises(ProviderConfigError):
        validate_recording_path(bad_path)


def test_recording_path_blocks_symlink_and_invalid_recording_files(tmp_path: Path) -> None:
    recordings = tmp_path / "sample_data" / "recordings"
    recordings.mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"meta":{},"outputs":{}}', encoding="utf-8")

    link = recordings / "escape.json"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this host")

    with pytest.raises(ProviderConfigError):
        validate_recording_path("sample_data/recordings/escape.json", root=recordings)


def test_replay_provider_rejects_malformed_recording_json(tmp_path: Path) -> None:
    recordings = tmp_path / "sample_data" / "recordings"
    recordings.mkdir(parents=True)
    bad_file = recordings / "bad.json"
    bad_file.write_text('{"meta":{},"outputs":{"not-a-sha":"{}"}}', encoding="utf-8")

    provider = ReplayLLMProvider(recordings_root=recordings)
    result = provider.extract(
        ["p1"],
        "Extract",
        SAMPLE_SCHEMA,
        {"recording": "sample_data/recordings/bad.json"},
        document_sha256="a" * 64,
    )
    assert result.status == "execution_error"
    assert result.error_category == "invalid_recording"


def test_extraction_parser_decimal_exactness_nulls_and_rejections() -> None:
    raw_decimal = (
        '{"fields":{'
        '"exact_amount":{"value":1180.10,"page":1,"quote":"1180.10"},'
        '"huge_amount":{"value":999999999999999999.123456,"page":1,"quote":null},'
        '"grouped":{"value":"1,180.10","page":1,"quote":"1,180.10"},'
        '"tax_amount":{"value":null}'
        "}}"
    )
    parsed = parse_extraction_output(raw_decimal, SAMPLE_SCHEMA)
    assert parsed.is_valid
    assert parsed.fields["exact_amount"].value == Decimal("1180.10")
    assert parsed.fields["huge_amount"].value == Decimal("999999999999999999.123456")
    assert parsed.fields["grouped"].value == "1,180.10"
    assert parsed.fields["tax_amount"].value is None
    assert parsed.fields["tax_amount"].page is None
    assert parsed.fields["tax_amount"].quote is None
    assert "missing_field" not in parsed.fields
    assert to_json_safe(parsed.normalized_fields["exact_amount"]) == "1180.10"

    # Duplicate keys rejected
    dup = parse_extraction_output('{"fields":{"a":{"value":1},"a":{"value":2}}}', SAMPLE_SCHEMA)
    assert dup.parse_error is not None and "Duplicate" in dup.parse_error

    # Non-finite rejected
    nan_out = parse_extraction_output('{"fields":{"a":{"value":NaN}}}', SAMPLE_SCHEMA)
    assert nan_out.parse_error is not None

    # Non-object, missing fields, invalid field structure, oversized
    for bad in [
        "",
        "[]",
        "{not json",
        '{"other":{}}',
        '{"fields":{"a":{"page":1}}}',
        '{"fields":{"a":{"value":"x","page":0}}}',
        '{"fields":{"a":{"value":"x","page":true}}}',
        "x" * (MAX_RAW_OUTPUT_BYTES + 1),
    ]:
        res = parse_extraction_output(bad, SAMPLE_SCHEMA)
        assert res.parse_error is not None

    # Valid JSON contract but fails extraction_schema -> schema_errors populated
    schema_fail = parse_extraction_output('{"other_top":{"x":1},"fields":{"a":{"value":1}}}', {
        "type": "object",
        "properties": {"fields": {"type": "object"}},
        "required": ["fields"],
        "additionalProperties": False,
    })
    assert schema_fail.parse_error is None
    assert len(schema_fail.schema_errors) >= 1


def test_gemini_adapter_mock_transport_retries_and_redaction() -> None:
    calls = 0
    sleeps: list[float] = []
    api_secret = "AIzaSyFakeTestSecretKeyDoNotLeak12345"

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["x-goog-api-key"] == api_secret
        assert request.url.path == "/v1beta/models/gemini-2.5-flash:generateContent"
        body = json.loads(request.content.decode("utf-8"))
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert "[[PAGE 1]]" in body["contents"][0]["parts"][0]["text"]
        if calls == 1:
            return httpx.Response(429, json={"error": {"message": f"rate limit {api_secret}"}})
        return httpx.Response(
            200,
            json={
                "modelVersion": "gemini-2.5-flash-001",
                "candidates": [{"content": {"parts": [{"text": VALID_RAW}]}}],
                "usageMetadata": {
                    "promptTokenCount": 12,
                    "candidatesTokenCount": 34,
                    "totalTokenCount": 46,
                },
            },
        )

    provider = GeminiLLMProvider(
        api_key=api_secret,
        model_identifier="gemini-2.5-flash",
        transport=httpx.MockTransport(handler),
        sleeper=sleeps.append,
    )
    result = provider.extract([(1, "Invoice No: INV-1001")], "Extract", SAMPLE_SCHEMA, {"temperature": 0})
    assert result.status == "succeeded"
    assert calls == 2
    assert sleeps == [0.5]
    assert result.model_used == "gemini-2.5-flash-001"
    assert result.token_usage == {"prompt_tokens": 12, "completion_tokens": 34, "total_tokens": 46}
    assert len(result.attempts) == 2
    assert result.attempts[0].error_category == "rate_limit"
    assert api_secret not in (result.attempts[0].error_message or "")

    # 401 is permanent -> no retry
    auth_calls = 0

    def auth_fail(_request: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        auth_calls += 1
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    auth_provider = GeminiLLMProvider(
        api_key=api_secret,
        model_identifier="gemini-2.5-flash",
        transport=httpx.MockTransport(auth_fail),
        sleeper=sleeps.append,
    )
    auth_res = auth_provider.extract(["p1"], "Extract", SAMPLE_SCHEMA, {})
    assert auth_res.status == "execution_error"
    assert auth_res.error_category == "auth_error"
    assert auth_calls == 1

    # Timeout retries up to max_retries=2 (3 attempts total)
    timeout_calls = 0

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        nonlocal timeout_calls
        timeout_calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_sleeps: list[float] = []
    timeout_provider = GeminiLLMProvider(
        api_key=api_secret,
        model_identifier="gemini-2.5-flash",
        transport=httpx.MockTransport(timeout_handler),
        sleeper=timeout_sleeps.append,
    )
    t_res = timeout_provider.extract(["p1"], "Extract", SAMPLE_SCHEMA, {"max_retries": 2})
    assert t_res.status == "execution_error"
    assert t_res.error_category == "timeout"
    assert timeout_calls == 3
    assert timeout_sleeps == [0.5, 1.0]

    # Logging filter redacts x-goog-api-key and gemini_api_key
    try:
        raise RuntimeError(f"x-goog-api-key={api_secret}")
    except RuntimeError:
        logger = logging.getLogger(__name__)
        record = logger.makeRecord(
            __name__, logging.ERROR, __file__, 1, "Failed %s", (api_secret,), sys.exc_info()
        )
    assert SecretRedactingFilter(extra_secrets=[api_secret]).filter(record)
    formatted = logging.Formatter("%(message)s").format(record)
    assert api_secret not in formatted


def test_workflow_api_replay_recording_config_reconciliation(client, m3_headers) -> None:
    owner = uuid4()
    headers = m3_headers(owner)
    project_id = create_project(client, m3_headers, owner)["id"]

    # Replay accepts valid repository-relative recording
    ok = create_workflow(
        client,
        headers,
        project_id,
        provider="replay",
        model_identifier="replay-v1",
        config={"recording": "sample_data/recordings/test_fixture.json"},
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["config"] == {"recording": "sample_data/recordings/test_fixture.json"}

    # Mock and Gemini reject recording
    for non_replay in ("mock", "gemini"):
        bad = create_workflow(
            client,
            headers,
            project_id,
            provider=non_replay,
            config={"recording": "sample_data/recordings/test_fixture.json"},
        )
        assert bad.status_code == 422

    # Replay rejects traversal recording path
    traversal = create_workflow(
        client,
        headers,
        project_id,
        provider="replay",
        config={"recording": "sample_data/recordings/../ground_truth.json"},
    )
    assert traversal.status_code == 422
