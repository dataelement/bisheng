"""F005 T012: a child's settings are its own copy; unsharing only removes.

覆盖 AC: AC-11, AC-13, AC-14, AC-17, AC-18, AC-19, AC-23
"""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

import bisheng.llm.domain.services.llm as llm_module  # noqa: F401  (import order: breaks a known cycle)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import tenant_filter
from bisheng.database.models.tenant import Tenant
from bisheng.llm.application import child_model_snapshot as subject
from bisheng.llm.application.model_default import ModelDefaultApplication
from bisheng.llm.domain.models import llm_server as dao_module
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer
from bisheng.llm.domain.models.tenant_system_model_config import TenantSystemModelConfig
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.llm.domain.services.llm import LLMService
from bisheng.resource_reference.application.source_contracts import canonical_payload_json

ROOT, CHILD = 1, 69
SHARED, UNSHARED, OWN = 10, 20, 30


@pytest.fixture
async def world(monkeypatch):
    names = {"tenant_system_model_config", "llm_server", "llm_model"}
    monkeypatch.setattr(tenant_filter, "_force_import_all_models", lambda: None)
    monkeypatch.setattr(tenant_filter, "_discover_tenant_aware_tables", lambda: names)
    monkeypatch.setattr(tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | names)
    tenant_filter.register_tenant_filter_events()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        for table in (Tenant.__table__, LLMServer.__table__, LLMModel.__table__, TenantSystemModelConfig.__table__):
            await connection.run_sync(table.create)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    async with sessions() as session, session.begin():
        with bypass_tenant_filter():
            session.add_all(
                [
                    Tenant(id=ROOT, tenant_code="root", tenant_name="Root", status="active"),
                    Tenant(id=CHILD, tenant_code="c", tenant_name="Child", parent_tenant_id=ROOT, status="active"),
                    LLMServer(id=SHARED, tenant_id=ROOT, name="shared", type="openai"),
                    LLMServer(id=UNSHARED, tenant_id=ROOT, name="unshared", type="openai"),
                    LLMServer(id=OWN, tenant_id=CHILD, name="own", type="openai"),
                    LLMModel(
                        id=101, server_id=SHARED, tenant_id=ROOT, model_name="s-llm", model_type="llm", online=True
                    ),
                    LLMModel(
                        id=102,
                        server_id=SHARED,
                        tenant_id=ROOT,
                        model_name="s-emb",
                        model_type="embedding",
                        online=True,
                    ),
                    LLMModel(
                        id=201, server_id=UNSHARED, tenant_id=ROOT, model_name="u-llm", model_type="llm", online=True
                    ),
                    LLMModel(id=301, server_id=OWN, tenant_id=CHILD, model_name="o-llm", model_type="llm", online=True),
                    LLMModel(
                        id=302, server_id=OWN, tenant_id=CHILD, model_name="o-off", model_type="llm", online=False
                    ),
                ]
            )

    saved, synced = [], []

    async def save(key, data, *, tenant_id=None, login_user=None, session=None):
        payload = data.model_dump(mode="json") if hasattr(data, "model_dump") else data
        async with sessions() as active:
            await ModelDefaultRepository().aput(active, key, canonical_payload_json(payload))
            await active.commit()
        saved.append((tenant_id, key))
        synced.append((tenant_id, "model_default", key))

    async def notify(tenant_id, source_type, source_id):
        synced.append((tenant_id, source_type, source_id))

    monkeypatch.setattr(subject, "get_async_db_session", sessions)
    monkeypatch.setattr(dao_module, "get_async_db_session", sessions)
    monkeypatch.setattr(subject, "notify_reference_sync", notify)
    monkeypatch.setattr(LLMService, "_save_model_default", save)
    monkeypatch.setattr(ModelDefaultApplication, "_authorize", AsyncMock())
    shared = {"ids": [SHARED]}
    monkeypatch.setattr(
        subject.LLMDao, "aget_shared_server_ids_for_leaf", AsyncMock(side_effect=lambda *_a, **_k: list(shared["ids"]))
    )
    yield {"sessions": sessions, "saved": saved, "synced": synced, "shared": shared}
    await engine.dispose()


async def put(world, tenant_id, key, payload):
    async with world["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            session.add(TenantSystemModelConfig(tenant_id=tenant_id, key=key, value=json.dumps(payload)))


async def own(world, tenant_id, key):
    async with world["sessions"]() as session:
        with bypass_tenant_filter():
            row = (
                await session.execute(
                    select(TenantSystemModelConfig).where(
                        TenantSystemModelConfig.tenant_id == tenant_id, TenantSystemModelConfig.key == key
                    )
                )
            ).scalar_one_or_none()
    return json.loads(row.value) if row is not None and row.value else None


WORKBENCH = {
    "models": [{"id": "201", "name": "u-llm"}, {"id": "101", "name": "s-llm"}],
    "chat_default_model_id": "201",
    "linsight_default_model_id": "101",
    "chat_title_llm": {"id": "201", "name": "u-llm"},
}


# --- prune ------------------------------------------------------------------


async def test_prune_removes_only_the_unshared_provider_and_never_fills(world):
    await put(world, CHILD, "linsight_llm", WORKBENCH)
    await put(world, CHILD, "evaluation_llm", {"model_id": 201})
    await put(world, CHILD, "workflow_llm", {"model_id": 101})
    await put(
        world,
        CHILD,
        "assistant_llm",
        {"llm_list": [{"model_id": 201, "default": True}, {"model_id": 101}], "auto_llm": {"model_id": 201}},
    )

    cleared = await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object())

    assert {(item.key, item.slot_key) for item in cleared} == {
        ("linsight_llm", "models.201.id"),
        ("linsight_llm", "chat_default_model_id"),
        ("linsight_llm", "chat_title_llm.id"),
        ("evaluation_llm", "model_id"),
        ("assistant_llm", "llm_list.201.model_id"),
        ("assistant_llm", "auto_llm.model_id"),
    }
    workbench = await own(world, CHILD, "linsight_llm")
    assert [item["id"] for item in workbench["models"]] == ["101"]
    assert workbench["chat_default_model_id"] is None and workbench["linsight_default_model_id"] == "101"
    assert workbench["chat_title_llm"] is None
    assert (await own(world, CHILD, "evaluation_llm"))["model_id"] is None
    assert (await own(world, CHILD, "workflow_llm"))["model_id"] == 101
    assistant = await own(world, CHILD, "assistant_llm")
    # The remaining item keeps its flags; nothing is promoted to default.
    assert assistant["llm_list"] == [{**assistant["llm_list"][0], "model_id": 101}]
    assert not assistant["llm_list"][0].get("default") and assistant["auto_llm"] is None
    assert ("knowledge_llm",) not in {(key,) for _, _, key in world["synced"]}


async def test_prune_dry_run_reports_the_same_slots_without_writing(world):
    await put(world, CHILD, "evaluation_llm", {"model_id": 201})
    preview = await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object(), dry_run=True)
    assert (await own(world, CHILD, "evaluation_llm"))["model_id"] == 201 and not world["synced"]
    applied = await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object())
    assert preview == applied


async def test_prune_dry_run_previews_a_provider_that_is_still_shared(world):
    await put(world, CHILD, "workflow_llm", {"model_id": 101})
    preview = await subject.aprune_unshared_model_defaults(CHILD, SHARED, login_user=object(), dry_run=True)
    assert [(item.key, item.model_id) for item in preview] == [("workflow_llm", 101)]
    # A real prune leaves a provider that is still shared untouched.
    assert await subject.aprune_unshared_model_defaults(CHILD, SHARED, login_user=object()) == []
    assert (await own(world, CHILD, "workflow_llm"))["model_id"] == 101


async def test_prune_is_idempotent(world):
    await put(world, CHILD, "evaluation_llm", {"model_id": 201})
    await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object())
    world["synced"].clear()
    assert await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object()) == []
    assert not world["synced"]


async def test_prune_keeps_an_offline_own_model_and_touches_only_model_defaults(world):
    await put(world, CHILD, "linsight_llm", {"models": [{"id": "302"}, {"id": "201"}], "chat_default_model_id": "302"})
    await subject.aprune_unshared_model_defaults(CHILD, UNSHARED, login_user=object())
    workbench = await own(world, CHILD, "linsight_llm")
    assert [item["id"] for item in workbench["models"]] == ["302"] and workbench["chat_default_model_id"] == "302"
    assert {source_type for _, source_type, _ in world["synced"]} == {"model_default"}


# --- snapshot ---------------------------------------------------------------


async def test_snapshot_keeps_usable_root_models_fills_the_rest_and_reports_empty_slots(world):
    await put(world, ROOT, "linsight_llm", WORKBENCH)
    await put(world, ROOT, "evaluation_llm", {"model_id": 201})
    await put(world, ROOT, "knowledge_llm", {"embedding_model_id": 102, "qa_similar_model_id": 201})

    pending = await subject.asnapshot_child_model_defaults(CHILD, login_user=object())

    workbench = await own(world, CHILD, "linsight_llm")
    assert [item["id"] for item in workbench["models"]] == ["101"]
    assert workbench["linsight_default_model_id"] == "101"
    # Emptied by filtering, then filled from the lowest usable model id (101).
    assert workbench["chat_default_model_id"] == "101" and workbench["chat_title_llm"]["id"] == "101"
    assert (await own(world, CHILD, "evaluation_llm"))["model_id"] == 101
    knowledge = await own(world, CHILD, "knowledge_llm")
    assert knowledge["embedding_model_id"] == 102 and knowledge["qa_similar_model_id"] == 101
    by_key = {item.key: item.slot_ids for item in pending}
    assert "knowledge_llm.asr_model_id" in by_key["knowledge_llm"]
    assert "linsight_llm.asr_model" in by_key["linsight_llm"] and "linsight_llm.tts_model" in by_key["linsight_llm"]
    assert "evaluation_llm" not in by_key
    assert {key for tenant, _, key in world["synced"] if tenant == CHILD} == {
        "knowledge_llm",
        "assistant_llm",
        "evaluation_llm",
        "workflow_llm",
        "linsight_llm",
    }


async def test_snapshot_with_no_usable_model_leaves_everything_empty_and_reports_it(world):
    world["shared"]["ids"] = []
    async with world["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            for model in (await session.execute(select(LLMModel).where(LLMModel.server_id == OWN))).scalars():
                model.online = False
    await put(world, ROOT, "evaluation_llm", {"model_id": 101})

    pending = await subject.asnapshot_child_model_defaults(CHILD, login_user=object())

    assert (await own(world, CHILD, "evaluation_llm"))["model_id"] is None
    assert (await own(world, CHILD, "linsight_llm"))["models"] == []
    assert {item.key for item in pending} == {
        "knowledge_llm",
        "assistant_llm",
        "evaluation_llm",
        "workflow_llm",
        "linsight_llm",
    }


async def test_snapshot_does_not_overwrite_a_key_the_child_already_has(world):
    await put(world, ROOT, "evaluation_llm", {"model_id": 101})
    await put(world, CHILD, "evaluation_llm", {"model_id": 301})
    await subject.asnapshot_child_model_defaults(CHILD, login_user=object())
    assert (await own(world, CHILD, "evaluation_llm"))["model_id"] == 301
    assert (CHILD, "evaluation_llm") not in world["saved"]


async def test_snapshot_treats_a_null_own_value_as_missing(world):
    await put(world, ROOT, "workflow_llm", {"model_id": 101})
    async with world["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            session.add(TenantSystemModelConfig(tenant_id=CHILD, key="workflow_llm", value=None))
    await subject.asnapshot_child_model_defaults(CHILD, login_user=object())
    assert (await own(world, CHILD, "workflow_llm"))["model_id"] == 101


async def test_snapshot_never_writes_root(world):
    with pytest.raises(ValueError):
        await subject.asnapshot_child_model_defaults(ROOT, login_user=object())


async def test_pending_slots_and_missing_keys_are_read_from_the_child_rows(world):
    assert await subject.amissing_model_keys(CHILD) == list(subject.MODEL_DEFAULT_SCHEMAS)
    pending = await subject.asnapshot_child_model_defaults(CHILD, login_user=object())
    assert await subject.amissing_model_keys(CHILD) == []
    # Reading the stored rows gives the same answer the snapshot returned.
    assert await subject.apending_model_slots(CHILD) == pending
