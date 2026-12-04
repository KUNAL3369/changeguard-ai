"""Private storage adapters for invoice PDFs."""

import re
from base64 import urlsafe_b64encode
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from time import time
from typing import BinaryIO, Protocol
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken

LINK_TTL = 300
_KEY = re.compile(r"[0-9a-f]{32}\.pdf")


class StorageError(Exception):
    pass


class Storage(Protocol):
    def put(self, key: str, source: BinaryIO, size: int) -> None: ...
    def read_bytes(self, key: str, *, max_bytes: int = 10 * 1024 * 1024) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def sign(self, key: str, document: UUID, owner: UUID) -> str: ...


def safe_key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise StorageError("Invalid object key")
    return key


class LocalStorage:
    def __init__(self, root: Path, secret: str) -> None:
        if not root.is_absolute() or len(secret.encode()) < 32:
            raise StorageError("Local storage requires a private absolute root and signing key")
        self.root = root.resolve()
        if self.root == self.root.parent:
            raise StorageError("Invalid private root")
        digest = sha256(b"changeguard:local-download:v1\0" + secret.encode()).digest()
        self.tickets = Fernet(urlsafe_b64encode(digest))

    def path(self, key: str) -> Path:
        target = self.root / safe_key(key)
        if target.is_symlink():
            raise StorageError("Invalid object path")
        return target

    def put(self, key: str, source: BinaryIO, size: int) -> None:
        target = self.path(key)
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            output = target.open("xb")
        except OSError as exc:
            raise StorageError("Unable to create private object") from exc
        try:
            with output:
                copyfileobj(source, output, 64 * 1024)
        except OSError as exc:
            target.unlink(missing_ok=True)
            raise StorageError("Unable to write private object") from exc

    def read_bytes(self, key: str, *, max_bytes: int = 10 * 1024 * 1024) -> bytes:
        target = self.path(key)
        if not target.is_file():
            raise StorageError("Private object unavailable")
        try:
            with target.open("rb") as handle:
                data = handle.read(max_bytes + 1)
        except OSError as exc:
            raise StorageError("Unable to read private object") from exc
        if len(data) > max_bytes:
            raise StorageError("Private object exceeds size limit")
        return data

    def delete(self, key: str) -> None:
        try:
            self.path(key).unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError("Unable to remove private object") from exc

    def sign(self, key: str, document: UUID, owner: UUID) -> str:
        if not self.path(key).is_file():
            raise StorageError("Private object unavailable")
        ticket = self.tickets.encrypt_at_time(document.bytes + owner.bytes, int(time())).decode(
            "ascii"
        )
        return f"/api/v1/documents/{document}/content?download_ticket={ticket}"

    def redeem(self, document: UUID, ticket: str) -> UUID:
        if len(ticket) > 2048:
            raise StorageError("Invalid download ticket")
        try:
            claims = self.tickets.decrypt_at_time(ticket, ttl=LINK_TTL, current_time=int(time()))
            if len(claims) != 32 or claims[:16] != document.bytes:
                raise ValueError("Incorrect document")
            return UUID(bytes=claims[16:])
        except (InvalidToken, ValueError):
            raise StorageError("Invalid download ticket") from None


class SupabaseStorage:
    def __init__(self, project_url: str, bucket: str, server_key: str) -> None:
        url = urlsplit(project_url)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", bucket)
            or not server_key
        ):
            raise StorageError("Invalid Supabase storage configuration")
        self.base = f"https://{url.netloc}/storage/v1"
        self.bucket = bucket
        self.headers = {"Authorization": f"Bearer {server_key}", "apikey": server_key}

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            with httpx.Client(
                headers=self.headers, timeout=5, follow_redirects=False, trust_env=False
            ) as client:
                response = client.request(method, f"{self.base}{path}", **kwargs)
                response.raise_for_status()
                return response
        except httpx.HTTPError:
            raise StorageError("Private storage operation failed") from None

    def check_private(self) -> None:
        try:
            body = self.request("GET", f"/bucket/{self.bucket}").json()
            if not isinstance(body, dict) or body.get("public") is not False:
                raise ValueError("Bucket is not private")
        except (ValueError, TypeError):
            raise StorageError("A private bucket is required") from None

    def put(self, key: str, source: BinaryIO, size: int) -> None:
        self.check_private()
        self.request(
            "POST",
            f"/object/{self.bucket}/{safe_key(key)}",
            headers={
                "content-type": "application/pdf",
                "content-length": str(size),
                "x-upsert": "false",
            },
            content=iter(lambda: source.read(65536), b""),
        )

    def read_bytes(self, key: str, *, max_bytes: int = 10 * 1024 * 1024) -> bytes:
        self.check_private()
        response = self.request("GET", f"/object/{self.bucket}/{safe_key(key)}")
        data = response.content
        if len(data) > max_bytes:
            raise StorageError("Private object exceeds size limit")
        return data

    def delete(self, key: str) -> None:
        self.request("DELETE", f"/object/{self.bucket}", json={"prefixes": [safe_key(key)]})

    def sign(self, key: str, document: UUID, owner: UUID) -> str:
        self.check_private()
        path = f"/object/sign/{self.bucket}/{safe_key(key)}"
        try:
            signed = self.request("POST", path, json={"expiresIn": LINK_TTL}).json()["signedURL"]
            url = urlsplit(signed)
            if url.netloc or url.scheme or url.path != path or not url.query or url.fragment:
                raise ValueError("Invalid signed URL")
            return self.base + signed
        except (ValueError, KeyError, TypeError):
            raise StorageError("Private download unavailable") from None
