"""HTTP face of the viewer upload application (F027).

Deliberately a separate router: the existing upload routes must keep their
current meaning for a viewer (18040) and must not grow an approval branch
(design decision 9 / AC-37). Everything here is additive.

The three-step shape exists because a directory batch can be a thousand files:
one multipart request cannot carry it, and streaming each file separately lets a
dropped connection resume instead of restarting.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, Field

from bisheng.api.v1.schemas import resp_200
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.approval import ApprovalRequestPermissionDeniedError
from bisheng.common.errcode.knowledge_space import (
    SpaceUploadRequestNotFoundError,
    SpaceUploadRequestNotWritableError,
)
from bisheng.knowledge.api.dependencies import get_knowledge_space_service
from bisheng.knowledge.application.upload_approval_submit import UploadApprovalSubmitApplication
from bisheng.knowledge.domain.models.knowledge_upload_approval import UploadApprovalStatus
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

# No prefix of its own: this router is included into ``knowledge_space_router``,
# which already carries ``/knowledge/space``. Declaring it twice produced
# ``/knowledge/space/knowledge/space/...``.
router = APIRouter(tags=["knowledge_space_upload_request"])

_STATUSES = (
    UploadApprovalStatus.PENDING,
    UploadApprovalStatus.EXCEPTION,
    UploadApprovalStatus.FAILED,
)


def build_submit_application(space) -> UploadApprovalSubmitApplication:
    """Indirection so a test can exercise the endpoints without MinIO or FGA."""
    return UploadApprovalSubmitApplication(space=space)


class UploadRequestItem(BaseModel):
    index: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=0)
    sha256: str = Field(default="", max_length=64)
    relative_path: str | None = Field(default=None, max_length=1024)


class UploadRequestCreate(BaseModel):
    # Client-generated and reused on retry, so a dropped connection cannot
    # create a second approval for the same selection.
    batch_key: str = Field(min_length=8, max_length=64)
    parent_id: int | None = Field(default=None, gt=0)
    items: list[UploadRequestItem] = Field(min_length=1)


@router.post("/{space_id}/upload-requests")
async def create_upload_request(
    space_id: int,
    body: UploadRequestCreate,
    svc=Depends(get_knowledge_space_service),
):
    application = build_submit_application(svc)
    return resp_200(
        await application.create_request(
            space_id=space_id,
            parent_id=body.parent_id,
            batch_key=body.batch_key,
            items=[item.model_dump() for item in body.items],
        )
    )


@router.put(
    "/{space_id}/upload-requests/{request_id}/items/{index}",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def put_upload_request_item(
    space_id: int,
    request_id: Annotated[int, Path(gt=0)],
    index: Annotated[int, Path(ge=0)],
    request: Request,
    file_name: Annotated[str, Query(min_length=1, max_length=255)],
    size: Annotated[int, Query(ge=0, lt=2**63)],
    sha256: Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")],
    svc=Depends(get_knowledge_space_service),
):
    # ``space_id`` is part of the path so the caller cannot address a batch of
    # another space through a different space's route; the batch row itself is
    # the authority on where its files belong.
    application = build_submit_application(svc)
    return resp_200(
        await application.put_item(
            request_id=request_id,
            index=index,
            file_name=file_name,
            size=size,
            sha256=sha256,
            chunks=request.stream(),
        )
    )


@router.post("/{space_id}/upload-requests/{request_id}/submit")
async def submit_upload_request(
    space_id: int,
    request_id: Annotated[int, Path(gt=0)],
    svc=Depends(get_knowledge_space_service),
):
    application = build_submit_application(svc)
    return resp_200(await application.submit(request_id=request_id))


class UploadRequestBacklogQuery(BaseModel):
    status: str | None = None
    cursor: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


# Registered before ``/upload-requests/{request_id}``: FastAPI matches path
# patterns in declaration order, and "admin" would otherwise be captured by the
# int path parameter and answered with 422.
@router.get("/upload-requests/admin/backlog")
async def list_upload_request_backlog(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Batches still holding storage: the governance view required by AC-26.

    Read-only plus explicit cancel (the cancel itself goes through the approval
    centre's existing cancel / exception-cancel routes). Nothing here expires on
    its own.
    """
    await _require_tenant_admin(login_user)
    statuses = (status,) if status else _STATUSES
    async with _session_factory()() as session:
        rows = await UploadApprovalRepository().alist_backlog(
            session, tenant_id=login_user.tenant_id, statuses=tuple(statuses), limit=limit
        )
    return resp_200({"items": [_describe_row(row, include_waiting=True) for row in rows]})


class UploadRequestCancel(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


@router.post("/upload-requests/admin/{request_id}/cancel")
async def cancel_upload_request(
    request_id: Annotated[int, Path(gt=0)],
    body: UploadRequestCancel,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Explicitly end one batch and release its bytes (AC-26).

    AC-26 makes explicit cancellation the *only* way a submitted batch ends
    without a decision, so an administrator needs a route that reaches both a
    healthy pending instance and one parked in an exception. A draft never
    reached the approval centre, so it is closed here directly.
    """
    await _require_tenant_admin(login_user)
    async with _session_factory()() as session:
        row = await UploadApprovalRepository().afind_by_id(
            session, tenant_id=login_user.tenant_id, request_id=int(request_id)
        )
    if row is None:
        raise SpaceUploadRequestNotFoundError()
    if row.status not in (
        UploadApprovalStatus.DRAFT,
        UploadApprovalStatus.PENDING,
        UploadApprovalStatus.EXCEPTION,
        UploadApprovalStatus.FAILED,
    ):
        raise SpaceUploadRequestNotWritableError(msg="this upload request has already ended")

    if row.instance_id is None:
        # A draft never reached the gate, so there is no instance to cancel: close
        # the row and release its bytes (the handler's terminal hook would look
        # the batch up by instance id and find nothing).
        from bisheng.knowledge.application import upload_approval_staging

        async with _session_factory()() as session:
            moved = await UploadApprovalRepository().acas_status(
                session,
                tenant_id=login_user.tenant_id,
                request_id=int(row.id),
                expect=UploadApprovalStatus.DRAFT,
                to=UploadApprovalStatus.CANCELLED,
            )
            await session.commit()
        if moved:
            await upload_approval_staging.delete_batch(
                tenant_id=int(row.tenant_id), request_id=int(row.id), manifest=row.file_manifest or []
            )
        return resp_200({"request_id": int(row.id), "status": UploadApprovalStatus.CANCELLED})

    from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

    # ``cancel_instance_by_business`` is the approval centre's own "the thing
    # this request was about is gone" path: it closes the instance, notifies the
    # approvers, and fires ``on_cancelled`` (which deletes the staged bytes).
    await ApprovalCenterService.cancel_instance_by_business(
        instance_id=int(row.instance_id),
        reason=body.reason,
        operator_user_id=login_user.user_id,
        operator_user_name=login_user.user_name,
    )
    return resp_200({"request_id": int(row.id), "status": UploadApprovalStatus.CANCELLED})


@router.get("/upload-requests/{request_id}")
async def read_upload_request(
    request_id: Annotated[int, Path(gt=0)],
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """One batch, for its applicant or an administrator.

    Approvers do not need this route: the approval detail already renders the
    space, the target folder and the file list from ``build_detail`` and applies
    the approval centre's own read guard.
    """
    row = await _read_visible_row(request_id, login_user)
    return resp_200(_describe_row(row))


@router.get("/upload-requests/{request_id}/files/{index}/preview")
async def preview_upload_request_file(
    request_id: Annotated[int, Path(gt=0)],
    index: Annotated[int, Path(ge=0)],
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Parse one staged file so the reader can actually open it (F027).

    Reading is scoped to this batch — applicant, administrator, or a holder of a
    task on its approval instance. "Can see the space" is deliberately not
    enough: the batch is not part of the space yet (AC-21), and letting every
    member read files that were never admitted would leak the submission itself.
    """
    from bisheng.knowledge.application import upload_approval_preview as preview

    async with _session_factory()() as session:
        row = await UploadApprovalRepository().afind_by_id(
            session, tenant_id=login_user.tenant_id, request_id=int(request_id)
        )
    if row is None:
        raise SpaceUploadRequestNotFoundError()

    item = next((one for one in (row.file_manifest or []) if int(one.get("index", -1)) == int(index)), None)
    if item is None:
        raise SpaceUploadRequestNotFoundError()

    async def check_reader() -> None:
        # A stranger gets "does not exist", not 403: a 403 would confirm that this
        # batch id is real (same rule as the detail route).
        if int(row.applicant_user_id) == int(login_user.user_id):
            return
        if getattr(login_user, "is_global_super", False) or (
            getattr(login_user, "is_admin", None) and login_user.is_admin()
        ):
            return
        if await preview._is_approver_of(row.instance_id, login_user.user_id):
            return
        raise SpaceUploadRequestNotFoundError()

    staged = await preview.read_staged_preview(row=row, item=item, login_user=login_user, check_reader=check_reader)
    return resp_200(
        {
            "request_id": int(row.id),
            "index": int(index),
            "file_name": item.get("name"),
            "size": item.get("size"),
            "parse_type": staged.parse_type,
            "file_url": staged.file_url,
            "chunks": staged.chunks,
            "partitions": staged.partitions,
        }
    )


def _session_factory():
    from bisheng.core.database import get_async_db_session

    return get_async_db_session


async def _require_tenant_admin(login_user) -> None:
    from bisheng.permission.application import is_tenant_admin

    if getattr(login_user, "is_global_super", False):
        return
    if getattr(login_user, "is_admin", None) and login_user.is_admin():
        return
    if not await is_tenant_admin(login_user.user_id, login_user.tenant_id):
        raise ApprovalRequestPermissionDeniedError()


async def _read_visible_row(request_id: int, login_user):
    async with _session_factory()() as session:
        row = await UploadApprovalRepository().afind_by_id(
            session, tenant_id=login_user.tenant_id, request_id=int(request_id)
        )
    if row is None:
        raise SpaceUploadRequestNotFoundError()
    if row.applicant_user_id == login_user.user_id:
        return row
    try:
        await _require_tenant_admin(login_user)
    except ApprovalRequestPermissionDeniedError:
        raise SpaceUploadRequestNotFoundError() from None
    return row


def _describe_row(row, *, include_waiting: bool = False) -> dict:
    from datetime import UTC, datetime

    manifest = row.file_manifest or []
    data = {
        "request_id": int(row.id),
        "space_id": int(row.space_id),
        "parent_id": int(row.parent_id) if row.parent_id is not None else None,
        "applicant_user_id": int(row.applicant_user_id),
        "applicant_user_name": row.applicant_user_name,
        "instance_id": int(row.instance_id) if row.instance_id is not None else None,
        "status": row.status,
        "file_count": int(row.file_count),
        "total_bytes": int(row.total_bytes),
        "error_summary": row.error_summary,
        "files": [
            {
                "name": item.get("name"),
                "size": item.get("size"),
                "relative_path": item.get("relative_path"),
                "state": item.get("state"),
                "file_id": item.get("file_id"),
            }
            for item in manifest
        ],
        "done_count": sum(1 for item in manifest if item.get("state") == "done"),
        "created_at": row.create_time.isoformat() if row.create_time else None,
    }
    if include_waiting:
        created = row.create_time
        if created is not None:
            reference = datetime.now(UTC).replace(tzinfo=None)
            data["waiting_seconds"] = max(0, int((reference - created).total_seconds()))
    return data
