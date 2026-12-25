"""Personal Work originals, accessed via the existing enterprise web session."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from bisheng.common.dependencies.personal_files import personal_file_user
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.dsh.api.endpoints.mobile import mobile_service
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Copy, Key, Source, Upload, Version
from bisheng.dsh.domain.services.work_files import WorkFileService
from bisheng.dsh.infrastructure.work_files import tenant_capacity, work_objects
from bisheng.knowledge.application.space_upload import make_space_upload_service


async def get_knowledge_space_service(request: Request, user: UserPayload = Depends(UserPayload.get_login_user)):
    return make_space_upload_service(request, user)


async def personal_files(
    response: Response, user: UserPayload = Depends(personal_file_user), objects=Depends(work_objects)
):
    response.headers["Cache-Control"] = "private, no-store"
    return WorkFileService(
        WorkFiles(user.tenant_id, user.user_id), objects, tenant_limit=tenant_capacity(), account=user
    )


router = APIRouter(prefix="/dsh/work-files")
Files = Annotated[WorkFileService, Depends(personal_files)]


@router.get("")
async def list_work_files(
    files: Files, cursor: str = Query("", pattern="^[a-f0-9]{0,32}$"), limit: int = Query(50, ge=1, le=100)
):
    return resp_200(await files.list_files(cursor, limit))


@router.post("/uploads")
async def create_upload(body: Upload, files: Files):
    return resp_200(await files.reserve(body))


@router.put("/uploads/{task_id}/content")
async def upload_content(task_id: Key, request: Request, files: Files):
    return resp_200(await files.content(task_id, request.stream()))


@router.get("/tasks/{task_id}")
async def work_file_task(task_id: Key, files: Files):
    return resp_200(await files.task(task_id))


@router.post("/upload-requests")
async def mobile_upload(
    body: Source, files: Files, user: UserPayload = Depends(UserPayload.get_login_user), mobile=Depends(mobile_service)
):
    return resp_200(await files.mobile(body, lambda device, request: mobile.rpc(user, device, request)))


@router.get("/{file_id}")
async def work_file_detail(file_id: Key, files: Files):
    return resp_200(await files.detail(file_id))


@router.post("/{file_id}/download-url")
async def download_work_file(file_id: Key, body: Version, files: Files):
    return resp_200(await files.download(file_id, body.version_id))


@router.delete("/{file_id}")
async def remove_work_file(
    file_id: Key,
    files: Files,
    if_match: Annotated[Key, Header()],
    request_id: Annotated[Key, Header(alias="Idempotency-Key")],
):
    return resp_200(await files.remove(file_id, if_match, request_id))


@router.post("/{file_id}/copies")
async def copy_work_file(file_id: Key, body: Copy, files: Files, space=Depends(get_knowledge_space_service)):
    return resp_200(await files.copy(file_id, body, space))
