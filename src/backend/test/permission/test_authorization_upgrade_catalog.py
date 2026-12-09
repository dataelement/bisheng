"""Authorization upgrades must publish a Catalog accepted by the real runtime."""

from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from sqlmodel import select

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.openfga.authorization_model_f048 import (
    authorization_model_checksum,
    get_authorization_model_f048,
)
from bisheng.permission.application.catalog_api import OpenFGACatalogProjector, SqlCatalogImpact, SqlCatalogState
from bisheng.permission.application.control_state import SqlPermissionControlState
from bisheng.permission.domain.models import (
    AuthorizationModelRelease,
    PermissionAction,
    PermissionCatalogRelease,
    PermissionGrant,
    PermissionModel,
    PermissionModelAction,
)
from bisheng.permission.domain.services.catalog_policy import derive_action_release
from bisheng.permission.domain.services.model_policy import CustomModelSelection
from scripts import publish_authorization_model_change as cli
from test.permission.test_f048_catalog_runtime import FakeCatalogMarker
from test.permission.test_f048_catalog_runtime import session_factory as session_factory
from test.permission.test_knowledge_edit_scope_upgrade import decisions, resource, setup_catalog


@pytest.fixture
async def legacy(session_factory, monkeypatch, request):
    customs = (
        CustomModelSelection(
            "legacy-floor",
            "Legacy",
            ("download",),
            visibility_only_resource_types=("tool",),
            visibility_level=3,
            retired_use_level_floor=3,
        ),
    )
    missing_types = getattr(request, "param", {"app", "dsh_market_plugin", "dsh_market_workbench"})
    value = await setup_catalog(
        session_factory,
        monkeypatch,
        old=False,
        customs=customs,
        action_transform=lambda release: derive_action_release(
            replace(a, resource_types=a.resource_types - missing_types) for a in release.actions
        ),
    )
    monkeypatch.setattr(cli, "get_async_db_session", session_factory)
    monkeypatch.setattr(cli, "SqlCatalogState", partial(SqlCatalogState, session_factory=session_factory))
    monkeypatch.setattr(cli, "SqlCatalogImpact", partial(SqlCatalogImpact, session_factory=session_factory))
    monkeypatch.setattr(
        cli, "SqlPermissionControlState", partial(SqlPermissionControlState, session_factory=session_factory)
    )
    marker = FakeCatalogMarker()
    marker.initialize = AsyncMock()
    monkeypatch.setattr(cli, "RedisConsistencyMarker", lambda: marker)
    monkeypatch.setattr(
        cli, "OpenFGACatalogProjector", partial(OpenFGACatalogProjector, session_factory=session_factory)
    )
    current = await cli._load_current_release()
    monkeypatch.setattr(
        cli,
        "discover_openfga_runtime",
        AsyncMock(return_value=SimpleNamespace(model_id=current.model_id, model_checksum=current.model_checksum)),
    )
    value.current = current
    value.checksum = authorization_model_checksum(get_authorization_model_f048())
    value.publish = partial(
        cli._publish_catalog_cutover,
        current=current,
        target_client=value.fga,
        target_release_id=current.model_release_id,
        operator_id=7,
        target_checksum=value.checksum,
    )
    value.fga.for_model = lambda model_id: value.fga
    value.fga.close = AsyncMock()
    monkeypatch.setattr(cli, "initialize_app_context", AsyncMock())
    monkeypatch.setattr(cli, "close_app_context", AsyncMock())
    monkeypatch.setattr(cli, "FGAClient", lambda **kwargs: value.fga)
    monkeypatch.setattr(cli, "_find_remote_model_id", AsyncMock(return_value=current.model_id))
    monkeypatch.setattr(cli, "_assert_apply_window", AsyncMock())
    monkeypatch.setattr(cli, "_assert_no_persisted_department_context", AsyncMock())
    monkeypatch.setattr(cli, "load_service_account_resource_markers", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(cli, "load_service_account_catalog_markers", AsyncMock(return_value=frozenset()))
    monkeypatch.setattr(cli, "ensure_service_account_resource_markers", AsyncMock())
    monkeypatch.setattr(cli, "ensure_service_account_catalog_markers", AsyncMock())
    value.args = cli.parse_args(
        [
            "--apply",
            "--confirm-store-id",
            current.store_id,
            "--confirm-target-model-checksum",
            value.checksum,
            "--operator-id",
            "7",
        ]
    )
    value.execute = partial(
        cli.execute,
        value.args,
        live_settings=SimpleNamespace(openfga=SimpleNamespace(api_url="http://unused", timeout=5)),
    )
    return value


async def test_upgrade_publishes_full_catalog_and_preserves_granted_model_choices(legacy):
    # A legacy standard model may have an explicit selection; never replace it
    # with the defaults when the authorization model changes.
    with bypass_tenant_filter():
        async with legacy.factory() as session, session.begin():
            editor = (await session.exec(select(PermissionModel).where(PermissionModel.model_key == "editor"))).one()
            rename = (
                await session.exec(
                    select(PermissionAction).where(
                        PermissionAction.catalog_release_id == legacy.current.catalog_id,
                        PermissionAction.code == "rename",
                    )
                )
            ).one()
            await session.execute(
                sa.delete(PermissionModelAction).where(
                    PermissionModelAction.model_id == editor.id, PermissionModelAction.action_id != rename.id
                )
            )
            session.add(
                PermissionGrant(
                    id=1,
                    tenant_id=101,
                    resource_type="folder",
                    resource_id="1",
                    model_key="manager",
                    state="ACTIVE",
                    projection_state="CURRENT",
                )
            )
    before = await legacy.state.load_snapshot(legacy.current.catalog_id)
    assert await cli._catalog_problems(legacy.checksum)
    release_id = await legacy.publish()
    assert release_id != legacy.current.catalog_id
    current = await SqlPermissionControlState(session_factory=legacy.factory).current_catalog()
    assert current.release_id == release_id
    assert await cli._verify() == cli.EXIT_OK
    after = await legacy.state.load_snapshot(release_id)
    old_models = {m.model_key: m for m in before.model_release.models}
    for model in after.model_release.models:
        assert model.selected_action_codes == old_models[model.model_key].selected_action_codes
    custom = next(m for m in after.model_release.models if m.model_key == "legacy-floor")
    assert custom.retired_use_level_floor == custom.visibility_level == 3
    assert custom.visibility_only_resource_types == ("tool",)
    assert not await cli._catalog_problems(legacy.checksum)
    # A lost caller acknowledgement resumes this publication rather than
    # creating another release or rewriting the resource Grant.
    writes = len(legacy.fga.write_calls)
    assert await legacy.publish() == release_id
    assert len(legacy.fga.write_calls) == writes
    with bypass_tenant_filter():
        async with legacy.factory() as session:
            assert (await session.get(PermissionGrant, 1)).model_key == "manager"


async def test_verify_rejects_action_only_checksum_even_with_matching_model_and_scopes(legacy):
    release_id = await legacy.publish()
    snapshot = await legacy.state.load_snapshot(release_id)
    with bypass_tenant_filter():
        async with legacy.factory() as session, session.begin():
            row = await session.get(PermissionCatalogRelease, release_id)
            row.checksum = snapshot.action_release.checksum
    assert await cli._verify() == cli.EXIT_BLOCKED
    assert await cli._catalog_problems(legacy.checksum)


async def test_verify_rejects_physical_model_discovery_mismatch(legacy, monkeypatch):
    await legacy.publish()
    monkeypatch.setattr(
        cli,
        "discover_openfga_runtime",
        AsyncMock(return_value=SimpleNamespace(model_id="unrelated-newer-model", model_checksum=legacy.checksum)),
    )
    assert await cli._verify() == cli.EXIT_BLOCKED


async def test_matching_model_with_missing_scopes_and_corrupt_catalog_is_repaired_not_skipped(legacy):
    assert await legacy.execute() == cli.EXIT_OK
    first = await legacy.state.current_release()
    assert first.id != legacy.current.catalog_id
    assert await legacy.execute() == cli.EXIT_OK
    assert (await legacy.state.current_release()).id == first.id
    with bypass_tenant_filter():
        async with legacy.factory() as session, session.begin():
            row = await session.get(PermissionCatalogRelease, first.id)
            row.checksum = (await legacy.state.load_snapshot(first.id)).action_release.checksum
    assert await legacy.execute() == cli.EXIT_OK
    repaired = await legacy.state.current_release()
    assert repaired.id != first.id
    assert await cli._verify() == cli.EXIT_OK


@pytest.mark.parametrize("legacy", [{"dsh_market_plugin", "dsh_market_workbench"}], indirect=True)
async def test_existing_app_scopes_do_not_hide_missing_market_types(legacy):
    if "dsh_market_plugin" not in set().union(*cli.ACTION_RESOURCE_SCOPES.values()):
        pytest.skip("Market types are shipped on feat/3.2.0-alpha1")
    assert await cli._catalog_problems(legacy.checksum)
    assert await legacy.execute() == cli.EXIT_OK
    assert not await cli._catalog_problems(legacy.checksum)


async def test_ordinary_viewer_stays_denied_and_editor_stays_allowed(legacy):
    from bisheng.permission.domain.services.permission_action_service import PermissionActor

    actor = PermissionActor(user_id=7, tenant_id=101)
    target = await resource(legacy, model="viewer")
    runtime = decisions(legacy)
    assert not await runtime.check_action(actor, target, "edit")
    await legacy.execute()
    assert not await runtime.check_action(actor, target, "edit")
    editor_target = await resource(legacy, ident="202", model="editor")
    assert await runtime.check_action(actor, editor_target, "edit")


async def test_changed_authorization_model_is_bound_by_full_catalog_publication(legacy, monkeypatch):
    from bisheng.core.openfga.authorization_model_f048 import required_relations_checksum

    source_id = legacy.current.model_id
    source_checksum = "a" * 64
    with bypass_tenant_filter():
        async with legacy.factory() as session, session.begin():
            old = await session.get(AuthorizationModelRelease, legacy.current.model_release_id)
            old.model_checksum = source_checksum
            session.add(
                AuthorizationModelRelease(
                    environment="test",
                    store_id=legacy.current.store_id,
                    model_id="new-model",
                    model_version="test-target",
                    predecessor_model_id=source_id,
                    model_checksum=legacy.checksum,
                    required_relations_checksum=required_relations_checksum(get_authorization_model_f048()),
                    openfga_version="test",
                    status="STAGED",
                )
            )

    async def discover(*args, **kwargs):
        if kwargs.get("required_model_id") == source_id:
            return SimpleNamespace(model_id=source_id, model_checksum=source_checksum)
        return SimpleNamespace(model_id="new-model", model_checksum=legacy.checksum)

    def for_model(model_id):
        legacy.fga.model_id = model_id
        return legacy.fga

    legacy.fga.for_model = for_model
    monkeypatch.setattr(cli, "discover_openfga_runtime", discover)
    monkeypatch.setattr(cli, "_find_remote_model_id", AsyncMock(return_value="new-model"))
    assert await legacy.execute() == cli.EXIT_OK
    final = await cli._load_current_release()
    assert final.model_id == "new-model"
    assert final.catalog_id != legacy.current.catalog_id
    with bypass_tenant_filter():
        async with legacy.factory() as session:
            old = await session.get(AuthorizationModelRelease, legacy.current.model_release_id)
            assert old.status == "RETIRED"
    assert await cli._verify() == cli.EXIT_OK


async def test_cancelled_catalog_publication_resumes_only_its_own_fenced_draft(legacy, monkeypatch):
    import asyncio

    stage = OpenFGACatalogProjector.stage_model_releases

    async def interrupted(*args):
        raise asyncio.CancelledError()

    monkeypatch.setattr(OpenFGACatalogProjector, "stage_model_releases", interrupted)
    with pytest.raises(asyncio.CancelledError):
        await legacy.execute()
    current = await cli._load_current_release()
    assert current.write_fenced
    with pytest.raises(cli.AuthorizationModelPublishBlockedError):
        await cli._check_catalog_fence(current, target_checksum=legacy.checksum, operator_id=8)
    monkeypatch.setattr(OpenFGACatalogProjector, "stage_model_releases", stage)
    assert await legacy.execute() == cli.EXIT_OK
    assert await cli._verify() == cli.EXIT_OK


@pytest.mark.parametrize("size", [200, 400])
async def test_catalog_upgrade_cost_and_noop_with_existing_grants(legacy, monkeypatch, size):
    import json
    import time
    import tracemalloc

    from bisheng.permission.domain.repositories.catalog_impact_repository import CatalogImpactRepository

    rows = 0
    statements = []
    original = CatalogImpactRepository.agrant_pages

    async def pages(self, keys):
        nonlocal rows
        async for batch in original(self, keys):
            assert len(batch) <= 200
            rows += len(batch)
            yield batch

    monkeypatch.setattr(CatalogImpactRepository, "agrant_pages", pages)
    async with legacy.factory() as session:
        engine = session.bind.sync_engine

    def sql(*args):
        statements.append(args[2])

    with bypass_tenant_filter():
        async with legacy.factory() as session, session.begin():
            session.add_all(
                [
                    PermissionGrant(
                        id=i,
                        tenant_id=101 + i % 2,
                        resource_type="folder",
                        resource_id=str(i),
                        model_key="manager",
                        state="ACTIVE",
                        projection_state="CURRENT",
                    )
                    for i in range(1, size + 1)
                ]
            )
    sa.event.listen(engine, "before_cursor_execute", sql)
    tracemalloc.start()
    start = time.monotonic()
    try:
        assert await legacy.execute() == cli.EXIT_OK
        scanned, writes = rows, len(legacy.fga.write_calls)
        assert scanned == size * 3  # Build and both pre-commit impact checks.
        assert await legacy.execute() == cli.EXIT_OK
        assert (rows, len(legacy.fga.write_calls)) == (scanned, writes)
        print(
            "AUTH_UPGRADE_SCALE="
            + json.dumps(
                {
                    "size": size,
                    "sql_calls": len(statements),
                    "scanned": rows,
                    "writes": writes,
                    "peak_bytes": tracemalloc.get_traced_memory()[1],
                    "seconds": time.monotonic() - start,
                }
            )
        )
    finally:
        tracemalloc.stop()
        sa.event.remove(engine, "before_cursor_execute", sql)


def test_new_market_types_get_code_scopes_without_expanding_known_resource_types(monkeypatch):
    from bisheng.permission.migration.f048_model_mapper import build_initial_action_release

    market = {"dsh_market_plugin", "dsh_market_workbench"}
    actions = tuple(
        replace(a, resource_types=a.resource_types - market) for a in build_initial_action_release().actions
    )
    policy = {
        code: types | (market if code in {"delete", "manage_permission", "publish", "unpublish"} else set())
        for code, types in cli.ACTION_RESOURCE_SCOPES.items()
    }
    monkeypatch.setattr(cli, "ACTION_RESOURCE_SCOPES", policy)
    narrowed = tuple(
        replace(a, resource_types=a.resource_types - {"app"}) if a.code == "publish" else a for a in actions
    )
    target = cli._target_actions(narrowed)
    for old, new in zip(narrowed, target, strict=True):
        assert new.resource_types - market == old.resource_types
    assert market <= next(a.resource_types for a in target if a.code == "publish")
