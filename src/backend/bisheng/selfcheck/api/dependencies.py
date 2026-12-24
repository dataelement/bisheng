"""Request dependencies shared by the self-check and setup guide endpoints (F001)."""

from fastapi import Depends

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.selfcheck import SelfcheckNotSuperAdminError


async def get_global_super(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    """The login user if they are the global super administrator; otherwise 28202."""
    if not user.is_global_super:
        raise SelfcheckNotSuperAdminError()
    return user
