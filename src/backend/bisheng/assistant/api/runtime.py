"""Authenticated browser transport for assistant runtime resources."""

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from bisheng.assistant.application.runtime import AssistantRuntimeApplication, InvalidFileRange
from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest
from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200

router = APIRouter(prefix="/assistant/runtime", tags=["Assistant"])


@router.post("/contexts")
async def create_context(body: ContextCreateRequest, actor: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200((await AssistantRuntimeApplication().create_context(body, actor)).model_dump())


@router.get("/contexts/{context_id}")
async def context_status(context_id: str, actor: UserPayload = Depends(UserPayload.get_login_user)):
    app = AssistantRuntimeApplication()
    row = await app._context(context_id, actor)
    return resp_200({"context_id": row.id, "state": row.state})


@router.post("/contexts/{context_id}/heartbeat")
async def context_heartbeat(context_id: str, actor: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200(await AssistantRuntimeApplication().touch(context_id, actor))


@router.delete("/contexts/{context_id}")
async def close_context(context_id: str, actor: UserPayload = Depends(UserPayload.get_login_user)):
    await AssistantRuntimeApplication().close_context(context_id, actor)
    return resp_200()


@router.post("/contexts/{context_id}/attachments")
async def upload_attachment(
    context_id: str, file: UploadFile = File(...), actor: UserPayload = Depends(UserPayload.get_login_user)
):
    maximum = await AttachmentService.current_maximum_bytes()
    content = await file.read(maximum + 1)
    try:
        return resp_200(
            await AssistantRuntimeApplication(maximum_bytes=maximum).upload(context_id, file.filename, content, actor)
        )
    finally:
        await file.close()


@router.get("/files/{file_id}/metadata")
async def file_metadata(file_id: str, actor: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200(await AssistantRuntimeApplication().file_metadata(file_id, actor))


@router.get("/files/{file_id}")
async def download_file(file_id: str, request: Request, actor: UserPayload = Depends(UserPayload.get_login_user)):
    try:
        opened = await AssistantRuntimeApplication().open_file(
            file_id, actor, range_header=request.headers.get("range")
        )
    except InvalidFileRange as exc:
        raise HTTPException(
            status_code=416, detail="Invalid byte range", headers={"Content-Range": f"bytes */{exc.size}"}
        ) from exc
    return StreamingResponse(
        opened["iterator"],
        status_code=opened["status_code"],
        headers=opened["headers"],
        media_type=opened["media_type"],
        background=BackgroundTask(opened["close"]),
    )


@router.get("/models")
async def model_options(
    assistant_id: str | None = None,
    workflow_id: str | None = None,
    node_id: str | None = None,
    version_id: int | None = None,
    actor: UserPayload = Depends(UserPayload.get_login_user),
):
    return resp_200(
        await AssistantRuntimeApplication().selections(
            ContextCreateRequest(assistant_id=assistant_id, workflow_id=workflow_id, node_id=node_id),
            actor,
            version_id=version_id,
        )
    )


@router.get("/skills")
async def skill_options(
    assistant_id: str | None = None,
    workflow_id: str | None = None,
    node_id: str | None = None,
    version_id: int | None = None,
    actor: UserPayload = Depends(UserPayload.get_login_user),
):
    return resp_200(
        await AssistantRuntimeApplication().selections(
            ContextCreateRequest(assistant_id=assistant_id, workflow_id=workflow_id, node_id=node_id),
            actor,
            skills=True,
            version_id=version_id,
        )
    )
