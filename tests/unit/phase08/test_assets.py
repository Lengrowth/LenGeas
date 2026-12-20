from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.assets import AssetError, InMemoryAssetService
from packages.persistence.r2.artifacts import (
    ArtifactStoreError,
    FilesystemArtifactStore,
    InMemoryArtifactStore,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"image-bytes" * 4


def service(scanner=None, license_expires: datetime | None = None) -> InMemoryAssetService:
    license = {
        "owner": "studio art team",
        "rights_territory": "global",
        "expires_at": license_expires,
    }
    del license
    quarantine = InMemoryArtifactStore()
    approved = InMemoryArtifactStore()
    return InMemoryAssetService(
        quarantine,
        approved,
        scanner=scanner or (lambda payload, name: (True, "clean")),
    )


def request(
    service_: InMemoryAssetService, *, filename: str = "hero.png", payload: bytes = PNG_BYTES
) -> str:
    license = {"owner": "studio art team", "rights_territory": "global"}
    asset = service_.request_upload(
        studio_id="studio-1",
        game_id="game_1",
        asset_type="image/png",
        filename=filename,
        sha256=hashlib.sha256(payload).hexdigest(),
        size=len(payload),
        license=license,
        requested_by="owner-1",
    )
    return asset.asset_id


def test_asset_walks_the_full_lifecycle() -> None:
    service_ = service()
    asset_id = request(service_)
    uploaded = service_.upload(asset_id, PNG_BYTES)
    assert uploaded.status == "quarantined"
    scanned = service_.scan(asset_id)
    assert scanned.status == "approved"
    published = service_.publish(asset_id)
    assert published.status == "published"
    assert published.published_url.startswith("assets.lengeas.com/")
    assert published.published_url.endswith(f"/{published.sha256}/{published.revision}")


def test_executables_and_scripts_are_rejected() -> None:
    service_ = service()
    for filename, payload in (
        ("trojan.exe", PNG_BYTES),
        ("macro.js", PNG_BYTES),
        ("bundle.zip", PNG_BYTES),
        ("payload.sh", PNG_BYTES),
    ):
        asset_id = request(service_, filename=filename, payload=payload)
        with pytest.raises(AssetError):
            service_.upload(asset_id, payload)
        assert service_.asset(asset_id).status == "rejected"


def test_svg_with_active_content_is_rejected() -> None:
    service_ = service()
    payload = b'<svg onload="alert(1)"><circle/></svg>'
    asset_id = request(service_, filename="icon.svg", payload=payload)
    with pytest.raises(AssetError, match="asset_svg_active_content"):
        service_.upload(asset_id, payload)


def test_digest_and_size_spoofing_is_rejected() -> None:
    service_ = service()
    spoofed = request(service_)
    with pytest.raises(AssetError, match="asset_digest_mismatch"):
        service_.upload(spoofed, b"x" * len(PNG_BYTES))
    short = request(service_)
    with pytest.raises(AssetError, match="asset_size_mismatch"):
        service_.upload(short, b"short")


def test_scan_findings_reject_and_record_reason() -> None:
    infected = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"
    service_ = service(scanner=lambda payload, name: (False, "Win.Test.EICAR"))
    asset_id = request(service_, payload=infected)
    service_.upload(asset_id, infected)
    with pytest.raises(AssetError, match="asset_scan_rejected"):
        service_.scan(asset_id)
    assert service_.asset(asset_id).status == "rejected"


def test_license_expiry_blocks_publish_and_references() -> None:
    service_ = service()
    asset_id = request(service_)
    service_.upload(asset_id, PNG_BYTES)
    service_.scan(asset_id)
    expired_license = {
        "owner": "studio art team",
        "rights_territory": "global",
        "expires_at": NOW - timedelta(days=1),
    }
    asset = service_.asset(asset_id)
    import dataclasses

    stale = dataclasses.replace(asset, license=expired_license)
    service_._assets[asset_id] = stale  # noqa: SLF001 - simulate expired license metadata
    with pytest.raises(AssetError, match="asset_license_expired"):
        service_.publish(asset_id)


def test_reference_validation_rejects_bad_states() -> None:
    service_ = service()
    asset_id = request(service_)
    service_.upload(asset_id, PNG_BYTES)
    with pytest.raises(AssetError, match="asset_reference_not_approved"):
        service_.validate_references(
            "game_1",
            [{"asset_id": asset_id, "revision_digest": service_.asset(asset_id).sha256}],
        )
    service_.scan(asset_id)
    service_.publish(asset_id)
    service_.validate_references(
        "game_1",
        [{"asset_id": asset_id, "revision_digest": service_.asset(asset_id).sha256}],
    )
    with pytest.raises(AssetError, match="asset_reference_digest_mismatch"):
        service_.validate_references(
            "game_1", [{"asset_id": asset_id, "revision_digest": "x" * 64}]
        )
    with pytest.raises(AssetError, match="asset_reference_wrong_game"):
        service_.validate_references(
            "game_2",
            [{"asset_id": asset_id, "revision_digest": service_.asset(asset_id).sha256}],
        )
    with pytest.raises(AssetError, match="asset_reference_missing"):
        service_.validate_references("game_1", [{"asset_id": "ghost", "revision_digest": "y" * 64}])


def test_revocation_removes_delivery_mapping() -> None:
    service_ = service()
    asset_id = request(service_)
    service_.upload(asset_id, PNG_BYTES)
    service_.scan(asset_id)
    published = service_.publish(asset_id)
    revoked = service_.revoke(asset_id, reason="dmca takedown")
    assert revoked.status == "archived"
    assert revoked.published_url == ""
    del published
    with pytest.raises(AssetError, match="asset_reference_not_approved"):
        service_.validate_references(
            "game_1",
            [{"asset_id": asset_id, "revision_digest": revoked.sha256}],
        )


def test_quarantine_and_reference_requires_license_metadata() -> None:
    service_ = service()
    with pytest.raises(AssetError, match="asset_license_incomplete"):
        service_.request_upload(
            studio_id="studio-1",
            game_id="game_1",
            asset_type="image/png",
            filename="hero.png",
            sha256=hashlib.sha256(PNG_BYTES).hexdigest(),
            size=len(PNG_BYTES),
            license={"owner": "", "rights_territory": ""},
            requested_by="owner-1",
        )


def test_filename_traversal_is_rejected() -> None:
    service_ = service()
    with pytest.raises(AssetError, match="asset_filename_invalid"):
        service_.request_upload(
            studio_id="studio-1",
            game_id="game_1",
            asset_type="image/png",
            filename="../escape.png",
            sha256=hashlib.sha256(PNG_BYTES).hexdigest(),
            size=len(PNG_BYTES),
            license={"owner": "art", "rights_territory": "global"},
            requested_by="owner-1",
        )


def test_artifact_stores_are_content_addressed(tmp_path) -> None:
    digest = hashlib.sha256(PNG_BYTES).hexdigest()
    memory = InMemoryArtifactStore()
    filesystem = FilesystemArtifactStore(tmp_path / "artifacts")
    for store in (memory, filesystem):
        key = store.put(
            studio_id="studio-1",
            game_id="game_1",
            artifact_type="definition-bundle",
            digest=digest,
            payload=PNG_BYTES,
        )
        assert key.endswith(digest)
        assert (
            store.get(
                studio_id="studio-1",
                game_id="game_1",
                artifact_type="definition-bundle",
                digest=digest,
            )
            == PNG_BYTES
        )
        assert store.exists(
            studio_id="studio-1",
            game_id="game_1",
            artifact_type="definition-bundle",
            digest=digest,
        )
        with pytest.raises(ArtifactStoreError, match="artifact_not_found"):
            store.get(
                studio_id="studio-1",
                game_id="game_1",
                artifact_type="definition-bundle",
                digest="0" * 64,
            )


def test_artifact_key_rejects_traversal() -> None:
    from packages.persistence.r2.artifacts import object_key

    with pytest.raises(ArtifactStoreError):
        object_key("studio-1", "game_1", "bundle", "..")
    with pytest.raises(ArtifactStoreError):
        object_key("studio-1", "game/1", "bundle", "x" * 64)
