"""Assistant business writes commit independently of auxiliary reference hints."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.api.services import assistant as assistant_module
from bisheng.api.services.assistant import AssistantService
from bisheng.api.v1.schemas import AssistantUpdateReq
from bisheng.assistant.domain.models.runtime import AssistantSkillBinding
from bisheng.assistant.domain.repositories.assistant_repository import AssistantRepository
from bisheng.assistant.domain.services.reference_extractor import (
    ASSISTANT_REFERENCE_EXTRACTOR_VERSION,
    extract_assistant_references,
)
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.knowledge import (
    ResourceReferenceInvalidError,
)
from bisheng.database.models.assistant import Assistant, AssistantLink, AssistantLinkDao, AssistantStatus
from bisheng.database.models.tenant import Tenant
from bisheng.knowledge.domain.models.knowledge import Knowledge
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer
from bisheng.resource_reference.application.contracts import (
    DeletionEvidence,
    SourceKey,
    TargetLockReceipt,
    TransactionIdentity,
)
from bisheng.resource_reference.application.source_sync import refresh_root
from bisheng.resource_reference.application.target_state import resolve_target_state
from bisheng.resource_reference.application.target_verification import ReferenceTargetVerifier
from bisheng.resource_reference.application.write_runtime import ReferenceBindingRuntime
from bisheng.resource_reference.domain.models.business_reference_set import BusinessReferenceSet
from bisheng.resource_reference.domain.models.business_resource_reference import BusinessResourceReference
from bisheng.resource_reference.domain.models.resource_reference_tombstone import ResourceReferenceTombstone
from bisheng.resource_reference.domain.repositories.reference_repository import ReferenceRepository

metadata = MetaData()
targets = Table(
    "test_assistant_targets",
    metadata,
    Column("kind", String, primary_key=True),
    Column("id", Integer, primary_key=True),
    Column("tenant_id", Integer, nullable=False),
    Column("stage", String, nullable=False),
)


class SqlTargetOwner:
    """The verifier calls this Owner; test callers never mint capabilities."""

    def lock_and_verify(self, session, target_keys, source_key, operation):
        raise AssertionError("assistant async writes must not fall back to synchronous verification")

    async def alock_and_verify(self, session, target_keys, source_key, operation):
        receipts = []
        for key in target_keys:
            row = (
                await session.execute(
                    select(targets)
                    .where(targets.c.kind == key.target_type.value, targets.c.id == int(key.target_id))
                    .with_for_update()
                )
            ).one_or_none()
            if row is None or row.tenant_id != source_key.tenant_id:
                raise ResourceReferenceInvalidError(reason="test_target_not_found")
            deletion = (
                DeletionEvidence(f"target-{key.target_id}", key, row.tenant_id, row.stage)
                if row.stage != "valid"
                else None
            )
            observed = resolve_target_state(
                key,
                exists=row.stage != "deleted",
                target_tenant_id=row.tenant_id,
                target_space_id=key.target_id if key.target_type == "knowledge_space" else None,
                model_server_id="7" if key.target_type == "model" else None,
                target_revision="r1",
                deletion_evidence=deletion,
            )
            receipts.append(TargetLockReceipt(source_key, observed, TransactionIdentity.capture(session), self))
        return tuple(receipts)


def source_key(assistant_id="assistant-a"):
    return SourceKey(101, "assistant", assistant_id, "current")


@pytest.fixture
def assistant_tenant(tenant_context):
    tenant_context(101)


@pytest.fixture
async def assistant_business(tmp_path, assistant_tenant, monkeypatch):
    from bisheng.data_source.domain.models.data_source import DataSourceUsage

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'assistant.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda conn: SQLModel.metadata.create_all(
                conn,
                tables=[
                    Tenant.__table__,
                    LLMServer.__table__,
                    LLMModel.__table__,
                    Assistant.__table__,
                    AssistantLink.__table__,
                    AssistantSkillBinding.__table__,
                    DataSourceUsage.__table__,
                    Knowledge.__table__,
                    BusinessReferenceSet.__table__,
                    BusinessResourceReference.__table__,
                    ResourceReferenceTombstone.__table__,
                ],
            )
        )
        await connection.run_sync(metadata.create_all)
        await connection.execute(
            insert(targets),
            [
                {"kind": kind, "id": target_id, "tenant_id": 101, "stage": "valid"}
                for kind, ids in (("model", [1, 2]), ("knowledge_space", [10, 20]))
                for target_id in ids
            ],
        )
    async with AsyncSession(engine) as session, session.begin():
        session.add(Tenant(id=101, tenant_code="leaf", tenant_name="Leaf"))
        session.add(LLMServer(id=7, tenant_id=101, name="test", type="openai"))
        session.add_all(
            [LLMModel(id=i, tenant_id=101, server_id=7, model_name=f"m-{i}", model_type="llm") for i in (1, 2)]
        )
        session.add_all(
            [
                Knowledge(id=target_id, tenant_id=101, user_id=9, name=f"space-{target_id}", type=3)
                for target_id in (10, 20)
            ]
        )

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    owner = SqlTargetOwner()
    verifier = ReferenceTargetVerifier({"model": owner, "knowledge_space": owner})
    repository = ReferenceRepository(verifier=verifier)
    runtime = ReferenceBindingRuntime(repository, verifier)
    monkeypatch.setattr(assistant_module, "get_async_db_session", sessions, raising=False)
    monkeypatch.setattr(
        assistant_module, "get_reference_binding_runtime", AsyncMock(return_value=runtime), raising=False
    )
    monkeypatch.setattr(assistant_module, "require_business_action", AsyncMock())
    monkeypatch.setattr(assistant_module, "check_business_action", AsyncMock(return_value=True))
    monkeypatch.setattr(assistant_module, "resolve_permission_actor", AsyncMock(return_value=object()))
    monkeypatch.setattr(assistant_module.telemetry_service, "log_event", AsyncMock())
    monkeypatch.setattr(assistant_module.telemetry_service, "log_event_sync", MagicMock())
    monkeypatch.setattr(AssistantService, "judge_name_repeat", MagicMock(return_value=False))
    monkeypatch.setattr(AssistantService, "create_assistant_hook_async", AsyncMock())
    # Audit connection visibility is covered by test/assistant/test_creation_audit_visibility.py.
    monkeypatch.setattr(assistant_module.AuditLogService, "create_build_assistant", MagicMock())
    monkeypatch.setattr(AssistantService, "get_logo_share_link", MagicMock())
    monkeypatch.setattr(AssistantService, "update_assistant_hook", MagicMock(return_value=True))
    monkeypatch.setattr(AssistantService, "delete_assistant_hook", MagicMock(return_value=True))
    monkeypatch.setattr(AssistantService, "get_link_info", AsyncMock(return_value=([], [], [])))
    monkeypatch.setattr(
        "bisheng.dsh.domain.services.model_catalog.visible_workbench_models",
        AsyncMock(return_value=[SimpleNamespace(id=str(i)) for i in (1, 2)]),
    )
    monkeypatch.setattr(assistant_module, "notify_reference_sync", AsyncMock())
    from bisheng.assistant.domain.services.assistant_boundary_service import AssistantBoundaryService

    knowledge_binding_authorization = AssistantBoundaryService.authorize_knowledge_bindings
    monkeypatch.setattr(AssistantBoundaryService, "authorize_knowledge_bindings", AsyncMock())
    monkeypatch.setattr(AssistantBoundaryService, "authorize_flow_bindings", AsyncMock())
    monkeypatch.setattr(assistant_module.KnowledgeDao, "get_list_by_ids", MagicMock(return_value=[]))
    permission_adapter = SimpleNamespace(
        load_permission_record=AsyncMock(return_value=object()), project_delete=AsyncMock(), cleanup_deleted=AsyncMock()
    )
    monkeypatch.setattr(assistant_module, "get_f048_resource_adapter", AsyncMock(return_value=permission_adapter))
    monkeypatch.setattr(
        assistant_module.AssistantDao,
        "get_one_assistant",
        MagicMock(side_effect=AssertionError("legacy independent-session read")),
    )
    for name in ("create_assistant", "update_assistant", "delete_assistant"):
        monkeypatch.setattr(
            assistant_module.AssistantDao, name, MagicMock(side_effect=AssertionError("legacy committing DAO write"))
        )
    for name in ("update_assistant_knowledge", "update_assistant_tool", "update_assistant_flow"):
        monkeypatch.setattr(
            AssistantLinkDao,
            name,
            MagicMock(side_effect=AssertionError("legacy committing link DAO write")),
        )

    async def old_read(assistant_id):
        async with sessions() as session:
            return await AssistantRepository().aget(session, assistant_id)

    monkeypatch.setattr(assistant_module.AssistantDao, "aget_one_assistant", old_read)
    context = SimpleNamespace(
        engine=engine,
        sessions=sessions,
        runtime=runtime,
        repository=repository,
        user=SimpleNamespace(user_id=7, tenant_id=101),
        request=MagicMock(),
        permission_adapter=permission_adapter,
        knowledge_binding_authorization=knowledge_binding_authorization,
    )
    yield context
    await engine.dispose()


async def seed(context, *, knowledge_ids=(10,)):
    async with context.sessions() as session:
        repository = AssistantRepository()
        assistant = Assistant(id="assistant-a", tenant_id=101, name="original", model_name="1", user_id=7)
        await repository.ainsert(session, assistant)

        async def lock_root(active_session):
            return await repository.aget(active_session, assistant.id, for_update=True)

        prepared = await context.runtime.aprepare_source_bindings(
            session,
            source_key(),
            extract_assistant_references(model_name="1", knowledge_ids=knowledge_ids),
            extractor_version=ASSISTANT_REFERENCE_EXTRACTOR_VERSION,
            lock_source_root=lock_root,
            new_source=True,
        )
        await repository.areplace_links(session, assistant.id, knowledge_ids=knowledge_ids)
        await context.runtime.aapply_source_bindings(session, prepared)
        await session.commit()


async def inspect_business(context, assistant_id="assistant-a"):
    async with context.sessions() as session:
        assistant = await AssistantRepository().aget(session, assistant_id)
        links = await AssistantRepository().alist_links(session, assistant_id) if assistant else ()
        references = (await session.execute(select(BusinessResourceReference))).scalars().all()
        source = await context.repository.aget_source_set(session, source_key(assistant_id))
        return assistant, links, references, source


async def stage(context, kind, target_id, value):
    async with context.sessions() as session:
        await session.execute(
            update(targets).where(targets.c.kind == kind, targets.c.id == target_id).values(stage=value)
        )
        if value == "deleted":
            model = LLMModel if kind == "model" else Knowledge
            await session.execute(delete(model).where(model.id == target_id))
        await session.commit()


async def test_create_commits_default_model_before_reference_refresh(assistant_business):
    context = assistant_business
    await AssistantService.create_assistant(
        context.request, context.user, Assistant(id="assistant-a", name="new", user_id=7)
    )
    assistant, _, references, source = await inspect_business(context)
    assert assistant.model_name == "1" and references == [] and source is None
    assistant_module.notify_reference_sync.assert_awaited_once_with(101, "assistant", "assistant-a")
    await refresh_root(101, "assistant", "assistant-a", session_factory=context.sessions)
    _, _, references, source = await inspect_business(context)
    assert {(ref.slot_key, ref.target_id) for ref in references} == {("model_name", "1")}
    assert source.effective


async def test_legacy_binding_failure_does_not_block_new_assistant(assistant_business, monkeypatch):
    context = assistant_business
    binding = AsyncMock(side_effect=RuntimeError("binding failed"))
    monkeypatch.setattr(context.runtime, "aapply_source_bindings", binding)
    await AssistantService.create_assistant(
        context.request, context.user, Assistant(id="assistant-a", name="new", user_id=7)
    )
    assistant, _, references, source = await inspect_business(context)
    assert assistant.model_name == "1" and references == [] and source is None
    binding.assert_not_awaited()


async def test_creation_projection_failure_does_not_commit_business_or_references(assistant_business, monkeypatch):
    context = assistant_business
    monkeypatch.setattr(
        AssistantService, "create_assistant_hook_async", AsyncMock(side_effect=RuntimeError("projection failed"))
    )
    with pytest.raises(RuntimeError, match="projection failed"):
        await AssistantService.create_assistant(
            context.request, context.user, Assistant(id="assistant-a", name="new", user_id=7)
        )
    assistant, links, references, source = await inspect_business(context)
    assert assistant is None and links == () and references == [] and source is None


async def test_update_commits_selection_without_synchronous_reference_writes(assistant_business, monkeypatch):
    context = assistant_business
    await seed(context)
    binding = AsyncMock(side_effect=RuntimeError("binding failed"))
    monkeypatch.setattr(context.runtime, "aapply_source_bindings", binding)
    await AssistantService.update_assistant(
        context.request,
        context.user,
        AssistantUpdateReq(id="assistant-a", name="changed", model_name="2", knowledge_list=[20], temperature=1),
    )
    assistant, links, references, _ = await inspect_business(context)
    assert (assistant.name, assistant.model_name) == ("changed", "2")
    assert [link.knowledge_id for link in links] == [20]
    assert {ref.target_id for ref in references} == {"1", "10"}
    binding.assert_not_awaited()
    await refresh_root(101, "assistant", "assistant-a", session_factory=context.sessions)
    assert {ref.target_id for ref in (await inspect_business(context))[2]} == {"2", "20"}


async def test_granted_owner_saves_and_publishes_without_personal_access_to_retained_knowledge(
    assistant_business, monkeypatch
):
    from bisheng.assistant.domain.services import assistant_boundary_service as boundary

    context = assistant_business
    await seed(context)
    async with context.sessions() as session, session.begin():
        await session.execute(update(Assistant).where(Assistant.id == "assistant-a").values(knowledge_auth=True))
    editor = SimpleNamespace(user_id=8, tenant_id=101)
    old_space = Knowledge(id=10, tenant_id=101, user_id=7, name="private", type=3)
    added_space = Knowledge(id=20, tenant_id=101, user_id=7, name="also private", type=3)
    monkeypatch.setattr(
        boundary.AssistantBoundaryService, "authorize_knowledge_bindings", context.knowledge_binding_authorization
    )

    async def get_knowledge(ids):
        return [row for row in (old_space, added_space) if row.id in ids]

    monkeypatch.setattr(boundary.AssistantBoundaryRepository, "knowledge", get_knowledge)
    deny_knowledge = AsyncMock(side_effect=UnAuthorizedError())
    monkeypatch.setattr(boundary, "require_business_action", deny_knowledge)
    assistant_module.KnowledgeDao.get_list_by_ids.return_value = [old_space]

    async def check_action(_identity, *, resource_type, resource_id, action):
        return resource_type == "assistant"

    monkeypatch.setattr(assistant_module, "check_business_action", check_action)
    response = await AssistantService.update_assistant(
        context.request,
        editor,
        AssistantUpdateReq(id="assistant-a", model_name="1", knowledge_list=[10], temperature=1),
    )
    deny_knowledge.assert_not_awaited()
    assert response.knowledge_ids == [10]
    AssistantService.get_link_info.assert_awaited_once_with(editor, None, None, [])

    with pytest.raises(UnAuthorizedError):
        await AssistantService.update_assistant(
            context.request,
            editor,
            AssistantUpdateReq(id="assistant-a", model_name="1", knowledge_list=[10, 20], temperature=1),
        )
    deny_knowledge.assert_awaited_once_with(editor, resource_type="knowledge_space", resource_id=20, action="visible")
    deny_knowledge.reset_mock()

    with pytest.raises(UnAuthorizedError):
        await AssistantService.update_assistant(
            context.request,
            editor,
            AssistantUpdateReq(id="assistant-a", model_name="1", knowledge_auth=False, temperature=1),
        )
    deny_knowledge.assert_awaited_once_with(editor, resource_type="knowledge_space", resource_id=10, action="visible")

    initialize = AsyncMock()
    monkeypatch.setattr(assistant_module.AssistantAgent, "init_assistant", initialize)
    assert await AssistantService.update_status(context.request, editor, "assistant-a", AssistantStatus.ONLINE.value)
    initialize.assert_awaited_once()
    assistant, links, _, _ = await inspect_business(context)
    assert assistant.user_id == 7 and assistant.status == AssistantStatus.ONLINE.value
    assert assistant.knowledge_auth is True
    assert [link.knowledge_id for link in links] == [10]


async def test_stale_reference_configuration_does_not_block_prompt_edit(assistant_business):
    context = assistant_business
    await seed(context)
    async with context.sessions() as session, session.begin():
        await session.execute(update(Assistant).where(Assistant.id == "assistant-a").values(model_name="2"))
    await AssistantService.update_prompt("assistant-a", "changed", context.user)
    assistant, _, references, _ = await inspect_business(context)
    assert assistant.model_name == "2" and assistant.prompt == "changed"
    assert {ref.target_id for ref in references} == {"1", "10"}


async def test_partial_invalid_repair_saves_but_still_cannot_execute(assistant_business):
    context = assistant_business
    await seed(context)
    await stage(context, "model", 1, "deleted")
    await stage(context, "knowledge_space", 10, "deleted")
    await AssistantService.update_assistant(
        context.request, context.user, AssistantUpdateReq(id="assistant-a", model_name="2", temperature=1)
    )
    assistant, links, references, source = await inspect_business(context)
    assert assistant.model_name == "2" and source.effective
    assert [link.knowledge_id for link in links] == [10]
    assert {ref.target_id for ref in references} == {"1", "10"}
    async with context.sessions() as session:
        with pytest.raises(ResourceReferenceInvalidError):
            await context.runtime.arequire_source_valid(session, source_key())


async def test_new_deleted_selection_is_refused_without_changing_business(assistant_business):
    context = assistant_business
    await seed(context)
    await stage(context, "knowledge_space", 20, "deleted")
    with pytest.raises(ResourceReferenceInvalidError):
        await AssistantService.update_assistant(
            context.request,
            context.user,
            AssistantUpdateReq(id="assistant-a", model_name="1", knowledge_list=[20], temperature=1),
        )
    _, links, references, _ = await inspect_business(context)
    assert [link.knowledge_id for link in links] == [10]
    assert {ref.target_id for ref in references} == {"1", "10"}


async def test_soft_delete_releases_source_only_after_business_save(assistant_business):
    context = assistant_business
    await seed(context)
    await AssistantService.delete_assistant(context.request, context.user, "assistant-a")
    assistant, links, references, source = await inspect_business(context)
    assert assistant.is_delete == 1 and len(links) == 1
    assert source.effective and len(references) == 2
    await refresh_root(101, "assistant", "assistant-a", session_factory=context.sessions)
    assert (await inspect_business(context))[2:] == ([], None)


async def test_reference_deletion_marker_does_not_fence_assistant_delete(assistant_business):
    context = assistant_business
    await seed(context)
    await stage(context, "model", 1, "deleting")
    await AssistantService.delete_assistant(context.request, context.user, "assistant-a")
    assistant, _, references, source = await inspect_business(context)
    assert assistant.is_delete == 1 and source.effective and len(references) == 2
    context.permission_adapter.project_delete.assert_awaited_once()


@pytest.mark.parametrize("setter", ["prompt", "flow", "tool"])
async def test_reference_deletion_marker_does_not_block_other_edits(assistant_business, setter):
    context = assistant_business
    await seed(context)
    await stage(context, "model", 1, "deleting")
    if setter == "prompt":
        await AssistantService.update_prompt("assistant-a", "changed", context.user)
    elif setter == "flow":
        await AssistantService.update_flow_list("assistant-a", ["flow-new"], context.user)
    else:
        await AssistantService.update_tool_list("assistant-a", [5], context.user)
    assistant, links, references, _ = await inspect_business(context)
    assert {ref.target_id for ref in references} == {"1", "10"}
    assert assistant.prompt == ("changed" if setter == "prompt" else "")
    if setter == "flow":
        assert "flow-new" in {link.flow_id for link in links}
    elif setter == "tool":
        assert 5 in {link.tool_id for link in links}


async def test_offline_retains_bindings_and_invalid_publish_keeps_original_error(assistant_business, monkeypatch):
    context = assistant_business
    await seed(context)
    await AssistantService.update_status(context.request, context.user, "assistant-a", AssistantStatus.OFFLINE.value)
    _, _, references, source = await inspect_business(context)
    assert source.effective and len(references) == 2
    await stage(context, "model", 1, "deleted")
    initialize = AsyncMock()
    monkeypatch.setattr(
        assistant_module, "AssistantAgent", MagicMock(return_value=SimpleNamespace(init_assistant=initialize))
    )
    with pytest.raises(ResourceReferenceInvalidError):
        await AssistantService.update_status(context.request, context.user, "assistant-a", AssistantStatus.ONLINE.value)
    initialize.assert_not_awaited()
    assistant, _, references, source = await inspect_business(context)
    assert assistant.status == AssistantStatus.OFFLINE.value and source.effective and len(references) == 2


async def mark_online(context):
    async with context.sessions() as session:
        await session.execute(
            update(Assistant)
            .where(Assistant.tenant_id == 101, Assistant.id == "assistant-a")
            .values(status=AssistantStatus.ONLINE.value)
        )
        await session.commit()


@pytest.mark.parametrize(
    "case,error",
    [
        ("deleted_model", ResourceReferenceInvalidError),
        ("missing_index", None),
        ("configuration_drift", None),
        ("deleting_model", None),
    ],
)
async def test_repeated_online_still_checks_current_source_and_targets(assistant_business, monkeypatch, case, error):
    context = assistant_business
    await seed(context)
    await mark_online(context)
    if case in {"deleted_model", "deleting_model"}:
        await stage(context, "model", 1, "deleted" if case == "deleted_model" else "deleting")
    else:
        async with context.sessions() as session:
            if case == "configuration_drift":
                await session.execute(
                    update(Assistant)
                    .where(Assistant.tenant_id == 101, Assistant.id == "assistant-a")
                    .values(model_name="2")
                )
            else:
                for model in (BusinessResourceReference, BusinessReferenceSet):
                    await session.execute(
                        delete(model).where(
                            model.tenant_id == 101, model.source_type == "assistant", model.source_id == "assistant-a"
                        )
                    )
            await session.commit()
    initialize = AsyncMock(side_effect=AssertionError("repeated ONLINE must not initialize the Agent"))
    monkeypatch.setattr(
        assistant_module, "AssistantAgent", MagicMock(return_value=SimpleNamespace(init_assistant=initialize))
    )
    if error:
        with pytest.raises(error):
            await AssistantService.update_status(
                context.request, context.user, "assistant-a", AssistantStatus.ONLINE.value
            )
    else:
        assert await AssistantService.update_status(
            context.request, context.user, "assistant-a", AssistantStatus.ONLINE.value
        )
    initialize.assert_not_awaited()
    assistant, _, references, source = await inspect_business(context)
    assert assistant.status == AssistantStatus.ONLINE.value
    if case == "missing_index":
        assert source is None and not references
    else:
        assert source.source_revision == 1 and {row.target_id for row in references} == {"1", "10"}


async def test_valid_repeated_online_revalidates_without_initialization_or_revision_changes(
    assistant_business, monkeypatch
):
    context = assistant_business
    await seed(context)
    await mark_online(context)
    initialize = AsyncMock(side_effect=AssertionError("repeated ONLINE must not initialize the Agent"))
    monkeypatch.setattr(
        assistant_module, "AssistantAgent", MagicMock(return_value=SimpleNamespace(init_assistant=initialize))
    )
    assert await AssistantService.update_status(
        context.request, context.user, "assistant-a", AssistantStatus.ONLINE.value
    )
    initialize.assert_not_awaited()
    assistant, _, references, source = await inspect_business(context)
    assert assistant.status == AssistantStatus.ONLINE.value and source.source_revision == 1 and len(references) == 2
    async with context.sessions() as session:
        assert (await context.repository.aget_root_guard(session, source_key())).source_revision == 1
    AssistantService.update_assistant_hook.assert_not_called()
    assistant_module.telemetry_service.log_event.assert_not_awaited()


@pytest.mark.parametrize("already_offline", [True, False])
async def test_offline_does_not_require_deleted_targets_to_be_executable(
    assistant_business, monkeypatch, already_offline
):
    context = assistant_business
    await seed(context)
    if not already_offline:
        await mark_online(context)
    await stage(context, "model", 1, "deleted")
    initialize = AsyncMock(side_effect=AssertionError("OFFLINE must not initialize the Agent"))
    monkeypatch.setattr(
        assistant_module, "AssistantAgent", MagicMock(return_value=SimpleNamespace(init_assistant=initialize))
    )
    assert await AssistantService.update_status(
        context.request, context.user, "assistant-a", AssistantStatus.OFFLINE.value
    )
    initialize.assert_not_awaited()
    assistant, _, references, source = await inspect_business(context)
    assert assistant.status == AssistantStatus.OFFLINE.value and source.effective and len(references) == 2
    assert source.source_revision == 1
