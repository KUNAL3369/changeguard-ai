"""Fetch and cache public signing keys from the configured project."""

import json
from threading import Lock
from time import monotonic

import httpx
from jwt import PyJWK, PyJWTError

ALGORITHMS = ("ES256", "RS256")


def fetch_jwks(url: str) -> dict[str, PyJWK]:
    deadline = monotonic() + 3
    payload = bytearray()
    with httpx.Client(timeout=2, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(chunk_size=4096):
                payload.extend(chunk)
                if len(payload) > 65536 or monotonic() > deadline:
                    raise ValueError("Signing key response exceeded limits")
    document = json.loads(payload)
    entries = document.get("keys") if isinstance(document, dict) else None
    if not isinstance(entries, list) or len(entries) > 32:
        raise ValueError("Invalid signing key response")

    keys: dict[str, PyJWK] = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("use", "sig") != "sig":
            continue
        kid = entry.get("kid")
        if not isinstance(kid, str) or not kid or len(kid) > 128 or "d" in entry:
            continue
        if entry.get("kty") not in ("EC", "RSA"):
            continue
        try:
            key = PyJWK.from_dict(entry)
        except (PyJWTError, ValueError, TypeError):
            continue
        if key.algorithm_name in ALGORITHMS:
            if kid in keys:
                raise ValueError("Ambiguous signing key identifier")
            keys[kid] = key
    if not keys:
        raise ValueError("No supported signing keys")
    return keys


class SigningKeys:
    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.keys: dict[str, PyJWK] = {}
        self.expires_at = 0.0
        self.retry_at = 0.0
        self.lock = Lock()

    def get(self, kid: str) -> PyJWK:
        with self.lock:
            now = monotonic()
            if now < self.expires_at and kid in self.keys:
                return self.keys[kid]
            if now >= self.retry_at:
                self.retry_at = now + 10
                self.keys = fetch_jwks(self.endpoint)
                self.expires_at = monotonic() + 300
            if monotonic() >= self.expires_at or kid not in self.keys:
                raise ValueError("Unknown signing key")
            return self.keys[kid]
