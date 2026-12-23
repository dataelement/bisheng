"""F014 Web listings with real SQL, real permission targets and controlled decisions."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import PageInfiniteCursorData
from bisheng.core.context.tenant import management_tenant_scope
from bisheng.knowledge.domain.models import knowledge_space_file
from bisheng.knowledge.domain.models.knowledge import KnowledgeRead
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.services.department_knowledge_space_service import DepartmentKnowledgeSpaceService
from bisheng.knowledge.domain.services.knowledge_permission_service import (
    F048KnowledgeFilePermissionAdapter,
    KnowledgeFileDaoPermissionLoader,
)
from bisheng.permission.application.control_state import PermissionResourceSnapshot
from bisheng.permission.application.data_scope import DATA_SCOPE_PERSONAL
from bisheng.permission.application.identity import reset_current_permission_actor, set_current_permission_actor
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from test.e2e.helpers.api import assert_resp_200
from test.knowledge_unification import test_space_abnormal_listing_api as api_tests
from test.knowledge_unification.test_space_abnormal_listing_repository import file, space

concrete_tenant, store, listing = api_tests.concrete_tenant, api_tests.store, api_tests.listing
BASE = "/api/v1/knowledge/space/"


def folder(ident, space_id=1, path=None, tenant=101):
    row = file(ident, space_id, kind=0, tenant=tenant, status=1)
    row.file_level_path = path
    return row


@pytest.fixture
async def client(listing):
    async def snapshots(keys):
        assert listing.store.facts.open_sessions == 0
        return {key: PermissionResourceSnapshot(*key, 3, "ctx", "CUSTOM", None, None, "READY") for key in keys}

    listing.snapshots = AsyncMock(side_effect=snapshots)
    adapter = F048KnowledgeFilePermissionAdapter(
        loader=KnowledgeFileDaoPermissionLoader(SimpleNamespace(get_permission_snapshots=listing.snapshots)),
        permission=SimpleNamespace(),
    )
    listing.service._resource_adapter = AsyncMock(return_value=adapter)
    listing.service.login_user = UserPayload(user_id=7, tenant_id=101, user_role=[], is_global_super=False)
    app = api_tests.app_for(listing.service)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: listing.service.login_user
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.mark.parametrize("route", ["mine", "joined", "department", "list", "admin/list"])
async def test_root_nodes(client, listing, monkeypatch, route):
    """AC-01, AC-02, AC-03, AC-04, AC-06: per-space flags, tenant boundary and page shape."""
    await listing.store.seed(
        *(space(i) for i in range(1, 7)),
        folder(10),
        folder(11, 2, ""),
        file(12, 3),
        folder(13, 4),
        folder(14, 4, "/13"),
        folder(15, 5, tenant=202),
    )
    listing.allowed.update({1, 2, 3, 4, 5, 6, 10, 11, 14, 15})
    rows = [KnowledgeRead(id=i, tenant_id=101, name="test", type=3) for i in range(1, 7)]
    listing.service.get_my_created_spaces = AsyncMock(return_value=rows)
    listing.service.get_my_followed_spaces = AsyncMock(return_value=rows)
    monkeypatch.setattr(DepartmentKnowledgeSpaceService, "get_user_department_spaces", AsyncMock(return_value=rows))
    if route == "admin/list":
        listing.service._permission_actor.return_value = PermissionActor(
            user_id=7, current_tenant_id=101, tenant_admin_tenant_ids=frozenset({101})
        )
    with management_tenant_scope(101) if route == "admin/list" else nullcontext():
        data = assert_resp_200(await client.get(BASE + route))
    if route == "list":
        assert data["has_more"] is False and data["next_cursor"] is None
        data = data["data"]
    elif route == "admin/list":
        assert data["total"] == 6
        data = data["data"]
    else:
        assert [item["id"] for item in data] == list(range(1, 7))
        assert all("avatar" in item for item in data)
    expected = {1, 2, 4} if route == "admin/list" else {1, 2}
    assert len(data) == 6
    for item in data:
        assert item["has_child_folders"] is (item["id"] in expected)
    listing.snapshots.assert_awaited_once()
    assert {key[2] for key in listing.snapshots.await_args.args[0]} == {"10", "11", "13"}


async def test_mutations_and_nested_paths(client, listing):
    """AC-01, AC-02, AC-04, AC-05, AC-06: reload after create, move, authorization and delete."""
    await listing.store.seed(space(1), space(2), folder(30, 2, "/8/9"), folder(31, 1, "/8/9/30"))
    listing.allowed.update({30, 31, 40})
    rows = [{"id": i, "file_level_path": "/8", "file_type": 0} for i in (9, 90)] + [{"id": 99, "file_type": 1}]
    listing.service.list_space_children = AsyncMock(
        return_value=PageInfiniteCursorData(data=rows, has_more=True, page_size=3, next_cursor="next")
    )

    async def check(first, second):
        page = assert_resp_200(await client.get(BASE + "1/children?parent_id=8"))
        assert page["next_cursor"] == "next" and page["has_more"] is True and page["page_size"] == 3
        assert page["data"] == [
            dict(rows[0], has_child_folders=first),
            dict(rows[1], has_child_folders=second),
            rows[2],
        ]
        assert "has_child_folders" not in page["data"][2]

    await check(False, False)
    await listing.store.seed(folder(40, 1, "/8/9"))
    await check(True, False)
    async with listing.store.repository._session_factory() as session:
        child = await session.get(KnowledgeFile, 40)
        child.file_level_path = "/8/90"
        await session.commit()
    await check(False, True)
    listing.allowed.remove(40)
    await check(False, False)
    listing.allowed.add(40)
    async with listing.store.repository._session_factory() as session:
        await session.delete(await session.get(KnowledgeFile, 40))
        await session.commit()
    await check(False, False)


async def test_continue_after_hidden_batch(client, listing):
    """AC-03, AC-04: the only visible directory is beyond the first 100 candidates."""
    await listing.store.seed(space(1), *(folder(i) for i in range(100, 201)))
    listing.allowed.update({1, 200})
    data = assert_resp_200(await client.get(BASE + "list"))
    assert data["data"][0]["has_child_folders"] is True
    assert [len(call.args[0]) for call in listing.snapshots.await_args_list] == [100, 1]


async def test_children_match_expansion(client, listing, monkeypatch):
    """AC-01, AC-04: real folder scan, enrichment and parent flags agree for a non-admin."""
    root, parent = space(1), folder(10)
    await listing.store.seed(root, parent, folder(11, path="/10"), folder(12, path="/10/11"))
    listing.allowed.update({10, 12})
    monkeypatch.setattr(knowledge_space_file, "get_async_db_session", listing.store.repository._session_factory)
    monkeypatch.setattr(knowledge_space_file.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=parent))
    listing.service._require_container_read_permission = AsyncMock(return_value=(root, parent))
    listing.service.knowledge_file_repo = SimpleNamespace(
        find_folder_descendant_status_flags=AsyncMock(return_value={})
    )
    url = BASE + "1/children?file_type=0"
    for expected in (False, True):
        [node] = assert_resp_200(await client.get(url))["data"]
        children = assert_resp_200(await client.get(url + "&parent_id=10"))["data"]
        assert node["id"] == 10 and node["has_child_folders"] is expected
        assert bool(children) is expected
        if expected:
            assert children[0]["id"] == 11 and children[0]["has_child_folders"] is True
        listing.allowed.add(11)


async def test_super_admin_shortcut_respects_narrowing(client, listing):
    """AC-04: a restricted actor still needs permission, even with a super-admin login."""
    await listing.store.seed(space(1), folder(10))
    listing.service.login_user.is_global_super = True
    listing.service.get_my_created_spaces = AsyncMock(
        return_value=[KnowledgeRead(id=1, tenant_id=101, name="test", type=3)]
    )
    [root] = assert_resp_200(await client.get(BASE + "mine"))
    assert root["has_child_folders"] is True
    listing.snapshots.assert_not_awaited()
    actor = PermissionActor(user_id=7, current_tenant_id=101, super_admin=True, data_scope=DATA_SCOPE_PERSONAL)
    listing.service._permission_actor.return_value = actor
    token = set_current_permission_actor(actor)
    try:
        [root] = assert_resp_200(await client.get(BASE + "mine"))
        assert root["has_child_folders"] is False
        listing.snapshots.assert_awaited_once()
    finally:
        reset_current_permission_actor(token)


async def test_permission_failure_does_not_fall_back_to_existence(client, listing):
    """AC-04: propagate the permission failure without substituting raw existence."""
    await listing.store.seed(space(1), folder(10))
    listing.allowed.add(1)
    listing.snapshots.side_effect = RuntimeError("permission snapshot unavailable")
    with pytest.raises(RuntimeError, match="permission snapshot unavailable"):
        await client.get(BASE + "list")


@pytest.mark.parametrize("visible, reads", [(100, 1), (1099, 3), (250, 2), (300, 4), (999, 5), (None, 5)])
async def test_wide_hidden_folder_probes_are_bounded_and_complete(client, listing, visible, reads):
    await listing.store.seed(space(1), *(folder(i) for i in range(100, 1100)))
    if visible:
        listing.allowed.add(visible)
    listing.store.facts.selects.clear()
    items = [{"id": 1}]
    await listing.service.add_child_folder_flags(items)
    assert items[0]["has_child_folders"] is (visible is not None)
    assert len(listing.store.facts.selects) == reads
    assert all(len(call.args[0]) <= 500 for call in listing.snapshots.await_args_list)
    assert all(len(batch) <= 100 for batch in listing.checked)
    checked = [ident for batch in listing.checked for ident in batch]
    assert len(checked) == len(set(checked))
    if visible == 300:
        assert len(checked) == 400
    if visible is None:
        assert set(checked) == set(range(100, 1100))


async def test_tail_hit_does_not_skip_other_parents_or_reuse_revoked_access(client, listing):
    await listing.store.seed(
        space(1),
        space(2),
        *(folder(i) for i in range(100, 1099)),
        folder(1099, 2),
    )
    listing.allowed.update({400, 1099})
    items = [{"id": 1}, {"id": 2}]
    await listing.service.add_child_folder_flags(items)
    assert [item["has_child_folders"] for item in items] == [True, True]
    listing.allowed.remove(1099)
    await listing.service.add_child_folder_flags(items)
    assert [item["has_child_folders"] for item in items] == [True, False]
