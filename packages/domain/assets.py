"""Asset metadata, lifecycle, quarantine scanning, and delivery revocation."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

ASSET_STATUSES = frozenset(
    {
        "requested",
        "uploading",
        "quarantined",
        "scanning",
        "approved",
        "published",
        "deprecated",
        "archived",
        "deleted",
        "rejected",
    }
)
ASSET_TRANSITIONS = {
    "requested": {"uploading", "rejected"},
    "uploading": {"quarantined", "rejected"},
    "quarantined": {"scanning", "rejected"},
    "scanning": {"approved", "rejected"},
    "approved": {"published", "deprecated", "rejected"},
    "published": {"deprecated", "archived"},
    "deprecated": {"archived"},
    "archived": {"deleted"},
    "deleted": set(),
    "rejected": set(),
}
FORBIDDEN_EXTENSIONS = frozenset(
    {".exe", ".dll", ".so", ".dylib", ".bat", ".cmd", ".sh", ".ps1", ".js", ".jar", ".com", ".msi"}
)
ARCHIVE_EXTENSIONS = frozenset({".zip", ".tar", ".gz", ".7z", ".rar"})
MAX_ASSET_BYTES = 512 * 1024 * 1024


class AssetError(ValueError):
    """An asset operation violated its lifecycle, safety, or license contract."""


@dataclass(frozen=True, slots=True)
class AssetMetadata:
    """Immutable metadata; binaries live in R2/Images, never in MongoDB."""

    asset_id: str
    studio_id: str
    game_id: str
    asset_type: str
    filename: str
    sha256: str
    size: int
    license: Mapping[str, Any]
    status: str
    requested_by: str
    created_at: datetime
    revision: int = 1
    published_url: str = ""
    revoked_reason: str = ""

    def __post_init__(self) -> None:
        if self.status not in ASSET_STATUSES:
            raise AssetError("invalid_asset_status")
        if not self.asset_id or not self.studio_id or not self.game_id:
            raise AssetError("asset_scope_required")
        if self.size < 0 or self.size > MAX_ASSET_BYTES:
            raise AssetError("asset_size_invalid")
        if len(self.sha256) != 64 or any(char not in "0123456789abcdef" for char in self.sha256):
            raise AssetError("asset_digest_invalid")
        if self.filename and ("/" in self.filename or ".." in self.filename):
            raise AssetError("asset_filename_invalid")


def _validate_upload(
    filename: str, declared_type: str, size: int, sha256: str, payload: bytes
) -> None:
    import hashlib

    lowered = filename.lower()
    if any(lowered.endswith(extension) for extension in FORBIDDEN_EXTENSIONS):
        raise AssetError("asset_extension_forbidden")
    if any(lowered.endswith(extension) for extension in ARCHIVE_EXTENSIONS):
        raise AssetError("asset_archive_rejected")
    if size != len(payload):
        raise AssetError("asset_size_mismatch")
    if hashlib.sha256(payload).hexdigest() != sha256:
        raise AssetError("asset_digest_mismatch")
    if lowered.endswith(".svg") and _svg_has_active_content(payload):
        raise AssetError("asset_svg_active_content")


def _svg_has_active_content(payload: bytes) -> bool:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return True
    lowered = text.lower()
    return any(
        marker in lowered
        for marker in (
            "<script",
            "onload=",
            "onclick=",
            "onerror=",
            "javascript:",
            "<foreignobject",
        )
    )


ScanResult = Callable[[bytes, str], tuple[bool, str]]


class InMemoryAssetService:
    """Asset lifecycle over injected stores; binaries never enter MongoDB."""

    def __init__(
        self,
        quarantine_store: Any,
        approved_store: Any,
        *,
        scanner: ScanResult | None = None,
    ) -> None:
        self._quarantine = quarantine_store
        self._approved = approved_store
        self._scanner = scanner or (lambda _payload, _filename: (True, "clean"))
        self._lock = threading.RLock()
        self._assets: dict[str, AssetMetadata] = {}
        self._events: list[dict[str, Any]] = []

    def _emit(self, event_type: str, asset: AssetMetadata, now: datetime, **extra: Any) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "game_id": asset.game_id,
                "asset_id": asset.asset_id,
                "status": asset.status,
                "occurred_at": now,
                **extra,
            }
        )

    def request_upload(
        self,
        *,
        studio_id: str,
        game_id: str,
        asset_type: str,
        filename: str,
        sha256: str,
        size: int,
        license: Mapping[str, Any],
        requested_by: str,
        now: datetime | None = None,
    ) -> AssetMetadata:
        clock = now or datetime.now(UTC)
        if not license.get("owner") or not license.get("rights_territory"):
            raise AssetError("asset_license_incomplete")
        asset = AssetMetadata(
            new_uuid7(),
            studio_id,
            game_id,
            asset_type,
            filename,
            sha256,
            size,
            dict(license),
            "requested",
            requested_by,
            clock,
        )
        with self._lock:
            self._assets[asset.asset_id] = asset
            self._emit("asset.upload_requested.v1", asset, clock)
            return asset

    def upload(
        self,
        asset_id: str,
        payload: bytes,
        *,
        now: datetime | None = None,
    ) -> AssetMetadata:
        """Receive the object into the quarantine bucket and validate it."""
        clock = now or datetime.now(UTC)
        with self._lock:
            asset = self._assets.get(asset_id)
            if asset is None:
                raise AssetError("asset_not_found")
            self._transition(asset_id, "uploading", clock)
            current = self._assets[asset_id]
            try:
                _validate_upload(
                    current.filename, current.asset_type, current.size, current.sha256, payload
                )
                self._quarantine.put(
                    studio_id=current.studio_id,
                    game_id=current.game_id,
                    artifact_type="asset-quarantine",
                    digest=current.sha256,
                    payload=payload,
                )
            except (AssetError, Exception) as error:  # noqa: BLE001 - any failure rejects upload
                code = str(error) if isinstance(error, AssetError) else "upload_failed"
                self._transition(asset_id, "rejected", clock, reason=code)
                raise AssetError(code) from error
            self._transition(asset_id, "quarantined", clock)
            return self._assets[asset_id]

    def scan(
        self,
        asset_id: str,
        *,
        now: datetime | None = None,
    ) -> AssetMetadata:
        """Verify, scan, and move approved originals into the approved bucket."""
        clock = now or datetime.now(UTC)
        with self._lock:
            asset = self._assets.get(asset_id)
            if asset is None:
                raise AssetError("asset_not_found")
            if asset.status != "quarantined":
                raise AssetError("asset_not_quarantined")
            self._transition(asset_id, "scanning", clock)
            current = self._assets[asset_id]
            payload = self._quarantine.get(
                studio_id=current.studio_id,
                game_id=current.game_id,
                artifact_type="asset-quarantine",
                digest=current.sha256,
            )
            clean, finding = self._scanner(payload, current.filename)
            if not clean:
                self._transition(asset_id, "rejected", clock, reason=finding)
                raise AssetError(f"asset_scan_rejected:{finding}")
            self._approved.put(
                studio_id=current.studio_id,
                game_id=current.game_id,
                artifact_type="asset-approved",
                digest=current.sha256,
                payload=payload,
            )
            self._transition(asset_id, "approved", clock)
            return self._assets[asset_id]

    def publish(
        self,
        asset_id: str,
        *,
        now: datetime | None = None,
    ) -> AssetMetadata:
        """Publish the approved original with a content-addressed delivery URL."""
        clock = now or datetime.now(UTC)
        with self._lock:
            asset = self._assets.get(asset_id)
            if asset is None:
                raise AssetError("asset_not_found")
            if asset.status != "approved":
                raise AssetError("asset_not_approved")
            if not self._license_active(asset, clock):
                raise AssetError("asset_license_expired")
            url = f"assets.lengeas.com/{asset.game_id}/assets/{asset.sha256}/{asset.revision}"
            self._transition(asset_id, "published", clock, published_url=url)
            return self._assets[asset_id]

    def revoke(
        self,
        asset_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> AssetMetadata:
        """Revoke delivery (takedown or expiry); the mapping and CDN entry purge."""
        clock = now or datetime.now(UTC)
        if not reason:
            raise AssetError("revocation_reason_required")
        with self._lock:
            asset = self._assets.get(asset_id)
            if asset is None:
                raise AssetError("asset_not_found")
            updated = replace(asset, status="archived", revoked_reason=reason, published_url="")
            self._assets[asset_id] = updated
            self._emit("asset.revoked.v1", updated, clock, reason=reason)
            return updated

    def validate_references(
        self,
        game_id: str,
        references: Iterable[Mapping[str, Any]],
        *,
        now: datetime | None = None,
    ) -> None:
        """Publishing rejects quarantined, unlicensed, wrong-game, or stale assets."""
        clock = now or datetime.now(UTC)
        with self._lock:
            for reference in references:
                asset = self._assets.get(str(reference.get("asset_id", "")))
                if asset is None:
                    raise AssetError("asset_reference_missing")
                if asset.game_id != game_id:
                    raise AssetError("asset_reference_wrong_game")
                if asset.status not in {"published", "approved"}:
                    raise AssetError("asset_reference_not_approved")
                if str(reference.get("revision_digest", "")) != asset.sha256:
                    raise AssetError("asset_reference_digest_mismatch")
                if not self._license_active(asset, clock):
                    raise AssetError("asset_reference_license_expired")

    def asset(self, asset_id: str) -> AssetMetadata:
        with self._lock:
            asset = self._assets.get(asset_id)
            if asset is None:
                raise AssetError("asset_not_found")
            return asset

    def assets(self) -> tuple[AssetMetadata, ...]:
        with self._lock:
            return tuple(self._assets.values())

    def events(self) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(self._events)

    @staticmethod
    def _license_active(asset: AssetMetadata, now: datetime) -> bool:
        expiry = asset.license.get("expires_at")
        if expiry is None:
            return True
        expires = expiry if isinstance(expiry, datetime) else datetime.fromisoformat(str(expiry))
        return now < expires

    def _transition(
        self,
        asset_id: str,
        target: str,
        now: datetime,
        *,
        reason: str = "",
        published_url: str | None = None,
    ) -> AssetMetadata:
        asset = self._assets[asset_id]
        if target not in ASSET_TRANSITIONS.get(asset.status, set()):
            raise AssetError("asset_transition_invalid")
        updated = replace(
            asset,
            status=target,
            published_url=published_url if published_url is not None else asset.published_url,
            revoked_reason=reason or asset.revoked_reason,
        )
        self._assets[asset_id] = updated
        self._emit("asset.transitioned.v1", updated, now, reason=reason)
        return updated
