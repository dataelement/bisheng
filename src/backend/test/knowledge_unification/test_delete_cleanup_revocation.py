"""Deleted resources retain their proof across subsequent source revocation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa

from bisheng.common.errcode.permission import PermissionPublishNotReadyError, PermissionVersionConflictError
from bisheng.core.context.tenant import bypass_tenant_filter, management_tenant_scope, tenant_execution_scope
from bisheng.permission.application.control_state import SqlGrantMutationState
from bisheng.permission.application.deleted_resource_cleanup import DeletedResourceCleanup
from bisheng.permission.application.identity import PermissionActor
from bisheng.permission.application.sql_runtime import stable_grant_key
from bisheng.permission.domain.models import (
    PermissionGrant,
    PermissionGrantAssignee,
    PermissionProjectionOperation,
    PermissionVisibleSourceProjection,
    ResourcePermissionMode,
)
from bisheng.permission.domain.repositories.deleted_resource_repository import DeletedResourceRepository
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.grant_service import CanonicalGrantChange, GrantMutationContext, GrantService
from bisheng.permission.domain.services.grant_source_service import (
    GrantModelSnapshot,
    GrantSnapshot,
    GrantSourceService,
)
from test.knowledge_unification import test_kn_delete_projection as native

application, context, db, deletion_tenant, service, projection_runtime = (
    native.application,
    native.context,
    native.db,
    native.deletion_tenant,
    native.service,
    native.projection_runtime,
)


@pytest.fixture
async def deleted(context, projection_runtime, monkeypatch, request):
    runtime, transport = projection_runtime.runtime, projection_runtime.transport
    target = VerifiedPermissionTarget.from_business_service(
        tenant_id=101,
        resource_type="knowledge_space",
        resource_id="2",
        resource_version=1,
        context_version="confirmed-deletion",
    )
    async with context.db.sessions() as session, session.begin():
        session.add(
            ResourcePermissionMode(
                id=1,
                tenant_id=101,
                resource_type="knowledge_space",
                resource_id="2",
                mode="CUSTOM",
                version=1,
                projection_state="CURRENT",
            )
        )
    model = GrantModelSnapshot(
        model_key="reader", action_codes=("download",), derived_level=1, active=True, allow_same_level=False
    )
    sources = GrantSourceService()
    runtime._grants = GrantService(
        source_service=sources,
        projection=runtime._projection,
        state=SqlGrantMutationState(runtime._state),
    )

    async def grant_context(*, actor, target):
        return GrantMutationContext(
            target=target,
            current_catalog_release_id=1,
            store_id="store",
            model_id="model",
            operator_id=actor.user_id,
            mode="CUSTOM",
            system_authorized=True,
            capabilities=(),
            models=(model,),
            grants=await runtime._state.load_grants(target=target, models=(model,))
            or (
                GrantSnapshot(
                    stable_grant_key(
                        tenant_id=101, resource_type="knowledge_space", resource_id="2", model_key="reader"
                    ),
                    101,
                    "knowledge_space",
                    "2",
                    model,
                    False,
                    (),
                ),
            ),
            existing_visible_sources=await runtime._state.load_visible_sources(target=target),
        )

    # Admission is covered by the SA lifecycle tests; retain actual SQL source
    # mutations, visibility compilation, projection journals and version CAS.
    monkeypatch.setattr(runtime, "build_grant_context", grant_context)
    actor = getattr(request, "param", PermissionActor(subject_type="service_account", subject_id=2, tenant_id=101))
    await runtime.mutate_grants(
        actor=actor,
        target=target,
        changes=tuple(
            CanonicalGrantChange(
                operation="ADD",
                model_key="reader",
                source=sources.canonicalize_source(
                    source_id=ident, subject_type="service_account", subject_id=str(ident + 1), source_type="DIRECT"
                ),
            )
            for ident in (1, 2)
        ),
        expected_resource_version=1,
        expected_catalog_release_id=1,
        idempotency_key="seed-grants",
    )
    target = target.model_copy(update={"resource_version": 2})
    transport.present.update(
        (subject, "permission_enabled", "knowledge_space:2") for subject in ("user:*", "service_account:*")
    )
    key = "knowledge-delete:original:knowledge_space:2"
    await runtime.project_delete(actor=actor, target=target, idempotency_key=key)
    repository = DeletedResourceRepository(context.db.sessions)
    original = await repository.aget_operation_by_idempotency(key)
    rows = await repository.aget_operation_tuples(original.id)
    original_facts = original.model_dump(), [row.model_dump() for row in rows]

    async def revoke(ident):
        await runtime.remove_absent_resource_sources(
            actor=PermissionActor(user_id=9, current_tenant_id=101),
            tenant_id=101,
            resource_type="knowledge_space",
            resource_id="2",
            assignees=((ident, 1),),
            # The prefix is deliberately unrelated to SA deletion: evidence,
            # not the idempotency key's spelling, establishes safe revocation.
            idempotency_key=f"ordinary-revocation-{ident}",
        )

    cleanup = DeletedResourceCleanup(runtime, repository=repository)

    async def run():
        await cleanup.run(actor=actor, target=target, delete_idempotency_key=key)

    return SimpleNamespace(
        runtime=runtime,
        transport=transport,
        target=target,
        actor=actor,
        repository=repository,
        original=original,
        original_facts=original_facts,
        sources=sources,
        cleanup=cleanup,
        revoke=revoke,
        run=run,
    )


@pytest.mark.parametrize("revocations", [1, 2])
@pytest.mark.parametrize("sql_failure", [False, True])
async def test_real_post_delete_revocations_preserve_original_receipt_and_resume_without_rewrite(
    deleted, context, monkeypatch, revocations, sql_failure
):
    for ident in range(1, revocations + 1):
        await deleted.revoke(ident)
    purge = deleted.repository.purge
    if sql_failure:
        monkeypatch.setattr(deleted.repository, "purge", AsyncMock(side_effect=RuntimeError("SQL unavailable")))
        with pytest.raises(RuntimeError, match="SQL unavailable"):
            await deleted.run()
        writes = deleted.transport.writes
        monkeypatch.setattr(deleted.repository, "purge", purge)
        await deleted.run()
        assert deleted.transport.writes == writes
    else:
        await deleted.run()
    writes = deleted.transport.writes
    await deleted.run()
    assert deleted.transport.writes == writes
    assert deleted.transport.present == {("tenant:101", "shared_with", "llm_server:1")}
    async with context.db.sessions() as session:
        for model in (
            PermissionGrant,
            PermissionGrantAssignee,
            PermissionVisibleSourceProjection,
            ResourcePermissionMode,
        ):
            assert (await session.execute(sa.select(sa.func.count()).select_from(model))).scalar_one() == 0
        journals = (await session.execute(sa.select(PermissionProjectionOperation))).scalars().all()
        assert len(journals) == 2 + revocations + (revocations == 1)
        assert all(row.status == "FINALIZED" for row in journals)
        if revocations == 1:
            cleanup = next(row for row in journals if row.operation_type == "RESOURCE_DELETE_PURGE")
            assert (cleanup.expected_version, cleanup.target_version, cleanup.operator_id) == (4, 5, 2)
    original = await deleted.repository.aget_operation(deleted.original.id)
    rows = await deleted.repository.aget_operation_tuples(original.id)
    assert (original.model_dump(), [row.model_dump() for row in rows]) == deleted.original_facts


async def test_new_permission_assignment_after_delete_remains_a_conflict(deleted):
    await deleted.revoke(1)
    await deleted.runtime.mutate_grants(
        actor=deleted.actor,
        target=deleted.target.model_copy(update={"resource_version": 4}),
        changes=(
            CanonicalGrantChange(
                operation="ADD",
                model_key="reader",
                source=deleted.sources.canonicalize_source(
                    source_id=3, subject_type="user", subject_id="99", source_type="DIRECT"
                ),
            ),
        ),
        expected_resource_version=4,
        expected_catalog_release_id=1,
        idempotency_key="sa-delete-misleading-prefix",
    )
    present, writes = set(deleted.transport.present), deleted.transport.writes
    with pytest.raises(PermissionVersionConflictError):
        await deleted.run()
    assert deleted.transport.present == present and deleted.transport.writes == writes
    assert (await deleted.repository.snapshot(deleted.target))[0] is not None


@pytest.mark.parametrize(
    "change",
    [
        {"status": "COMMITTED"},
        {"scope_key": "knowledge_space:99"},
        {"store_id": "other-store"},
        {"target_version": 5},
        {"request_checksum": "0" * 64},
        {"before_checksum": "0" * 64},
        {"after_checksum": "0" * 64},
        {"commit_checksum": None},
    ],
)
async def test_incomplete_or_changed_successor_cannot_authorize_purge(deleted, context, change):
    await deleted.revoke(1)
    async with context.db.sessions() as session, session.begin():
        await session.execute(
            sa.update(PermissionProjectionOperation)
            .where(
                PermissionProjectionOperation.tenant_id == 101,
                PermissionProjectionOperation.idempotency_key == "ordinary-revocation-1",
            )
            .values(**change)
        )
    present, writes = set(deleted.transport.present), deleted.transport.writes
    with pytest.raises((PermissionVersionConflictError, PermissionPublishNotReadyError)):
        await deleted.run()
    assert deleted.transport.present == present and deleted.transport.writes == writes
    assert (await deleted.repository.snapshot(deleted.target))[0] is not None


async def test_finalized_cleanup_replay_still_checks_for_new_external_relations(deleted):
    await deleted.revoke(1)
    await deleted.run()
    deleted.transport.present.add(("user:99", "visible", "knowledge_space:2"))
    writes = deleted.transport.writes
    with pytest.raises(PermissionPublishNotReadyError):
        await deleted.run()
    assert deleted.transport.writes == writes


async def test_uncertain_commit_resumes_same_versioned_cleanup_without_rewriting_fga(deleted, monkeypatch):
    await deleted.revoke(1)
    write, read = deleted.transport.write_atomic, deleted.transport.read_present

    async def lose_ack(**kwargs):
        await write(**kwargs)
        monkeypatch.setattr(
            deleted.transport, "read_present", AsyncMock(side_effect=ConnectionError("FGA read outage"))
        )
        raise TimeoutError("commit acknowledgement lost")

    monkeypatch.setattr(deleted.transport, "write_atomic", lose_ack)
    with pytest.raises(ConnectionError, match="FGA read outage"):
        await deleted.run()
    journal = await deleted.repository.aget_operation_by_idempotency(f"resource-purge:{deleted.original.id}")
    assert journal.status == "COMMIT_UNKNOWN" and journal.expected_version == 4
    writes = deleted.transport.writes
    monkeypatch.setattr(deleted.transport, "read_present", read)
    monkeypatch.setattr(deleted.transport, "write_atomic", write)
    await deleted.run()
    assert deleted.transport.writes == writes
    assert (await deleted.repository.aget_operation(journal.id)).status == "FINALIZED"
    assert (await deleted.repository.snapshot(deleted.target))[0] is None


async def test_ambiguous_successor_does_not_authorize_purge(deleted, context):
    await deleted.revoke(1)
    operation = await deleted.repository.aget_operation_by_idempotency("ordinary-revocation-1")
    facts = {name: getattr(operation, name) for name in type(operation).model_fields if name != "id"}
    async with context.db.sessions() as session, session.begin():
        session.add(PermissionProjectionOperation(**{**facts, "idempotency_key": "another-finalized-successor"}))
    writes = deleted.transport.writes
    with pytest.raises(PermissionVersionConflictError, match="incomplete or ambiguous"):
        await deleted.run()
    assert deleted.transport.writes == writes


@pytest.mark.parametrize("deleted", [PermissionActor(user_id=3, tenant_id=1, super_admin=True)], indirect=True)
async def test_super_admin_cleanup_requires_verified_management_scope(deleted):
    writes = deleted.transport.writes
    with pytest.raises(PermissionVersionConflictError, match="tenant changed"):
        await deleted.run()
    with management_tenant_scope(202), pytest.raises(PermissionVersionConflictError, match="tenant changed"):
        await deleted.run()
    with management_tenant_scope(101):
        with bypass_tenant_filter(), pytest.raises(PermissionVersionConflictError, match="tenant changed"):
            await deleted.run()
        with pytest.raises(PermissionVersionConflictError, match="tenant changed"):
            await deleted.cleanup.run(
                actor=PermissionActor(user_id=3, tenant_id=1),
                target=deleted.target,
                delete_idempotency_key=deleted.original.idempotency_key,
            )
        assert deleted.transport.writes == writes
        await deleted.run()
        await deleted.run()
    assert deleted.transport.present == {("tenant:101", "shared_with", "llm_server:1")}


async def test_tenant_boundary_and_foreign_resource_mirrors_survive_cleanup(deleted, context):
    await deleted.revoke(1)
    writes = deleted.transport.writes
    with tenant_execution_scope(202), pytest.raises(PermissionVersionConflictError, match="tenant changed"):
        await deleted.run()
    assert deleted.transport.writes == writes
    with bypass_tenant_filter():
        async with context.db.sessions() as session, session.begin():
            session.add(
                ResourcePermissionMode(
                    id=2,
                    tenant_id=202,
                    resource_type="knowledge_space",
                    resource_id="2",
                    mode="CUSTOM",
                    projection_state="CURRENT",
                    version=17,
                )
            )
    await deleted.run()
    with bypass_tenant_filter():
        async with context.db.sessions() as session:
            foreign = await session.get(ResourcePermissionMode, 2)
            assert (foreign.tenant_id, foreign.version, foreign.projection_state) == (202, 17, "CURRENT")


async def test_concurrent_version_change_after_inventory_is_rejected_by_cas(deleted, context, monkeypatch):
    await deleted.revoke(1)
    mark = deleted.runtime._state.mark_projecting

    async def advance_before_reservation(**kwargs):
        async with context.db.sessions() as session, session.begin():
            await session.execute(
                sa.update(ResourcePermissionMode)
                .where(ResourcePermissionMode.tenant_id == 101, ResourcePermissionMode.id == 1)
                .values(version=5)
            )
        await mark(**kwargs)

    monkeypatch.setattr(deleted.runtime._state, "mark_projecting", advance_before_reservation)
    writes, present = deleted.transport.writes, set(deleted.transport.present)
    with pytest.raises(PermissionVersionConflictError):
        await deleted.run()
    assert deleted.transport.writes == writes and deleted.transport.present == present
    assert (await deleted.repository.snapshot(deleted.target))[0] is not None
