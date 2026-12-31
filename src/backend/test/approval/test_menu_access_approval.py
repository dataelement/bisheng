import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import bisheng.approval.domain.services.approval_center_service as approval_center_service_module
import bisheng.approval.domain.services.user_menu_access_service as user_menu_access_service_module
import bisheng.user.domain.services.auth as auth_module
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateResult
from bisheng.common.errcode.approval import ApprovalMenuApplyDisabledError
from bisheng.role.application.effective_roles import EffectiveRoles


def test_expand_menu_keys_with_dependencies_adds_parent_entries():
    UserMenuAccessService = importlib.reload(user_menu_access_service_module).UserMenuAccessService
    keys = UserMenuAccessService.expand_menu_keys_with_dependencies(["create_knowledge"])

    assert keys == ["admin", "knowledge", "create_knowledge"]


def test_plugin_workbench_menu_keys_expand_to_admin_and_parent():
    assert user_menu_access_service_module.UserMenuAccessService.expand_menu_keys_with_dependencies(
        ["plugin_workbench_cloud"]
    ) == [
        "admin",
        "plugin_workbench",
        "plugin_workbench_cloud",
    ]
    assert user_menu_access_service_module.UserMenuAccessService.expand_menu_keys_with_dependencies(
        ["plugin_workbench"]
    ) == [
        "admin",
        "plugin_workbench",
    ]


def test_menu_apply_is_rejected_when_mode_disabled():
    UserMenuAccessService = importlib.reload(user_menu_access_service_module).UserMenuAccessService

    with pytest.raises(ApprovalMenuApplyDisabledError):
        UserMenuAccessService.ensure_application_allowed(menu_approval_mode=False, has_menu_access=False)


def test_menu_apply_is_rejected_when_user_already_has_access():
    UserMenuAccessService = importlib.reload(user_menu_access_service_module).UserMenuAccessService

    with pytest.raises(ApprovalMenuApplyDisabledError):
        UserMenuAccessService.ensure_application_allowed(menu_approval_mode=True, has_menu_access=True)


@pytest.mark.asyncio
async def test_grant_menu_access_writes_leaf_and_parent_dependencies():
    UserMenuAccessService = importlib.reload(user_menu_access_service_module).UserMenuAccessService

    recorded = []

    async def _fake_upsert(**kwargs):
        recorded.append(kwargs)
        return SimpleNamespace(**kwargs)

    with patch(
        "bisheng.approval.domain.services.user_menu_access_service.UserMenuAccessRepository.upsert_active_grant",
        new=_fake_upsert,
    ):
        rows = await UserMenuAccessService.grant_menu_access(
            tenant_id=1,
            user_id=7,
            menu_key="create_knowledge",
            menu_name="新建知识库",
            grant_source="approval_instance",
            grant_instance_id=99,
        )

    assert [row.menu_key for row in rows] == ["admin", "knowledge", "create_knowledge"]
    assert recorded[-1]["menu_name"] == "新建知识库"
    assert recorded[0]["menu_name"] is None


@pytest.mark.asyncio
async def test_revoke_menu_access_records_revoke_on_leaf_first():
    UserMenuAccessService = importlib.reload(user_menu_access_service_module).UserMenuAccessService

    recorded = []

    async def _fake_revoke(**kwargs):
        recorded.append(kwargs)
        return SimpleNamespace(**kwargs)

    with patch(
        "bisheng.approval.domain.services.user_menu_access_service.UserMenuAccessRepository.revoke_grant",
        new=_fake_revoke,
    ):
        rows = await UserMenuAccessService.revoke_menu_access(
            tenant_id=1,
            user_id=7,
            menu_key="create_knowledge",
            grant_source="approval_instance",
            revoked_by_user_id=1,
            revoked_reason="manual revoke",
        )

    assert [row.menu_key for row in rows] == ["create_knowledge", "knowledge", "admin"]
    assert recorded[0]["revoked_reason"] == "manual revoke"
    assert recorded[-1]["revoked_reason"] is None


@pytest.mark.asyncio
async def test_apply_menu_access_request_uses_gate_when_mode_enabled():
    ApprovalCenterService = importlib.reload(approval_center_service_module).ApprovalCenterService
    login_user = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1)
    db_user = SimpleNamespace(user_id=7, tenant_id=1)

    with (
        patch(
            "bisheng.approval.domain.services.approval_center_service.UserDao.aget_user",
            new_callable=AsyncMock,
            return_value=db_user,
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.DepartmentDao.aget_user_admin_departments",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.LoginUser.get_roles_web_menu",
            new_callable=AsyncMock,
            return_value=([2], ["apps"]),
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.LoginUser.compute_menu_approval_mode_for_menu",
            new_callable=AsyncMock,
            return_value=True,
        ),
        patch.object(
            approval_center_service_module.UserDepartmentDao,
            "aget_user_primary_department",
            return_value=SimpleNamespace(department_id=42),
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalGate.request_or_pass",
            new_callable=AsyncMock,
            return_value=ApprovalGateResult(decision="pending", instance_id=99),
        ) as mock_request,
    ):
        result = await ApprovalCenterService.apply_menu_access_request(
            login_user=login_user,
            menu_key="knowledge",
            menu_name="知识管理",
            reason="need access",
        )

    assert result["instance_id"] == 99
    req = (
        mock_request.await_args.kwargs
        if mock_request.await_args and mock_request.await_args.kwargs
        else mock_request.await_args.args[0]
    )
    assert req.applicant_department_id == 42
    assert req.scenario_code == "menu_access_request"
    assert req.payload_snapshot["menu_key"] == "knowledge"


@pytest.mark.asyncio
async def test_apply_admin_menu_rejected_when_only_workbench_scope_enabled():
    """An admin-area menu can't be applied for when only the workbench scope is on."""
    ApprovalCenterService = importlib.reload(approval_center_service_module).ApprovalCenterService
    login_user = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1)
    db_user = SimpleNamespace(user_id=7, tenant_id=1)

    with (
        patch(
            "bisheng.approval.domain.services.approval_center_service.UserDao.aget_user",
            new_callable=AsyncMock,
            return_value=db_user,
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.DepartmentDao.aget_user_admin_departments",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.LoginUser.get_roles_web_menu",
            new_callable=AsyncMock,
            return_value=([2], ["apps"]),
        ),
        patch(
            # workbench scope on, admin scope off → the resolver returns False for 'knowledge'.
            "bisheng.approval.domain.services.approval_center_service.LoginUser.compute_menu_approval_mode_for_menu",
            new_callable=AsyncMock,
            return_value=False,
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalGate.request_or_pass",
            new_callable=AsyncMock,
        ) as mock_request,
    ):
        with pytest.raises(ApprovalMenuApplyDisabledError):
            await ApprovalCenterService.apply_menu_access_request(
                login_user=login_user,
                menu_key="knowledge",
                menu_name="知识管理",
                reason="need access",
            )

    mock_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_revoke_menu_grant_uses_instance_payload_menu_key():
    ApprovalCenterService = importlib.reload(approval_center_service_module).ApprovalCenterService

    with (
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalInstanceRepository.get_instance",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(
                id=22,
                tenant_id=1,
                applicant_user_id=7,
                payload_snapshot={"menu_key": "knowledge"},
                scenario_code="menu_access_request",
                scenario_name="菜单访问申请",
                business_name="知识管理",
            ),
        ),
        patch(
            "bisheng.approval.domain.services.approval_center_service.UserMenuAccessService.revoke_menu_access",
            new_callable=AsyncMock,
            return_value=[SimpleNamespace(menu_key="knowledge")],
        ) as mock_revoke,
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalInstanceRepository.create_action_log",
            new_callable=AsyncMock,
        ) as mock_action_log,
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalCenterService._write_audit_log",
            new_callable=AsyncMock,
        ) as mock_audit_log,
        patch.object(
            approval_center_service_module.UserDao, "aget_user", return_value=SimpleNamespace(user_id=7, tenant_id=1)
        ),
        patch.object(approval_center_service_module.DepartmentDao, "aget_user_admin_departments", return_value=[]),
        patch.object(approval_center_service_module.LoginUser, "get_roles_web_menu", return_value=([2], ["apps"])),
        patch.object(ApprovalCenterService, "_send_approval_notify") as notify,
    ):
        result = await ApprovalCenterService.revoke_menu_grant(
            instance_id=22,
            operator_user_id=1,
            operator_user_name="admin",
            reason="manual revoke",
        )

    assert result["revoked_keys"] == ["knowledge"]
    mock_revoke.assert_awaited_once()
    mock_action_log.assert_awaited_once()
    logged_action = mock_action_log.await_args.args[0]
    assert logged_action.action == "revoke_grant"
    assert logged_action.detail == {"reason": "manual revoke", "menu_key": "knowledge"}
    assert logged_action.operator_user_name == "admin"
    mock_audit_log.assert_awaited_once()
    assert mock_audit_log.await_args.kwargs["note"] == "菜单访问申请"
    notify.assert_awaited_once()
    assert notify.await_args.kwargs["receiver_user_ids"] == [7]


@pytest.mark.asyncio
async def test_get_roles_web_menu_includes_personal_menu_grants():
    LoginUser = importlib.reload(auth_module).LoginUser
    user = SimpleNamespace(user_id=7, tenant_id=3)
    policy = EffectiveRoles(
        user_id=user.user_id,
        home_tenant_id=user.tenant_id,
        role_ids=(2,),
        roles=(SimpleNamespace(id=2),),
        web_menu=frozenset({"apps"}),
        is_identity_admin=False,
    )

    with (
        patch("bisheng.permission.application.is_tenant_admin", return_value=False) as is_admin,
        patch(
            "bisheng.user.domain.services.auth.UserMenuAccessService.list_effective_menu_grants",
            new_callable=AsyncMock,
            return_value=["workstation", "home"],
        ) as mock_personal_menu,
    ):
        role, web_menu = await LoginUser.get_roles_web_menu(user, is_department_admin=False, policy=policy)

    is_admin.assert_awaited_once_with(7, 3)
    assert role == [2]
    assert set(web_menu) == {"apps", "workstation", "home"}
    mock_personal_menu.assert_awaited_once_with(3, 7)


@pytest.mark.asyncio
async def test_get_roles_web_menu_gives_department_admin_only_system_identity_menu():
    LoginUser = importlib.reload(auth_module).LoginUser
    user = SimpleNamespace(user_id=9, tenant_id=1)
    policy = EffectiveRoles(
        user_id=user.user_id,
        home_tenant_id=user.tenant_id,
        role_ids=(2,),
        roles=(SimpleNamespace(id=2),),
        web_menu=frozenset({"workstation"}),
        is_identity_admin=False,
    )

    with (
        patch(
            "bisheng.user.domain.services.auth.UserMenuAccessService.list_effective_menu_grants",
            new_callable=AsyncMock,
            return_value=["home"],
        ),
    ):
        _, web_menu = await LoginUser.get_roles_web_menu(user, is_department_admin=True, policy=policy)

    assert set(web_menu) == {"admin", "system_config", "sys", "workstation", "home"}
