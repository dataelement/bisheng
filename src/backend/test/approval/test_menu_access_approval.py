import importlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import bisheng.approval.domain.services.approval_center_service as approval_center_service_module
import bisheng.approval.domain.services.user_menu_access_service as user_menu_access_service_module
import bisheng.user.domain.services.auth as auth_module
from bisheng.common.errcode.approval import ApprovalMenuApplyDisabledError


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
            grant_instance_id=99,
            revoked_by_user_id=1,
            revoked_reason="manual revoke",
        )

    assert [row.menu_key for row in rows] == ["create_knowledge", "knowledge", "admin"]
    assert all(call["grant_instance_id"] == 99 for call in recorded)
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
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalGate.request_or_pass",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(model_dump=lambda: {"decision": "pending", "instance_id": 99}),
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
@pytest.mark.parametrize("status", ["approved", "executed"])
async def test_revoke_menu_grant_uses_instance_payload_menu_key(status):
    ApprovalCenterService = importlib.reload(approval_center_service_module).ApprovalCenterService

    with (
        patch(
            "bisheng.approval.domain.services.approval_center_service.ApprovalInstanceRepository.get_instance",
            new_callable=AsyncMock,
            return_value=SimpleNamespace(
                id=22,
                scenario_name="菜单权限申请",
                status=status,
                tenant_id=1,
                applicant_user_id=7,
                payload_snapshot={"menu_key": "knowledge"},
                scenario_code="menu_access_request",
                business_name="知识管理",
            ),
        ),
        patch.object(
            approval_center_service_module.ApprovalInstanceRepository,
            "list_action_logs",
            AsyncMock(return_value=[SimpleNamespace(tenant_id=1, action="approved", operator_user_id=1)]),
        ),
        patch.object(approval_center_service_module.UserDao, "aget_user", AsyncMock(return_value=None)),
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
    ):
        result = await ApprovalCenterService.revoke_menu_grant(
            instance_id=22,
            operator_tenant_id=1,
            operator_user_id=1,
            operator_user_name="admin",
            reason="manual revoke",
        )

    assert result["revoked_keys"] == ["knowledge"]
    mock_revoke.assert_awaited_once()
    assert mock_revoke.await_args.kwargs["grant_instance_id"] == 22
    mock_action_log.assert_awaited_once()
    logged_action = mock_action_log.await_args.args[0]
    assert logged_action.action == "revoke_grant"
    assert logged_action.detail == {"reason": "manual revoke", "menu_key": "knowledge"}
    assert logged_action.operator_user_name == "admin"
    mock_audit_log.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_roles_web_menu_includes_personal_menu_grants():
    LoginUser = importlib.reload(auth_module).LoginUser
    user = SimpleNamespace(user_id=7, tenant_id=3)
    role_rows = [SimpleNamespace(role_id=2)]
    role_access_rows = [SimpleNamespace(third_id="apps")]

    with (
        patch(
            "bisheng.user.domain.services.auth.UserRoleDao.aget_user_roles",
            new_callable=AsyncMock,
            return_value=role_rows,
        ),
        patch(
            "bisheng.user.domain.services.auth.RoleAccessDao.aget_role_access",
            new_callable=AsyncMock,
            return_value=role_access_rows,
        ),
        patch(
            "bisheng.user.domain.services.auth.UserMenuAccessService.list_effective_menu_grants",
            new_callable=AsyncMock,
            return_value=["workstation", "home"],
        ) as mock_personal_menu,
    ):
        role, web_menu = await LoginUser.get_roles_web_menu(user, is_department_admin=False)

    assert role == [2]
    assert set(web_menu) == {"apps", "workstation", "home"}
    mock_personal_menu.assert_awaited_once_with(3, 7)


@pytest.mark.asyncio
async def test_get_roles_web_menu_gives_department_admin_only_system_identity_menu():
    LoginUser = importlib.reload(auth_module).LoginUser
    user = SimpleNamespace(user_id=9, tenant_id=1)

    with (
        patch(
            "bisheng.user.domain.services.auth.UserRoleDao.aget_user_roles",
            new_callable=AsyncMock,
            return_value=[SimpleNamespace(role_id=2)],
        ),
        patch(
            "bisheng.user.domain.services.auth.RoleAccessDao.aget_role_access",
            new_callable=AsyncMock,
            return_value=[SimpleNamespace(third_id="workstation")],
        ),
        patch(
            "bisheng.user.domain.services.auth.UserMenuAccessService.list_effective_menu_grants",
            new_callable=AsyncMock,
            return_value=["home"],
        ),
    ):
        _, web_menu = await LoginUser.get_roles_web_menu(user, is_department_admin=True)

    assert set(web_menu) == {"admin", "system_config", "sys", "workstation", "home"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tenant", "action", "actor", "scenario", "status", "key", "denied"),
    [
        (2, "approved", 1, "menu_access_request", "executed", "knowledge", True),
        (1, "approved", 9, "menu_access_request", "executed", "knowledge", True),
        (1, "rejected", 1, "menu_access_request", "executed", "knowledge", True),
        (1, None, None, "menu_access_request", "executed", "knowledge", True),
        (1, "approved", 1, "app_publish_request", "executed", "knowledge", False),
        (1, "approved", 1, "menu_access_request", "pending", "knowledge", False),
        (1, "approved", 1, "menu_access_request", "withdrawn", "knowledge", False),
        (1, "approved", 1, "menu_access_request", "executed", "", False),
    ],
)
async def test_menu_revocation_checks_scope_before_writing(
    monkeypatch, tenant, action, actor, scenario, status, key, denied
):
    mod = approval_center_service_module
    instance = SimpleNamespace(
        id=22,
        tenant_id=tenant,
        applicant_user_id=7,
        scenario_code=scenario,
        status=status,
        payload_snapshot={"menu_key": key},
    )
    actions = [SimpleNamespace(tenant_id=tenant, action=action, operator_user_id=actor)] if action else []
    monkeypatch.setattr(mod.ApprovalInstanceRepository, "get_instance", AsyncMock(return_value=instance))
    monkeypatch.setattr(mod.ApprovalInstanceRepository, "list_action_logs", AsyncMock(return_value=actions))
    revoke = AsyncMock()
    monkeypatch.setattr(mod.UserMenuAccessService, "revoke_menu_access", revoke)
    error = mod.ApprovalRequestPermissionDeniedError if denied else mod.ApprovalGrantNotRevokableError
    with pytest.raises(error):
        await mod.ApprovalCenterService.revoke_menu_grant(instance_id=22, operator_tenant_id=1, operator_user_id=1)
    revoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_revoke_uses_authenticated_identity_even_if_body_names_approver(monkeypatch):
    from starlette.requests import Request

    from bisheng.approval.api.endpoints.approval_user import ApprovalRevokeReq, revoke_menu_grant

    mod = approval_center_service_module
    instance = SimpleNamespace(id=22, tenant_id=1, scenario_code="menu_access_request", status="executed")
    approval = SimpleNamespace(tenant_id=1, action="approved", operator_user_id=9)
    monkeypatch.setattr(mod.ApprovalInstanceRepository, "get_instance", AsyncMock(return_value=instance))
    monkeypatch.setattr(mod.ApprovalInstanceRepository, "list_action_logs", AsyncMock(return_value=[approval]))
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)})
    body = ApprovalRevokeReq.model_validate({"reason": "revoke", "operator_user_id": 9})
    user = SimpleNamespace(user_id=7, tenant_id=1, user_name="alice")
    with pytest.raises(mod.ApprovalRequestPermissionDeniedError):
        await revoke_menu_grant(instance_id=22, req=body, request=request, login_user=user)
