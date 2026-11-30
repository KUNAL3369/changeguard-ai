from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import select

from app.adapters import storage as adapters
from app.api.routes.documents import get_storage
from app.main import app
from app.models.records import Document
from tests.test_projects import create

PDF = (Path(__file__).resolve().parents[1] / "sample_data/pdfs/inv-001.pdf").read_bytes()


def upload(client, owner, project, data=PDF, media="application/pdf", name="invoice.pdf"):
    return client.post(
        f"/api/v1/projects/{project}/documents", headers=owner, files={"file": (name, data, media)}
    )


def test_private_upload_ownership_archival_and_signed_download(
    client: TestClient, m3_headers, local_storage
) -> None:
    owner, foreign = uuid4(), uuid4()
    headers, outsider = m3_headers(owner), m3_headers(foreign)
    project = create(client, m3_headers, owner)["id"]
    other_project = create(client, m3_headers, foreign)["id"]
    result = upload(client, headers, project, name="../../fixture.pdf")
    assert result.status_code == 201, result.text
    row = result.json()
    assert row["original_filename"] == "fixture.pdf"
    assert "storage_key" not in row and "owner_id" not in row
    assert len(list(local_storage.glob("*.pdf"))) == 1
    doc = f"/api/v1/documents/{row['id']}"
    assert client.get(doc, headers=outsider).status_code == 404
    assert client.get(doc + "/download", headers=outsider).status_code == 404
    assert client.get(doc).status_code == 401
    assert client.get(doc + "/download").status_code == 401
    assert client.get(f"/api/v1/projects/{project}/documents", headers=outsider).status_code == 404
    assert client.get(f"/api/v1/projects/{project}/documents").status_code == 401
    assert client.get(
        f"/api/v1/projects/{project}/documents?limit=1&offset=9", headers=headers
    ).json() == {"items": [], "total": 1}
    assert upload(client, outsider, project).status_code == 404
    assert upload(client, {}, project).status_code == 401
    assert upload(client, headers, uuid4()).status_code == 404
    duplicate = upload(client, headers, project)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["details"] == {"existing_document_id": row["id"]}
    other = upload(client, outsider, other_project)
    assert other.status_code == 201
    link = client.get(doc + "/download", headers=headers).json()
    assert link["expires_in"] == 300
    assert client.get(link["url"]).content == PDF
    assert client.get(doc + "/content").status_code == 404
    ticket = parse_qs(urlsplit(link["url"]).query)["download_ticket"][0]
    assert client.get(doc + "/content", params={"download_ticket": "x" + ticket}).status_code == 404
    assert (
        client.get(
            f"/api/v1/documents/{other.json()['id']}/content", params={"download_ticket": ticket}
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/projects/{project}", headers=headers).status_code == 204
    assert upload(client, headers, project).status_code == 404
    assert client.get(doc, headers=headers).status_code == 200


@pytest.mark.parametrize(
    "data,media,code",
    [
        (PDF, "text/plain", 415),
        (b"not pdf", "application/pdf", 415),
        (b"", "application/pdf", 422),
        (b"%PDF-1.7\nno objects", "application/pdf", 422),
    ],
)
def test_invalid_pdfs(client: TestClient, m3_headers, local_storage, data, media, code) -> None:
    owner = uuid4()
    project = create(client, m3_headers, owner)["id"]
    assert upload(client, m3_headers(owner), project, data, media).status_code == code
    assert not list(local_storage.iterdir())


def test_encrypted_and_exact_cap(
    client: TestClient, m3_headers, m3_settings, local_storage
) -> None:
    owner = uuid4()
    project = create(client, m3_headers, owner)["id"]
    headers = m3_headers(owner)
    encrypted = PdfWriter()
    encrypted.add_blank_page(width=10, height=10)
    encrypted.encrypt("fixture-password")
    output = BytesIO()
    encrypted.write(output)
    assert upload(client, headers, project, output.getvalue()).status_code == 422
    m3_settings.max_upload_mb = 1
    cap = 1024 * 1024
    # A leading PDF comment absorbs padding; xref offsets must remain valid.
    # For exact cap, pypdf accepts whitespace after EOF only within its scan limit,
    # so write a large metadata value and tune its length to byte precision.

    def generate(padding):
        writer = PdfWriter()
        writer.add_blank_page(width=10, height=10)
        writer.add_metadata({"/Title": "x" * padding})
        data = BytesIO()
        writer.write(data)
        return data.getvalue()

    size = cap - len(generate(0))
    data = generate(size)
    while len(data) != cap:
        size += cap - len(data)
        data = generate(size)
    assert upload(client, headers, project, data).status_code == 201
    assert upload(client, headers, project, data + b" ").status_code == 413
    assert upload(client, headers, project, data + b" " * 70000).status_code == 413


def test_concurrent_duplicate_only_stores_one_object(client: TestClient, m3_headers, local_storage):
    owner = uuid4()
    project = create(client, m3_headers, owner)["id"]
    headers = m3_headers(owner)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: upload(client, headers, project), range(2)))
    assert sorted(item.status_code for item in responses) == [201, 409]
    assert len(list(local_storage.glob("*.pdf"))) == 1


def test_upload_storage_failure_rollback(client: TestClient, m3_headers, local_storage, db_session):
    owner = uuid4()
    project = create(client, m3_headers, owner)["id"]

    class Unavailable:
        def put(self, *args):
            raise adapters.StorageError("do not disclose a private storage failure")

    app.dependency_overrides[get_storage] = lambda: Unavailable()
    try:
        result = upload(client, m3_headers(owner), project)
        assert result.status_code == 503 and "do not disclose" not in result.text
    finally:
        app.dependency_overrides.pop(get_storage, None)
    assert db_session.scalar(select(Document).where(Document.project_id == project)) is None
    assert not list(local_storage.iterdir())


def test_local_expiry_and_no_overwrite(tmp_path, monkeypatch):
    storage = adapters.LocalStorage(tmp_path, "fixture-secret".ljust(40, "x"))
    key = uuid4().hex + ".pdf"
    doc, owner = uuid4(), uuid4()
    storage.put(key, BytesIO(PDF), len(PDF))
    with pytest.raises(adapters.StorageError):
        storage.put(key, BytesIO(b"overwrite"), 9)
    assert storage.path(key).read_bytes() == PDF
    with pytest.raises(adapters.StorageError):
        storage.path("../outside.pdf")
    link = storage.sign(key, doc, owner)
    ticket = parse_qs(urlsplit(link).query)["download_ticket"][0]
    assert storage.redeem(doc, ticket) == owner
    monkeypatch.setattr(
        adapters.jwt.api_jwt,
        "datetime",
        type(
            "Clock",
            (),
            {
                "now": staticmethod(
                    lambda tz: __import__("datetime").datetime.fromtimestamp(4_000_000_000, tz)
                )
            },
        ),
    )
    with pytest.raises(adapters.StorageError):
        storage.redeem(doc, ticket)


def test_supabase_private_bucket_operations(monkeypatch):
    events = []
    key = uuid4().hex + ".pdf"
    fixture_key = "mock-provider-key"
    final = f"/object/sign/private-bucket/{key}"

    def remote(req):
        assert req.headers["authorization"] == f"Bearer {fixture_key}"
        events.append(req)
        if req.method == "GET":
            return httpx.Response(200, json={"public": False})
        if req.url.path.endswith(final):
            return httpx.Response(200, json={"signedURL": f"{final}?token=signed-opaque"})
        return httpx.Response(200, json={})

    real = httpx.Client
    monkeypatch.setattr(
        adapters.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(remote), **kw)
    )
    storage = adapters.SupabaseStorage(
        "https://storage.example.test", "private-bucket", fixture_key
    )
    storage.put(key, BytesIO(PDF), len(PDF))
    assert events[1].content == PDF and events[1].headers["x-upsert"] == "false"
    assert storage.sign(key, uuid4(), uuid4()).endswith(final + "?token=signed-opaque")
    storage.delete(key)
    assert [item.method for item in events] == ["GET", "POST", "GET", "POST", "DELETE"]
