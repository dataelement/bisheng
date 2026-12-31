"""Byte limits include Work reservations, unreclaimed versions and independent space copies."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from bisheng.dsh.domain.services.profile import profile_scope
from bisheng.dsh.domain.services.work_files import WorkFileService, clean_tenant
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.role.domain.repositories.storage import GB, check_storage, lock_storage, storage_bytes
from bisheng.role.domain.services.quota_service import QuotaService
from test.dsh import test_work_files as work

env = work.env


async def add_file(ctx, size, *, user=1, tenant=1, source="space_upload"):
    with profile_scope(tenant):
        async with ctx.service(tenant, user).repo.transaction() as rows:
            rows.db.add(
                KnowledgeFile(
                    tenant_id=tenant,
                    user_id=user,
                    knowledge_id=42,
                    file_name="copy.docx",
                    file_size=size,
                    file_source=source,
                )
            )


async def test_shared_personal_quota_and_deletion_receipt(env):
    await add_file(env, 3, source="channel")
    await add_file(env, 5)
    await add_file(env, 33, user=2)
    await add_file(env, 22, tenant=2)
    env.files.personal_limit.return_value = 11
    with pytest.raises(HTTPException) as blocked:
        await env.files.reserve(work.upload())
    assert blocked.value.detail["code"] == "personal_quota"
    env.files.personal_limit.return_value = 12
    uploaded = await work.create(env.files)
    await env.files.remove(uploaded["file_id"], uploaded["version_id"], "remove")
    async with env.files.repo.transaction() as rows:
        assert await rows.db.scalar(storage_bytes(1, 1, now=env.now)) == 12
        assert await rows.db.scalar(storage_bytes(1, now=env.now)) == 45
        assert await rows.db.scalar(storage_bytes(1, 1, library_only=True, now=env.now)) == 4
        assert await check_storage(rows.db, await lock_storage(rows.db, 1), 1, 12, 1, env.now) == "personal_quota"
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    async with env.files.repo.transaction() as rows:
        assert await rows.db.scalar(storage_bytes(1, 1, now=env.now)) == 8


async def test_role_limit_is_independent_of_remaining_enterprise_bytes(env, monkeypatch):
    actor = SimpleNamespace(user_id=1, tenant_id=1, is_admin=lambda: False)
    files = WorkFileService(env.files.repo, env.objects, tenant_limit=4 * GB, account=actor, clock=lambda: env.now)
    policy = SimpleNamespace(roles=[SimpleNamespace(quota_config={"knowledge_space_file": 2})])
    monkeypatch.setattr(QuotaService, "_budget_policy", AsyncMock(return_value=policy))
    await add_file(env, GB)
    assert (await files.reserve(work.upload()))["status"] == "reserved"
    actor.user_id = 2
    with pytest.raises(HTTPException) as mismatched:
        await files.reserve(work.upload(req="other"))
    assert mismatched.value.status_code == 403


async def test_parent_covers_sibling_reservations_and_distinct_enterprises(env):
    async with env.files.repo.transaction() as rows:
        await rows.db.execute(text("UPDATE tenant SET parent_tenant_id=1 WHERE id=2"))
        await rows.db.execute(text("UPDATE tenant SET quota_config=:q WHERE id=1"), {"q": '{"storage_gb":1}'})
    await add_file(env, GB - 7)
    await env.files.reserve(work.upload())
    with profile_scope(2):
        with pytest.raises(HTTPException) as blocked:
            await env.service(2).reserve(work.upload(req="child"))
        assert blocked.value.detail["code"] == "tenant_quota"
        env.now += 300
        assert (await env.service(2).reserve(work.upload(req="child")))["status"] == "reserved"


async def test_simultaneous_reservations_share_one_remaining_slot(env):
    import asyncio

    if env.engine.dialect.name == "sqlite":
        pytest.skip("Requires row-level locks")
    async with env.files.repo.transaction() as rows:
        await rows.db.execute(text("UPDATE tenant SET quota_config=:q WHERE id=1"), {"q": '{"storage_gb":1}'})
    await add_file(env, GB - 4)

    async def reserve(user):
        try:
            await env.service(1, user).reserve(work.upload(req=f"r{user}"))
            return "admitted"
        except HTTPException as exc:
            return exc.detail["code"]

    assert sorted(await asyncio.gather(reserve(1), reserve(2))) == ["admitted", "tenant_quota"]


async def test_chat_original_shared_across_delivery_refs_and_hidden_entries(env):
    from bisheng.workstation.domain.models.library import LibraryHidden
    from test.workstation.test_library import item

    await add_file(env, 3)
    async with env.files.repo.transaction() as rows:
        for key, owner in [("a", 1), ("b", 1), ("c", 2), ("d", 1)]:
            entry = item(key, user=owner)
            entry.storage_key = "f" * 64
            if key == "d":
                entry.availability = "missing"
                entry.size = 32
            rows.db.add(entry)
        rows.db.add(LibraryHidden(tenant_id=1, user_id=1, identity_key="a" * 64, hidden_at=1))
    env.files.personal_limit.return_value = 14
    with pytest.raises(HTTPException) as blocked:
        await env.files.reserve(work.upload())
    assert blocked.value.detail["code"] == "personal_quota"
    env.files.personal_limit.return_value = 15
    await work.create(env.files)
    async with env.files.repo.transaction() as rows:
        assert await rows.db.scalar(storage_bytes(1, 1, now=env.now)) == 15
        assert await rows.db.scalar(storage_bytes(1, 1, library_only=True, now=env.now)) == 12
        assert await rows.db.scalar(storage_bytes(1, now=env.now)) == 23
