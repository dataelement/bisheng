"""Admission for capability management, independent of chat use or upload rights."""

from fastapi import Depends

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.core.context.tenant import tenant_execution_scope


async def require_capability_management(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    if user.is_admin():
        return user
    policy = user._role_policy
    if policy is None:
        raise UnAuthorizedError.http_exception()
    if "capabilities" in policy.web_menu and policy.web_menu.intersection({"workstation", "frontend"}):
        return user
    # Personal approvals and parent-menu dependencies follow the same policy as /user/info.
    with tenant_execution_scope(user.tenant_id):
        await UserPayload.assert_effective_web_menu_contains(user.user_id, "capabilities")
    return user
