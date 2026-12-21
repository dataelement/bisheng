import json
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from loguru import logger
from pydantic import BaseModel
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from bisheng.approval.dependencies import get_approval_status_read_port
from bisheng.approval.domain.ports.approval_status_reader import ApprovalStatusReadPort
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import ServerError
from bisheng.common.schemas.api import SSEResponse, resp_200
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.knowledge.api.dependencies import (
    get_knowledge_space_chat_service,
    get_knowledge_space_file_change_service,
    get_knowledge_space_service,
)
from bisheng.knowledge.domain.models.folder_deletion import public_metadata
from bisheng.knowledge.domain.models.knowledge_file import FileType
from bisheng.knowledge.domain.schemas.folder_deletion import FolderDeletionQuery, FolderReconcileRequest
from bisheng.knowledge.domain.schemas.knowledge_space_download_schema import DownloadManifestRequest
from bisheng.knowledge.domain.schemas.knowledge_space_file_change_schema import (
    FileBatchDeleteMutationResp,
    FileBatchRenameMutationResp,
    FileBatchRenameReq,
    FileMoveMutationResp,
    FileMutationItemResult,
    FileMutationResult,
    KnowledgeSpaceFolderUploadStageReq,
    KnowledgeSpaceUploadIdsReq,
    ResourceMutationItemResult,
)
from bisheng.knowledge.domain.schemas.knowledge_space_schema import (
    BatchDeleteReq,
    BatchDownloadReq,
    ChatFolderReq,
    ChatReq,
    DepartmentKnowledgeSpaceAdminReplaceReq,
    DepartmentKnowledgeSpaceBatchCreateReq,
    DepartmentKnowledgeSpaceVisibilityReq,
    FileEncodingUpdateReq,
    FileMoveReq,
    FileRenameReq,
    FolderCreateReq,
    FolderRenameReq,
    KnowledgeChatSessionResponse,
    KnowledgeSpaceCreateReq,
    KnowledgeSpaceUpdateReq,
    WebLinkCreateReq,
)
from bisheng.knowledge.domain.schemas.knowledge_space_recycle_schema import (
    RECYCLE_BATCH_LIMIT,
    RecycleIds,
    RecycleSort,
    RecycleSortOrder,
)
from bisheng.knowledge.domain.services.department_knowledge_space_service import (
    DepartmentKnowledgeSpaceService,
)
from bisheng.knowledge.domain.services.knowledge_folder_deletion_service import (
    KnowledgeFolderDeletionService,
)
from bisheng.knowledge.domain.services.knowledge_space_chat_service import (
    KnowledgeSpaceChatService,
)
from bisheng.knowledge.domain.services.knowledge_space_download_stream import DownloadStream
from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import (
    recycle_result_payload,
    request_recycle_mutations,
)
from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService
from bisheng.knowledge.domain.services.knowledge_space_service import (
    KnowledgeSpaceService,
)
from bisheng.llm.domain.services.model_rate_limit import (
    ModelCallEntry,
    ModelCallResumeMode,
    ModelRateLimitService,
    RecoveryAction,
    RecoveryCommand,
)
from bisheng.llm.domain.services.model_recovery_service import (
    ModelRecoveryService,
    RecoveryNotAllowedError,
    build_recovery_rejected_sse,
)
from bisheng.workstation.domain.services.workstation_service import WorkStationService

router = APIRouter(prefix="/knowledge/space", tags=["knowledge_space"])

SPACE_FILE_PREVIEW_PERMISSION_ACTION = None
SPACE_FILE_DOWNLOAD_PERMISSION_ACTION = "download"


class KnowledgeChatRecoveryRequest(BaseModel):
    attempt_id: str
    subject_id: str
    action: RecoveryAction
    target_model_id: int | None = None


class KnowledgeChatRecoveryPort:
    def __init__(self, space_id: int, service: KnowledgeSpaceChatService) -> None:
        self._space_id = space_id
        self._service = service
        self.question: ChatMessage | None = None

    async def ensure_subject_access(self, execution) -> None:
        try:
            message = await ChatMessageDao.aget_message_by_id(int(execution.subject_id))
        except (TypeError, ValueError) as exc:
            raise RecoveryNotAllowedError("knowledge execution subject is invalid") from exc
        if message is None or message.user_id != self._service.login_user.user_id:
            raise RecoveryNotAllowedError("knowledge execution subject is unavailable")
        try:
            extra = json.loads(message.extra or "{}")
            recovery = extra["recovery_request"]
            content = json.loads(message.message or "{}")
            if str(message.id) != execution.execution_id:
                raise RecoveryNotAllowedError("knowledge recovery identity does not match")
            execution.active_model_id = int(content["model_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RecoveryNotAllowedError("knowledge recovery metadata is unavailable") from exc
        if int(recovery.get("space_id", 0)) != self._space_id:
            raise RecoveryNotAllowedError("knowledge execution belongs to another space")
        if recovery.get("mode") == "file":
            await self._service._require_file_view_permission(self._space_id, int(recovery["file_id"]))
        else:
            folder_id = int(recovery.get("folder_id", 0))
            if folder_id:
                await self._service._require_folder_view_permission(self._space_id, folder_id)
            else:
                await self._service._require_space_view_permission(self._space_id)
        self.question = message

    async def ensure_target_model(self, execution, model_id: int, *, allow_busy: bool = False) -> None:
        if not allow_busy:
            states = await ModelRateLimitService().list_model_states(
                self._service.login_user.tenant_id,
                [model_id],
            )
            if states[model_id].rate_limit_state.value != "normal":
                raise RecoveryNotAllowedError("target model is rate limited")


def _resource_payload(resource: Any) -> dict | None:
    if resource is None:
        return None
    if isinstance(resource, dict):
        payload = dict(resource)
    elif hasattr(resource, "model_dump"):
        payload = resource.model_dump()
    else:
        raise TypeError("mutation resource must be a mapping or pydantic model")
    if payload.get("user_metadata"):
        payload["user_metadata"] = public_metadata(payload["user_metadata"])
    for forbidden_key in ("object_name", "storage_object_name", "tenant_id"):
        payload.pop(forbidden_key, None)
    return payload


def _single_mutation_payload(result) -> FileMutationResult:
    return FileMutationResult(
        decision=result.decision,
        approval_instance_id=result.approval_instance_id,
        change_request_id=result.change_request_id,
        resource=_resource_payload(result.resource),
        error_code=result.error_code,
        error_message=result.error_message,
    )


def _mutation_item_payload(item: dict, result) -> FileMutationItemResult:
    return FileMutationItemResult(
        input_id=str(item["input_id"]),
        resource_type=item["type"],
        decision=result.decision,
        resource=_resource_payload(result.resource),
        approval_instance_id=result.approval_instance_id,
        change_request_id=result.change_request_id,
        error_code=result.error_code,
        error_message=result.error_message,
    )


def _resource_item_payload(item: dict, result) -> ResourceMutationItemResult:
    return ResourceMutationItemResult(
        id=int(item["id"]),
        type=item["type"],
        resource=_resource_payload(result.resource),
        approval_instance_id=result.approval_instance_id,
        change_request_id=result.change_request_id,
        error_code=result.error_code,
        error_message=result.error_message,
        operation_id=result.operation_id,
        outcome_unknown=result.outcome_unknown,
    )


async def _request_item_changes(
    *,
    owner_service,
    change_service,
    space_id: int,
    action: str,
    items: list[dict],
    **kwargs,
):
    commands = await owner_service.build_file_change_commands(
        action=action,
        space_id=space_id,
        items=items,
        **kwargs,
    )
    return await change_service.request_changes(commands)


# ──────────────────────────── Space CRUD ──────────────────────────────────────


# No `@require_quota` here, unlike assistant / workflow / tool. Those have no
# domain-level quota check, so the decorator is their only gate. Knowledge spaces
# gate inside `KnowledgeSpaceService._assert_space_creation_quota`, which also
# covers the two paths the decorator cannot reach (the v2 open API in
# `open_endpoints/filelib.py` and the F050 prospective-grant GETs). Keeping the
# decorator would only duplicate the COUNT and — because it runs first — replace
# the domain error 18001 ("创建知识空间数量已达上限") with the generic 19402
# ("当前角色配额已用尽"), losing which resource actually ran out.
@router.post("")
async def create_space(
    req: KnowledgeSpaceCreateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    space = await svc.create_knowledge_space(
        name=req.name,
        description=req.description,
        icon=req.icon,
        auth_type=req.auth_type,
        is_released=req.is_released,
        auto_tag_enabled=req.auto_tag_enabled,
        auto_tag_library_id=req.auto_tag_library_id,
        auto_tag_custom_tags=req.auto_tag_custom_tags,
        creation_request_id=req.creation_request_id,
        initial_permissions=req.initial_permissions,
    )
    return resp_200(space)


@router.get("/auto-tag-visibility")
async def get_auto_tag_visibility(
    _: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """Whether the knowledge-space auto-tag UI is enabled for the current tenant.

    Read-only for any logged-in user; respects the same root→tenant inheritance
    as the rest of the workstation knowledge-space config.
    """
    (
        cfg,
        _inherited,
        _src,
        _has_override,
    ) = await WorkStationService.get_knowledge_space_config_with_meta()
    visible = bool(getattr(cfg, "auto_tag_visible", False)) if cfg else False
    return resp_200({"visible": visible})


@router.get("/creation-permission-context")
async def get_creation_permission_context(
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.get_creation_permission_context())


@router.get("/creation-grant-subjects/users")
async def list_creation_grant_users(
    keyword: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.list_creation_grant_users(keyword=keyword, page=page, page_size=page_size))


@router.get("/creation-grant-subjects/users/tree/children")
async def list_creation_grant_user_tree_children(
    parent_id: int | None = None,
    user_page: int = Query(1, ge=1),
    user_page_size: int = Query(100, ge=1, le=500),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """The person picker's tree while the space is still being created."""
    return resp_200(
        await svc.list_creation_grant_user_tree_children(
            parent_id=parent_id,
            user_page=user_page,
            user_page_size=user_page_size,
        )
    )


@router.get("/creation-grant-subjects/users/tree/search")
async def search_creation_grant_user_tree(
    keyword: str = "",
    limit: int = Query(50, ge=1, le=200),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.search_creation_grant_user_tree(keyword=keyword, limit=limit))


@router.get("/creation-grant-subjects/user-groups")
async def list_creation_grant_user_groups(
    keyword: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.list_creation_grant_user_groups(keyword=keyword, page=page, page_size=page_size))


@router.get("/creation-grant-subjects/departments/children")
async def list_creation_grant_department_children(
    parent_id: int | None = None,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.list_creation_grant_department_children(parent_id=parent_id))


@router.get("/creation-grant-subjects/departments/search")
async def search_creation_grant_departments(
    keyword: str = "",
    limit: int = Query(50, ge=1, le=200),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.search_creation_grant_departments(keyword=keyword, limit=limit))


@router.get("/creation-grant-subjects/departments/{department_id}/path-tree")
async def get_creation_grant_department_path(
    department_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(await svc.get_creation_grant_department_path(department_id))


@router.get("/{space_id}/info")
async def get_space_info(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    space_info = await svc.get_space_info(space_id)
    return resp_200(space_info)


@router.put("/{space_id}")
async def update_space(
    space_id: int,
    req: KnowledgeSpaceUpdateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    space = await svc.update_knowledge_space(
        space_id=space_id,
        name=req.name,
        description=req.description,
        icon=req.icon,
        auth_type=req.auth_type,
        is_released=req.is_released,
        auto_tag_enabled=req.auto_tag_enabled,
        auto_tag_library_id=req.auto_tag_library_id,
        auto_tag_custom_tags=req.auto_tag_custom_tags,
    )
    return resp_200(space)


@router.post("/{space_id}/set-pin")
async def set_channel_pin(
    space_id: int,
    is_pined: bool = Body(default=True, embed=True),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    """Set channel pin status."""
    await svc.pin_space(space_id, is_pined)
    return resp_200(data=True)


@router.delete("/{space_id}")
async def delete_space(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    await svc.delete_space(space_id)
    return resp_200()


@router.get("/{space_id}/recycle_bin")
async def list_space_recycle_bin(
    space_id: int,
    keyword: str | None = None,
    page_size: int = Query(default=10, ge=1, le=100),
    cursor: str | None = None,
    deleter_id: int | None = Query(default=None, gt=0),
    file_type: int | None = Query(default=None, ge=0, le=1),
    sort_by: RecycleSort = "delete_time",
    sort_order: RecycleSortOrder = "desc",
    access_only: bool = False,
    approval_status_port: ApprovalStatusReadPort = Depends(get_approval_status_read_port),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    return resp_200(await KnowledgeSpaceRecycleService(svc, approval_status_port=approval_status_port).list_items(
        space_id, keyword=keyword, page_size=page_size, cursor=cursor,
        deleter_id=deleter_id, file_type=file_type, sort_by=sort_by,
        sort_order=sort_order, access_only=access_only,
    ))


@router.post("/{space_id}/recycle_bin/trash")
async def trash_space_recycle_items(
    space_id: int,
    req: RecycleIds,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
):
    results = await request_recycle_mutations(svc, change_service, space_id, [(item_id, None) for item_id in req.ids])
    return resp_200({"items": [recycle_result_payload(i, result) for i, result in zip(req.ids, results, strict=True)]})


@router.post("/{space_id}/recycle_bin/restore")
async def restore_space_recycle_items(
    space_id: int,
    req: RecycleIds,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
):
    results = await request_recycle_mutations(
        svc, change_service, space_id, [(item_id, None) for item_id in req.ids], restore=True,
    )
    return resp_200({"items": [recycle_result_payload(i, result) for i, result in zip(req.ids, results, strict=True)]})


@router.post("/{space_id}/recycle_bin/purge")
async def purge_space_recycle_items(
    space_id: int,
    req: RecycleIds,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    return resp_200(await KnowledgeSpaceRecycleService(svc).purge(space_id, req.ids))


@router.post("/{space_id}/recycle_bin/clear")
async def clear_space_recycle_bin(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    return resp_200(await KnowledgeSpaceRecycleService(svc).clear(space_id))


# ──────────────────────────── Space Listings ───────────────────────────────────


@router.get("/uploadable")
async def list_uploadable_spaces(
    keyword: str | None = Query(default=None, description="substring filter on space name"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """F028: list knowledge spaces where the user has ``upload_file`` permission.

    Powers the ``AddToKnowledgeModal`` data source for the workstation
    conversation-export flow. Returns a flat list (no cursor pagination —
    INV-6 豁免, see spec §3): per-user uploadable spaces typically number
    in the dozens. Body returns ``{"data": [{"id", "name", "icon", "description"}]}``.
    """
    spaces = await svc.list_uploadable_spaces(keyword=keyword)
    return resp_200(
        {
            "data": [
                {
                    "id": s.id,
                    "name": s.name or "",
                    "icon": None,
                    "description": s.description,
                }
                for s in spaces
            ]
        }
    )


@router.get("/mine")
async def get_my_created_spaces(
    order_by: str = "update_time",
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    spaces = await svc.get_my_created_spaces(order_by)
    return resp_200(spaces)


@router.get("/managed")
async def get_my_managed_spaces(
    order_by: str = "name",
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    spaces = await svc.get_my_managed_spaces(order_by)
    return resp_200(spaces)


@router.get("/joined")
async def get_my_followed_spaces(
    order_by: str = "update_time",
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    spaces = await svc.get_my_followed_spaces(order_by)
    return resp_200(spaces)


@router.get("/department")
async def get_my_department_spaces(
    request: Request,
    order_by: str = "update_time",
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    spaces = await DepartmentKnowledgeSpaceService.get_user_department_spaces(
        request=request,
        login_user=login_user,
        order_by=order_by,
    )
    return resp_200(spaces)


@router.get("/department/all")
async def get_all_department_spaces(
    request: Request,
    order_by: str = "update_time",
    include_hidden: bool = False,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        spaces = await DepartmentKnowledgeSpaceService.get_all_department_spaces(
            request=request,
            login_user=login_user,
            order_by=order_by,
            include_hidden=include_hidden,
        )
        return resp_200(spaces)
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.post("/department/visibility")
async def set_department_spaces_visibility(
    req: DepartmentKnowledgeSpaceVisibilityReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        changed = await DepartmentKnowledgeSpaceService.set_spaces_hidden(
            login_user=login_user,
            req=req,
        )
        return resp_200({"changed": changed})
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.put("/department/{department_id}/admin")
async def replace_department_space_admin(
    department_id: int,
    req: DepartmentKnowledgeSpaceAdminReplaceReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """F045: atomically replace the single space admin (super admin only)."""
    try:
        space = await DepartmentKnowledgeSpaceService.replace_admin(
            request=request,
            login_user=login_user,
            department_id=department_id,
            new_admin_user_id=req.admin_user_id,
        )
        return resp_200(space)
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.post("/department/batch-create")
async def batch_create_department_spaces(
    req: DepartmentKnowledgeSpaceBatchCreateReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        spaces = await DepartmentKnowledgeSpaceService.batch_create_spaces(
            request=request,
            login_user=login_user,
            req=req,
        )
        return resp_200(spaces)
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.get("/square")
async def get_knowledge_square(
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_knowledge_square(keyword, page, page_size)
    return resp_200(result)


@router.get("/{space_id}/public-preview/children")
async def list_public_preview_children(
    space_id: int,
    parent_id: int | None = Query(default=None, ge=1),
    cursor: str | None = None,
    page_size: int = Query(default=20, ge=1, le=100),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    return resp_200(
        await svc.list_public_preview_children(space_id, parent_id=parent_id, cursor=cursor, page_size=page_size)
    )


@router.get("/{space_id}/children")
async def list_space_children(
    space_id: int,
    parent_id: int | None = None,
    file_ids: list[int] = Query(default=None, description="精确文件ID列表"),
    order_field: str = "file_type",
    order_sort: str = "asc",
    file_status: list[int] = Query(default=None, description="文件状态列表"),
    page_size: int = 40,
    cursor: str | None = Query(
        default=None,
        description="F027 cursor-based pagination token from the previous response's "
        "`next_cursor`. Omit (or pass empty) to fetch the first page.",
    ),
    file_type: int | None = Query(default=None, description="0=DIR only, 1=FILE only, empty=both"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """List space children (F027 cursor-based pagination).

    Response shape (PageInfiniteCursorData): ``{data, page_size, has_more, next_cursor}``.
    The legacy ``total`` / ``page`` fields have been removed (AC-03).
    """
    result = await svc.list_space_children(
        space_id,
        parent_id,
        file_ids,
        order_field,
        order_sort,
        file_status=file_status,
        cursor=cursor,
        page_size=page_size,
        file_type=file_type,
    )
    return resp_200(result)


@router.get("/{space_id}/search")
async def search_space_children(
    space_id: int,
    parent_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
    order_field: str = "file_type",
    order_sort: str = "asc",
    tag_ids: list[int] = Query(default=None, description="标签ID列表"),
    file_status: list[int] = Query(default=None, description="文件状态列表"),
    keyword: str | None = None,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.search_space_children(
        space_id,
        parent_id,
        tag_ids=tag_ids,
        keyword=keyword,
        page=page,
        page_size=page_size,
        file_status=file_status,
        order_field=order_field,
        order_sort=order_sort,
    )
    return resp_200(result)


@router.get("/{space_id}/tag")
async def get_space_tag(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.get_space_tags(space_id)
    return resp_200(result)


@router.post("/{space_id}/tag")
async def add_space_tags(
    space_id: int,
    tag_name: str = Body(..., embed=True, description="标签名称"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.add_space_tag(space_id, tag_name)
    return resp_200(result)


@router.delete("/{space_id}/tag")
async def delete_space_tags(
    space_id: int,
    tag_id: int = Body(..., embed=True, description="标签ID"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.delete_space_tag(space_id, tag_id)
    return resp_200(result)


# ──────────────────────────── Folders ─────────────────────────────────────────


@router.post("/{space_id}/folders")
async def add_folder(
    space_id: int,
    req: FolderCreateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    folder = await svc.add_folder(
        knowledge_id=space_id,
        folder_name=req.name,
        parent_id=req.parent_id,
    )
    return resp_200(folder)


@router.post("/{space_id}/folders/upload")
async def upload_folder(
    space_id: int,
    req: KnowledgeSpaceFolderUploadStageReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    items = [
        {
            "input_id": item.upload_id,
            "type": "file",
            "upload_id": item.upload_id,
            "relative_path": item.relative_path,
        }
        for item in req.items
    ]
    results = await _request_item_changes(
        owner_service=svc,
        change_service=change_service,
        space_id=space_id,
        action="upload",
        items=items,
        parent_id=req.parent_id,
    )
    return resp_200([_mutation_item_payload(item, result) for item, result in zip(items, results, strict=True)])


@router.put("/{space_id}/folders/{folder_id}")
async def rename_folder(
    space_id: int,
    folder_id: int,
    req: FolderRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    command = await svc.build_file_change_command(
        action="rename",
        space_id=space_id,
        resource_id=folder_id,
        resource_type="folder",
        name=req.name,
    )
    return resp_200(_single_mutation_payload(await change_service.request_change(command)))


@router.post("/{space_id}/folder-deletions/status")
async def folder_deletion_status(
    space_id: int, req: FolderDeletionQuery, svc: KnowledgeSpaceService = Depends(get_knowledge_space_service)
):
    items = await KnowledgeFolderDeletionService(space_id).query(
        svc, req.folder_ids, {item.folder_id: item.operation_id for item in req.known_operations}
    )
    return resp_200({"items": items})


@router.post("/{space_id}/folder-deletions/{operation_id}/reconcile")
async def reconcile_folder_deletion(
    space_id: int,
    operation_id: Annotated[str, Path(min_length=1, max_length=64)],
    req: FolderReconcileRequest,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    return resp_200(await KnowledgeFolderDeletionService(space_id).reconcile(svc, req.folder_id, operation_id))


@router.delete("/{space_id}/folders/{folder_id}")
async def delete_folder(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    (result,) = await request_recycle_mutations(svc, change_service, space_id, [(folder_id, FileType.DIR.value)])
    return resp_200(_single_mutation_payload(result))


@router.get("/{space_id}/folders/{folder_id}/parent")
async def get_folder_parent(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_folder_file_parent(space_id, folder_id)
    return resp_200(result)


# ──────────────────────────── Files ───────────────────────────────────────────


@router.post("/{space_id}/files")
async def add_file(
    space_id: int,
    req: KnowledgeSpaceUploadIdsReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    items = [{"input_id": upload_id, "type": "file", "upload_id": upload_id} for upload_id in req.upload_ids]
    results = await _request_item_changes(
        owner_service=svc,
        change_service=change_service,
        space_id=space_id,
        action="upload",
        items=items,
        parent_id=req.parent_id,
    )
    return resp_200([_mutation_item_payload(item, result) for item, result in zip(items, results, strict=True)])


@router.post("/{space_id}/web-links")
async def import_web_link(
    space_id: int,
    req: WebLinkCreateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.import_web_link(
        knowledge_id=space_id,
        url=req.url,
        title=req.title,
        parent_id=req.parent_id,
        overwrite=req.overwrite,
    )
    return resp_200(file_record)


@router.put("/{space_id}/files/{file_id}")
async def rename_file(
    space_id: int,
    file_id: int,
    req: FileRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    command = await svc.build_file_change_command(
        action="rename",
        space_id=space_id,
        resource_id=file_id,
        resource_type="file",
        name=req.name,
    )
    return resp_200(_single_mutation_payload(await change_service.request_change(command)))


@router.put("/{space_id}/files/{file_id}/encoding")
async def update_file_encoding(
    space_id: int,
    file_id: int,
    req: FileEncodingUpdateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.update_file_encoding(file_id, req.encoding)
    return resp_200(file_record)


@router.delete("/{space_id}/files/{file_id}")
async def delete_file(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    (result,) = await request_recycle_mutations(svc, change_service, space_id, [(file_id, FileType.FILE.value)])
    return resp_200(_single_mutation_payload(result))


@router.post("/{space_id}/files/move")
async def move_file_folder(
    space_id: int,
    req: FileMoveReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    items = [{"input_id": str(item.id), "id": item.id, "type": item.type} for item in req.items]
    results = await _request_item_changes(
        owner_service=svc,
        change_service=change_service,
        space_id=space_id,
        action="move",
        items=items,
        target_space_id=req.target_space_id,
        target_folder_id=req.target_folder_id,
    )
    response = FileMoveMutationResp()
    for item, result in zip(items, results, strict=True):
        payload = _resource_item_payload(item, result)
        getattr(response, "moved" if result.decision == "direct" else result.decision).append(payload)
    return resp_200(response)


@router.get("/{space_id}/files/{file_id}/preview")
async def get_file_preview(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    urls = await svc.get_file_preview(file_id)
    return resp_200(urls)


class KnowledgeFileDownloadResponse(StreamingResponse):
    def __init__(self, stream: DownloadStream):
        headers = {
            "Cache-Control": "no-store",
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
            "X-Accel-Buffering": "no",
        }
        if stream.content_length:
            headers["Content-Length"] = stream.content_length
        super().__init__(stream.chunks, media_type="application/octet-stream", headers=headers)
        self._stream = stream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._stream.close()


@router.get("/{space_id}/files/{file_id}/download")
async def get_file_download(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    revision: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
) -> Any:
    if revision is None:
        urls = await svc.get_file_download(file_id, space_id=space_id)
        return resp_200(urls)

    stream = await svc.get_file_download_stream(space_id, file_id, revision)
    return KnowledgeFileDownloadResponse(stream)


@router.post("/{space_id}/files/{file_id}/tag")
async def update_file_tags(
    space_id: int,
    file_id: int,
    tag_ids: list[int] = Body(..., embed=True, description="标签ID列表"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.update_file_tags(space_id, file_id, tag_ids)
    return resp_200(result)


# ──────────────────────────── Batch Ops ───────────────────────────────────────


@router.post("/{space_id}/files/download-manifest")
async def get_download_manifest(
    space_id: int,
    req: DownloadManifestRequest,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    page = await svc.get_download_manifest(space_id, req.file_ids, req.folder_ids, cursor=req.cursor)
    return resp_200(page)


@router.post("/{space_id}/files/batch-download")
async def batch_download(
    space_id: int,
    req: BatchDownloadReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.batch_download(space_id, req.file_ids, req.folder_ids)
    return resp_200(result)


@router.post("/{space_id}/files/batch-delete")
async def batch_delete(
    space_id: int,
    req: BatchDeleteReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    items = [
        *({"input_id": str(resource_id), "id": resource_id, "type": "file"} for resource_id in req.file_ids),
        *({"input_id": str(resource_id), "id": resource_id, "type": "folder"} for resource_id in req.folder_ids),
    ]
    if len(items) > RECYCLE_BATCH_LIMIT:
        raise HTTPException(status_code=400, detail=f"A single batch supports at most {RECYCLE_BATCH_LIMIT} items")
    results = await request_recycle_mutations(
        svc, change_service, space_id,
        [(item["id"], FileType.DIR.value if item["type"] == "folder" else FileType.FILE.value) for item in items],
    )
    response = FileBatchDeleteMutationResp()
    for item, result in zip(items, results, strict=True):
        payload = _resource_item_payload(item, result)
        getattr(response, "deleted" if result.decision == "direct" else result.decision).append(payload)
    return resp_200(response)


@router.post("/{space_id}/files/batch-rename")
async def batch_rename(
    space_id: int,
    req: FileBatchRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
    change_service=Depends(get_knowledge_space_file_change_service),
) -> Any:
    items = [{"input_id": str(item.id), "id": item.id, "type": item.type, "name": item.name} for item in req.items]
    results = await _request_item_changes(
        owner_service=svc,
        change_service=change_service,
        space_id=space_id,
        action="rename",
        items=items,
    )
    response = FileBatchRenameMutationResp()
    for item, result in zip(items, results, strict=True):
        payload = _resource_item_payload(item, result)
        getattr(response, "renamed" if result.decision == "direct" else result.decision).append(payload)
    return resp_200(response)


@router.post("/{space_id}/files/batch-tag")
async def batch_update_tags(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="文件ID列表"),
    tag_ids: list[int] = Body(..., embed=True, description="标签ID列表"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.batch_add_file_tags(space_id, file_ids, tag_ids)
    return resp_200(result)


@router.post("/{space_id}/files/batch-retry")
async def batch_retry_failed_files(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="file or folder ids"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.batch_retry_failed_files(space_id, file_ids)
    return resp_200(result)


@router.post("/{space_id}/files/retry")
async def retry_space_files(
    space_id: int,
    req_data: dict = Body(...),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Retry files in a knowledge space with potentially new split rules"""
    result = await svc.retry_space_files(space_id, req_data)
    return resp_200(result)


# ──────────────────────────── Subscribe ───────────────────────────────────────


@router.post("/{space_id}/subscribe", response_model=None)
async def subscribe_space(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.subscribe_space(space_id)
    return resp_200(result)


@router.post("/{space_id}/unsubscribe", response_model=None)
async def unsubscribe_space(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.unsubscribe_space(space_id)
    return resp_200(result)


# ──────────────────────────── Chat ────────────────────────────────────────────


@router.post("/{space_id}/chat/file/{file_id}")
async def chat_single_file(
    space_id: int,
    file_id: int,
    req: ChatReq,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
) -> Any:
    async def event_stream():
        try:
            async for one in svc.chat_single_file(space_id, file_id, req.query, req.model_id):
                yield SSEResponse(data=one).to_string()
        except BaseErrorCode as e:
            yield e.to_sse_event_instance_str()
        except Exception as e:
            logger.exception("chat_file error")
            yield ServerError(exception=e).to_sse_event_instance_str()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/{space_id}/chat/file/{file_id}/history")
async def chat_single_file_history(
    space_id: int,
    file_id: int,
    page_size: int = 20,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
) -> Any:
    response = await svc.single_file_history(space_id, file_id, page_size)
    return resp_200(response)


@router.delete("/{space_id}/chat/file/{file_id}/history")
async def clear_single_file_history(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    response = await svc.clear_file_history(space_id, file_id)
    return resp_200(response)


@router.get("/{space_id}/chat/folder/session")
async def get_chat_folder_session(
    space_id: int,
    folder_id: int = Query(default=0, description="folder id"),
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.get_chat_folder_session(space_id, folder_id)
    return resp_200([KnowledgeChatSessionResponse.model_validate(item) for item in result])


@router.post("/{space_id}/chat/folder/session")
async def create_chat_folder_session(
    space_id: int,
    folder_id: int = Body(default=0, embed=True, description="folder id"),
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.create_chat_folder_session(space_id, folder_id)
    return resp_200(KnowledgeChatSessionResponse.model_validate(result))


@router.delete("/{space_id}/chat/folder/session")
async def delete_chat_folder_session(
    space_id: int,
    folder_id: int = Body(default=0, description="folder id"),
    chat_id: str = Body(..., description="Chat ID"),
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.delete_chat_folder_session(space_id, folder_id, chat_id)
    return resp_200(result)


@router.get("/{space_id}/chat/folder/history")
async def get_chat_folder_history(
    space_id: int,
    folder_id: int = Query(default=0, description="folder id"),
    chat_id: str = Query(..., description="Chat ID"),
    page_size: int = 20,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.get_chat_folder_history(space_id, folder_id, chat_id, page_size)
    return resp_200(result)


@router.delete("/{space_id}/chat/folder/history")
async def delete_chat_folder_history(
    space_id: int,
    folder_id: int = Query(default=0, description="folder id"),
    chat_id: str = Query(..., description="Chat ID"),
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.delete_chat_folder_history(space_id, folder_id, chat_id)
    return resp_200(result)


@router.post("/{space_id}/chat/folder")
async def chat_folder(
    space_id: int,
    req: ChatFolderReq,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
) -> Any:
    async def event_stream():
        try:
            async for one in svc.chat_folder(
                space_id,
                req.folder_id,
                req.chat_id,
                req.query,
                req.model_id,
                req.tags,
                req.selected_ids,
            ):
                yield SSEResponse(data=one).to_string()
        except BaseErrorCode as e:
            yield e.to_sse_event_instance_str()
        except Exception as e:
            logger.exception("chat_folder error")
            yield ServerError(exception=e).to_sse_event_instance_str()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/{space_id}/chat/executions/{execution_id}/recover")
async def recover_knowledge_chat(
    space_id: int,
    execution_id: str,
    req: KnowledgeChatRecoveryRequest,
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
) -> Any:
    port = KnowledgeChatRecoveryPort(space_id, svc)
    recovery_service = ModelRecoveryService()
    command = RecoveryCommand(
        execution_id=execution_id,
        attempt_id=req.attempt_id,
        subject_id=req.subject_id,
        action=req.action,
        target_model_id=req.target_model_id,
    )
    try:
        claimed = await recovery_service.claim_recovery(
            command,
            tenant_id=svc.login_user.tenant_id,
            user_id=svc.login_user.user_id,
            entry=ModelCallEntry.KNOWLEDGE,
            subject_type="chat_message",
            resume_mode=ModelCallResumeMode.READ_ONLY_REINVOKE,
            port=port,
        )
    except BaseErrorCode:
        return StreamingResponse(
            iter([build_recovery_rejected_sse(command)]),
            media_type="text/event-stream",
        )
    if not claimed.should_execute:
        return StreamingResponse(
            iter([build_recovery_rejected_sse(claimed)]),
            media_type="text/event-stream",
        )
    if port.question is None:
        await recovery_service.release_recovery_lock(
            claimed,
            tenant_id=svc.login_user.tenant_id,
            user_id=svc.login_user.user_id,
        )
        return StreamingResponse(
            iter([build_recovery_rejected_sse(command)]),
            media_type="text/event-stream",
        )

    async def event_stream():
        try:
            async for event in svc.recover_attempt(claimed, port.question):
                yield SSEResponse(data=event).to_string()
        except BaseErrorCode as exc:
            yield exc.to_sse_event_instance_str()
        except Exception as exc:
            logger.exception("knowledge chat recovery failed")
            yield ServerError(exception=exc).to_sse_event_instance_str()

    return StreamingResponse(
        recovery_service.release_lock_after_stream(
            event_stream(),
            claimed,
            tenant_id=svc.login_user.tenant_id,
            user_id=svc.login_user.user_id,
        ),
        media_type="text/event-stream",
    )
