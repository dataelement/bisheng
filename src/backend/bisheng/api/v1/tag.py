from fastapi import APIRouter, Body, Depends, Query, Request

from bisheng.api.services.tag import TagService
from bisheng.api.v1.schemas import resp_200
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.permission_identity import check_tenant_admin
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
from bisheng.database.models.group_resource import ResourceTypeEnum

router = APIRouter(prefix="/tag", tags=["Tag"])


async def get_application_tag_admin(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    tenant_id = get_current_tenant_id()
    if user.is_admin() or (
        tenant_id is not None and tenant_id != DEFAULT_TENANT_ID and await check_tenant_admin(user.user_id, tenant_id)
    ):
        return user
    raise UnAuthorizedError.http_exception()


@router.get("")
def get_all_tag(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    keyword: str = Query(default=None, description="Search keyword ..."),
    page: int = Query(default=0, description="Page"),
    limit: int = Query(default=10, description="Listings Per Page"),
):
    result, total = TagService.get_all_tag(request, login_user, keyword, page, limit)
    return resp_200(data={"data": result, "total": total})


@router.post("")
def create_tag(
    request: Request,
    login_user: UserPayload = Depends(get_application_tag_admin),
    name: str = Body(..., embed=True, description="Label Name"),
):
    result = TagService.create_tag(request, login_user, name)
    return resp_200(result)


@router.put("")
def update_tag(
    request: Request,
    login_user: UserPayload = Depends(get_application_tag_admin),
    tag_id: int = Body(..., embed=True, description="labelID"),
    name: str = Body(..., embed=True, description="Label Name"),
):
    result = TagService.update_tag(request, login_user, tag_id, name)
    return resp_200(result)


@router.delete("")
def delete_tag(
    request: Request,
    login_user: UserPayload = Depends(get_application_tag_admin),
    tag_id: int = Body(..., embed=True, description="labelID"),
):
    TagService.delete_tag(request, login_user, tag_id)
    return resp_200()


@router.post("/link")
def create_tag_link(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tag_id: int = Body(..., embed=True, description="labelID"),
    resource_id: str = Body(..., embed=True, description="reasourseID"),
    resource_type: ResourceTypeEnum = Body(..., embed=True, description="Resource Type"),
):
    result = TagService.create_tag_link(request, login_user, tag_id, resource_id, resource_type)
    return resp_200(result)


@router.delete("/link")
def delete_tag_link(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tag_id: int = Body(..., embed=True, description="labelID"),
    resource_id: str = Body(..., embed=True, description="reasourseID"),
    resource_type: ResourceTypeEnum = Body(..., embed=True, description="Resource Type"),
):
    TagService.delete_tag_link(request, login_user, tag_id, resource_id, resource_type)
    return resp_200()


@router.get("/home")
async def get_home_tag(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """
    Get a list of tags to show on the homepage
    """

    result = await TagService.get_home_tag(request, login_user)
    return resp_200(result)


@router.post("/home")
async def update_home_tag(
    request: Request,
    login_user: UserPayload = Depends(get_application_tag_admin),
    tag_ids: list[int] = Body(..., embed=True, description="labelIDVertical"),
):
    """
    Update the list of tags displayed on the homepage
    """

    result = await TagService.update_home_tag(request, login_user, tag_ids)
    return resp_200(result)
