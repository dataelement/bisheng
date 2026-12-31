"""Shared admission for workbench and desktop personal skill uploads."""

from fastapi import Depends

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.linsight import SkillPermissionError
from bisheng.role.domain.menu import UPLOAD


async def require_personal_skill_upload(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    # Use the request's verified role policy, not personal grants from menu approvals.
    policy = user._role_policy
    if not user.is_admin() and (policy is None or UPLOAD not in policy.web_menu):
        raise SkillPermissionError()
    return user
