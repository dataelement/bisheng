"""Environment defaults do not require catalogs, registry access or image digests."""

from copy import deepcopy

import pytest

from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeProfile, RuntimeProfileDefault
from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
from bisheng.app_runtime.domain.schemas.runtime_images import default_profiles, image_references
from bisheng.app_runtime.domain.services.runtime_profile_service import RuntimeProfileService, validate_resolved_profile
from bisheng.app_runtime.domain.services.system_profile_service import official_catalog_ready, seed_official_catalog
from test.app_runtime.test_runtime_delivery_repository import runtime_repo as runtime_repo


async def test_env_defaults_initialize_and_change_only_future_system_defaults(runtime_repo, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BISHENG_APP_PYTHON_IMAGE", "private.example:5443/python:beta1")
    assert not await official_catalog_ready(repository=runtime_repo)
    assert await seed_official_catalog(repository=runtime_repo) == 3
    assert await official_catalog_ready(repository=runtime_repo)
    first = await RuntimeProfileService(runtime_repo).resolve("python3.11", None, "linux/arm64")
    assert first["runtime_image"] == "private.example:5443/python:beta1"
    assert first["runtime_image_id"] == ""
    await seed_official_catalog(repository=runtime_repo)
    assert len(await runtime_repo.find(RuntimeProfile)) == 3
    monkeypatch.setenv("BISHENG_APP_PYTHON_IMAGE", "private.example:5443/python:beta2")
    await seed_official_catalog(repository=runtime_repo)
    second = await RuntimeProfileService(runtime_repo).resolve("python3.11", None, "linux/arm64")
    assert second["runtime_image"].endswith(":beta2")
    assert second["profile_id"] != first["profile_id"]
    assert (
        (await runtime_repo.get(RuntimeProfile, first["profile_id"]))
        .definition["platforms"]["linux/arm64"]["runtime_image"]
        .endswith(":beta1")
    )
    assert not list(tmp_path.glob("*.json"))


async def test_custom_default_survives_environment_change(runtime_repo, monkeypatch):
    await seed_official_catalog(repository=runtime_repo)
    custom = RuntimeProfile(
        id="custom",
        code="custom",
        revision=1,
        language="python3.11",
        origin="user",
        definition={},
        content_digest="a" * 64,
    )
    await runtime_repo.insert(custom)
    default = (await runtime_repo.find(RuntimeProfileDefault, language="python3.11"))[0]
    default.profile_id = custom.id
    await runtime_repo.save(default)
    monkeypatch.setenv("BISHENG_APP_PYTHON_IMAGE", "private.example/python:next")
    await seed_official_catalog(repository=runtime_repo)
    assert (await runtime_repo.find(RuntimeProfileDefault, language="python3.11"))[0].profile_id == custom.id


@pytest.mark.parametrize(
    "reference",
    [
        "",
        "https://host/image:tag",
        "host/image",
        "host/image:",
        "../image:tag",
        "host/image:tag;cmd",
        "host/image@sha256:bad",
    ],
)
def test_invalid_configured_reference(reference, monkeypatch):
    monkeypatch.setenv("BISHENG_APP_PYTHON_IMAGE", reference)
    with pytest.raises(ValueError, match="BISHENG_APP_PYTHON_IMAGE"):
        image_references()


def test_freezing_cannot_change_environment_or_replace_an_existing_identity():
    original = default_profiles()[0]["platforms"]["linux/amd64"]
    resolved = deepcopy(original)
    for role in ("runtime", "preparer"):
        resolved[role + "_image"] = original[role + "_image"].rsplit(":", 1)[0] + "@sha256:" + "a" * 64
        resolved[role + "_image_id"] = "sha256:" + "b" * 64
    assert validate_resolved_profile(original, resolved) == resolved
    with pytest.raises(RuntimeConflict):
        validate_resolved_profile(original, {**resolved, "uid": 0})
    with pytest.raises(RuntimeConflict):
        validate_resolved_profile(original, {**resolved, "runtime_image": "other/image@sha256:" + "a" * 64})
    with pytest.raises(RuntimeConflict):
        validate_resolved_profile(resolved, {**resolved, "runtime_image_id": "sha256:" + "c" * 64})


async def test_resolved_images_are_persisted_and_cannot_be_replaced(runtime_repo, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeExecutionFact, RuntimeOperation
    from bisheng.app_runtime.domain.schemas.runtime_delivery import ExecutionFactInput
    from bisheng.app_runtime.domain.services.runtime_operation_service import RuntimeOperationService
    from test.app_runtime.test_runtime_delivery_repository import operation

    initial = default_profiles()[0]["platforms"]["linux/arm64"]
    request = operation("freeze-images")
    request.kind = "prepare"
    request.payload = {"profile": initial}
    op = await runtime_repo.create_operation(request)
    await runtime_repo.admit(op.id, memory_mb=128, cpu_millicores=100)
    service = RuntimeOperationService(runtime_repo)
    # Isolate the SQL freeze from user credential revalidation, covered by authorization tests.
    monkeypatch.setattr(service, "_authorize_effect", AsyncMock())
    resolved = deepcopy(initial)
    for role in ("runtime", "preparer"):
        resolved[role + "_image"] = "sha256:" + "a" * 64
        resolved[role + "_image_id"] = resolved[role + "_image"]
    identity = SimpleNamespace(node_id=op.node_id, roles=["manager"])
    fact = ExecutionFactInput(
        sequence=1,
        node_id=op.node_id,
        generation=1,
        owner_epoch=1,
        phase="preparing",
        detail={"resolved_profile": resolved},
    )
    await service.fact(op, identity, fact)
    saved = await runtime_repo.get(RuntimeOperation, op.id)
    assert saved.payload["profile"] == resolved and saved.payload["profile_images_resolved"]
    # A later manager retry cannot switch the images already committed for this operation.
    changed = {**resolved, "runtime_image_id": "sha256:" + "b" * 64}
    with pytest.raises(RuntimeConflict, match="resolved_profile_conflict"):
        await service.fact(
            saved, identity, fact.model_copy(update={"sequence": 2, "detail": {"resolved_profile": changed}})
        )
    assert len(await runtime_repo.find(RuntimeExecutionFact, operation_id=op.id)) == 1
