"""F027 AC-07/08/09: department lifecycle and member changes write one audit row on success only."""

from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bisheng.database.models.audit_log import EventType
from bisheng.department.domain.services import department_service as m

LOGIN = SimpleNamespace(user_id=7, user_name="admin", user_role=[1], tenant_id=1, is_global_super=True)


class _Rows:
    def __init__(self, value):
        self.value = value

    def first(self):
        return self.value

    def all(self):
        return self.value if isinstance(self.value, list) else []


def _session(*exec_results):
    db = MagicMock()
    db.exec = AsyncMock(side_effect=[_Rows(v) for v in exec_results])
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.flush = AsyncMock()
    db.delete = AsyncMock()

    @asynccontextmanager
    async def fake():
        yield db

    return db, fake


def _dept(status="active", name="研发部"):
    return SimpleNamespace(
        id=10,
        dept_id="BS@d",
        name=name,
        status=status,
        parent_id=1,
        path="/1/10/",
        source="local",
        default_role_ids=[],
    )


@pytest.fixture
def audits():
    calls = []

    def _record(login_user, event_type, **kw):
        calls.append({"event_type": event_type, "operator": login_user.user_id, **kw})

    with patch.object(m, "_audit_department", _record):
        yield calls


def _common(stack, fake_session, dept):
    stack.enter_context(patch.object(m, "get_async_db_session", fake_session))
    stack.enter_context(patch.object(m, "_get_dept_and_check_permission", AsyncMock(return_value=dept)))
    stack.enter_context(patch.object(m, "_prepare_department_projection", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(m, "_bind_department_projection", AsyncMock()))
    stack.enter_context(patch.object(m, "_execute_department_projection", AsyncMock()))
    stack.enter_context(patch.object(m, "_resume_department_projection_if_needed", AsyncMock(return_value=False)))
    handler = stack.enter_context(patch.object(m, "DepartmentChangeHandler"))
    handler.execute_async = AsyncMock()
    handler.on_admin_removed.return_value = []
    handler.on_member_removed.return_value = []


async def test_update_department_audits_changed_fields(audits):
    from bisheng.department.domain.schemas.department_schema import DepartmentUpdate

    dept = _dept()
    _, fake = _session(None)  # duplicate-name lookup
    with ExitStack() as stack:
        _common(stack, fake, dept)
        await m.DepartmentService.aupdate_department("BS@d", DepartmentUpdate(name="平台部"), LOGIN)

    assert len(audits) == 1
    row = audits[0]
    assert row["event_type"] == EventType.UPDATE_DEPARTMENT.value
    assert row["object_name"] == "平台部"
    assert "原名称=研发部" in row["note"] and "name" in row["note"]


async def test_update_department_failure_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentArchivedReadonlyError
    from bisheng.department.domain.schemas.department_schema import DepartmentUpdate

    _, fake = _session()
    with ExitStack() as stack:
        _common(stack, fake, _dept(status="archived"))
        with pytest.raises(DepartmentArchivedReadonlyError):
            await m.DepartmentService.aupdate_department("BS@d", DepartmentUpdate(name="x1"), LOGIN)
    assert audits == []


async def test_restore_department_audits(audits):
    _, fake = _session(SimpleNamespace(status="active"))  # parent lookup
    with ExitStack() as stack:
        _common(stack, fake, _dept(status="archived"))
        await m.DepartmentService.arestore_department("BS@d", LOGIN)
    assert [(a["event_type"], a["object_id"], a["object_name"]) for a in audits] == [
        (EventType.RESTORE_DEPARTMENT.value, "10", "研发部")
    ]


async def test_purge_department_audits_name_read_before_delete(audits):
    db, fake = _session()
    db.exec = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    with ExitStack() as stack:
        _common(stack, fake, _dept(status="archived"))
        stack.enter_context(patch.object(m, "_ensure_department_can_purge", AsyncMock()))
        stack.enter_context(patch.object(m, "select"))
        stack.enter_context(patch.object(m, "delete"))
        stack.enter_context(
            patch(
                "bisheng.permission.application.get_permission_relation_api",
                AsyncMock(side_effect=RuntimeError("down")),
            )
        )
        await m.DepartmentService.apurge_department("BS@d", LOGIN)
    assert len(audits) == 1
    assert audits[0]["event_type"] == EventType.PURGE_DEPARTMENT.value
    assert audits[0]["object_name"] == "研发部"


async def test_purge_rejected_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentNotArchivedError

    _, fake = _session()
    with ExitStack() as stack:
        _common(stack, fake, _dept(status="active"))
        with pytest.raises(DepartmentNotArchivedError):
            await m.DepartmentService.apurge_department("BS@d", LOGIN)
    assert audits == []


async def test_remove_member_audits_user_and_department(audits):
    ud = SimpleNamespace(user_id=5)
    _, fake = _session(ud)
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        stack.enter_context(
            patch("bisheng.user.application.policy_bindings.retire_invalid_policy_bindings", AsyncMock())
        )
        stack.enter_context(patch.object(m.DepartmentAdminGrantDao, "adelete", AsyncMock()))
        stack.enter_context(
            patch(
                "bisheng.knowledge.domain.services.department_knowledge_space_service."
                "DepartmentKnowledgeSpaceService.sync_department_admin_memberships",
                AsyncMock(),
            )
        )
        stack.enter_context(
            patch(
                "bisheng.user.domain.models.user.UserDao.aget_user",
                AsyncMock(return_value=SimpleNamespace(user_name="张三")),
            )
        )
        await m.DepartmentService.aremove_member("BS@d", 5, LOGIN)
    assert len(audits) == 1
    row = audits[0]
    assert row["event_type"] == EventType.REMOVE_DEPT_MEMBER.value
    assert (row["object_type"], row["object_id"], row["object_name"]) == ("user_conf", "5", "张三")
    assert "部门=研发部" in row["note"]
    assert row["operator"] == 7


async def test_remove_missing_member_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentMemberNotFoundError

    _, fake = _session(None)
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        with pytest.raises(DepartmentMemberNotFoundError):
            await m.DepartmentService.aremove_member("BS@d", 5, LOGIN)
    assert audits == []


async def test_add_members_audits_one_row_per_user(audits):
    from bisheng.department.domain.schemas.department_schema import DepartmentMemberAdd

    _, fake = _session([])  # no existing members
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        stack.enter_context(
            patch("bisheng.user.application.policy_bindings.retire_invalid_policy_bindings", AsyncMock())
        )
        stack.enter_context(patch.object(m.DepartmentService, "_grant_default_roles_to_users", AsyncMock()))
        stack.enter_context(
            patch(
                "bisheng.user.domain.models.user.UserDao.aget_user_by_ids",
                AsyncMock(
                    return_value=[
                        SimpleNamespace(user_id=5, user_name="张三"),
                        SimpleNamespace(user_id=6, user_name="李四"),
                    ]
                ),
            )
        )
        await m.DepartmentService.aadd_members("BS@d", DepartmentMemberAdd(user_ids=[5, 6]), LOGIN)
    assert [(a["event_type"], a["object_id"], a["object_name"]) for a in audits] == [
        (EventType.ADD_DEPT_MEMBER.value, "5", "张三"),
        (EventType.ADD_DEPT_MEMBER.value, "6", "李四"),
    ]
    assert all("部门=研发部" in a["note"] for a in audits)


async def test_add_existing_member_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentMemberExistsError
    from bisheng.department.domain.schemas.department_schema import DepartmentMemberAdd

    _, fake = _session([5])
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        with pytest.raises(DepartmentMemberExistsError):
            await m.DepartmentService.aadd_members("BS@d", DepartmentMemberAdd(user_ids=[5]), LOGIN)
    assert audits == []


async def test_delete_local_account_audits_deleted_user(audits):
    db_user = SimpleNamespace(user_id=5, user_name="张三", delete=0)
    db, fake = _session()
    db.exec = AsyncMock(return_value=_Rows(db_user))
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        stack.enter_context(patch.object(m.DepartmentService, "acheck_local_member_delete", AsyncMock()))
        stack.enter_context(
            patch.object(m.DepartmentService, "_count_user_owned_data_assets", AsyncMock(return_value={}))
        )
        stack.enter_context(patch.object(m.UserDepartmentDao, "aget_user_departments", AsyncMock(return_value=[])))
        retire = stack.enter_context(
            patch("bisheng.user.application.policy_bindings.retire_invalid_policy_bindings", AsyncMock())
        )
        stack.enter_context(
            patch("bisheng.user.domain.services.user.UserService.ainvalidate_jwt_after_account_disabled", AsyncMock())
        )
        await m.DepartmentService.adelete_local_organization_member("BS@d", 5, LOGIN)
    # F027 AC-20: the role-binding audit row names the administrator, not "system".
    assert retire.await_args.kwargs["operator_id"] == 7
    assert len(audits) == 1
    row = audits[0]
    assert row["event_type"] == EventType.DELETE_LOCAL_ACCOUNT.value
    assert (row["object_type"], row["object_id"], row["object_name"]) == ("user_conf", "5", "张三")


async def test_delete_local_account_blocked_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentMemberDeleteBlockedError

    with ExitStack() as stack:
        stack.enter_context(patch.object(m.DepartmentService, "acheck_local_member_delete", AsyncMock()))
        stack.enter_context(
            patch.object(m.DepartmentService, "_count_user_owned_data_assets", AsyncMock(return_value={"flow": 1}))
        )
        with pytest.raises(DepartmentMemberDeleteBlockedError):
            await m.DepartmentService.adelete_local_organization_member("BS@d", 5, LOGIN)
    assert audits == []


def test_audit_helper_passes_event_without_ip():
    """The helper writes a legacy row through AuditLogService.record and leaves ip to the insert hook."""
    with patch("bisheng.api.services.audit_log.AuditLogService.record") as record:
        m._audit_department(
            LOGIN,
            EventType.CREATE_DEPARTMENT.value,
            object_id="10",
            object_name="研发部",
            note="部门=研发部；结果=成功",
        )
    kw = record.call_args.kwargs
    assert kw["event_type"] == "create_department"
    assert kw["object_type"] == "department"
    assert kw["operator_id"] == 7 and kw["operator_name"] == "admin"
    assert "ip_address" not in kw


async def test_delete_department_audits(audits):
    _, fake = _session()
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        stack.enter_context(patch.object(m, "_ensure_department_can_archive", AsyncMock()))
        stack.enter_context(
            patch("bisheng.user.application.policy_bindings.affected_policy_users", AsyncMock(return_value=[]))
        )
        stack.enter_context(
            patch("bisheng.user.application.policy_bindings.retire_invalid_policy_bindings", AsyncMock())
        )
        stack.enter_context(patch("bisheng.core.cache.redis_manager.get_redis_client_sync", MagicMock()))
        await m.DepartmentService.adelete_department("BS@d", LOGIN)
    assert [(a["event_type"], a["object_name"]) for a in audits] == [(EventType.DELETE_DEPARTMENT.value, "研发部")]


async def test_delete_guest_department_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentPermissionDeniedError

    guest = _dept()
    guest.dept_id = "BS@guest"
    _, fake = _session()
    with ExitStack() as stack:
        _common(stack, fake, guest)
        with pytest.raises(DepartmentPermissionDeniedError):
            await m.DepartmentService.adelete_department("BS@guest", LOGIN)
    assert audits == []


async def test_create_department_audits(audits):
    from bisheng.department.domain.schemas.department_schema import DepartmentCreate

    parent = SimpleNamespace(id=1, path="/1/", status="active", tenant_id=1)
    db, fake = _session(parent, None, None)  # parent, duplicate name, dept_id collision
    added = []
    db.add.side_effect = added.append

    async def _flush():
        added[-1].id = 2

    db.flush = AsyncMock(side_effect=_flush)
    with ExitStack() as stack:
        stack.enter_context(patch.object(m, "get_async_db_session", fake))
        stack.enter_context(patch.object(m, "_check_permission", AsyncMock()))
        stack.enter_context(patch.object(m, "_get_dept_id_prefix", return_value="BS"))
        stack.enter_context(patch.object(m, "generate_dept_id", return_value="BS@c1"))
        stack.enter_context(patch.object(m.DepartmentChangeHandler, "execute_async", AsyncMock()))
        stack.enter_context(patch.object(m, "_uses_f048_department_projection", return_value=False))
        await m.DepartmentService.acreate_department(DepartmentCreate(name="研发部", parent_id=1), LOGIN)
    assert [(a["event_type"], a["object_id"], a["object_name"]) for a in audits] == [
        (EventType.CREATE_DEPARTMENT.value, "2", "研发部")
    ]


async def test_create_department_duplicate_writes_nothing(audits):
    from bisheng.common.errcode.department import DepartmentNameDuplicateError
    from bisheng.department.domain.schemas.department_schema import DepartmentCreate

    parent = SimpleNamespace(id=1, path="/1/", status="active", tenant_id=1)
    _, fake = _session(parent, SimpleNamespace(id=3))
    with ExitStack() as stack:
        stack.enter_context(patch.object(m, "get_async_db_session", fake))
        stack.enter_context(patch.object(m, "_check_permission", AsyncMock()))
        with pytest.raises(DepartmentNameDuplicateError):
            await m.DepartmentService.acreate_department(DepartmentCreate(name="研发部", parent_id=1), LOGIN)
    assert audits == []


async def test_change_primary_department_audits_user_name_and_operator(audits):
    """F027 AC-22 / AC-20: change_member_dept names the moved user; bindings record the admin."""
    old_primary = SimpleNamespace(user_id=5, department_id=10, is_primary=1)
    _, fake = _session([old_primary])
    with ExitStack() as stack:
        _common(stack, fake, _dept())
        stack.enter_context(patch.object(m, "_uses_f048_department_projection", return_value=False))
        retire = stack.enter_context(
            patch("bisheng.user.application.policy_bindings.retire_invalid_policy_bindings", AsyncMock())
        )
        stack.enter_context(patch.object(m.DepartmentAdminGrantDao, "adelete", AsyncMock()))
        stack.enter_context(
            patch(
                "bisheng.knowledge.domain.services.department_knowledge_space_service."
                "DepartmentKnowledgeSpaceService.cleanup_removed_department_admins",
                AsyncMock(),
            )
        )
        stack.enter_context(
            patch(
                "bisheng.tenant.domain.services.user_tenant_sync_service.UserTenantSyncService.sync_user",
                AsyncMock(),
            )
        )
        stack.enter_context(
            patch(
                "bisheng.user.domain.models.user.UserDao.aget_user",
                AsyncMock(return_value=SimpleNamespace(user_name="张三")),
            )
        )
        await m.DepartmentService._apply_local_primary_department_change(5, 20, LOGIN)
    assert [call.kwargs["operator_id"] for call in retire.await_args_list] == [7, 7]
    assert len(audits) == 1
    row = audits[0]
    assert row["event_type"] == EventType.CHANGE_MEMBER_DEPT.value
    assert (row["object_type"], row["object_id"], row["object_name"]) == ("user_conf", "5", "张三")
    assert row["operator"] == 7
