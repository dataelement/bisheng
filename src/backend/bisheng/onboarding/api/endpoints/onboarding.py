"""Setup-guide state and system-settings writes (F001). Global super admin only."""

from typing import Any, Literal

from fastapi import APIRouter, Body, Depends

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.selfcheck import SelfcheckNotSuperAdminError
from bisheng.common.schemas.api import resp_200
from bisheng.onboarding.domain.schemas.onboarding_schema import OnboardingStateBody
from bisheng.onboarding.domain.services import env_checks, parse_test
from bisheng.onboarding.domain.services.onboarding_state_service import OnboardingStateService
from bisheng.onboarding.domain.services.settings_merge import merge_settings, read_settings

router = APIRouter()


async def get_global_super(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    if not user.is_global_super:
        raise SelfcheckNotSuperAdminError()
    return user


@router.get("/state")
async def get_onboarding_state(user: UserPayload = Depends(get_global_super)):
    row = await OnboardingStateService.get_or_init()
    return resp_200({"status": row.status, "current_step": row.current_step})


@router.put("/state")
async def update_onboarding_state(body: OnboardingStateBody, user: UserPayload = Depends(get_global_super)):
    await OnboardingStateService.save(body.status, body.current_step, user.user_id)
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


@router.post("/env-checks")
async def run_env_checks(user: UserPayload = Depends(get_global_super)):
    """Step 1 (AC-08): the deployment-file probes, run inline and read-only."""
    return resp_200(await env_checks.run_checks(env_checks.env_item_ids()))


@router.post("/capability-checks/{name}")
async def run_capability_check(name: Literal["office", "information"], user: UserPayload = Depends(get_global_super)):
    """Step 7 (AC-14): test OnlyOffice or the information service right after saving it."""
    return resp_200(await env_checks.run_checks(env_checks.CAPABILITY_ITEMS[name]))


@router.post("/parse-test")
async def run_parse_test(user: UserPayload = Depends(get_global_super)):
    """Step 4 (AC-11): parse the built-in sample with the saved loader."""
    return resp_200(await parse_test.parse_sample(user.user_id))
