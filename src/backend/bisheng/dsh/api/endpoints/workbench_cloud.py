"""What the Desktop needs to know before it writes a workbench development instruction (F009, plan v1.4 §4.9.1).

The instruction tells the Agent whether a cloud-capable workbench is possible for
this employee on this server, and if not, why and whether an application can be
filed. The Desktop only has its own session; the three facts live here.
"""

from fastapi import APIRouter, Depends
from loguru import logger

from bisheng.common.services.config_service import settings
from bisheng.database.models.role_access import WebMenuResource
from bisheng.dsh.api.dependencies import desktop_principal
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.domain.services.access import DshPrincipal, principal_scope

router = APIRouter(prefix="/dsh/workbench-cloud", route_class=DshRoute)

CLOUD_MENU_KEY = WebMenuResource.PLUGIN_WORKBENCH_CLOUD.value
MENU_SCENARIO = "menu_access_request"


async def _is_administrator(user_id: int, tenant_id: int) -> bool:
    """Platform administrators (the identity admin role) and tenant administrators alike."""
    from bisheng.common.permission_identity import check_tenant_admin
    from bisheng.role.application.effective_roles import load_effective_roles

    try:
        if (await load_effective_roles(user_id)).is_identity_admin:
            return True
    except Exception as exc:  # advisory: the tenant-admin probe below still decides
        logger.debug("workbench_cloud.context identity-admin probe failed user={}: {}", user_id, exc)
    return await check_tenant_admin(user_id, tenant_id)


async def _holds_cloud_menu(user_id: int) -> bool:
    from bisheng.user.domain.services.auth import LoginUser

    return await LoginUser.effective_web_menu_contains(user_id, CLOUD_MENU_KEY)


async def _can_apply(user_id: int) -> bool:
    """The same flag the menu-access application endpoint checks: the role shows unauthorized menus and allows applying for them."""
    from bisheng.user.domain.models.user import UserDao
    from bisheng.user.domain.services.auth import LoginUser

    user = await UserDao.aget_user(user_id)
    if user is None:
        return False
    return bool(await LoginUser.compute_menu_approval_mode_for_menu(user, CLOUD_MENU_KEY))


async def _pending_application(user_id: int, tenant_id: int) -> dict | None:
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository

    duplicate = await ApprovalInstanceRepository.find_duplicate_active_instance(
        tenant_id=tenant_id,
        scenario_code=MENU_SCENARIO,
        business_key=f"menu:{CLOUD_MENU_KEY}:user:{user_id}",
        applicant_user_id=user_id,
    )
    if duplicate is None:
        return None
    return {"instance_id": duplicate.id, "status": duplicate.status}


async def workbench_cloud_context(user_id: int, tenant_id: int) -> dict:
    runtime_enabled = bool(settings.app_runtime.enabled)
    administrator = await _is_administrator(user_id, tenant_id)
    cloud_allowed = administrator or await _holds_cloud_menu(user_id)
    can_apply = False
    pending = None
    if not cloud_allowed:
        can_apply = await _can_apply(user_id)
        pending = await _pending_application(user_id, tenant_id)
    return {
        "runtime_enabled": runtime_enabled,
        "administrator": administrator,
        "cloud_allowed": cloud_allowed,
        "menu_key": CLOUD_MENU_KEY,
        "can_apply": can_apply,
        "pending_application": pending,
    }


@router.get("/context")
async def context(principal: DshPrincipal = Depends(desktop_principal)):
    with principal_scope(principal):
        return await workbench_cloud_context(int(principal.user_id), int(principal.tenant_id))
