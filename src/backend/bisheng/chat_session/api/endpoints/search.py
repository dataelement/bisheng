from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from bisheng.chat_session.domain.services import conversation_search
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200

router = APIRouter(prefix="/chat")


class SearchRequest(BaseModel):
    keyword: str = Field(default="", max_length=100)
    offset: int = Field(default=0, ge=0)


class LocationRequest(BaseModel):
    chat_id: str = Field(min_length=1, max_length=255)
    target: str = Field(min_length=1, max_length=48)
    direction: Literal["around", "older", "newer"] = "around"


@router.post("/search")
def search(
    request: SearchRequest, background: BackgroundTasks, user: UserPayload = Depends(UserPayload.get_login_user)
):
    page = conversation_search.results(user, request.keyword, request.offset)
    if page["indexing"]:
        background.add_task(conversation_search.backfill, conversation_search.actor(user))
    return resp_200(page)


@router.post("/locate")
def locate(request: LocationRequest, user: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200(conversation_search.window(user, request))
