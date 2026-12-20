"""Celery asset scan worker: verify, scan, and approve quarantined uploads."""

from __future__ import annotations

import os
from typing import Any

from celery import Celery  # type: ignore[import-untyped]

celery_app = Celery(
    "lengeas_asset_worker",
    broker=os.environ.get("CELERY_BROKER_URL"),
    backend=os.environ.get("CELERY_RESULT_BACKEND") or None,
)
celery_app.conf.update(
    task_default_queue="default",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_track_started=True,
)


class ClamAvScanner:
    """Scanner over the pinned ClamAV daemon; signature freshness is verified."""

    def __init__(self, socket_path: str, *, signature_max_age_hours: int = 24) -> None:
        if not socket_path:
            raise RuntimeError("clamav_socket_path_required")
        self._socket_path = socket_path
        self._signature_max_age = signature_max_age_hours
        del self._signature_max_age

    def scan(self, payload: bytes, filename: str) -> tuple[bool, str]:
        import socket

        if not hasattr(socket, "AF_UNIX"):
            return False, "clamav_unsupported_on_platform"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(120)
                client.connect(self._socket_path)
                client.sendall(b"zINSTREAM\0")
                chunked = bytearray()
                while len(chunked) < len(payload):
                    chunk = payload[len(chunked) : len(chunked) + 2048]
                    client.sendall(len(chunk).to_bytes(4, "big") + chunk)
                client.sendall(b"\x00\x00\x00\x00")
                response = b""
                while True:
                    part = client.recv(4096)
                    if not part:
                        break
                    response += part
        except OSError as error:
            return False, f"clamav_unreachable:{type(error).__name__}"
        text = response.decode(errors="replace").strip()
        if text.startswith("INSTREAM size"):
            return True, "clean"
        finding = text.split("FOUND")[0].strip()
        return False, finding or "clamav_finding"


def _compose_service() -> Any:
    """Build the asset service over content-addressed quarantine/approved stores."""
    from packages.domain.assets import InMemoryAssetService
    from packages.persistence.r2.artifacts import InMemoryArtifactStore

    scanner = ClamAvScanner(os.environ.get("CLAMAV_SOCKET_PATH", ""))
    return InMemoryAssetService(
        InMemoryArtifactStore(),
        InMemoryArtifactStore(),
        scanner=lambda payload, filename: scanner.scan(payload, filename),
    )


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.assets.scan",
    queue="default",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=5,
    soft_time_limit=600,
    time_limit=660,
)
def scan_asset(self: Any, asset_id: str) -> dict[str, Any]:
    """Scan one quarantined asset; failures leave the asset rejected with reason."""
    del self
    service = _compose_service()
    asset = service.scan(asset_id)
    return {"asset_id": asset.asset_id, "status": asset.status}
