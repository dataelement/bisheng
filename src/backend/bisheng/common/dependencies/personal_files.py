"""A personal file and its destination must belong to the same admitted tenant."""

from fastapi import Depends, HTTPException

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.request_scope import get_admitted_request_scope


async def personal_file_user(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    # The management target may differ from the signed-in administrator's tenant.
    admitted = get_admitted_request_scope()
    if admitted and (admitted.tenant_id, admitted.user_id) != (user.tenant_id, user.user_id):
        raise HTTPException(403, "Personal files require the signed-in user's home tenant")
    return user
