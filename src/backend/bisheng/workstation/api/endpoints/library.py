"""Personal browser library. Source and owner are resolved by the server."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from bisheng.common.dependencies.personal_files import personal_file_user
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.dsh.domain.schemas.work_files import Key
from bisheng.dsh.infrastructure.work_files import tenant_capacity
from bisheng.knowledge.application.space_upload import make_space_upload_service
from bisheng.workstation.domain.repositories.library import LibraryRepository
from bisheng.workstation.domain.services.library import ENTRY, LibraryObjects, LibraryService

router = APIRouter(prefix="/library")
Entry = Annotated[str, Path(pattern=f"^{ENTRY}$")]
Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: Revision


class Copy(Version):
    request_id: Key
    space_id: int = Field(gt=0)
    parent_id: int | None = Field(default=None, gt=0)


async def personal_library(response: Response, user: UserPayload = Depends(personal_file_user)):
    has_workbench, _ = await user.effective_workbench_admin_flags(user)
    if not has_workbench:
        raise HTTPException(403, "Workbench access required")
    response.headers["Cache-Control"] = "private, no-store"
    objects = LibraryObjects(await get_minio_storage())
    return LibraryService(user, LibraryRepository(user), objects, tenant_capacity())


Library = Annotated[LibraryService, Depends(personal_library)]


@router.get("/items")
async def list_items(
    library: Library,
    q: str = Query("", max_length=1024),
    source: Literal["all", "chat", "work"] = "all",
    order: Literal["asc", "desc"] = "desc",
    cursor: str = Query("", max_length=512),
    limit: int = Query(50, ge=1, le=100),
):
    return resp_200(await library.list_items(q=q, source=source, order=order, cursor=cursor, limit=limit))


@router.post("/items/{entry_id}/download-url")
async def download(entry_id: Entry, body: Version, library: Library):
    return resp_200(await library.download(entry_id, body.revision))


@router.delete("/items/{entry_id}")
async def remove(
    entry_id: Entry,
    library: Library,
    if_match: Annotated[Revision, Header()],
    request_id: Annotated[Key, Header(alias="Idempotency-Key")],
):
    return resp_200(await library.remove(entry_id, if_match, request_id))


@router.post("/items/{entry_id}/copies")
async def copy(entry_id: Entry, body: Copy, library: Library, request: Request):
    space = make_space_upload_service(request, library.user)
    return resp_200(await library.copy(entry_id, body, space))


@router.get("/tasks/{task_id}")
async def task(task_id: Key, library: Library):
    return resp_200(await library.task(task_id))
