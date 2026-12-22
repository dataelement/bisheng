"""F010: real SQL Catalog, publication ledger, and OpenFGA model evaluator.

覆盖 AC: AC-01, AC-02, AC-03, AC-04
"""

import asyncio
import json
import time
import tracemalloc
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from sqlmodel import select

from bisheng.common.errcode.permission import (
    InvalidCatalogActionError,
    PermissionImpactExpiredError,
    PermissionProjectionFailedError,
    PermissionPublishNotReadyError,
    PermissionVersionConflictError,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.openfga import authorization_model_f048 as schema
from bisheng.permission.application import knowledge_edit_scope_upgrade as scopes
from bisheng.permission.domain.models import PermissionGrant, PermissionGrantAssignee, ResourcePermissionMode
from bisheng.permission.domain.repositories.catalog_impact_repository import BATCH_SIZE, CatalogImpactRepository
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.catalog_policy import derive_action_release
from bisheng.permission.domain.services.catalog_service import _checksum
from bisheng.permission.domain.services.model_policy import CustomModelSelection
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from test.permission.test_f048_authorization_model import _resource_grant_tuples
from test.permission.test_f048_catalog_runtime import session_factory as session_factory
from test.permission.test_knowledge_edit_scope_upgrade import apply, decisions, setup_catalog
from test.permission.test_knowledge_edit_scope_upgrade import request_tenant as request_tenant


def _legacy_actions(release, **changes):
    return derive_action_release(
        replace(row, resource_types=row.resource_types - {"app"}, **changes) if row.code == "share" else row
        for row in release.actions
    )


async def _catalog(factory, monkeypatch, *, transform=_legacy_actions, **kwargs):
    value = await setup_catalog(factory, monkeypatch, old=False, action_transform=transform, **kwargs)
    value.edit_upgrade = value.upgrade
    value.upgrade = scopes.HostedAppShareUpgrade(state=value.state, projector=value.projector)
    return value


@pytest.fixture
async def legacy(session_factory, monkeypatch):
    return await _catalog(session_factory, monkeypatch)


async def _grants(value, models, *, members=1):
    with bypass_tenant_filter():
        async with value.factory() as session, session.begin():
            for ident, model in enumerate(models, 1):
                resource = {"tenant_id": 101, "resource_type": "app", "resource_id": str(ident)}
                session.add(ResourcePermissionMode(**resource, mode="CUSTOM", projection_state="CURRENT"))
                session.add(
                    PermissionGrant(**resource, id=ident, model_key=model, state="ACTIVE", projection_state="CURRENT")
                )
                for user in range(7, 7 + members):
                    session.add(
                        PermissionGrantAssignee(
                            tenant_id=101,
                            grant_id=ident,
                            subject_type="user",
                            subject_id=str(user),
                            source_type="DIRECT",
                            source_ref=str(user),
                            source_locator=str(user),
                            source_fingerprint=f"{user:064x}",
                            projected_subject=f"user:{user}",
                            protected=model == "owner",
                            state="ACTIVE",
                        )
                    )
                    value.fga.tuples |= _resource_grant_tuples(
                        resource=f"app:{ident}",
                        grant=f"permission_grant:{ident}",
                        model_key=model,
                        subject=f"user:{user}",
                        protected=model == "owner",
                    )


def _target(ident):
    return VerifiedPermissionTarget.from_business_service(
        tenant_id=101, resource_type="app", resource_id=str(ident), resource_version=1, context_version="v1"
    )


async def _grant_rows(value):
    with bypass_tenant_filter():
        async with value.factory() as session:
            return [
                (await session.exec(select(model).order_by(model.id))).all()
                for model in (PermissionGrant, PermissionGrantAssignee, ResourcePermissionMode)
            ]


def test_share_scope_does_not_change_physical_authorization_model(monkeypatch):
    current = schema.build_authorization_model_f048()
    app = next(row for row in current["type_definitions"] if row["type"] == "app")
    assert "can_share" in app["relations"]
    monkeypatch.setitem(schema.RESOURCE_ACTION_SCOPES, "share", schema.RESOURCE_ACTION_SCOPES["share"] - {"app"})
    old = schema.build_authorization_model_f048()
    assert schema.authorization_model_checksum(old) == schema.authorization_model_checksum(current)


@pytest.mark.parametrize("fresh", [False, True])
async def test_default_models_and_existing_grants(session_factory, monkeypatch, fresh):
    value = await _catalog(session_factory, monkeypatch, transform=None if fresh else _legacy_actions)
    await _grants(value, ("viewer", "editor", "manager", "owner"))
    actor = PermissionActor(user_id=7, tenant_id=101)
    runtime = decisions(value)
    rows = await _grant_rows(value)
    tuples = {row for row in value.fga.tuples if row[2].startswith(("permission_grant:", "app:"))}
    writes = len(value.fga.write_calls)
    plan = await value.upgrade.plan()
    assert plan == await value.upgrade.plan()
    assert len(value.fga.write_calls) == writes
    assert plan["share_level"] == 3 and plan["share_active"]
    assert plan["upgrade"] == "hosted-app-share-v1:"
    if fresh:
        assert plan["event"] == "noop" and plan["missing_scopes"] == []
        result = await value.upgrade.verify()
    else:
        assert plan["missing_scopes"] == [["share", "app"]]
        assert plan["impact"]["expansion_count"] == 2 and not plan["impact"]["revocation_count"]
        assert await runtime.check_action(actor, _target(3), "visible")
        with pytest.raises(InvalidCatalogActionError):
            await runtime.check_action(actor, _target(3), "share")
        with pytest.raises(PermissionPublishNotReadyError):
            await value.upgrade.verify()
        result = await value.upgrade.apply(plan_digest=plan["plan_digest"], operator_id=7, idempotency_key="key")
    assert result["event"] == "verified"
    assert result["share_scopes"] == ["app", "assistant", "knowledge_file", "knowledge_space", "workflow"]
    assert [await runtime.check_action(actor, _target(i), "share") for i in range(1, 5)] == [False, False, True, True]
    assert not await runtime.check_action(PermissionActor(user_id=8, tenant_id=101), _target(3), "share")
    assert not await runtime.check_action(PermissionActor(user_id=7, tenant_id=102), _target(3), "share")
    assert await _grant_rows(value) == rows
    assert {row for row in value.fga.tuples if row[2].startswith(("permission_grant:", "app:"))} == tuples
    writes = len(value.fga.write_calls)
    assert await apply(value, key="key") == result == await apply(value, key="other")
    assert len(value.fga.write_calls) == writes


async def test_custom_share_does_not_include_management_and_preserves_legacy_visibility(session_factory, monkeypatch):
    custom = CustomModelSelection(
        "custom-share",
        "Share",
        ("share",),
        visibility_only_resource_types=("app",),
        visibility_level=3,
        retired_use_level_floor=3,
    )
    value = await _catalog(
        session_factory,
        monkeypatch,
        customs=(custom, CustomModelSelection("custom-edit", "Edit", ("edit",))),
        transform=lambda release: _legacy_actions(release, level=2),
        standard_actions={"manager": ("manage_permission",)},
    )
    await _grants(value, ("custom-share", "custom-edit", "manager"))
    before = await value.state.load_snapshot((await value.state.current_release()).id)
    result = await apply(value)
    assert result["share_level"] == 2
    after = await value.state.load_snapshot(result["catalog_release_id"])
    assert _legacy_actions(after.action_release) == before.action_release
    assert before.model_release.models == after.model_release.models
    actor = PermissionActor(user_id=7, tenant_id=101)
    runtime = decisions(value)
    for action in ("visible", "share"):
        assert await runtime.check_action(actor, _target(1), action)
    for action in ("edit", "manage_permission", "delete", "publish", "unpublish"):
        assert not await runtime.check_action(actor, _target(1), action)
    for ident in (2, 3):
        assert not await runtime.check_action(actor, _target(ident), "share")


async def test_share_only_standard_recomputes_app_visibility_with_live_grant(session_factory, monkeypatch):
    value = await _catalog(session_factory, monkeypatch, standard_actions={"viewer": ("share",)})
    await _grants(value, ("viewer",))
    plan = await value.upgrade.plan()
    assert plan["impact"]["expansion_count"] == 1
    assert plan["impact"]["model_changes"][0]["model_key"] == "viewer"
    await value.upgrade.apply(plan_digest=plan["plan_digest"], operator_id=7, idempotency_key="standard")
    assert await decisions(value).check_action(PermissionActor(user_id=7, tenant_id=101), _target(1), "share")


@pytest.mark.parametrize("active,level", [(False, 3), (True, None)])
async def test_disabled_or_unassigned_share_is_stored_but_not_allowed(session_factory, monkeypatch, active, level):
    value = await _catalog(
        session_factory, monkeypatch, transform=lambda release: _legacy_actions(release, active=active, level=level)
    )
    await _grants(value, ("manager",))
    assert (await value.upgrade.plan())["impact"]["expansion_count"] == 0
    result = await apply(value)
    assert "app" in result["share_scopes"] and result["share_active"] is active and result["share_level"] == level
    actor = PermissionActor(user_id=7, tenant_id=101)
    runtime = decisions(value)
    with pytest.raises(InvalidCatalogActionError):
        await runtime.check_action(actor, _target(1), "share")
    assert await runtime.check_action(actor, _target(1), "visible")
    assert (await value.upgrade.plan())["event"] == "noop"


async def test_original_edit_plan_and_publication_key_are_compatible(session_factory, monkeypatch):
    value = await setup_catalog(session_factory, monkeypatch, action_transform=_legacy_actions)
    plan = await value.upgrade.plan()
    assert plan["upgrade"] == "file-folder-edit-v1:"
    assert scopes.publication_key("same") == "file-folder-edit-v1:" + _checksum("same")[:32]
    assert plan["missing_scopes"] == [["edit", "folder"], ["edit", "knowledge_file"]]
    assert plan["edit_active"] and plan["edit_level"] == 2
    digest = _checksum(
        {
            key: plan[key]
            for key in (
                "upgrade",
                "base_release_id",
                "base_checksum",
                "store_id",
                "model_id",
                "model_checksum",
                "action_checksum",
                "model_selection_checksum",
                "impact_checksum",
            )
        }
    )
    assert digest == plan["plan_digest"]
    result = await value.upgrade.apply(plan_digest=digest, operator_id=7, idempotency_key="same")
    assert scopes.EDIT_TYPES <= set(result["edit_scopes"])
    share = scopes.HostedAppShareUpgrade(state=value.state, projector=value.projector)
    with pytest.raises(PermissionVersionConflictError):
        await share.resume(draft_id=result["catalog_release_id"], operator_id=7, idempotency_key="same")
    assert (await share.plan())["missing_scopes"] == [["share", "app"]]


async def test_reconcile_commit_ack_rejects_other_command_key_or_operator(legacy, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(legacy.state, "mark_committed", AsyncMock(side_effect=RuntimeError("lost SQL ack")))
        with pytest.raises(PermissionProjectionFailedError):
            await apply(legacy, key="same")
    row = await legacy.state.release_for_idempotency("hosted-app-share-v1:" + _checksum("same")[:32])
    writes = len(legacy.fga.write_calls)
    for command, key, operator in (
        (legacy.edit_upgrade, "same", 7),
        (legacy.upgrade, "same", 8),
        (legacy.upgrade, "other", 7),
    ):
        with pytest.raises(PermissionVersionConflictError):
            await command.resume(draft_id=row.id, operator_id=operator, idempotency_key=key)
    result = await legacy.upgrade.resume(draft_id=row.id, operator_id=7, idempotency_key="same")
    assert result["catalog_release_id"] == row.id
    assert not any(written for written, _ in legacy.fga.write_calls[writes:])
    for subject in schema.TECHNICAL_MARKER_SUBJECTS:
        legacy.fga.tuples.discard((subject, "active", f"permission_catalog_release:{row.release_key}"))
    with pytest.raises(PermissionPublishNotReadyError):
        await legacy.upgrade.verify()


async def _change_sources(value):
    with bypass_tenant_filter():
        async with value.factory() as session, session.begin():
            await session.execute(
                sa.update(PermissionGrantAssignee).where(PermissionGrantAssignee.tenant_id == 101).values(version=2)
            )


async def test_changed_reference_to_rederived_standard_blocks_publish(session_factory, monkeypatch):
    value = await _catalog(session_factory, monkeypatch, standard_actions={"viewer": ("share",)})
    await _grants(value, ("viewer",))
    stage = value.projector.stage_model_releases

    async def changed(draft):
        await stage(draft)
        # A reference changed without changing app expansion or assignee counts.
        with bypass_tenant_filter():
            async with value.factory() as session, session.begin():
                session.add(
                    PermissionGrant(
                        tenant_id=102,
                        resource_type="workflow",
                        resource_id="2",
                        model_key="viewer",
                        state="ACTIVE",
                        projection_state="CURRENT",
                    )
                )

    monkeypatch.setattr(value.projector, "stage_model_releases", changed)
    current = await value.state.current_release()
    with pytest.raises(PermissionImpactExpiredError):
        await apply(value)
    assert await value.projector.read_active_release_keys() == {current.release_key}


async def test_drift_while_building_cannot_be_resumed_as_a_confirmed_draft(legacy, monkeypatch):
    await _grants(legacy, ("manager",))
    reserve = legacy.state.reserve_draft

    async def changed(**kwargs):
        reservation = await reserve(**kwargs)
        await _change_sources(legacy)
        return reservation

    monkeypatch.setattr(legacy.state, "reserve_draft", changed)
    current = await legacy.state.current_release()
    with pytest.raises(PermissionImpactExpiredError):
        await apply(legacy, key="drift")
    row = await legacy.state.release_for_idempotency("hosted-app-share-v1:" + _checksum("drift")[:32])
    with pytest.raises(PermissionPublishNotReadyError):
        await legacy.upgrade.resume(draft_id=row.id, operator_id=7, idempotency_key="drift")
    assert await legacy.projector.read_active_release_keys() == {current.release_key}


async def test_impact_drift_during_staging_blocks_pointer_switch(legacy, monkeypatch):
    await _grants(legacy, ("manager",))
    stage = legacy.projector.stage_model_releases

    async def changed(draft):
        await stage(draft)
        await _change_sources(legacy)

    monkeypatch.setattr(legacy.projector, "stage_model_releases", changed)
    current = await legacy.state.current_release()
    with pytest.raises(PermissionImpactExpiredError):
        await apply(legacy)
    assert (await legacy.state.current_release()).id == current.id
    assert await legacy.projector.read_active_release_keys() == {current.release_key}


@pytest.mark.parametrize(
    "size,members,refs,tuples",
    [
        (120, 1, 0, 0),
        (240, 1, 0, 0),
        (120, 2, 0, 0),
        (120, 1, 120, 0),
        (120, 1, 240, 0),
        (120, 1, 0, 120),
        (120, 1, 0, 240),
    ],
)
@pytest.mark.parametrize("interrupted", [False, True])
async def test_upgrade_phase_costs(session_factory, monkeypatch, size, members, refs, tuples, interrupted):
    legacy = await _catalog(session_factory, monkeypatch, standard_actions={"viewer": ("share",)} if refs else None)
    await _grants(legacy, ["manager"] * size, members=members)
    if refs:
        with bypass_tenant_filter():
            async with legacy.factory() as session, session.begin():
                session.add_all(
                    [
                        PermissionGrant(
                            tenant_id=102,
                            resource_type="workflow",
                            resource_id=str(i),
                            model_key="viewer",
                            state="ACTIVE",
                            projection_state="CURRENT",
                        )
                        for i in range(refs)
                    ]
                )
    legacy.fga.tuples.update(("user:7", "visible", f"workflow:{i}") for i in range(tuples))
    counts = Counter()
    pages = CatalogImpactRepository.agrant_pages
    sources = CatalogImpactRepository.asource_summaries
    reads = AsyncMock(wraps=legacy.fga.read_tuples)
    monkeypatch.setattr(legacy.fga, "read_tuples", reads)

    async def scan(self, keys):
        async for rows in pages(self, keys):
            assert len(rows) <= BATCH_SIZE
            counts["grants"] += len(rows)
            yield rows

    async def summarize(self, ids):
        assert len(ids) <= BATCH_SIZE
        result = await sources(self, ids)
        counts["sources"] += sum(count for count, _ in result.values())
        return result

    monkeypatch.setattr(CatalogImpactRepository, "agrant_pages", scan)
    monkeypatch.setattr(CatalogImpactRepository, "asource_summaries", summarize)
    async with legacy.factory() as session:
        engine = session.bind.sync_engine

    def sql(*args):
        counts["sql"] += 1

    def transaction(*args):
        counts["transactions"] += 1

    @contextmanager
    def phase(name, scans):
        counts.clear()
        reads.reset_mock()
        writes = len(legacy.fga.write_calls)
        sa.event.listen(engine, "before_cursor_execute", sql)
        sa.event.listen(engine, "begin", transaction)
        tracemalloc.start()
        start = time.monotonic()
        try:
            yield
            counts["seconds"] = round(time.monotonic() - start, 3)
            counts["peak_bytes"] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            sa.event.remove(engine, "before_cursor_execute", sql)
            sa.event.remove(engine, "begin", transaction)
        counts.update(reads=reads.await_count, writes=len(legacy.fga.write_calls) - writes)
        print(
            "SHARE_SCALE="
            + json.dumps(dict(size=size, members=members, refs=refs, tuples=tuples, phase=name, **counts))
        )
        # Changed standards require a second bounded read of their references only.
        assert counts["grants"] == (size + 2 * refs) * scans and counts["sources"] == size * members * scans
        assert counts["reads"] < 60 and counts["writes"] < 8
        assert counts["sql"] < 400 and counts["transactions"] < 90
        assert all(call.kwargs["object"].startswith("permission_") for call in reads.await_args_list)
        if name in {"plan", "stale", "verify", "noop"}:
            assert not counts["writes"] and counts["sql"] < 80

    with phase("plan", 1):
        plan = await legacy.upgrade.plan()
        assert plan["impact"]["resource_count"] == plan["impact"]["grant_count"] == size
        assert plan["impact"]["assignee_count"] == plan["impact"]["expansion_count"] == size * members
    common = {"operator_id": 7, "idempotency_key": "scale"}
    if interrupted:
        await _change_sources(legacy)
        with phase("stale", 1), pytest.raises(PermissionVersionConflictError):
            await legacy.upgrade.apply(plan_digest=plan["plan_digest"], **common)
        assert await legacy.state.release_for_idempotency("hosted-app-share-v1:" + _checksum("scale")[:32]) is None
        plan = await legacy.upgrade.plan()
        with monkeypatch.context() as patch:
            patch.setattr(legacy.projector, "run_model_tests", AsyncMock(side_effect=asyncio.CancelledError()))
            with phase("interrupted", 3), pytest.raises(asyncio.CancelledError):
                await legacy.upgrade.apply(plan_digest=plan["plan_digest"], **common)
        row = await legacy.state.release_for_idempotency("hosted-app-share-v1:" + _checksum("scale")[:32])
        assert row.status == "PROJECTING"
        with phase("resume", 2):
            result = await legacy.upgrade.resume(draft_id=row.id, **common)
    else:
        with phase("apply", 4):
            result = await legacy.upgrade.apply(plan_digest=plan["plan_digest"], **common)
    with phase("verify", 0):
        assert await legacy.upgrade.verify() == result
    with phase("noop", 0):
        assert await apply(legacy, key="noop") == result
