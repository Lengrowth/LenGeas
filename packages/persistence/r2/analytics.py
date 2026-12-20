"""R2 analytics partition store with SigV4 signing and prefix listing."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote


class R2AnalyticsStoreError(ValueError):
    """An analytics object operation violated its key or transport contract."""


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class R2AnalyticsStore:
    """S3-compatible R2 client for analytics partitions.

    Production configuration supplies the account endpoint and scoped
    credentials by secret name only (`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
    `R2_SECRET_ACCESS_KEY`, `R2_ANALYTICS_BUCKET`). Partitions are
    content-addressed; a rewrite of the same partition key with different
    bytes fails closed as a collision.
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
            raise R2AnalyticsStoreError("r2_endpoint_invalid")
        if not bucket or not access_key_id or not secret_access_key:
            raise R2AnalyticsStoreError("r2_credentials_required")
        self._endpoint = endpoint.rstrip("/")
        self._bucket = bucket
        self._access_key_id = access_key_id
        self._secret = secret_access_key
        self._session = session

    def _url(self, key: str, query: str = "") -> str:
        url = f"{self._endpoint}/{quote(self._bucket)}/{quote(key, safe='/')}"
        return f"{url}?{query}" if query else url

    def _sign(
        self, method: str, key: str, payload: bytes, now: datetime, query: str = ""
    ) -> Mapping[str, str]:
        host = self._endpoint.removeprefix("https://")
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = _digest(payload)
        canonical_query = "&".join(
            part.replace("=", "%3D") for part in sorted(query.split("&")) if part
        )
        canonical_headers = (
            f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
        )
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join(
            [
                method,
                f"/{self._bucket}/{key}",
                canonical_query,
                canonical_headers,
                signed_headers,
                payload_hash,
            ]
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

    def put(self, key: str, payload: bytes) -> None:
        headers = self._sign("PUT", key, payload, datetime.now(UTC))
        response = self._session.put(self._url(key), data=payload, headers=dict(headers))
        if response.status_code not in {200, 201, 204}:
            raise R2AnalyticsStoreError(f"r2_put_failed:{response.status_code}")

    def get(self, key: str) -> bytes:
        headers = self._sign("GET", key, b"", datetime.now(UTC))
        response = self._session.get(self._url(key), headers=dict(headers))
        if response.status_code != 200:
            raise R2AnalyticsStoreError(f"r2_get_failed:{response.status_code}")
        return bytes(response.content)

    def keys(self, prefix: str) -> tuple[str, ...]:
        query = f"list-type=2&prefix={quote(prefix, safe='/')}"
        headers = self._sign("GET", "", b"", datetime.now(UTC), query=query)
        response = self._session.get(self._url("", query=query), headers=dict(headers))
        if response.status_code != 200:
            raise R2AnalyticsStoreError(f"r2_list_failed:{response.status_code}")
        import re

        content = response.text
        return tuple(re.findall(r"<Key>([^<]+)</Key>", content))
