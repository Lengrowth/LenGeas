"""LiveOps and asset API contract tests over an authenticated TestClient."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.liveops_api import create_liveops_router
from packages.domain.assets import InMemoryAssetService
from packages.domain.liveops import InMemoryLiveOpsService
from packages.domain.localization import InMemoryLocalizationService
from packages.persistence.r2.artifacts import InMemoryArtifactStore

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"image-bytes" * 4


class Principal:
    actor_id = "owner-1"

    class kind:
        value = "account"


async def trusted() -> tuple[Principal, None]:
    return Principal(), None


def build_client() -> TestClient:
    liveops = InMemoryLiveOpsService()
    assets = InMemoryAssetService(
        InMemoryArtifactStore(),
        InMemoryArtifactStore(),
        scanner=lambda payload, name: (True, "clean"),
    )
    localization = InMemoryLocalizationService(source_locale="en", supported_locales=["en", "de"])
    app = FastAPI()
    app.include_router(create_liveops_router(liveops, assets, localization, trusted))
    client = TestClient(app)
    client.state = {"liveops": liveops}  # type: ignore[assignment]
    return client


def test_liveops_create_overlap_and_kill_contract() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/liveops"
    created = client.post(
        base,
        json={
            "object_type": "live_event",
            "name": "harvest",
            "start_at": NOW.isoformat(),
            "end_at": (NOW + timedelta(days=3)).isoformat(),
            "end_behavior": "stop",
        },
    )
    assert created.status_code == 201
    overlapping = client.post(
        base,
        json={
            "object_type": "live_event",
            "name": "harvest",
            "start_at": (NOW + timedelta(days=1)).isoformat(),
            "end_at": (NOW + timedelta(days=4)).isoformat(),
            "end_behavior": "stop",
        },
    )
    assert overlapping.status_code == 422
    assert overlapping.json()["detail"]["code"] == "liveops_overlap_detected"
    killed = client.post(
        f"{base}/{created.json()['object_id']}/kill",
        json={"reason": "exploited reward loop"},
    )
    assert killed.status_code == 200
    assert killed.json()["killed"] is True


def test_liveops_calendar_contract() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/liveops"
    client.post(
        base,
        json={
            "object_type": "season",
            "name": "winter",
            "start_at": (NOW + timedelta(days=1)).isoformat(),
            "end_at": (NOW + timedelta(days=30)).isoformat(),
            "end_behavior": "archive",
        },
    )
    calendar = client.get(
        f"{base}/calendar?start_at={NOW.isoformat().replace('+00:00', 'Z')}"
        f"&end_at={(NOW + timedelta(days=40)).isoformat().replace('+00:00', 'Z')}"
    )
    assert calendar.status_code == 200
    entries = calendar.json()["entries"]
    assert [row["name"] for row in entries] == ["winter"]
    assert entries[0]["state"] == "scheduled"


def test_asset_upload_scan_publish_revoke_contract() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/assets"
    requested = client.post(
        base,
        json={
            "asset_type": "image/png",
            "filename": "hero.png",
            "sha256": hashlib.sha256(PNG_BYTES).hexdigest(),
            "size": len(PNG_BYTES),
            "license": {"owner": "art team", "rights_territory": "global"},
        },
    )
    assert requested.status_code == 201
    asset_id = requested.json()["asset_id"]
    assert requested.json()["upload_url"].startswith("r2://quarantine/")
    uploaded = client.post(
        f"{base}/{asset_id}/upload",
        json={"content_base64": base64.b64encode(PNG_BYTES).decode()},
    )
    assert uploaded.status_code == 200
    assert uploaded.json()["status"] == "quarantined"
    scanned = client.post(f"{base}/{asset_id}/scan")
    assert scanned.status_code == 200
    assert scanned.json()["status"] == "approved"
    published = client.post(f"{base}/{asset_id}/publish")
    assert published.status_code == 200
    assert published.json()["published_url"].startswith("assets.lengeas.com/")
    revoked = client.post(f"{base}/{asset_id}/revoke", json={"reason": "dmca takedown"})
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "archived"


def test_malicious_upload_is_rejected_at_upload_boundary() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/assets"
    payload = b"<svg onload='alert(1)'><rect/></svg>"
    requested = client.post(
        base,
        json={
            "asset_type": "image/svg",
            "filename": "icon.svg",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size": len(payload),
            "license": {"owner": "art team", "rights_territory": "global"},
        },
    )
    asset_id = requested.json()["asset_id"]
    uploaded = client.post(
        f"{base}/{asset_id}/upload",
        json={"content_base64": base64.b64encode(payload).decode()},
    )
    assert uploaded.status_code == 422
    assert uploaded.json()["detail"]["code"] == "asset_svg_active_content"


def test_localization_catalog_and_resolution_contract() -> None:
    client = build_client()
    base = "/api/v1/studios/studio-1/games/game_1/localization"
    added = client.post(
        f"{base}/catalogs",
        json={"locale": "en", "messages": {"ui.welcome": "Welcome, {name}!"}},
    )
    assert added.status_code == 201
    assert len(added.json()["digest"]) == 64
    resolved = client.get(f"{base}?locale=en&keys=ui.welcome")
    assert resolved.json()["messages"] == {"ui.welcome": "Welcome, {name}!"}


def test_unauthenticated_liveops_routes_fail_closed() -> None:
    async def unauthenticated() -> tuple[Any, Any]:
        raise RuntimeError("no identity")

    app = FastAPI()
    app.include_router(
        create_liveops_router(
            InMemoryLiveOpsService(),
            InMemoryAssetService(InMemoryArtifactStore(), InMemoryArtifactStore()),
            InMemoryLocalizationService(source_locale="en", supported_locales=["en"]),
            unauthenticated,
        )
    )
    response = TestClient(app).get("/api/v1/studios/studio-1/games/game_1/liveops/calendar")
    assert response.status_code == 401
