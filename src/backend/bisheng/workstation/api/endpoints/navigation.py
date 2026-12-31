from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import resp_200
from bisheng.workstation.domain.schemas.navigation import Draft, Version
from bisheng.workstation.domain.services import navigation

router = APIRouter(prefix="/navigation")
admin_dep = Depends(UserPayload.get_tenant_admin_user)


@router.get("")
@request_scope(RequestScope.IDENTITY)
async def employee_navigation(response: Response, user=Depends(UserPayload.get_login_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return resp_200(data=await navigation.employee(user))


@router.get("/admin")
async def read_navigation(response: Response, user=admin_dep):
    response.headers["Cache-Control"] = "private, no-store"
    return resp_200(data=await navigation.admin(user))


@router.get("/admin/apps")
async def navigation_apps(
    response: Response,
    q: str = "",
    kind: Literal["", "external", "hosted"] = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user=admin_dep,
):
    response.headers["Cache-Control"] = "private, no-store"
    return resp_200(data=await navigation.candidates(q.strip(), kind, page, page_size))


@router.put("/admin/draft")
async def save_navigation(body: Draft, user=admin_dep):
    return resp_200(data=await navigation.admin(user, "draft", body))


@router.post("/admin/discard")
async def discard_navigation(body: Version, user=admin_dep):
    return resp_200(data=await navigation.admin(user, "discard", body))


@router.post("/admin/publish")
async def publish_navigation(body: Version, user=admin_dep):
    return resp_200(data=await navigation.admin(user, "publish", body))


@router.post("/admin/inherit")
async def inherit_navigation(body: Version, user=admin_dep):
    return resp_200(data=await navigation.admin(user, "inherit", body))
