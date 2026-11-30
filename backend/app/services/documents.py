from hashlib import sha256
from typing import BinaryIO
from uuid import UUID, uuid4

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.adapters.storage import Storage, StorageError
from app.api.errors import APIError
from app.models.records import Document, Project
from app.services.projects import own_project


def inspect_pdf(source: BinaryIO, content_type: str | None, cap: int) -> tuple[int, str, int]:
    if content_type != "application/pdf":
        raise APIError(415, "unsupported_media_type", "An application/pdf file is required")
    size, digest = 0, sha256()
    while chunk := source.read(64 * 1024):
        size += len(chunk)
        if size > cap:
            raise APIError(413, "file_too_large", "Uploaded file exceeds the size limit")
        digest.update(chunk)
    source.seek(0)
    if size == 0:
        raise APIError(422, "invalid_pdf", "A non-empty PDF is required")
    if source.read(4) != b"%PDF":
        raise APIError(415, "unsupported_media_type", "The file does not have a PDF header")
    source.seek(0)
    try:
        pdf = PdfReader(source, strict=True)
        if pdf.is_encrypted:
            raise ValueError
        pages = len(pdf.pages)
        if not pages:
            raise ValueError
    except (
        PdfReadError,
        ValueError,
        OSError,
        TypeError,
        IndexError,
        KeyError,
        OverflowError,
        RecursionError,
    ):
        raise APIError(
            422, "invalid_pdf", "The PDF is encrypted, malformed, or unreadable"
        ) from None
    source.seek(0)
    return size, digest.hexdigest(), pages


def conflict(row: Document) -> APIError:
    return APIError(
        409,
        "duplicate_document",
        "This project already has that PDF",
        {"existing_document_id": str(row.id)},
    )


def upload(
    db: Session,
    storage: Storage,
    owner: UUID,
    project_id: UUID,
    original: str,
    source: BinaryIO,
    content_type: str | None,
    cap: int,
) -> Document:
    size, digest, pages = inspect_pdf(source, content_type, cap)
    own_project(db, owner, project_id, writing=True)
    lookup = select(Document).where(Document.project_id == project_id, Document.sha256 == digest)
    existing = db.scalar(lookup)
    if existing is not None:
        raise conflict(existing)
    # Retain a display name only. The key is always generated and is independent of it.
    name = original.replace(chr(92), "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()[:255] or "invoice.pdf"
    key = uuid4().hex + ".pdf"
    row = Document(
        id=uuid4(),
        project_id=project_id,
        original_filename=name,
        storage_key=key,
        sha256=digest,
        size_bytes=size,
        page_count=pages,
        content_type="application/pdf",
    )
    identifier = row.id
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(lookup)
        if existing is not None:
            raise conflict(existing) from None
        raise APIError(503, "storage_unavailable", "Unable to store document") from None
    try:
        storage.put(key, source, size)
    except StorageError:
        db.rollback()
        raise APIError(503, "storage_unavailable", "Unable to store document") from None
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        try:
            if db.get(Document, identifier) is None:
                storage.delete(key)
        except (SQLAlchemyError, StorageError):
            # An uncertain commit outcome or failed cleanup can leave an orphan.
            pass
        raise APIError(503, "storage_unavailable", "Unable to store document") from None
    return row


def own_document(db: Session, owner: UUID, doc_id: UUID) -> Document:
    row = db.scalar(
        select(Document).join(Project).where(Document.id == doc_id, Project.owner_id == owner)
    )
    if row is None:
        raise APIError(404, "not_found", "Document not found")
    return row


def list_documents(db: Session, owner: UUID, project_id: UUID, limit: int, offset: int):
    own_project(db, owner, project_id)
    query = select(Document).where(Document.project_id == project_id)
    return (
        list(
            db.scalars(query.order_by(Document.created_at, Document.id).limit(limit).offset(offset))
        ),
        db.scalar(select(func.count()).select_from(query.subquery())),
    )
