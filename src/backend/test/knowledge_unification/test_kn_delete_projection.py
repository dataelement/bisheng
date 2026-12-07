"""File deletion crosses actual F048 journals and native history cutover."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError
from bisheng.knowledge.application import knowledge_deletion as module
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.models.knowledge_operation_plan import KnowledgeOperationPlan
from bisheng.knowledge.domain.models.knowledge_processing_item import KnowledgeProcessingItem
from bisheng.knowledge.domain.models.knowledge_processing_job import KnowledgeProcessingJob
from bisheng.knowledge.domain.models.knowledge_space_delete_job import KnowledgeSpaceDeleteJob
from bisheng.knowledge.domain.schemas.direct_delete_scope import DeleteSelection
from bisheng.knowledge.domain.schemas.processing_job import ProcessingCreateRequest
from bisheng.permission.application import control_state, sql_runtime
from bisheng.permission.application.identity import PermissionActor
from bisheng.permission.application.runtime import F048PermissionRuntime
from bisheng.permission.domain.models import (
    PermissionGrant,
    PermissionGrantAssignee,
    PermissionProjectionOperation,
    PermissionProjectionTuple,
    PermissionVisibleSourceProjection,
    ResourcePermissionMode,
)
from bisheng.permission.domain.repositories.projection_repository import ProjectionRepository
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.projection_service import ProjectionService
from test.knowledge_unification import test_kn_delete_plan as native
from test.knowledge_unification import test_processing_identity as origins
from test.knowledge_unification.test_model_share_projection_deferred import Marker, Transport

application, context, db, deletion_tenant, service = (
    native.application,
    native.context,
    native.db,
    native.deletion_tenant,
    native.service,
)
api_ports = origins.api_ports


@pytest.fixture
async def projection_runtime(application, context, monkeypatch):
    models = (
        PermissionProjectionOperation,
        PermissionProjectionTuple,
        ResourcePermissionMode,
        PermissionGrant,
        PermissionGrantAssignee,
        PermissionVisibleSourceProjection,
    )
    metadata = sa.MetaData()
    pending = [model.__table__ for model in models]
    while pending:
        original = pending.pop()
        if original.name in metadata.tables:
            continue
        table = original.to_metadata(metadata)
        table.c.id.type = sa.Integer()
        pending.extend(foreign.column.table for foreign in original.foreign_keys)
    async with context.db.engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    monkeypatch.setattr(sql_runtime, "get_async_db_session", context.db.sessions)
    monkeypatch.setattr(control_state, "get_async_db_session", context.db.sessions)
    state = control_state.SqlPermissionControlState()
    catalog = await application.permission_runtime.current_catalog()
    monkeypatch.setattr(state, "current_catalog", AsyncMock(return_value=catalog))
    transport = Transport()
    projections = ProjectionService(
        repository=ProjectionRepository(context.db.sessions),
        marker=Marker(),
        scope_guard=sql_runtime.SqlProjectionScopeGuard(),
        fga=transport,
        finalizer=sql_runtime.SqlProjectionFinalizer(),
    )
    runtime = F048PermissionRuntime(
        client=SimpleNamespace(store_id="store", model_id="model"),
        state=state,
        marker=Marker(),
        decision=None,
        projection=projections,
        sources=None,
        owner=None,
        grants=None,
        modes=None,
        explain=None,
    )
    monkeypatch.setattr(module, "get_f048_runtime", AsyncMock(return_value=runtime))

    async def read_tuples(*, object, consistency):
        assert consistency == "HIGHER_CONSISTENCY"
        return [
            {"user": user, "relation": relation, "object": obj}
            for user, relation, obj in transport.present
            if obj == object
        ]

    runtime._client.read_tuples = read_tuples
    return SimpleNamespace(runtime=runtime, transport=transport)


@pytest.fixture(params=["web", "service_account"])
def deletion_origin(application, api_ports, request, monkeypatch):
    principal = actor = None
    if request.param == "service_account":
        principal = origins.principal().model_copy(
            update={"actor_id": 2, "authorization_subject_id": 2, "resource_owner_user_id": 7}
        )
        api_ports.current[0], api_ports.row.subject_id = principal, 2
        actor = PermissionActor(subject_type="service_account", subject_id=2, tenant_id=101)
        monkeypatch.setattr(module.admission, "get_open_api_operator_async", AsyncMock(return_value=application.user))
    with origins.request_context(actor, principal):
        yield actor


@pytest.mark.parametrize("residual_count", [0, 180])
@pytest.mark.parametrize("failed_copy", [False, True])
async def test_historical_file_delete_requires_real_projection_and_preserves_primary(
    application, context, monkeypatch, projection_runtime, deletion_origin, api_ports, residual_count, failed_copy
):
    transport = projection_runtime.transport
    async with context.db.sessions() as session, session.begin():
        if failed_copy:
            now = datetime(2026, 11, 16)
            session.add(
                KnowledgeOperationPlan(
                    id="old-copy-plan",
                    tenant_id=101,
                    actor_user_id=7,
                    actor_reference={},
                    operation="space_copy",
                    space_id=1,
                    operation_id="old-copy-job",
                    consumed_at=now,
                    request_hash="a" * 64,
                    plan_digest="b" * 64,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            session.add(
                KnowledgeProcessingJob(
                    id="old-copy-job",
                    tenant_id=101,
                    space_id=2,
                    kind="space_copy",
                    state="failed",
                    actor_user_id=7,
                    idempotency_key="old-copy",
                    request_hash="a" * 64,
                    expected_model_config_revision=0,
                    total_count=1,
                    failed_count=1,
                    pending_count=0,
                )
            )
            session.add(
                KnowledgeProcessingItem(
                    id="old-copy-item",
                    tenant_id=101,
                    job_id="old-copy-job",
                    file_id=31,
                    document_id=100,
                    version_id=301,
                    expected_space_id=2,
                    state="failed",
                    step="pending",
                )
            )
        session.add(
            ResourcePermissionMode(
                id=1,
                tenant_id=101,
                resource_type="knowledge_file",
                resource_id="31",
                mode="INHERIT",
                parent_type="folder",
                parent_id="20",
                version=1,
                projection_state="CURRENT",
            )
        )
        if residual_count:
            session.add(
                PermissionGrant(
                    id=1,
                    tenant_id=101,
                    resource_type="knowledge_file",
                    resource_id="31",
                    model_key="reader",
                    state="ACTIVE",
                    projection_state="CURRENT",
                )
            )
            session.add(
                PermissionGrantAssignee(
                    id=1,
                    tenant_id=101,
                    grant_id=1,
                    subject_type="user",
                    subject_id="7",
                    source_type="DIRECT",
                    source_ref="old-direct",
                    source_locator="old-direct",
                    source_fingerprint="a" * 64,
                    projected_subject="user:7",
                    state="ACTIVE",
                )
            )
            session.add(
                PermissionVisibleSourceProjection(
                    id=1,
                    tenant_id=101,
                    resource_type="knowledge_file",
                    resource_id="31",
                    visibility_class="ordinary",
                    projected_subject="user:7",
                    source_kind="GRANT",
                    source_owner_key="old-direct",
                    source_locator="old-direct",
                    source_fingerprint="a" * 64,
                    contribution_fingerprint="b" * 64,
                    source_version=1,
                    tuple_fingerprint="c" * 64,
                    state="ACTIVE",
                )
            )
    cleanup_actors = []

    async def cleanup(**kwargs):
        cleanup_actors.append(kwargs["actor"])
        await application._cleanup_permission(**kwargs)

    application.permission_cleanup = cleanup
    if deletion_origin:
        finalize = application._finalize

        async def finalize_then_expire(job):
            await finalize(job)
            api_ports.get.side_effect = AssertionError("post-cutover cleanup must not restore expired credentials")

        monkeypatch.setattr(application, "_finalize", finalize_then_expire)
    original_narrow = module.admission.narrow

    async def narrow_live_rows(resources):
        # A personal data-scope ownership resolver cannot find deleted rows.
        # The live admission must finish before business cutover; subsequent
        # cleanup uses the original finalized receipt, not a new owner query.
        async with context.db.sessions() as session:
            for kind, ident in resources:
                if kind == "knowledge_file":
                    assert await session.get(KnowledgeFile, int(ident)) is not None
        await original_narrow(resources)

    monkeypatch.setattr(module.admission, "narrow", narrow_live_rows)
    grant_key = "permission_grant:" + sql_runtime.stable_grant_key(
        tenant_id=101, resource_type="knowledge_file", resource_id="31", model_key="reader"
    )
    if residual_count:
        transport.present.update(
            (f"user:{ident}", "visible", "knowledge_file:31") for ident in range(residual_count - 2)
        )
        transport.present.add(("permission_model:reader", "model", grant_key))
        transport.present.add(("user:7", "ordinary_assignee", grant_key))

    target = VerifiedPermissionTarget.from_business_service(
        tenant_id=101,
        resource_type="knowledge_file",
        resource_id="31",
        resource_version=1,
        context_version="native-history-31",
        parent_type="folder",
        parent_id="20",
    )
    # The existing business adapter's transport is isolated here; every actual
    # permission reservation/journal/finalize and physical version fact is SQL.
    adapter = SimpleNamespace(
        load_permission_record=AsyncMock(
            return_value=SimpleNamespace(tenant_id=101, resource_type="knowledge_file", resource_id="31")
        ),
        _lifecycle_target=lambda *args: target,
    )
    monkeypatch.setattr(module, "get_f048_resource_adapter", AsyncMock(return_value=adapter))
    with pytest.raises(KnowledgeOperationPlanConflictError):
        await application.aprecheck(
            identity=application.user,
            space_id=1,
            selections=(DeleteSelection("knowledge_file", 30),),
            historical_version_id=300,
        )
    review = await application.aprecheck(
        identity=application.user,
        space_id=1,
        selections=(DeleteSelection("knowledge_file", 31),),
        historical_version_id=301,
    )
    request = ProcessingCreateRequest(
        confirmation_id=review.confirmation_id, plan_digest=review.plan_digest, idempotency_key="historical-delete"
    )
    result = await application.aconfirm(identity=application.user, space_id=1, request=request)
    expected_writes = 1 + (2 if residual_count else 0)
    assert result["state"] == "succeeded" and transport.writes == expected_writes
    assert [(actor.subject_type, actor.subject_id) for actor in cleanup_actors] == [
        ("service_account", 2) if deletion_origin else ("user", 7)
    ]
    async with context.db.sessions() as session:
        assert await session.get(KnowledgeFile, 31) is None
        assert await session.get(KnowledgeFile, 30) is not None
        if failed_copy:
            assert (await session.get(KnowledgeProcessingJob, "old-copy-job")).state == "failed"
        assert await session.get(KnowledgeDocument, 100) is not None
        versions = (
            (
                await session.execute(
                    sa.select(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.document_id == 100)
                )
            )
            .scalars()
            .all()
        )
        assert [row.knowledge_file_id for row in versions] == [30]
        journals = (await session.execute(sa.select(PermissionProjectionOperation))).scalars().all()
        expected_operator = deletion_origin.subject_id if deletion_origin else 7
        assert {row.operator_id for row in journals} == {expected_operator}
        job = await session.get(KnowledgeSpaceDeleteJob, review.confirmation_id)
        assert job.applicant_user_id == 7
        assert job.manifest["execution"]["actor_reference"]["actor"]["subject_id"] == expected_operator
        assert {row.operation_type for row in journals} == (
            {"RESOURCE_DELETE", "RESOURCE_DELETE_PURGE"} if residual_count else {"RESOURCE_DELETE"}
        )
        assert all(row.status == "FINALIZED" for row in journals)
        assert await session.get(ResourcePermissionMode, 1) is None
        for model in (PermissionGrant, PermissionGrantAssignee, PermissionVisibleSourceProjection):
            assert (await session.execute(sa.select(sa.func.count()).select_from(model))).scalar_one() == 0
    assert transport.present == {("tenant:101", "shared_with", "llm_server:1")}
    # A new API request must authenticate again; only the completed cutover's
    # physical cleanup may rely on the original finalized deletion receipt.
    api_ports.get.side_effect = None
    assert (await application.aconfirm(identity=application.user, space_id=1, request=request))["state"] == "succeeded"
    assert transport.writes == expected_writes
