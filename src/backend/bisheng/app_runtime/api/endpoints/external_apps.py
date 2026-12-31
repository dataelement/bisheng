from typing import Literal

from fastapi import APIRouter, Depends, Response

from bisheng.app_runtime.domain.schemas.external_app import ExternalAppEdit, ExternalAppInput, ExternalPublish
from bisheng.app_runtime.domain.services.external_app_service import ExternalAppService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200

router = APIRouter(tags=["ExternalApp"])
login = Depends(UserPayload.get_login_user)


@router.post("/external-apps")
async def create_external(data: ExternalAppInput, user=Depends(UserPayload.get_app_creator_user)):
    return resp_200(data=await ExternalAppService.create(user, data))


@router.get("/external-apps/{app_id}")
async def read_external(app_id: str, user=login):
    return resp_200(data=await ExternalAppService.detail(user, app_id))


@router.patch("/external-apps/{app_id}")
async def edit_external(app_id: str, data: ExternalAppEdit, user=login):
    return resp_200(data=await ExternalAppService.detail(user, app_id, data))


@router.post("/external-apps/{app_id}/publish")
async def publish_external(app_id: str, data: ExternalPublish, user=login):
    return resp_200(data=await ExternalAppService.change_state(user, app_id, "publish", data.revision))


@router.post("/external-apps/{app_id}/{action}")
async def change_external(app_id: str, action: Literal["stop", "resume"], user=login):
    return resp_200(data=await ExternalAppService.change_state(user, app_id, action))


@router.delete("/external-apps/{app_id}")
async def delete_external(app_id: str, user=login):
    return resp_200(data=await ExternalAppService.change_state(user, app_id, "delete"))


@router.post("/workstation/external-apps/{app_id}/open")
async def open_external(app_id: str, response: Response, user=login):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=await ExternalAppService.resolve_entry(user, app_id))
