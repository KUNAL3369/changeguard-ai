import logging
import sys
from base64 import urlsafe_b64decode
from tempfile import SpooledTemporaryFile
from threading import get_ident
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from starlette.requests import Request

from app.adapters import storage as adapters
from app.api.errors import is_versioned_route
from app.api.routes.documents import RolloverSafeUploadFile
from app.logging_config import SecretRedactingFilter
from tests.test_documents import upload
from tests.test_projects import create


def test_versioned_errors_hide_request_inputs(client, m3_headers, local_storage):
    headers = m3_headers(uuid4())
    paths = (
        ("/api/v1/projects", {"name": "bad\0name", "document_type": "invoice"}),
        (
            "/api/v1/projects",
            {"name": "Invoice", "description": "bad\0description", "document_type": "invoice"},
        ),
    )
    for path, payload in paths:
        response = client.post(path, json=payload, headers=headers)
        assert response.status_code == 422
        assert response.json() == {
            "error": {"code": "validation_error", "message": "Invalid request", "details": {}}
        }

    invalid_route = client.get("/api/v1/nonexistent")
    assert invalid_route.status_code == 404
    assert invalid_route.json()["error"]["code"] == "not_found"
    wrong_method = client.put("/api/v1/projects")
    assert wrong_method.status_code == 405 and "allow" in wrong_method.headers
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"
    assert client.get("/health").json() == {"status": "ok"}


def test_local_capability_is_private_and_not_cached(client, m3_headers, local_storage):
    owner = uuid4()
    headers = m3_headers(owner)
    project = create(client, m3_headers, owner)["id"]
    doc = upload(client, headers, project).json()
    response = client.get(f"/api/v1/documents/{doc['id']}/download", headers=headers)
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    url = response.json()["url"]
    ticket = parse_qs(urlsplit(url).query)["download_ticket"][0]
    assert owner.bytes not in urlsafe_b64decode(ticket)
    assert next(local_storage.glob("*.pdf")).name not in url
    assert client.get(url).status_code == 200


def test_signatures_and_keys_redacted_in_args_and_exceptions():
    marker, provider_marker = uuid4().hex, uuid4().hex
    local = f"/api/v1/documents/{uuid4()}/content?download_ticket={marker}"
    provider = f"https://storage.example.test/storage/v1/object/sign/private/{uuid4().hex}.pdf?token={provider_marker}"
    try:
        raise RuntimeError(f"download error: {local} {provider}")
    except RuntimeError:
        logger = logging.getLogger(__name__)
        record = logger.makeRecord(
            __name__, logging.ERROR, __file__, 1, "%s %s", (local, provider), sys.exc_info()
        )
    assert SecretRedactingFilter().filter(record)
    formatted = logging.Formatter("%(message)s").format(record)
    assert marker not in formatted and provider_marker not in formatted
    assert formatted.count("***REDACTED***") >= 4


@pytest.mark.parametrize("public", [True, None])
def test_supabase_denies_unsafe_bucket_before_signing(monkeypatch, public):
    def remote(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"public": public})

    real = httpx.Client
    monkeypatch.setattr(
        adapters.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(remote), **kwargs),
    )
    storage = adapters.SupabaseStorage("https://storage.example.test", "private-bucket", "mock-key")
    with pytest.raises(adapters.StorageError, match="private bucket"):
        storage.sign(f"{uuid4().hex}.pdf", uuid4(), uuid4())


def test_pdf_parser_diagnostics_omit_document_payload():
    logger = logging.getLogger("pypdf._reader")
    record = logger.makeRecord(
        logger.name, logging.WARNING, __file__, 1, "Bad header %s", ("private invoice",), None
    )
    assert SecretRedactingFilter().filter(record)
    assert record.getMessage() == "PDF parser diagnostic"


@pytest.mark.parametrize(
    "path,expected",
    [("/api/v1", True), ("/api/v1/projects", True), ("/api/v10", False), ("/health", False)],
)
def test_error_namespace_uses_routing_scope(path, expected):
    assert is_versioned_route(Request({"type": "http", "path": path})) is expected


@pytest.mark.asyncio
async def test_upload_spool_rolls_over_off_the_event_loop(monkeypatch):
    from starlette.formparsers import MultiPartParser

    max_size = MultiPartParser.max_file_size
    thread = get_ident()
    with SpooledTemporaryFile(max_size=max_size) as spool:
        upload_file = RolloverSafeUploadFile(spool, size=0)
        rollover = spool.rollover
        workers = []

        def observe_rollover():
            workers.append(get_ident())
            rollover()

        monkeypatch.setattr(spool, "rollover", observe_rollover)
        await upload_file.write(b"x" * max_size)
        assert not workers
        await upload_file.write(b"y")
        assert len(workers) == 1 and workers[0] != thread
        assert upload_file.size == max_size + 1
        await upload_file.seek(max_size)
        assert await upload_file.read() == b"y"
