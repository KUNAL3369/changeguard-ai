import hashlib
import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pypdf import PdfWriter
from reportlab.pdfgen import canvas

from app.adapters import storage as storage_mod
from app.adapters.pdf import PageText, PdfExtractionError, PypdfTextExtractor

BACKEND_DIR = Path(__file__).resolve().parents[1]
GROUND_TRUTH = BACKEND_DIR / "sample_data" / "ground_truth.json"


def _make_blank_pdf(pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_text_pdf(text: str) -> bytes:
    buf = BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.showPage()
    c.save()
    return buf.getvalue()


def test_extracts_all_25_committed_pdfs_and_30_pages_without_modifying_hashes() -> None:
    manifest = json.loads(GROUND_TRUTH.read_text(encoding="utf-8"))
    cases = manifest["cases"]
    assert len(cases) == 25

    extractor = PypdfTextExtractor()
    total_pages = 0
    saw_layout_e_page2 = False
    saw_inr_rupee = False

    for case in cases:
        pdf_path = BACKEND_DIR / "sample_data" / case["file"]
        raw_bytes = pdf_path.read_bytes()
        before_sha = hashlib.sha256(raw_bytes).hexdigest()

        doc = extractor.extract_pages(raw_bytes)
        assert doc.page_count == len(doc.pages)
        total_pages += doc.page_count
        assert [p.page_number for p in doc.pages] == list(range(1, doc.page_count + 1))

        expected = case["expected"]
        if case["layout"] == "E":
            assert doc.page_count == 2
            assert str(expected["total_amount"]) in doc.pages[1].text.replace(",", "")
            saw_layout_e_page2 = True
        if expected["currency"] == "INR":
            assert any(tok in doc.pages[0].text for tok in ("\u20b9", "INR", "Rs."))
            saw_inr_rupee = True

        # Hash unchanged after read
        assert hashlib.sha256(pdf_path.read_bytes()).hexdigest() == before_sha

    assert total_pages == 30
    assert saw_layout_e_page2
    assert saw_inr_rupee


def test_pdf_extractor_rejects_empty_malformed_encrypted_and_no_text_layer() -> None:
    extractor = PypdfTextExtractor()

    for bad in (b"", b"not a pdf", b"%PDF-1.7\ncorrupted"):
        with pytest.raises(PdfExtractionError):
            extractor.extract_pages(bad)

    # No selectable text (blank / image-only)
    with pytest.raises(PdfExtractionError) as exc_info:
        extractor.extract_pages(_make_blank_pdf(1))
    assert exc_info.value.category == "no_text_layer"

    # Encrypted PDF
    writer = PdfWriter()
    writer.append(BytesIO(_make_text_pdf("Secret Invoice")))
    writer.encrypt("password")
    enc_buf = BytesIO()
    writer.write(enc_buf)
    with pytest.raises(PdfExtractionError) as enc_exc:
        extractor.extract_pages(enc_buf.getvalue())
    assert enc_exc.value.category == "encrypted_pdf"


def test_pdf_extractor_enforces_byte_page_and_text_budgets() -> None:
    sample_pdf = _make_text_pdf("Invoice INV-999 Total 100.00")

    with pytest.raises(PdfExtractionError) as size_exc:
        PypdfTextExtractor(max_bytes=10).extract_pages(sample_pdf)
    assert size_exc.value.category == "pdf_too_large"

    with pytest.raises(PdfExtractionError) as text_exc:
        PypdfTextExtractor(max_total_chars=5).extract_pages(sample_pdf)
    assert text_exc.value.category == "text_limit_exceeded"

    two_page_blank_plus_text = PdfWriter()
    two_page_blank_plus_text.append(BytesIO(_make_text_pdf("Page 1 text")))
    two_page_blank_plus_text.add_blank_page(width=200, height=200)
    buf = BytesIO()
    two_page_blank_plus_text.write(buf)
    two_page_bytes = buf.getvalue()

    with pytest.raises(PdfExtractionError) as page_exc:
        PypdfTextExtractor(max_pages=1).extract_pages(two_page_bytes)
    assert page_exc.value.category == "page_limit_exceeded"

    # Multi-page PDF with one blank page preserves both 1-based pages
    extracted = PypdfTextExtractor().extract_pages(two_page_bytes)
    assert [p.page_number for p in extracted.pages] == [1, 2]
    assert isinstance(extracted.pages[0], PageText)


def test_storage_read_bytes_local_and_supabase_mock(tmp_path: Path, monkeypatch) -> None:
    local = storage_mod.LocalStorage(tmp_path, "secret-key-with-at-least-32-bytes!")
    key = "a" * 32 + ".pdf"
    payload = b"%PDF-1.7\ntest"
    local.put(key, BytesIO(payload), len(payload))
    assert local.read_bytes(key) == payload

    with pytest.raises(storage_mod.StorageError):
        local.read_bytes(key, max_bytes=4)
    with pytest.raises(storage_mod.StorageError):
        local.read_bytes("../escape.pdf")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/bucket/priv"):
            return httpx.Response(200, json={"public": False})
        if request.url.path.endswith(f"/object/priv/{key}"):
            return httpx.Response(200, content=payload)
        return httpx.Response(404)

    real_client = httpx.Client
    monkeypatch.setattr(
        storage_mod.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    supa = storage_mod.SupabaseStorage("https://storage.example.test", "priv", "srv-key")
    assert supa.read_bytes(key) == payload
    with pytest.raises(storage_mod.StorageError):
        supa.read_bytes(key, max_bytes=4)
    assert uuid4()  # keep import clean
