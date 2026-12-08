"""Space delete/private notices reach users authorized through the Grant roster."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

_MODULE = "bisheng.knowledge.domain.services.knowledge_space_service"


def _source(subject_type, subject_id, *, userset_relation=None, include_children=False, protected=False):
    return SimpleNamespace(
        subject_type=subject_type,
        subject_id=str(subject_id),
        userset_relation=userset_relation,
        include_children=include_children,
        protected=protected,
    )


_SOURCES = (
    _source("user", 11, protected=True),  # creator
    _source("user", 21),
    _source("department", 5),
    _source("department", 6, include_children=True),
    _source("user_group", 8, userset_relation="member"),
    _source("user_group", 9, userset_relation="admin"),
    _source("tenant", 1),  # whole tenant: never fanned out
)


async def _resolve(sources, **kwargs):
    service = KnowledgeSpaceService(request=MagicMock(), login_user=SimpleNamespace(user_id=11, tenant_id=7))
    service._permission_actor = AsyncMock(return_value=SimpleNamespace())
    adapter = SimpleNamespace(resolve_permission_target=AsyncMock(return_value="target"))
    runtime = SimpleNamespace(read_effective_action_sources=AsyncMock(return_value=sources))
    dept_users = AsyncMock(return_value={51, 61, 62})
    with (
        patch(f"{_MODULE}.get_f048_resource_adapter", new=AsyncMock(return_value=adapter)),
        patch(f"{_MODULE}.get_f048_runtime", new=AsyncMock(return_value=runtime)),
        patch(
            f"{_MODULE}.DepartmentDao.aget_by_ids", new=AsyncMock(return_value=[SimpleNamespace(id=6, path="/1/6/")])
        ),
        patch(f"{_MODULE}.DepartmentDao.aget_subtree_ids", new=AsyncMock(return_value=[6, 60])),
        patch(f"{_MODULE}.UserDepartmentDao.aget_user_ids_by_department_ids", new=dept_users),
        patch(
            f"{_MODULE}.UserGroupDao.aget_group_users",
            new=AsyncMock(
                return_value=[
                    SimpleNamespace(group_id=8, user_id=81, is_group_admin=False),
                    SimpleNamespace(group_id=8, user_id=82, is_group_admin=True),
                    SimpleNamespace(group_id=9, user_id=91, is_group_admin=True),
                    SimpleNamespace(group_id=9, user_id=92, is_group_admin=False),
                ]
            ),
        ),
    ):
        result = await service._authorized_space_user_ids(101, **kwargs)
    runtime.read_effective_action_sources.assert_awaited_once_with(target="target", action="visible")
    return result, dept_users


async def test_expands_users_departments_and_groups() -> None:
    result, dept_users = await _resolve(_SOURCES)

    assert result == {11, 21, 51, 61, 62, 81, 91}
    dept_users.assert_awaited_once_with([5, 6, 60])


async def test_private_switch_skips_protected_sources() -> None:
    result, _ = await _resolve(_SOURCES, ordinary_only=True)

    assert 11 not in result
    assert 21 in result


async def test_roster_read_failure_does_not_block_the_operation() -> None:
    service = KnowledgeSpaceService(request=MagicMock(), login_user=SimpleNamespace(user_id=11, tenant_id=7))
    service._permission_actor = AsyncMock(side_effect=RuntimeError("fga down"))

    assert await service._authorized_space_user_ids(101) == set()
