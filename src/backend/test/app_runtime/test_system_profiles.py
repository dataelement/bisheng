"""F009 AC-13/14/15: official seeds never invent an administrator."""

import hashlib
import json

import pytest

from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
from bisheng.app_runtime.domain.services.system_profile_service import seed_official_catalog
from test.app_runtime.test_runtime_delivery_repository import runtime_repo as runtime_repo
from test.app_runtime.test_runtime_profiles import definition


def catalog(tmp_path, documents):
    raw = json.dumps(
        {"profiles": documents, "defaults": {doc["language"]: f"{doc['code']}@{doc['revision']}" for doc in documents}}
    ).encode()
    (tmp_path / "catalog.json").write_bytes(raw)
    (tmp_path / "catalog.lock.json").write_text(
        json.dumps({"schema_version": 1, "release": "3.1.0-beta1", "catalog_sha256": hashlib.sha256(raw).hexdigest()})
    )
    return tmp_path


async def test_system_seed_has_no_fake_user_and_is_idempotent(runtime_repo, tmp_path):
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeProfile, RuntimeProfileDefault

    root = catalog(tmp_path, [definition()])
    await seed_official_catalog(root, repository=runtime_repo)
    rows = await runtime_repo.find(RuntimeProfile)
    assert len(rows) == 1 and rows[0].created_by is None and rows[0].origin == "system"
    defaults = await runtime_repo.find(RuntimeProfileDefault)
    defaults[0].generation = 7
    await runtime_repo.save(defaults[0])
    await seed_official_catalog(root, repository=runtime_repo)
    assert len(await runtime_repo.find(RuntimeProfile)) == 1
    assert (await runtime_repo.find(RuntimeProfileDefault))[0].generation == 7


async def test_catalog_conflict_and_tampering_fail(runtime_repo, tmp_path):
    root = catalog(tmp_path, [definition()])
    await seed_official_catalog(root, repository=runtime_repo)
    changed = definition()
    changed["platforms"]["linux/amd64"]["abi"] = "changed"
    catalog(tmp_path, [changed])
    with pytest.raises(RuntimeConflict, match="immutable"):
        await seed_official_catalog(root, repository=runtime_repo)
    (root / "catalog.json").write_text("{}")
    with pytest.raises(RuntimeConflict, match="catalog"):
        await seed_official_catalog(root, repository=runtime_repo)


async def test_bundled_catalog_initializes_without_external_mount(runtime_repo, tmp_path, monkeypatch):
    from bisheng.app_runtime.domain.services import system_profile_service as service

    root = catalog(tmp_path, [definition()])
    monkeypatch.setattr(service, "bundled_catalog_root", lambda: root)
    assert await service.official_catalog_ready(repository=runtime_repo) is False
    await service.seed_official_catalog(repository=runtime_repo)
    assert await service.official_catalog_ready(repository=runtime_repo) is True


@pytest.mark.parametrize("mode", ["source-image", "bundle"])
async def test_existing_frozen_delivery_does_not_resolve_new_environment(runtime_repo, monkeypatch, mode):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeDelivery
    from bisheng.app_runtime.domain.services.runtime_delivery_coordinator import RuntimeDeliveryCoordinator
    from bisheng.app_runtime.domain.services.runtime_profile_service import RuntimeProfileService
    from bisheng.app_runtime.domain.services.runtime_protocol import content_digest

    frozen = {"mode": mode, "image_id": "sha256:" + "d" * 64, "platform": "linux/arm64"}
    if mode == "bundle":
        frozen["profile"] = {"profile_id": "old-profile", "uid": 12001, "gid": 12001}
        frozen["compiled_artifact_id"] = "old-compiled-artifact"
    original = await runtime_repo.save(
        RuntimeDelivery(
            tenant_id=1,
            app_id="old-app",
            version_id="old-version",
            execution_mode=mode,
            profile_id="old-profile" if mode == "bundle" else "",
            resolved_platform="linux/arm64",
            delivery_digest=content_digest(frozen),
            content=frozen,
        )
    )
    resolve = AsyncMock(side_effect=AssertionError("existing delivery must not use a new environment"))
    monkeypatch.setattr(RuntimeProfileService, "resolve", resolve)
    result = await RuntimeDeliveryCoordinator(runtime_repo).prepare(
        SimpleNamespace(app_id="old-app", version_id="old-version"),
        None,
        None,
    )
    assert result.id == original.id and result.content == frozen
    assert result.delivery_digest == original.delivery_digest and result.profile_id == original.profile_id
    assert result.update_time == original.update_time
    assert len(await runtime_repo.find(RuntimeDelivery)) == 1
    resolve.assert_not_awaited()


async def test_concurrent_insert_retry_revalidates_and_preserves_defaults(runtime_repo, tmp_path, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeProfileDefault
    from bisheng.app_runtime.domain.services import system_profile_service as service

    root = catalog(tmp_path, [definition()])
    original = service._seed_official_catalog
    calls = 0

    async def race(root, repo):
        nonlocal calls
        calls += 1
        if calls == 1:
            await original(root, repo)
            raise IntegrityError("fixture unique race", {}, Exception())
        return await original(root, repo)

    monkeypatch.setattr(service, "_seed_official_catalog", race)
    assert await service.seed_official_catalog(root, repository=runtime_repo) == 1
    assert calls == 2
    assert len(await runtime_repo.find(RuntimeProfileDefault)) == 1


def test_public_release_profile_schema_matches_actual_product_model():
    from pathlib import Path

    from pydantic import ValidationError

    from bisheng.app_runtime.domain.schemas.runtime_delivery import RuntimeProfileDefinition

    root = Path(__file__).parents[4]
    schema = json.loads((root / "docker/helm/bisheng/files/runtime-profile.schema.json").read_text())
    assert schema == RuntimeProfileDefinition.model_json_schema()
    with pytest.raises(ValidationError):
        RuntimeProfileDefinition.model_validate({**definition(), "origin": "system"})
