"""Real SQL paging and bounded loaded-row F048 checks for unified lists."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.cursor import decode_cursor, encode_cursor
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge import KnowledgeCPError
from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
from bisheng.common.errcode.permission import PermissionDeniedError, PermissionEnumerationIncompleteError
from bisheng.core.context.tenant import bypass_tenant_filter, management_tenant_scope, tenant_execution_scope
from bisheng.core.database import tenant_filter
from bisheng.core.database.tenant_filter import register_tenant_filter_events
from bisheng.knowledge.domain.models.knowledge import Knowledge
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.repositories.knowledge_space_listing_repository import KnowledgeSpaceListingRepository
from bisheng.knowledge.domain.services.knowledge_permission_service import (
    F048KnowledgeContainerPermissionAdapter,
    KnowledgeContainerDaoPermissionLoader,
)
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService
from bisheng.permission.application import business_authorization
from bisheng.permission.application.control_state import PermissionResourceSnapshot
from bisheng.permission.application.data_scope import DATA_SCOPE_PERSONAL
from bisheng.permission.application.identity import reset_current_permission_actor, set_current_permission_actor
from bisheng.permission.application.runtime import F048PermissionRuntime
from bisheng.permission.domain.services.permission_action_service import F048PermissionService, PermissionActor
from bisheng.user.domain.models.user import UserDao


@pytest.fixture
def concrete_tenant(tenant_context):
    tenant_context(101)


@pytest.fixture
async def catalog(concrete_tenant, monkeypatch):
    from bisheng.knowledge.domain.services.knowledge_space_service import DepartmentKnowledgeSpaceDao

    monkeypatch.setattr(DepartmentKnowledgeSpaceDao, "aget_by_space_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(UserDao, "aget_user_by_ids", AsyncMock(return_value=[]))
    register_tenant_filter_events()
    # Other native-SQL fixtures narrow discovery during the first global
    # registration; pin this fixture's real model even in a combined selection.
    monkeypatch.setattr(
        tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | {"knowledge", "knowledgefile"}
    )
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    metadata = sa.MetaData()
    table = Knowledge.__table__.to_metadata(metadata)
    KnowledgeFile.__table__.to_metadata(metadata)
    # Old installations may still contain NULL times; do not mutate shared ORM metadata.
    table.c.update_time.nullable = True
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    facts = SimpleNamespace(open_sessions=0, allowed=set(), checked=[], snapshots=[], queries=[])

    @sa.event.listens_for(engine.sync_engine, "before_cursor_execute")
    def query_seen(_connection, _cursor, statement, parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            facts.queries.append((statement, parameters))

    @asynccontextmanager
    async def sessions():
        facts.open_sessions += 1
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                yield session
        finally:
            facts.open_sessions -= 1

    async def seed(rows, null_ids=()):
        async with sessions() as session:
            with bypass_tenant_filter():
                session.add_all(rows)
                await session.flush()
                if null_ids:
                    await session.exec(
                        sa.update(Knowledge)
                        .where(Knowledge.tenant_id == 101, Knowledge.id.in_(null_ids))
                        .values(update_time=None)
                    )
                await session.commit()

    async def snapshots(keys):
        assert facts.open_sessions == 0
        facts.snapshots.append(keys)
        return {key: PermissionResourceSnapshot(*key, 3, "ctx3", "CUSTOM", None, None, "READY") for key in keys}

    async def check(actor, targets, action):
        assert facts.open_sessions == 0 and action == "visible"
        facts.checked.append(tuple(int(target.resource_id) for target in targets))
        return tuple(int(target.resource_id) in facts.allowed for target in targets)

    runtime = SimpleNamespace(
        batch_check_actions=AsyncMock(side_effect=check),
        list_visible_objects=AsyncMock(side_effect=AssertionError("ordinary list must not enumerate all FGA IDs")),
    )
    monkeypatch.setattr(business_authorization, "get_f048_runtime", AsyncMock(return_value=runtime))
    adapter = F048KnowledgeContainerPermissionAdapter(
        loader=KnowledgeContainerDaoPermissionLoader(
            SimpleNamespace(get_permission_snapshots=AsyncMock(side_effect=snapshots))
        ),
        permission=SimpleNamespace(),
    )
    repository = KnowledgeSpaceListingRepository(session_factory=sessions)
    service = KnowledgeSpaceService(
        None,
        SimpleNamespace(user_id=7, tenant_id=101),
        f048_permission_adapter=adapter,
        space_listing_repository=repository,
    )
    service._permission_actor = AsyncMock(return_value=PermissionActor(user_id=7, current_tenant_id=101))
    try:
        yield SimpleNamespace(
            **vars(facts), facts=facts, seed=seed, repository=repository, service=service, runtime=runtime
        )
    finally:
        await engine.dispose()


def row(ident, *, tenant=101, kind=3, timestamp=None, name=None):
    return Knowledge(
        id=ident,
        tenant_id=tenant,
        user_id=99,
        name=name or f"space {ident}",
        type=kind,
        update_time=timestamp or datetime(2026, 11, 6),
        state=3 if ident % 2 else 0,
    )


async def test_candidate_seek_keeps_equal_times_and_legacy_nulls_in_one_stable_tenant_order(catalog):
    await catalog.seed([row(ident) for ident in range(1, 6)] + [row(6, tenant=202), row(7, kind=1)], null_ids=[4, 5])
    found = []
    after = None
    for _ in range(5):
        batch = await catalog.repository.alist_candidates(keyword=None, after=after, limit=2)
        if not batch:
            break
        found.extend(item.id for item in batch)
        after = (batch[-1].update_time, batch[-1].id)
    assert found == [3, 2, 1, 5, 4]


async def test_ordinary_pages_do_not_skip_unconsumed_rows_or_infer_space_visibility_from_other_grants(catalog):
    await catalog.seed([row(ident) for ident in range(1, 9)] + [row(20, tenant=202), row(21, kind=0)], null_ids=[1, 2])
    catalog.facts.allowed.update({1, 3, 5, 7, 20, 21})
    found, cursor = [], None
    for _ in range(10):
        page = await catalog.service.list_visible_spaces(page_size=2, cursor=cursor)
        assert "total" not in page.model_dump()
        found.extend(item.id for item in page.data)
        if not page.has_more:
            assert page.next_cursor is None
            break
        assert page.next_cursor and page.next_cursor != cursor
        cursor = page.next_cursor
    else:
        pytest.fail("ordinary cursor did not terminate")
    assert found == [7, 5, 3, 1]
    assert all(set(batch) <= set(range(1, 9)) for batch in catalog.facts.checked)
    catalog.runtime.list_visible_objects.assert_not_awaited()


async def test_all_denied_budget_page_can_be_empty_and_resume_after_last_consumed_candidate(catalog):
    await catalog.seed([row(ident) for ident in range(1, 1202)])
    catalog.facts.allowed.add(1)
    first = await catalog.service.list_visible_spaces(page_size=20)
    assert first.data == [] and first.has_more and first.next_cursor
    assert len(catalog.facts.checked) == 10
    assert sum(map(len, catalog.facts.checked)) == 1000
    assert all(len(batch) <= 100 for batch in catalog.facts.checked)
    second = await catalog.service.list_visible_spaces(page_size=20, cursor=first.next_cursor)
    assert [item.id for item in second.data] == [1] and not second.has_more
    assert [value for batch in catalog.facts.checked for value in batch] == list(range(1201, 0, -1))


async def test_cursor_is_bound_to_original_identity_tenant_and_filters(catalog):
    await catalog.seed([row(ident, name="matched") for ident in range(1, 4)])
    catalog.facts.allowed.update({1, 2, 3})
    first = await catalog.service.list_visible_spaces(keyword="matched", page_size=1)
    for options in [{"keyword": "other"}, {"keyword": "matched"}]:
        if options["keyword"] == "matched":
            catalog.service._permission_actor.return_value = PermissionActor(user_id=8, current_tenant_id=101)
        with pytest.raises(KnowledgeSpaceInvalidCursorError):
            await catalog.service.list_visible_spaces(page_size=1, cursor=first.next_cursor, **options)
    catalog.service._permission_actor.return_value = PermissionActor(user_id=7, current_tenant_id=202)
    with management_tenant_scope(202), pytest.raises(KnowledgeSpaceInvalidCursorError):
        await catalog.service.list_visible_spaces(keyword="matched", page_size=1, cursor=first.next_cursor)


@pytest.mark.parametrize(
    "cursor",
    ["broken", "W10", encode_cursor([None, 0], context="wrong"), encode_cursor(["broken", 1], context="wrong")],
)
async def test_bad_cursor_never_scans_candidates(catalog, cursor):
    catalog.repository.alist_candidates = AsyncMock(side_effect=AssertionError("invalid cursor must not scan SQL"))
    with pytest.raises(KnowledgeSpaceInvalidCursorError):
        await catalog.service.list_visible_spaces(cursor=cursor)
    catalog.repository.alist_candidates.assert_not_awaited()


async def test_same_context_malformed_cursor_keys_are_rejected(catalog):
    await catalog.seed([row(1), row(2)])
    catalog.facts.allowed.update({1, 2})
    first = await catalog.service.list_visible_spaces(page_size=1)
    import base64
    import json

    payload = json.loads(base64.urlsafe_b64decode(first.next_cursor + "=" * (-len(first.next_cursor) % 4)))
    for key in [[None, True], ["not-a-time", 1], [None, -1], [None, "2"]]:
        bad = encode_cursor(key, context=payload["s"])
        with pytest.raises(KnowledgeSpaceInvalidCursorError):
            await catalog.service.list_visible_spaces(page_size=1, cursor=bad)
    assert decode_cursor(first.next_cursor, expected_key_len=2, expected_context=payload["s"])


async def test_navigation_search_classifies_only_authorized_hits(catalog, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_space_service as service

    await catalog.seed([row(1), row(2), row(3)])
    catalog.facts.allowed.update({1, 2})
    bindings = AsyncMock(return_value=[SimpleNamespace(space_id=1)])
    monkeypatch.setattr(service.DepartmentKnowledgeSpaceDao, "aget_by_space_ids", bindings)
    monkeypatch.setattr(service.KnowledgeSpaceUserPinDao, "list_pinned_space_ids", AsyncMock(return_value={2, 3}))
    visible = await catalog.service.list_visible_spaces(keyword="space")
    result = await catalog.service.decorate_navigation_search(visible)
    bindings.assert_awaited_once_with([2, 1])
    assert [(r["id"], r["space_kind"], r["is_pinned"]) for r in result["data"]] == [
        (2, "normal", True),
        (1, "department", False),
    ]


def joined_runtime(monkeypatch, ids):
    client = SimpleNamespace(visible_context_key=AsyncMock(return_value=()))
    marker = SimpleNamespace(consistency_for=AsyncMock(return_value=None), window_seconds=35)
    decision = SimpleNamespace(list_visible_objects=AsyncMock(return_value=SimpleNamespace(object_ids=ids)))
    runtime = F048PermissionRuntime(
        client=client,
        marker=marker,
        decision=decision,
        state=None,
        projection=None,
        sources=None,
        owner=None,
        grants=None,
        modes=None,
        explain=None,
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.get_f048_runtime", AsyncMock(return_value=runtime)
    )
    return runtime, decision.list_visible_objects, marker, client


async def test_department_batches_keep_tenant_kind_and_actor_rules(catalog, monkeypatch):
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.get_async_db_session", catalog.repository._session_factory
    )
    await catalog.seed([row(i) for i in range(1, 502)] + [row(502, tenant=202), row(503, kind=1)])
    catalog.allowed.update({1, 501, 502, 503})
    ids = list(range(1, 505))
    service = catalog.service
    catalog.queries.clear()
    assert await service.visible_department_ids(ids) == [1, 501]
    assert len(catalog.queries) == 2
    assert [len(batch) for batch in catalog.snapshots] == [500, 1]
    assert [len(batch) for batch in catalog.checked] == [100] * 5 + [1]
    catalog.checked.clear()
    service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, tenant_admin_tenant_ids=frozenset({101})
    )
    assert await service.visible_department_ids([1, 2, 502, 503]) == [1, 2]
    assert catalog.checked == []
    service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, super_admin=True, data_scope=DATA_SCOPE_PERSONAL
    )
    assert await service.visible_department_ids([1, 2]) == [1]
    assert catalog.checked == [(1, 2)]
    service._permission_actor.return_value = PermissionActor(user_id=7, current_tenant_id=101, super_admin=True)
    service._batch_actions = AsyncMock(return_value={"2": {"visible"}})
    assert await service.visible_department_ids([1, 2]) == [2]
    service._batch_actions.assert_awaited_once_with("knowledge_space", [1, 2], ("visible",))


async def test_department_copy_readiness_and_auth_failures_are_not_silently_allowed(catalog, monkeypatch):
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.get_async_db_session", catalog.repository._session_factory
    )
    copying = row(2)
    copying.copy_source_id = 1
    await catalog.seed([row(1), copying])
    with pytest.raises(KnowledgeCPError):
        await catalog.service.visible_department_ids([2])
    catalog.runtime.batch_check_actions.side_effect = PermissionDeniedError()
    with pytest.raises(PermissionDeniedError):
        await catalog.service.visible_department_ids([1])
    with management_tenant_scope(202):
        assert await catalog.service.visible_department_ids([1]) == []


@pytest.mark.parametrize("page_size", [2, 50])
async def test_joined_continuation_rechecks_personal_grants_and_repages_after_revoke(catalog, monkeypatch, page_size):
    from bisheng.knowledge.domain.services import knowledge_space_service as service

    async with catalog.repository._session_factory() as session:
        await session.exec(
            sa.text(
                "CREATE TABLE department_knowledge_space(id INTEGER PRIMARY KEY, tenant_id INTEGER, space_id INTEGER)"
            )
        )
        await session.commit()
    total = 2 * page_size + 3
    ordered = [1, *range(total, 1, -1)]
    spaces = [row(i) for i in ordered]
    for item in spaces:
        item.state = 1
    await catalog.seed(spaces)
    monkeypatch.setattr(service.KnowledgeSpaceUserPinDao, "list_pinned_space_ids", AsyncMock(return_value={1}))
    monkeypatch.setattr(service.KnowledgeSpaceService, "_space_creator_avatars", AsyncMock(return_value={}))
    ids = tuple(map(str, range(1, 1002)))
    _, enumerate_ids, marker, _ = joined_runtime(monkeypatch, ids)
    catalog.service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, tenant_admin_tenant_ids=frozenset({101})
    )
    catalog.allowed.update(ordered)
    page = catalog.service.navigation_page
    first = await page("joined", "update_time", 1, page_size)
    assert [item["id"] for item in first.data] == ordered[:page_size]
    second = await page("joined", "update_time", 2, page_size)
    assert [item["id"] for item in second.data] == ordered[page_size : 2 * page_size]
    assert enumerate_ids.await_count == 1 and catalog.checked == [tuple(ordered[page_size : 2 * page_size])]
    revoked = ordered[page_size]
    catalog.allowed.remove(revoked)
    enumerate_ids.return_value = SimpleNamespace(object_ids=tuple(i for i in ids if i != str(revoked)))
    changed = await page("joined", "update_time", 2, page_size)
    assert changed.total == total - 1
    assert [item["id"] for item in changed.data] == ordered[page_size + 1 : 2 * page_size + 1]
    assert enumerate_ids.await_count == 2
    catalog.allowed.add(revoked)
    marker.consistency_for.return_value = "HIGHER_CONSISTENCY"
    enumerate_ids.return_value = SimpleNamespace(object_ids=ids)
    granted = await page("joined", "update_time", 2, page_size)
    assert granted.total == total and [item["id"] for item in granted.data] == ordered[page_size : 2 * page_size]
    empty = await page("joined", "update_time", 5, page_size)
    assert empty.total == total and not empty.data
    enumerate_ids.side_effect = PermissionEnumerationIncompleteError()
    with pytest.raises(PermissionEnumerationIncompleteError):
        await page("joined", "update_time", 2, page_size)


async def test_joined_hint_is_bounded_by_actor_context_marker_and_fixed_expiry(monkeypatch):
    ids = tuple(map(str, range(1, 5001)))
    runtime, enumerate_ids, marker, client = joined_runtime(monkeypatch, ids)
    actor = PermissionActor(user_id=7, current_tenant_id=101)
    now = 0
    monkeypatch.setattr("bisheng.permission.application.runtime.monotonic", lambda: now)

    async def reused(subject=actor, page=2):
        result, hit = await runtime.visible_page_candidates(
            subject, resource_type="knowledge_space", max_results=5000, page=page, page_size=200
        )
        assert result == ids
        return hit

    assert not await reused(page=1)
    now = 9
    assert await reused()
    now = 11
    assert not await reused()
    assert not await reused(PermissionActor(user_id=7, current_tenant_id=202))
    assert not await reused(PermissionActor(user_id=8, current_tenant_id=101))
    client.visible_context_key.return_value = (("subtree_member", "department:3"),)
    assert not await reused()
    assert not await reused(page=1)
    marker.consistency_for.side_effect = RuntimeError("Redis unavailable")
    assert not await reused()
    marker.consistency_for.side_effect = None
    for other in (
        PermissionActor(user_id=7, current_tenant_id=101, data_scope=DATA_SCOPE_PERSONAL),
        PermissionActor(subject_type="service_account", subject_id=7, tenant_id=101),
    ):
        assert not await reused(other, 1)
        assert not await reused(other)
    enumerate_ids.return_value = SimpleNamespace(object_ids=ids[:600])
    await runtime.visible_page_candidates(
        actor, resource_type="knowledge_space", max_results=5000, page=1, page_size=200
    )
    assert not (
        await runtime.visible_page_candidates(
            actor, resource_type="knowledge_space", max_results=5000, page=2, page_size=200
        )
    )[1]


@pytest.mark.parametrize("page_size", [50, 200])
async def test_navigation_pages_filter_permissions_and_sort_pins_before_paging(catalog, monkeypatch, page_size):
    from bisheng.knowledge.domain.services import knowledge_space_service as service

    async with catalog.repository._session_factory() as session:
        await session.exec(
            sa.text(
                "CREATE TABLE department_knowledge_space (id INTEGER PRIMARY KEY, tenant_id INTEGER, space_id INTEGER)"
            )
        )
        await session.exec(sa.text("INSERT INTO department_knowledge_space VALUES (1, 101, 1), (2, 101, 2)"))
        await session.commit()
    rows = [row(i) for i in range(1, 205)] + [row(205, tenant=202)]
    for space in rows:
        space.state = 1
    rows[2].user_id = 7
    await catalog.seed(rows)
    monkeypatch.setattr(
        service.DepartmentKnowledgeSpaceDao,
        "aget_all",
        AsyncMock(
            return_value=[
                SimpleNamespace(space_id=1),
                SimpleNamespace(space_id=2),
            ]
        ),
    )
    monkeypatch.setattr(
        service.SpaceChannelMemberDao,
        "async_get_user_created_members",
        AsyncMock(return_value=[SimpleNamespace(business_id=i, user_role=None) for i in (1, 3, 205)]),
    )
    monkeypatch.setattr(service.KnowledgeSpaceUserPinDao, "list_pinned_space_ids", AsyncMock(return_value={4}))
    monkeypatch.setattr(service.KnowledgeSpaceService, "_space_creator_avatars", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.get_async_db_session", catalog.repository._session_factory
    )
    catalog.allowed.add(1)
    joined_runtime(monkeypatch, tuple(str(i) for i in range(1, 206)))
    department = await catalog.service.navigation_page("department", "update_time", 1, page_size)
    mine = await catalog.service.navigation_page("created", "update_time", 1, page_size)
    assert [item["id"] for item in department.data] == [1]
    assert [item["id"] for item in mine.data] == [3]
    expected = [4, *range(204, 4, -1)]
    for offset in range(0, len(expected), page_size):
        joined = await catalog.service.navigation_page("joined", "update_time", offset // page_size + 1, page_size)
        assert joined.total == len(expected)
        assert [item["id"] for item in joined.data] == expected[offset : offset + page_size]
        assert all(item["is_pinned"] == (item["id"] == 4) for item in joined.data)
        assert all(item["has_child_folders"] is False for item in joined.data)
    assert all(item["has_child_folders"] is False for item in department.data + mine.data)


async def test_admin_space_kind_filters_before_count_and_paging(catalog):
    async with catalog.repository._session_factory() as session:
        await session.exec(
            sa.text(
                "CREATE TABLE department_knowledge_space (id INTEGER PRIMARY KEY, tenant_id INTEGER, space_id INTEGER)"
            )
        )
        await session.exec(sa.text("INSERT INTO department_knowledge_space VALUES (1, 101, 2)"))
        await session.commit()
    await catalog.seed([row(1, name="B"), row(2), row(3, name="A"), row(4, tenant=202)])
    catalog.service._permission_actor.return_value = PermissionActor(user_id=7, current_tenant_id=101, super_admin=True)
    with management_tenant_scope(101):
        departments = await catalog.service.list_admin_spaces(space_kind="department", page_size=1)
        personal = await catalog.service.list_admin_spaces(space_kind="normal", page_size=1, page=2, order_by="name")
    assert departments.total == 1 and [(r.id, r.space_kind) for r in departments.data] == [(2, "department")]
    assert personal.total == 2 and [(r.id, r.space_kind) for r in personal.data] == [(1, "normal")]


async def test_admin_total_is_sql_filtered_and_is_not_a_visible_or_pinned_subset(catalog):
    await catalog.seed(
        [row(ident, name="matched") for ident in range(1, 6)]
        + [row(6, name="other"), row(7, tenant=202, name="matched"), row(8, kind=1, name="matched")]
    )
    catalog.service._permission_actor.return_value = PermissionActor(user_id=7, current_tenant_id=101, super_admin=True)
    with management_tenant_scope(101):
        page = await catalog.service.list_admin_spaces(keyword="matched", page=2, page_size=2)
    assert page.total == 5 and [item.id for item in page.data] == [3, 2]
    assert not catalog.facts.checked


async def test_permission_failure_does_not_turn_partial_scan_into_a_success_page(catalog):
    await catalog.seed([row(1)])
    catalog.runtime.batch_check_actions.side_effect = RuntimeError("permission transport unavailable")
    with pytest.raises(RuntimeError, match="permission transport unavailable"):
        await catalog.service.list_visible_spaces()


@pytest.mark.parametrize("keyword", ["%", "_", "/", "PoLiCy%_/"])
async def test_name_only_sql_matches_literal_name_and_keeps_original_keyword_search(catalog, keyword):
    description_only = row(4, name="unrelated")
    description_only.description = "POLICY%_/"
    await catalog.seed(
        [
            row(1, name="Policy%_/"),
            row(2, name="PolicyXYZ"),
            row(3, name="prefix POLICY%_/ suffix"),
            description_only,
            row(5, tenant=202, name="Policy%_/"),
            row(6, kind=1, name="Policy%_/"),
            row(7, kind=0, name="Policy%_/"),
        ]
    )
    found, after = [], None
    for _ in range(3):
        batch = await catalog.repository.alist_candidates(keyword=keyword, name_only=True, after=after, limit=1)
        found.extend(item.id for item in batch)
        if not batch:
            break
        after = (batch[-1].update_time, batch[-1].id)
    assert found == [3, 1]
    original = await catalog.repository.alist_candidates(keyword="Policy", limit=100)
    assert [item.id for item in original] == [4, 3, 2, 1]
    assert all("LIMIT" in sql.upper() for sql, _ in catalog.facts.queries)


async def test_name_only_service_trims_name_and_binds_mode_in_both_cursor_directions(catalog):
    await catalog.seed([row(1, name="Policy"), row(2, name="POLICY")])
    catalog.facts.allowed.update({1, 2})
    names = await catalog.service.list_visible_spaces(keyword="  policy  ", name_only=True, page_size=1)
    assert [item.id for item in names.data] == [2] and names.has_more
    ordinary = await catalog.service.list_visible_spaces(keyword="policy", page_size=1)
    for options in [{"cursor": names.next_cursor}, {"cursor": ordinary.next_cursor, "name_only": True}]:
        with pytest.raises(KnowledgeSpaceInvalidCursorError):
            await catalog.service.list_visible_spaces(keyword="policy", page_size=1, **options)
    last = await catalog.service.list_visible_spaces(
        keyword="policy", name_only=True, page_size=1, cursor=names.next_cursor
    )
    assert [item.id for item in last.data] == [1] and not last.has_more


async def test_name_only_real_sql_eof_probe_does_not_count_description_matches(catalog, monkeypatch):
    description_only = row(1, name="other")
    description_only.description = "policy"
    await catalog.seed([description_only] + [row(ident, name="Policy") for ident in range(2, 102)])
    catalog.facts.allowed.update(range(1, 102))
    original = catalog.repository.alist_candidates
    calls = []

    async def candidates(**options):
        calls.append(options)
        return await original(**options)

    monkeypatch.setattr(catalog.repository, "alist_candidates", candidates)
    page = await catalog.service.list_visible_spaces(keyword="policy", name_only=True, page_size=100)
    assert [item.id for item in page.data] == list(range(101, 1, -1))
    assert not page.has_more and page.next_cursor is None
    assert [call["limit"] for call in calls] == [100, 1]
    assert all(call["name_only"] is True for call in calls)
    assert len(catalog.facts.queries) == 3  # two bounded candidates plus one final-page abnormal marker query
    assert sum(map(len, catalog.facts.checked)) == 100


async def test_name_only_sparse_sql_budget_resumes_after_1000_matching_candidates(catalog):
    description_rows = [row(ident, name="other") for ident in range(1202, 1503)]
    for item in description_rows:
        item.description = "policy"
    await catalog.seed([row(ident, name="Policy") for ident in range(1, 1202)] + description_rows)
    catalog.facts.allowed.add(1)
    first = await catalog.service.list_visible_spaces(keyword="policy", name_only=True, page_size=20)
    assert first.data == [] and first.has_more and first.next_cursor
    assert sum(map(len, catalog.facts.checked)) == 1000
    assert len(catalog.facts.queries) == 11  # ten <=100-row candidates and one unconsumed EOF probe
    assert all("LIMIT" in sql.upper() for sql, _ in catalog.facts.queries)
    second = await catalog.service.list_visible_spaces(
        keyword="policy", name_only=True, page_size=20, cursor=first.next_cursor
    )
    assert [item.id for item in second.data] == [1] and not second.has_more
    assert [ident for batch in catalog.facts.checked for ident in batch] == list(range(1201, 0, -1))
    catalog.runtime.list_visible_objects.assert_not_awaited()


async def test_real_root_super_uses_existing_business_shortcut_after_selected_tenant_target_validation(
    catalog, monkeypatch
):
    invalid = row(5)
    invalid.state = -1
    await catalog.seed([row(1), row(2), row(3, tenant=1), row(4, tenant=202), invalid, row(6)])
    snapshots = catalog.service.f048_permission_adapter._loader._versions.get_permission_snapshots
    original_snapshots = snapshots.side_effect

    async def missing_snapshot(keys):
        return {key: value for key, value in (await original_snapshots(keys)).items() if key[2] != "6"}

    snapshots.side_effect = missing_snapshot
    original = UserPayload(user_id=7, tenant_id=1, user_role=[], is_global_super=True)
    service = KnowledgeSpaceService(
        None,
        original,
        f048_permission_adapter=catalog.service.f048_permission_adapter,
        space_listing_repository=catalog.repository,
    )
    # Exercise management-target validation against this fixture's database.
    from bisheng.permission.application.resource_authorization import (
        BoundResourceAuthorizationPort,
        ResourceAuthorizationRegistry,
    )

    registry = ResourceAuthorizationRegistry()
    registry.register(
        "knowledge_space",
        BoundResourceAuthorizationPort(resource_type="knowledge_space", adapter=service.f048_permission_adapter),
    )
    monkeypatch.setattr(business_authorization, "get_f048_resource_registry", AsyncMock(return_value=registry))
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.get_async_db_session", catalog.repository._session_factory
    )
    business_actions = AsyncMock(wraps=service._batch_actions)
    monkeypatch.setattr(service, "_batch_actions", business_actions)
    fga = SimpleNamespace(batch_check=AsyncMock(return_value=[]))
    decision = F048PermissionService(
        catalog=SimpleNamespace(ensure_runtime_ready=AsyncMock()),
        scope_fence=SimpleNamespace(ensure_readable=AsyncMock()),
        marker=SimpleNamespace(consistency_for=AsyncMock()),
        fga=fga,
        list_policy=SimpleNamespace(),
    )
    runtime = AsyncMock(return_value=decision)
    monkeypatch.setattr(business_authorization, "get_f048_runtime", runtime)
    token = set_current_permission_actor(None)
    try:
        with management_tenant_scope(101):
            actor = await service._permission_actor()
            assert actor.current_tenant_id == 1 and actor.super_admin
            loaded = await catalog.repository.alist_candidates(limit=100)
            targets = await service.f048_permission_adapter.resolve_permission_targets_from_rows(
                rows=loaded,
                resource_type="knowledge_space",
                actor=actor,
            )
            assert {target.tenant_id for target in targets} == {101}
            assert [target.resource_id for target in targets] == ["2", "1"]
            # The joined/square visible protocol must keep its original tenant
            # fence; the business full-scope-super shortcut is a separate path.
            assert await decision.batch_check_actions(actor, targets, "visible") == (False, False)
            page = await service.list_visible_spaces()
        assert [item.id for item in page.data] == [2, 1]
        assert original.tenant_id == actor.current_tenant_id == 1
        assert await service._permission_actor() is actor
        business_actions.assert_awaited_once_with("knowledge_space", ["2", "1"], ("visible",))
        runtime.assert_not_awaited()
        fga.batch_check.assert_not_awaited()
        assert all(key[0] == 101 for batch in catalog.facts.snapshots for key in batch)
    finally:
        reset_current_permission_actor(token)


@pytest.mark.parametrize("context", ["no_pin", "wrong_pin", "different_subject"])
async def test_real_super_home_actor_cannot_adopt_untrusted_management_scope(catalog, monkeypatch, context):
    original = UserPayload(user_id=7, tenant_id=1, user_role=[], is_global_super=True)
    service = KnowledgeSpaceService(
        None,
        original,
        f048_permission_adapter=catalog.service.f048_permission_adapter,
        space_listing_repository=catalog.repository,
    )
    scan = AsyncMock(side_effect=AssertionError("untrusted tenant must not scan SQL"))
    monkeypatch.setattr(catalog.repository, "alist_candidates", scan)
    contextual = (
        PermissionActor(user_id=8, current_tenant_id=1, super_admin=True) if context == "different_subject" else None
    )
    token = set_current_permission_actor(contextual)
    try:
        scope = tenant_execution_scope(101) if context == "no_pin" else management_tenant_scope(101)
        if context == "wrong_pin":
            monkeypatch.setattr(
                "bisheng.knowledge.domain.services.knowledge_space_service.get_admin_scope_tenant_id", lambda: 202
            )
        with scope, pytest.raises(PermissionDeniedError):
            await service.list_visible_spaces()
        scan.assert_not_awaited()
        assert original.tenant_id == (await service._permission_actor()).current_tenant_id == 1
    finally:
        reset_current_permission_actor(token)


@pytest.mark.parametrize("home,super_admin,narrowed", [(1, False, False), (202, False, False), (1, True, True)])
async def test_management_pin_does_not_expand_ordinary_tenant_admin_or_narrowed_actor(
    catalog, monkeypatch, home, super_admin, narrowed
):
    from bisheng.permission.application import relation_api

    original = UserPayload(user_id=7, tenant_id=home, user_role=[], is_global_super=super_admin)
    monkeypatch.setattr(relation_api, "is_tenant_admin", AsyncMock(return_value=home == 202))
    service = KnowledgeSpaceService(
        None,
        original,
        f048_permission_adapter=catalog.service.f048_permission_adapter,
        space_listing_repository=catalog.repository,
    )
    scan = AsyncMock(side_effect=AssertionError("cross-tenant denied identity must not scan SQL"))
    monkeypatch.setattr(catalog.repository, "alist_candidates", scan)
    contextual = (
        PermissionActor(user_id=7, current_tenant_id=home, super_admin=True, data_scope=DATA_SCOPE_PERSONAL)
        if narrowed
        else None
    )
    token = set_current_permission_actor(contextual)
    try:
        with management_tenant_scope(101), pytest.raises(PermissionDeniedError):
            await service.list_visible_spaces()
        scan.assert_not_awaited()
        actor = await service._permission_actor()
        assert actor.current_tenant_id == original.tenant_id == home
        if narrowed:
            assert actor is contextual
    finally:
        reset_current_permission_actor(token)


@pytest.fixture
async def home_search(catalog, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_space_service as service

    async with catalog.repository._session_factory() as db:
        await db.exec(
            sa.text("CREATE TABLE department_knowledge_space (id INTEGER PRIMARY KEY, tenant_id INT, space_id INT)")
        )
        await db.exec(
            sa.text(
                "CREATE TABLE space_channel_member (id INTEGER PRIMARY KEY, business_id TEXT, business_type TEXT, user_id INT, user_role TEXT, status TEXT)"
            )
        )
        await db.exec(sa.text("INSERT INTO department_knowledge_space VALUES (1,101,1),(2,101,2),(3,202,5)"))
        await db.exec(
            sa.text(
                "INSERT INTO space_channel_member VALUES (1,'1','SPACE',7,'CREATOR','ACTIVE'),(2,'3','SPACE',7,'CREATOR','ACTIVE'),(3,'4','SPACE',7,'CREATOR','PENDING')"
            )
        )
        await db.commit()
    monkeypatch.setattr(service.KnowledgeSpaceUserPinDao, "list_pinned_space_ids", AsyncMock(return_value={5}))
    monkeypatch.setattr(service.KnowledgeSpaceService, "_space_creator_avatars", AsyncMock(return_value={}))
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.get_async_db_session", catalog.repository._session_factory
    )

    async def complete_ids(actor, *, resource_type, max_results):
        assert catalog.facts.open_sessions == 0
        assert actor.current_tenant_id == 101 and resource_type == "knowledge_space" and max_results == 5000
        return SimpleNamespace(
            resource_type=resource_type, status="NORMAL", object_ids=tuple(map(str, catalog.allowed))
        )

    catalog.runtime.list_visible_objects.side_effect = complete_ids
    monkeypatch.setattr(service, "get_f048_runtime", AsyncMock(return_value=catalog.runtime))
    return catalog.service.search_navigation


@pytest.mark.parametrize("order_by", ["update_time", "create_time", "name"])
async def test_home_search_literal_membership_order_and_continuation(catalog, home_search, order_by):
    rows = [row(i, name="A%_b/空间") for i in range(1, 10)]
    for item in rows:
        item.state = 1
    rows[3].user_id = 7
    rows[5].state = 0
    rows[6].name = "Ax_b/空间"
    rows[6].description = "A%_b/空间"
    rows[7].tenant_id = 202
    rows[8].copy_source_id = 123
    rows[8].state = 2
    await catalog.seed(rows)
    catalog.allowed.update([1, 3, 4, 5, 6, 7, 8, 9])
    catalog.queries.clear()
    for category, expected in {
        "all": [(5, "joined"), (1, "department"), (3, "created")],
        "created": [(3, "created")],
        "department": [(1, "department")],
        "joined": [(5, "joined")],
    }.items():
        cursor = None
        results = []
        for _ in range(6):
            page = await home_search(
                keyword=" a%_B/ ", category=category, order_by=order_by, page_size=1, cursor=cursor
            )
            assert "total" not in page.model_dump()
            results.extend((r["id"], r["source"]) for r in page.data)
            if not page.has_more:
                assert page.next_cursor is None
                break
            assert page.next_cursor and page.next_cursor != cursor
            cursor = page.next_cursor
        assert results == expected
    assert {n for group in catalog.checked for n in group} == {1, 2, 5}
    assert not any("count(" in sql.lower() for sql, _ in catalog.queries)


@pytest.mark.parametrize("revoke", [False, True])
async def test_home_search_sparse_seek_and_cursor_isolation(catalog, home_search, monkeypatch, revoke):
    stop = 1062 if revoke else 1061
    rows = [row(i, name="Last hit") for i in range(10, stop)]
    for item in rows:
        item.state = 1
        item.create_time = datetime(2026, 11, 6)
    await catalog.seed(rows)
    catalog.allowed.update(range(1010, stop))

    fetch = catalog.repository.navigation_candidates

    async def delete_scanned_row(**kwargs):
        batch = await fetch(**kwargs)
        if kwargs["start_at"] is None:
            async with catalog.repository._session_factory() as db:
                await db.exec(sa.delete(Knowledge).where(Knowledge.tenant_id == 101, Knowledge.id == 10))
                await db.commit()
        return batch

    monkeypatch.setattr(catalog.repository, "navigation_candidates", delete_scanned_row)
    page = await home_search(keyword="hit")
    assert page.has_more and [r["id"] for r in page.data] == list(range(1010, 1060))
    assert max(map(len, catalog.checked)) <= 100
    for change in ({"keyword": "other"}, {"category": "joined"}, {"order_by": "name"}, {"cursor": "bad"}):
        with pytest.raises(KnowledgeSpaceInvalidCursorError):
            await home_search(**({"keyword": "hit", "cursor": page.next_cursor} | change))
    if revoke:
        catalog.allowed.remove(1060)
    last = await home_search(keyword="hit", cursor=page.next_cursor)
    assert not last.has_more and [r["id"] for r in last.data] == [stop - 1]
    catalog.service._permission_actor.return_value = PermissionActor(user_id=8, current_tenant_id=101)
    with pytest.raises(KnowledgeSpaceInvalidCursorError):
        await home_search(keyword="hit", cursor=page.next_cursor)


async def test_home_search_does_not_rescan_denied_gap_or_trust_the_probe(catalog, home_search):
    rows = [row(i, name="hit") for i in range(10, 1062)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)
    catalog.allowed.update([*range(10, 60), 1060, 1061])
    first = await home_search(keyword="hit", order_by="name")
    assert [r["id"] for r in first.data] == list(range(10, 60))
    assert first.has_more and first.next_cursor
    catalog.allowed.remove(1060)
    catalog.checked.clear()
    last = await home_search(keyword="hit", order_by="name", cursor=first.next_cursor)
    assert catalog.checked == [(1060, 1061)]
    assert not last.has_more and [r["id"] for r in last.data] == [1061]


@pytest.mark.parametrize("tail", [1, 1001])
async def test_home_search_only_denied_tail_has_no_cursor(catalog, home_search, tail):
    rows = [row(i, name="hit") for i in range(10, 60 + tail)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)
    catalog.allowed.update(range(10, 60))
    page = await home_search(keyword="hit", order_by="name")
    assert [r["id"] for r in page.data] == list(range(10, 60))
    assert not page.has_more and page.next_cursor is None
    assert catalog.runtime.list_visible_objects.await_count == int(tail > 1)


async def test_home_search_incomplete_joined_snapshot_is_retryable(catalog, home_search):
    rows = [row(i, name="hit") for i in (10, 11, 12)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)
    catalog.allowed.update([10, 11])
    snapshots = catalog.service.f048_permission_adapter._loader._versions.get_permission_snapshots
    original = snapshots.side_effect

    async def missing(keys):
        return {key: snapshot for key, snapshot in (await original(keys)).items() if key[2] != "11"}

    snapshots.side_effect = missing
    with pytest.raises(PermissionEnumerationIncompleteError):
        await home_search(keyword="hit", category="joined")
    snapshots.side_effect = original
    page = await home_search(keyword="hit", category="joined", order_by="name")
    assert [r["id"] for r in page.data] == [10, 11]
    assert not page.has_more
    catalog.runtime.list_visible_objects.assert_not_awaited()


async def test_home_search_admin_department_only_no_joined_bypass(catalog, home_search):
    rows = [row(i, name="Äpfel") for i in (1, 3, 7)]
    for item in rows:
        item.state = 1
        item.create_time = datetime(2026, 11, 6)
    await catalog.seed(rows)
    catalog.service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, tenant_admin_tenant_ids=frozenset({101})
    )
    result = await home_search(keyword="äpfel")
    assert [(item["id"], item["source"]) for item in result.data] == [(1, "department"), (3, "created")]
    assert catalog.checked == [(7,)]
    catalog.runtime.batch_check_actions.side_effect = PermissionDeniedError()
    with pytest.raises(PermissionDeniedError):
        await home_search(keyword="äpfel")


async def test_home_search_web_cursor_contract(catalog, home_search):
    import httpx
    from fastapi import FastAPI

    from bisheng.knowledge.api.endpoints.knowledge_space import get_knowledge_space_service, router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_knowledge_space_service] = lambda: catalog.service
    rows = [row(i, name="e2e-home-term") for i in (10, 11, 12)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)
    catalog.allowed.update([10, 12])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = "/api/v1/knowledge/space/navigation/search"
        params = {"keyword": "home-term", "page_size": 1}
        response = (await client.get(path, params=params)).json()
        assert response["status_code"] == 200 and response["status_message"] == "SUCCESS"
        page = response["data"]
        assert page["has_more"] and page["data"][0]["id"] == 10 and "total" not in page
        last = (await client.get(path, params={**params, "cursor": page["next_cursor"]})).json()["data"]
        assert not last["has_more"] and last["data"][0]["id"] == 12
        for invalid in ({"category": "admin"}, {"page_size": 51}, {"order_by": "invalid"}):
            assert (await client.get(path, params={**params, **invalid})).status_code == 422

        sparse = [row(i, name="e2e-adaptive") for i in range(100, 300)]
        for item in sparse:
            item.state = 1
        await catalog.seed(sparse)
        catalog.allowed.update(range(245, 300))
        params = {"keyword": "e2e-adaptive", "order_by": "name"}
        for expected, more in [(range(245, 295), True), (range(295, 300), False)]:
            response = (await client.get(path, params=params)).json()
            assert response["status_code"] == 200 and response["status_message"] == "SUCCESS"
            page = response["data"]
            assert page["has_more"] is more and "total" not in page
            assert [(r["id"], r["source"]) for r in page["data"]] == [(i, "joined") for i in expected]
            params["cursor"] = page["next_cursor"]
        catalog.runtime.list_visible_objects.assert_awaited_once()


async def test_home_search_checks_one_more_personal_result_without_enumeration(catalog, home_search):
    rows = [row(i, name="İtem") for i in range(10, 111)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)
    catalog.allowed.update(range(10, 111))
    catalog.service._permission_actor.return_value = PermissionActor(
        user_id=7,
        current_tenant_id=101,
        data_scope=DATA_SCOPE_PERSONAL,
    )
    page = await home_search(keyword="i", order_by="update_time", category="joined")
    assert page.has_more and len(page.data) == 50
    assert catalog.checked == [tuple(range(10, 61))]
    assert catalog.runtime.batch_check_actions.await_args.args[0].data_scope == DATA_SCOPE_PERSONAL
    catalog.runtime.list_visible_objects.assert_not_awaited()
    catalog.service._permission_actor.return_value = PermissionActor(user_id=7, current_tenant_id=202)
    with pytest.raises(PermissionDeniedError):
        await home_search(keyword="i")


async def seed_search_rows(catalog, count):
    rows = [row(i, name="hit") for i in range(10, 10 + count)]
    for item in rows:
        item.state = 1
    await catalog.seed(rows)


@pytest.mark.parametrize("grants", [[], [1009], [11, 501, 1009]])
async def test_home_search_sparse_uses_complete_ids_and_checks_survivors(catalog, home_search, grants):
    await seed_search_rows(catalog, 1000)
    catalog.allowed.update(grants)
    page = await home_search(keyword="hit", order_by="name", category="joined")
    assert [item["id"] for item in page.data] == grants
    assert not page.has_more and page.next_cursor is None
    catalog.runtime.list_visible_objects.assert_awaited_once()
    assert [i for batch in catalog.checked for i in batch] == [*range(10, 61), *(i for i in grants if i >= 61)]


@pytest.mark.parametrize(
    "failure", ["overflow", "partial", "malformed", "timeout", "wrong_type", "oversized", "huge_id"]
)
async def test_home_search_unusable_enumeration_continues_from_first_unread_row(catalog, home_search, failure):
    await seed_search_rows(catalog, 350)
    catalog.allowed.update([61, 359])
    probe = catalog.runtime.list_visible_objects
    probe.side_effect = None
    if failure == "overflow":
        probe.side_effect = PermissionEnumerationIncompleteError()
    elif failure == "timeout":

        async def stalled(*args, **kwargs):
            await asyncio.sleep(1)
            pytest.fail("the reverse lookup exceeded its time budget")

        probe.side_effect = stalled
    else:
        probe.return_value = SimpleNamespace(
            status="PARTIAL" if failure == "partial" else "NORMAL",
            resource_type="workflow" if failure == "wrong_type" else "knowledge_space",
            object_ids={
                "malformed": ("bad",),
                "oversized": tuple(map(str, range(1000, 6001))),
                "huge_id": (str(2**63),),
            }.get(failure, ()),
        )
    page = await home_search(keyword="hit", order_by="name")
    assert [item["id"] for item in page.data] == [61, 359] and not page.has_more
    assert [i for batch in catalog.checked for i in batch] == list(range(10, 360))
    probe.assert_awaited_once()


async def test_home_search_reverse_lookup_cannot_grant_or_mask_pending_visibility(catalog, home_search):
    await seed_search_rows(catalog, 300)
    catalog.allowed.add(309)
    probe = catalog.runtime.list_visible_objects
    probe.side_effect = None
    probe.return_value = SimpleNamespace(status="NORMAL", resource_type="knowledge_space", object_ids=("308", "309"))
    page = await home_search(keyword="hit", order_by="name")
    assert [item["id"] for item in page.data] == [309] and catalog.checked[-1] == (308, 309)
    snapshots = catalog.service.f048_permission_adapter._loader._versions.get_permission_snapshots
    original = snapshots.side_effect

    async def pending(keys):
        return {key: value for key, value in (await original(keys)).items() if key[2] != "309"}

    snapshots.side_effect = pending
    with pytest.raises(PermissionEnumerationIncompleteError):
        await home_search(keyword="hit", order_by="name")


async def test_home_search_empty_personal_set_preserves_other_sources_and_tenant(catalog, home_search):
    await seed_search_rows(catalog, 150)
    rows = [row(i, name="hit z") for i in (1, 2, 3, 4, 5)]
    for item in rows:
        item.state = 1
    rows[-1].tenant_id = 202
    await catalog.seed(rows)
    catalog.service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, tenant_admin_tenant_ids=frozenset({101})
    )
    page = await home_search(keyword="hit", order_by="name")
    assert [(r["id"], r["source"]) for r in page.data] == [(1, "department"), (2, "department"), (3, "created")]
    assert not page.has_more and catalog.checked == [tuple(range(10, 61))]
    catalog.runtime.list_visible_objects.assert_awaited_once()


async def test_home_search_large_dense_personal_visibility_keeps_all_pages(catalog, home_search):
    await seed_search_rows(catalog, 5001)
    catalog.allowed.update(range(10, 5011))
    ids = []
    cursor = None
    for _ in range(101):
        page = await home_search(keyword="hit", order_by="name", cursor=cursor)
        ids.extend(item["id"] for item in page.data)
        if not page.has_more:
            break
        cursor = page.next_cursor
    assert ids == list(range(10, 5011)) and not page.has_more
    catalog.runtime.list_visible_objects.assert_not_awaited()


async def test_home_search_full_capacity_keeps_one_order_and_rechecks_new_grants(catalog, home_search):
    await seed_search_rows(catalog, 1200)
    catalog.allowed.update([61, 604, 1209, *range(2000, 6997)])
    first = await home_search(keyword="hit", category="joined", order_by="name")
    assert [item["id"] for item in first.data] == [61, 604, 1209]
    assert catalog.checked[-1] == (61, 604, 1209)
    assert len(catalog.allowed) == 5000
    catalog.allowed.remove(604)
    catalog.allowed.add(900)
    again = await home_search(keyword="hit", order_by="name")
    assert [item["id"] for item in again.data] == [61, 900, 1209]
    assert catalog.runtime.list_visible_objects.await_count == 2


async def test_home_search_restricted_scope_never_replaces_batch_checks(catalog, home_search):
    await seed_search_rows(catalog, 200)
    catalog.allowed.add(209)
    catalog.service._permission_actor.return_value = PermissionActor(
        user_id=7, current_tenant_id=101, data_scope=DATA_SCOPE_PERSONAL
    )
    page = await home_search(keyword="hit", order_by="name")
    assert [item["id"] for item in page.data] == [209]
    catalog.runtime.list_visible_objects.assert_not_awaited()


async def test_home_search_does_not_hide_final_decision_errors(catalog, home_search):
    await seed_search_rows(catalog, 200)
    catalog.allowed.add(209)
    probe = catalog.runtime.list_visible_objects
    original = probe.side_effect

    async def revoke_service(*args, **kwargs):
        catalog.runtime.batch_check_actions.side_effect = PermissionDeniedError()
        return await original(*args, **kwargs)

    probe.side_effect = revoke_service
    with pytest.raises(PermissionDeniedError):
        await home_search(keyword="hit", order_by="name")
