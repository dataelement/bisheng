"""Setup-guide state and system-settings writes (F001). Global super admin only."""

from typing import Any

from fastapi import APIRouter, Body, Depends

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.selfcheck import SelfcheckNotSuperAdminError
from bisheng.common.schemas.api import resp_200
from bisheng.onboarding.domain.models.onboarding_state import OnboardingStateDao
from bisheng.onboarding.domain.schemas.onboarding_schema import OnboardingStateBody
from bisheng.onboarding.domain.services.settings_merge import merge_settings, read_settings

router = APIRouter()


async def get_global_super(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    if not user.is_global_super:
        raise SelfcheckNotSuperAdminError()
    return user


@router.get("/state")
async def get_onboarding_state(user: UserPayload = Depends(get_global_super)):
    row = await OnboardingStateDao.aget_or_init()
    return resp_200({"status": row.status, "current_step": row.current_step})


@router.put("/state")
async def update_onboarding_state(body: OnboardingStateBody, user: UserPayload = Depends(get_global_super)):
    await OnboardingStateDao.asave(body.status, body.current_step, user.user_id)
    return resp_200(body.model_dump())


@router.get("/settings")
def get_onboarding_settings(user: UserPayload = Depends(get_global_super)):
    # Sync handler: blocking DB read, run in the threadpool.
    return resp_200(read_settings())


@router.patch("/settings")
def update_onboarding_settings(updates: dict[str, Any] = Body(...), user: UserPayload = Depends(get_global_super)):
    # Sync handler: the merge does blocking DB and Redis calls, FastAPI runs it in the threadpool.
    merge_settings(updates, user)
    return resp_200()
