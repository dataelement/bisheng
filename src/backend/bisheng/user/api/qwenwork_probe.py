import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from bisheng.common.schemas.api import resp_200
from bisheng.user.domain.services.auth import LoginUser
from bisheng.user.domain.services.qwenwork_probe import has_binding, record_binding

router = APIRouter(prefix="/user/qwenwork-probe", tags=["User"], include_in_schema=False)
_CLIENT_MARKER = re.compile(r"(?:^|[\s(;])QwenWorkCN/\d", re.IGNORECASE)


def _require_qwenwork_marker(request: Request) -> None:
    if not _CLIENT_MARKER.search(request.headers.get("user-agent", "")):
        raise HTTPException(status_code=404)


class QwenWorkProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    qwen_user_id: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:@-]+$")]


@router.post("/binding", dependencies=[Depends(_require_qwenwork_marker)])
async def bind_qwenwork_probe_account(
    payload: QwenWorkProbeRequest,
    login_user: Annotated[LoginUser, Depends(LoginUser.get_login_user)],
):
    outcome = await record_binding(payload.qwen_user_id, tenant_id=login_user.tenant_id, user_id=login_user.user_id)
    logger.info("qwenwork_sso_probe binding={}", outcome)
    return resp_200()


@router.post("/check", dependencies=[Depends(_require_qwenwork_marker)])
async def check_qwenwork_probe_account(payload: QwenWorkProbeRequest):
    # The mapping is diagnostic data. Keep hits and misses indistinguishable to callers.
    matched = await has_binding(payload.qwen_user_id)
    logger.info("qwenwork_sso_probe check={}", "hit" if matched else "miss")
    return resp_200()
