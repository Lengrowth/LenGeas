"""Content-addressed artifact stores: in-memory, filesystem, and R2 SigV4."""

from __future__ import annotations

import hashlib
import hmac
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote


class ArtifactStoreError(ValueError):
    """An artifact operation violated digest, size, or authorization rules."""


def digest_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class ArtifactStore(Protocol):
    """Writes and reads content-addressed bundles under a tenant/game prefix."""

    def put(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
        payload: bytes,
    ) -> str: ...

    def get(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bytes: ...

    def exists(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bool: ...


def object_key(studio_id: str, game_id: str, artifact_type: str, digest: str) -> str:
    """R2 keys use `<environment>/<studio_id>/<game_id>/<artifact_type>/<digest>`."""
    for value in (studio_id, game_id, artifact_type, digest):
        if not value or "/" in value or ".." in value:
            raise ArtifactStoreError("artifact_key_invalid")
    return f"{studio_id}/{game_id}/{artifact_type}/{digest}"


class InMemoryArtifactStore:
    """Thread-safe content-addressed store used by deterministic tests."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._objects: dict[str, bytes] = {}

    def put(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
        payload: bytes,
    ) -> str:
        if digest_bytes(payload) != digest:
            raise ArtifactStoreError("artifact_digest_mismatch")
        key = object_key(studio_id, game_id, artifact_type, digest)
        with self._lock:
            existing = self._objects.get(key)
            if existing is not None and existing != payload:
                raise ArtifactStoreError("artifact_key_collision")
            self._objects[key] = payload
        return key

    def get(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bytes:
        key = object_key(studio_id, game_id, artifact_type, digest)
        with self._lock:
            payload = self._objects.get(key)
            if payload is None:
                raise ArtifactStoreError("artifact_not_found")
            if digest_bytes(payload) != digest:
                raise ArtifactStoreError("artifact_digest_mismatch")
            return payload

    def exists(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bool:
        key = object_key(studio_id, game_id, artifact_type, digest)
        with self._lock:
            return key in self._objects


class FilesystemArtifactStore:
    """Content-addressed directory layout mirroring the R2 key structure."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, studio_id: str, game_id: str, artifact_type: str, digest: str) -> Path:
        return self._root / object_key(studio_id, game_id, artifact_type, digest)

    def put(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
        payload: bytes,
    ) -> str:
        if digest_bytes(payload) != digest:
            raise ArtifactStoreError("artifact_digest_mismatch")
        path = self._path(studio_id, game_id, artifact_type, digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != payload:
                raise ArtifactStoreError("artifact_key_collision")
            return object_key(studio_id, game_id, artifact_type, digest)
        path.write_bytes(payload)
        return object_key(studio_id, game_id, artifact_type, digest)

    def get(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bytes:
        path = self._path(studio_id, game_id, artifact_type, digest)
        if not path.is_file():
            raise ArtifactStoreError("artifact_not_found")
        payload = path.read_bytes()
        if digest_bytes(payload) != digest:
            raise ArtifactStoreError("artifact_digest_mismatch")
        return payload

    def exists(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bool:
        return self._path(studio_id, game_id, artifact_type, digest).is_file()


class R2ArtifactStore:
    """S3-compatible R2 client with in-process SigV4 request signing.

    Production configuration supplies the account endpoint and scoped
    credentials by secret name only (`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
    `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`). Credentials are never logged or
    persisted; every object is verified against its SHA-256 on read.
    """

    SERVICE = "s3"
    REGION = "auto"

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        *,
        session: Any,
    ) -> None:
        if not endpoint.startswith("https://"):
            raise ArtifactStoreError("r2_endpoint_invalid")
        if not bucket or not access_key_id or not secret_access_key:
            raise ArtifactStoreError("r2_credentials_required")
        self._endpoint = endpoint.rstrip("/")
        self._bucket = bucket
        self._access_key_id = access_key_id
        self._secret = secret_access_key
        self._session = session

    def _url(self, key: str) -> str:
        return f"{self._endpoint}/{quote(self._bucket)}/{quote(key, safe='/')}"

    def _sign(self, method: str, key: str, payload: bytes, now: datetime) -> Mapping[str, str]:
        host = self._endpoint.removeprefix("https://")
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = digest_bytes(payload)
        canonical_headers = (
            f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
        )
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join(
            [method, f"/{self._bucket}/{key}", "", canonical_headers, signed_headers, payload_hash]
        )
        scope = f"{date_stamp}/{self.REGION}/{self.SERVICE}/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode()).hexdigest(),
            ]
        )
        key_bytes = f"AWS4{self._secret}".encode()
        for part in (
            date_stamp.encode(),
            self.REGION.encode(),
            self.SERVICE.encode(),
            b"aws4_request",
        ):
            key_bytes = hmac.new(key_bytes, part, hashlib.sha256).digest()
        signature = hmac.new(key_bytes, string_to_sign.encode(), hashlib.sha256).hexdigest()
        authorization = (
            f"AWS4-HMAC-SHA256 Credential={self._access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return {
            "Authorization": authorization,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }

    def put(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
        payload: bytes,
    ) -> str:
        if digest_bytes(payload) != digest:
            raise ArtifactStoreError("artifact_digest_mismatch")
        key = object_key(studio_id, game_id, artifact_type, digest)
        headers = self._sign("PUT", key, payload, datetime.now(UTC))
        response = self._session.put(self._url(key), data=payload, headers=dict(headers))
        if response.status_code not in {200, 201, 204}:
            raise ArtifactStoreError(f"r2_put_failed:{response.status_code}")
        return key

    def get(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bytes:
        key = object_key(studio_id, game_id, artifact_type, digest)
        headers = self._sign("GET", key, b"", datetime.now(UTC))
        response = self._session.get(self._url(key), headers=dict(headers))
        if response.status_code != 200:
            raise ArtifactStoreError(f"r2_get_failed:{response.status_code}")
        payload = bytes(response.content)
        if digest_bytes(payload) != digest:
            raise ArtifactStoreError("artifact_digest_mismatch")
        return payload

    def exists(
        self,
        *,
        studio_id: str,
        game_id: str,
        artifact_type: str,
        digest: str,
    ) -> bool:
        key = object_key(studio_id, game_id, artifact_type, digest)
        headers = self._sign("HEAD", key, b"", datetime.now(UTC))
        response = self._session.head(self._url(key), headers=dict(headers))
        return bool(response.status_code == 200)
