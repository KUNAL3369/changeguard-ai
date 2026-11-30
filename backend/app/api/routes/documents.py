from datetime import datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.adapters.storage import LINK_TTL, LocalStorage, Storage, StorageError, SupabaseStorage
from app.api.auth import AuthenticatedUser
from app.api.dependencies import Database, Limit, Offset
from app.api.errors import APIError
from app.api.schemas import Page, ResultModel
from app.config import Settings, get_settings
from app.services import documents
from app.services.projects import own_project

router = APIRouter(tags=["documents"])


class DocumentResult(ResultModel):
    id: UUID
    original_filename: str
    size_bytes: int
    sha256: str
    page_count: int
    created_at: datetime


def get_storage(settings: Annotated[Settings, Depends(get_settings)]) -> Storage | None:
    try:
        if settings.storage_mode == "local" and settings.storage_local_root:
            return LocalStorage(Path(settings.storage_local_root), settings.secret_key)
        if settings.storage_mode == "supabase" and settings.supabase_storage_key is not None:
            return SupabaseStorage(
                settings.supabase_url,
                settings.supabase_storage_bucket,
                settings.supabase_storage_key.get_secret_value(),
            )
    except (StorageError, ValueError):
        pass
    return None


PrivateStorage = Annotated[Storage | None, Depends(get_storage)]


def require_storage(storage: Storage | None) -> Storage:
    if storage is None:
        raise APIError(503, "storage_unavailable", "Private storage is unavailable")
    return storage


UploadSettings = Annotated[Settings, Depends(get_settings)]


class RequestLimit(MultiPartException):
    pass


class RolloverSafeUploadFile(UploadFile):
    async def write(self, data: bytes) -> None:
        # Starlette's in-memory write can synchronously roll the file over to disk.
        if self._in_memory and self.size is not None:
            if self.size + len(data) > MultiPartParser.max_file_size:
                await run_in_threadpool(self.file.rollover)
        await super().write(data)


class UploadParser(MultiPartParser):
    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        file = self._current_part.file
        if file is not None:
            self._current_part.file = RolloverSafeUploadFile(
                file.file, size=file.size, filename=file.filename, headers=file.headers
            )

    async def parse(self) -> FormData:
        try:
            return await super().parse()
        except BaseException:
            for file in self._files_to_close_on_error:
                file.close()
            raise


@router.post(
    "/projects/{project_id}/documents",
    response_model=DocumentResult,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload(
    project_id: UUID,
    request: Request,
    user: AuthenticatedUser,
    db: Database,
    storage: PrivateStorage,
    settings: UploadSettings,
):
    project = await run_in_threadpool(own_project, db, user.id, project_id)
    if project.archived_at is not None:
        raise APIError(404, "not_found", "Project not found")
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "multipart/form-data"
    ):
        raise APIError(415, "unsupported_media_type", "A multipart upload is required")
    storage = require_storage(storage)
    cap = settings.max_upload_mb * 1024 * 1024

    async def bounded_stream():
        seen = 0
        async for chunk in request.stream():
            seen += len(chunk)
            if seen > cap + 65536:
                raise RequestLimit("Upload exceeds request limit")
            yield chunk

    parser = UploadParser(request.headers, bounded_stream(), max_files=1, max_fields=0)
    try:
        form = await parser.parse()
    except RequestLimit:
        raise APIError(413, "file_too_large", "Uploaded file exceeds the size limit") from None
    except (MultiPartException, MultipartParseError, KeyError, ValueError):
        raise APIError(422, "validation_error", "Invalid multipart upload") from None
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise APIError(422, "validation_error", "A file part is required")
        return await run_in_threadpool(
            documents.upload,
            db,
            storage,
            user.id,
            project_id,
            file.filename or "",
            file.file,
            file.content_type,
            cap,
        )
    finally:
        await form.close()


@router.get("/projects/{project_id}/documents", response_model=Page[DocumentResult])
def list_documents(
    project_id: UUID, user: AuthenticatedUser, db: Database, limit: Limit = 50, offset: Offset = 0
):
    items, total = documents.list_documents(db, user.id, project_id, limit, offset)
    return {"items": items, "total": total}


@router.get("/documents/{document_id}", response_model=DocumentResult)
def get_document(document_id: UUID, user: AuthenticatedUser, db: Database):
    return documents.own_document(db, user.id, document_id)


@router.get("/documents/{document_id}/download")
def download(
    document_id: UUID,
    response: Response,
    user: AuthenticatedUser,
    db: Database,
    storage: PrivateStorage,
):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    row = documents.own_document(db, user.id, document_id)
    try:
        return {
            "url": require_storage(storage).sign(row.storage_key, row.id, user.id),
            "expires_in": LINK_TTL,
        }
    except StorageError:
        raise APIError(503, "storage_unavailable", "Private download unavailable") from None


@router.get("/documents/{document_id}/content", include_in_schema=False)
def local_content(
    document_id: UUID, db: Database, storage: PrivateStorage, download_ticket: str = ""
):
    try:
        if not isinstance(storage, LocalStorage):
            raise StorageError("Unavailable")
        owner = storage.redeem(document_id, download_ticket)
        row = documents.own_document(db, owner, document_id)
        path = storage.path(row.storage_key)
        if not path.is_file():
            raise StorageError("Unavailable")
    except StorageError:
        raise APIError(404, "not_found", "Document not found") from None
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=row.original_filename,
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )
