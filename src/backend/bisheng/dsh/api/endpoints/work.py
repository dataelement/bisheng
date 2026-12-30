"""Work consumes existing browser sessions minted by the Desktop host."""

from typing import Literal

from fastapi import APIRouter, Depends, Form, Path, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, StrictBool

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.core.session_activity import business_activity
from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
from bisheng.dsh.domain.services.work_images import WorkImages
from bisheng.dsh.work_mcp import WorkMcpResponse

router = APIRouter()


class WorkPublicationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.api_route("/dsh/work/mcp", methods=["GET", "POST", "DELETE"])
@business_activity(http=False, rpc_methods=("tools/call",))
async def work_mcp(request: Request, user: UserPayload = Depends(UserPayload.get_login_user)):
    return WorkMcpResponse(request.app.state.work_mcp_runtime, user, connection=request)


@router.get("/dsh/work/publications")
async def publications(user: UserPayload = Depends(UserPayload.get_tenant_admin_user)):
    service = WorkCapabilitiesService(user)
    return resp_200(
        {kind: sorted(await service.publications.list_enabled(user.tenant_id, kind)) for kind in ("tool", "skill")}
    )


@router.post("/dsh/work/image-inputs")
async def work_image_inputs(
    files: list[UploadFile],
    operation_id: str = Form(pattern=r"^[0-9a-f]{32}$"),
    tool_id: int = Form(gt=0),
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    return resp_200(await WorkImages(WorkCapabilitiesService(user)).upload(operation_id, tool_id, files))


@router.get("/dsh/work/image-results/{operation_id}")
async def work_image_results(operation_id: str, user: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200(await WorkImages(WorkCapabilitiesService(user)).status(operation_id))


@router.get("/dsh/work/image-results/{operation_id}/{file_id}")
async def work_image_file(operation_id: str, file_id: str, user: UserPayload = Depends(UserPayload.get_login_user)):
    data, mime = await WorkImages(WorkCapabilitiesService(user)).download(operation_id, file_id)
    return Response(content=data, media_type=mime, headers={"Cache-Control": "private, no-store"})


@router.put("/dsh/work/publications/{kind}/{resource_id}")
async def publish(
    kind: Literal["tool", "skill"],
    body: WorkPublicationInput,
    resource_id: int = Path(gt=0),
    user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    return resp_200(await WorkCapabilitiesService(user).publish(kind, resource_id, body.enabled))


@router.get("/dsh/work/skills/{skill_id}/dependencies")
async def skill_dependencies(
    skill_id: int = Path(gt=0),
    version: str = Query(pattern=r"^[a-f0-9]{64}$"),
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    return resp_200(await WorkCapabilitiesService(user).skill_dependencies(skill_id, version))
