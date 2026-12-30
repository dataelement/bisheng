"""Session-bound controls. None of these endpoints accept business arguments."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StrictBool

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.tool.domain.services.mcp_pending import PendingService
from bisheng.tool.domain.services.mcp_turn import browser_reference

router = APIRouter(prefix="/mcp/pending")
User = Annotated[UserPayload, Depends(UserPayload.get_login_user)]


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_write: StrictBool


@router.get("")
@request_scope(RequestScope.PERSONAL)
async def pending(user: User, chat_id: Annotated[str, Query(min_length=1, max_length=256)]) -> UnifiedResponseModel:
    if browser_reference(user) is None:
        return resp_200([])
    return resp_200(await PendingService(user).list_cards(chat_id))


@router.post("/{operation_id}/authorize")
@request_scope(RequestScope.PERSONAL)
async def authorize(operation_id: UUID, user: User) -> UnifiedResponseModel:
    return resp_200(await PendingService(user).authorize(operation_id.hex))


@router.post("/{operation_id}/resume")
@request_scope(RequestScope.PERSONAL)
async def resume(operation_id: UUID, user: User, req: ResumeRequest) -> UnifiedResponseModel:
    return resp_200(await PendingService(user).resume(operation_id.hex, req.confirm_write))


@router.post("/{operation_id}/cancel")
@request_scope(RequestScope.PERSONAL)
async def cancel(operation_id: UUID, user: User) -> UnifiedResponseModel:
    return resp_200(await PendingService(user).cancel(operation_id.hex))
