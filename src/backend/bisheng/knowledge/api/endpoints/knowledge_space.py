from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from loguru import logger
from pydantic import BaseModel
from starlette.responses import StreamingResponse

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.schemas.api import SSEResponse, resp_200, resp_500
from bisheng.common.stream_errors import (
    StreamRetryEvent,
    StreamStageError,
    stream_error_sse,
    stream_retry_sse,
)
from bisheng.knowledge.api.dependencies import (
    get_knowledge_space_chat_service,
    get_knowledge_space_service,
    get_portal_pdf_download_service,
)
from bisheng.knowledge.api.portal_pdf_download_response import prepare_portal_pdf_download_response
from bisheng.knowledge.domain.models.knowledge_space_scope import KnowledgeSpaceLevelEnum
from bisheng.knowledge.domain.schemas.knowledge_space_schema import (
    BatchAliasActionReq,
    BatchDeleteReq,
    BatchDownloadReq,
    BatchMoveReq,
    ChatFolderReq,
    ChatReq,
    DepartmentBindingReq,
    DepartmentBindingUpdateReq,
    DepartmentKnowledgeSpaceBatchCreateReq,
    FileCreateReq,
    FileEncodingUpdateReq,
    FileRenameReq,
    FileTagRecommendReq,
    FolderCreateReq,
    FolderRenameReq,
    KnowledgeSpaceCreateReq,
    KnowledgeSpaceFilePermissionsReq,
    KnowledgeSpaceFolderStatsReq,
    KnowledgeSpaceUpdateReq,
    MoveFileFolderReq,
    MoveFolderReq,
    RemoveSpaceMemberRequest,
    UpdateSpaceMemberRoleRequest,
    UploadFolderRecommendationReq,
    WebLinkCreateReq,
)
from bisheng.knowledge.domain.schemas.portal_pdf_download_schema import PortalPdfDownloadRequest
from bisheng.knowledge.domain.services.department_knowledge_space_service import (
    DepartmentKnowledgeSpaceService,
)
from bisheng.knowledge.domain.services.knowledge_space_chat_service import (
    KnowledgeSpaceChatService,
)
from bisheng.knowledge.domain.services.knowledge_space_service import (
    KnowledgeSpaceService,
)
from bisheng.role.domain.services.quota_service import QuotaResourceType, require_quota
from bisheng.workstation.domain.services.workstation_service import WorkStationService

router = APIRouter(prefix="/knowledge/space", tags=["knowledge_space"])


# ──────────────────────────── Space CRUD ──────────────────────────────────────


@router.post("")
@require_quota(QuotaResourceType.KNOWLEDGE_SPACE)
async def create_space(
    req: KnowledgeSpaceCreateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    space = await svc.create_knowledge_space(
        name=req.name,
        description=req.description,
        icon=req.icon,
        auth_type=req.auth_type,
        is_released=req.is_released,
        space_level=req.space_level,
        department_id=req.department_id,
        user_group_id=req.user_group_id,
        is_clinic=req.is_clinic,
        auto_tag_enabled=req.auto_tag_enabled,
        auto_tag_library_id=req.auto_tag_library_id,
        auto_tag_library_ids=req.auto_tag_library_ids,
        auto_tag_custom_tags=req.auto_tag_custom_tags,
    )
    return resp_200(svc.build_created_space_info(space))


@router.get("/create-options")
async def get_create_options(
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    options = await svc.get_create_options()
    return resp_200(options)


@router.get("/create-options/departments")
async def get_create_option_departments(
    keyword: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    approval_request: bool = Query(default=False),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    options = await svc.get_create_departments(
        keyword=keyword,
        page=page,
        page_size=page_size,
        approval_request=approval_request,
    )
    return resp_200(options)


@router.get("/create-options/my-department-tree")
async def get_create_option_my_department_tree(
    exclude_space_id: int | None = Query(default=None),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """返回管理员授权子树及班组最近上级科室，裁剪到科室层级并标记已有绑定。"""
    options = await svc.get_my_department_tree_for_create(
        exclude_space_id=exclude_space_id,
    )
    return resp_200(options)


@router.get("/create-options/user-groups")
async def get_create_option_user_groups(
    keyword: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    options = await svc.get_create_user_groups(
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return resp_200(options)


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
    visible = bool(getattr(cfg, "auto_tag_visible", True)) if cfg else True
    return resp_200({"visible": visible})


@router.get("/review-tag-visibility")
async def get_review_tag_visibility(
    _: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """Whether pending-review tag submission is enabled for the current tenant."""
    (
        cfg,
        _inherited,
        _src,
        _has_override,
    ) = await WorkStationService.get_knowledge_space_config_with_meta()
    enabled = bool(getattr(cfg, "review_tag_visible", True)) if cfg else True
    return resp_200({"enabled": enabled})


@router.get("/options")
async def get_authorized_space_options(
    keyword: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    order_by: str = Query(default="name"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    options = await svc.get_authorized_space_options(
        keyword=keyword,
        page=page,
        page_size=page_size,
        order_by=order_by,
    )
    return resp_200(options)


@router.get("/{space_id}/info")
async def get_space_info(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    space_info = await svc.get_space_info(space_id)
    return resp_200(space_info.model_dump(exclude={"follower_num", "file_num"}))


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
        auto_tag_library_ids=req.auto_tag_library_ids,
        auto_tag_custom_tags=req.auto_tag_custom_tags,
        department_id=req.department_id,
        portal_discovery_enabled=req.portal_discovery_enabled,
    )
    if req.department_id is not None or req.portal_discovery_enabled is not None:
        # Rebind responses must carry authoritative owner metadata so the portal
        # does not depend on a second best-effort detail request.
        space = await svc.get_space_info(space_id)
    return resp_200(space)


@router.post("/{space_id}/set-pin")
async def set_space_pin(
    space_id: int,
    is_pined: bool = Body(default=True, embed=True),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    """设置当前用户的知识库置顶偏好。"""
    await svc.pin_space(space_id, is_pined)
    return resp_200(data=True)


@router.post("/{space_id}/sort")
async def reorder_space(
    space_id: int,
    prev_space_id: int | None = Body(default=None, embed=True),
    next_space_id: int | None = Body(default=None, embed=True),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    """调整知识库在其工作集内的排序.

    传入拖拽后左右相邻的知识库 ID (列表首/尾时对应一侧为空), 只改被拖动的这一条.
    系统管理员 / 运营岗 / 部门管理员按服务端矩阵鉴权, 无权返回 18040.
    """
    await svc.reorder_space(space_id, prev_space_id=prev_space_id, next_space_id=next_space_id)
    return resp_200(data=True)


@router.post("/{space_id}/folders/{folder_id}/sort")
async def reorder_folder(
    space_id: int,
    folder_id: int,
    prev_folder_id: int | None = Body(default=None, embed=True),
    next_folder_id: int | None = Body(default=None, embed=True),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    """调整文件夹在其所在目录内的排序.

    传入拖拽后上下相邻的文件夹 ID (列表首/尾时对应一侧为空), 只改被拖动的这一条.
    仅文件夹参与排序, 文件保持原有排序规则. 鉴权当前父目录 can_manage.
    """
    await svc.reorder_folder(
        space_id,
        folder_id,
        prev_folder_id=prev_folder_id,
        next_folder_id=next_folder_id,
    )
    return resp_200(data=True)


@router.get("/{space_id}/delete-preflight")
async def preflight_delete_space(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """What deleting this space would do to files published or shared elsewhere."""
    return resp_200(await svc.preflight_container_delete(space_id=space_id))


@router.delete("/{space_id}")
async def delete_space(
    space_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    await svc.delete_space(space_id)
    return resp_200()


# ──────────────────────────── Space Listings ───────────────────────────────────


@router.get("/grouped")
async def get_grouped_spaces(
    order_by: str = "update_time",
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    spaces = await svc.get_grouped_spaces(order_by)
    return resp_200(spaces)


@router.get("/level/{space_level}")
async def get_spaces_by_level(
    space_level: KnowledgeSpaceLevelEnum,
    # Default to the admin-defined manual order; spaces never dragged keep falling back
    # to recency behind the ordered ones.
    order_by: str = "sort_weight",
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    if space_level == KnowledgeSpaceLevelEnum.PUBLIC:
        spaces = await svc.get_public_spaces(order_by)
    else:
        spaces = await svc.get_spaces_by_level(space_level, order_by)
    return resp_200(spaces)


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
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        spaces = await DepartmentKnowledgeSpaceService.get_all_department_spaces(
            request=request,
            login_user=login_user,
            order_by=order_by,
        )
        return resp_200(spaces)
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


@router.post("/department-binding")
async def bind_department_space(
    body: DepartmentBindingReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        data = await DepartmentKnowledgeSpaceService.bind_space_to_department(
            login_user, space_id=body.space_id, department_id=body.department_id
        )
        return resp_200(data)
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.delete("/department-binding/{space_id}")
async def unbind_department_space(
    space_id: int,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        await DepartmentKnowledgeSpaceService.unbind_space(login_user, space_id=space_id)
        return resp_200()
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.put("/department-binding/{space_id}")
async def rebind_department_space(
    space_id: int,
    body: DepartmentBindingUpdateReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """Rebind a department/clinic knowledge space to another department."""
    try:
        space = await DepartmentKnowledgeSpaceService.rebind_space_to_department(
            request=request,
            login_user=login_user,
            space_id=space_id,
            department_id=body.department_id,
        )
        return resp_200(space)
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.get("/department-binding/bindings")
async def list_department_bindings(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        return resp_200(await DepartmentKnowledgeSpaceService.list_bindings(login_user))
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.get("/department-binding/bindable-spaces")
async def list_bindable_spaces(
    keyword: str | None = None,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        return resp_200(await DepartmentKnowledgeSpaceService.list_bindable_team_spaces(login_user, keyword=keyword))
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.get("/department-binding/departments")
async def list_binding_departments(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    try:
        return resp_200(await DepartmentKnowledgeSpaceService.list_departments(login_user))
    except BaseErrorCode as e:
        return e.return_resp_instance()


@router.get("/square")
async def get_knowledge_square(
    page: int = 1,
    page_size: int = 20,
    keyword: str = None,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_knowledge_square(keyword, page, page_size)
    return resp_200(result)


@router.get("/my-uploaded-files")
async def list_my_uploaded_files(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    space_id: int | None = Query(default=None),
    status: int | None = Query(default=None),
    keyword: str | None = Query(default=None),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.list_my_uploaded_files(
        page=page,
        page_size=page_size,
        space_id=space_id,
        status=status,
        keyword=keyword,
    )
    return resp_200(result)


# ──────────────────────────── Members ─────────────────────────────────────────


@router.get("/{space_id}/members")
async def get_space_members(
    space_id: int,
    page: int = Query(1, description="Page number"),
    page_size: int = Query(20, description="Page size"),
    keyword: str | None = Query(None, description="Search keyword"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_space_members(space_id, page, page_size, keyword)
    return resp_200(result)


@router.put("/{space_id}/members/role")
async def update_member_role(
    space_id: int,
    req: UpdateSpaceMemberRoleRequest,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    req.space_id = space_id
    result = await svc.update_member_role(req)
    return resp_200(result)


@router.delete("/{space_id}/members")
async def remove_member(
    space_id: int,
    req: RemoveSpaceMemberRequest,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    req.space_id = space_id
    result = await svc.remove_member(req)
    return resp_200(result)


@router.get("/{space_id}/children")
async def list_space_children(
    space_id: int,
    parent_id: int | None = None,
    file_ids: list[int] = Query(default=None, description="精确文件ID列表"),
    order_field: str = "file_type",
    order_sort: str = "asc",
    file_status: list[int] = Query(default=None, description="文件状态列表"),
    page_size: int = 20,
    cursor: str | None = Query(
        default=None,
        description="F027 cursor-based pagination token from the previous response's "
        "`next_cursor`. Omit (or pass empty) to fetch the first page.",
    ),
    file_type: int | None = Query(default=None, description="0=DIR only, 1=FILE only, empty=both"),
    enrich_files: bool = Query(
        default=True,
        description="是否富化文件的 tags/缩略图/摘要/版本字段；门户 QA 树传 false 以省开销",
    ),
    folder_count_mode: str = Query(
        default="none",
        description="none=列表不统计目录数量(默认);shallow=直接子文件数(门户 QA 树,零 openfga)",
    ),
    qa_selection: bool = Query(default=False, description="门户问答选择，解析收藏源文件的可选状态"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """List space children (F027 cursor-based pagination).

    Response shape: ``{data, page_size, has_more, next_cursor, can_reorder_folders}``.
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
        enrich_files=enrich_files,
        folder_count_mode=folder_count_mode,
        qa_selection=qa_selection,
    )
    return resp_200(result)


@router.get("/{space_id}/file-count")
async def get_space_file_count(
    space_id: int,
    parent_id: int | None = Query(default=None),
    direct: bool = Query(default=False),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """direct 为真时只数当前目录这一层、当前用户可见的文件."""
    if direct:
        result = await svc.count_direct_directory_files(space_id, parent_id)
    else:
        result = await svc.count_space_files(space_id)
    return resp_200(result)


@router.post("/{space_id}/folder-stats")
async def get_space_folder_stats(
    space_id: int,
    req: KnowledgeSpaceFolderStatsReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_space_folder_stats(
        space_id,
        req.folder_ids,
        file_status=req.file_status,
        keyword=req.keyword,
        tag_ids=req.tag_ids,
    )
    return resp_200(result)


@router.post("/{space_id}/file-permissions")
async def get_public_space_file_permissions(
    space_id: int,
    req: KnowledgeSpaceFilePermissionsReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Return action permissions for files already displayed in a public space."""
    result = await svc.get_public_space_file_permissions(space_id, req.file_ids)
    return resp_200(result)


@router.get("/global-search")
async def global_search_files(
    keyword: str = Query(default="", description="搜索关键词"),
    page: int = 1,
    page_size: int = 30,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.global_search_files(keyword=keyword, page=page, page_size=page_size)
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


@router.get("/{space_id}/tag/lookup")
async def lookup_space_tag(
    space_id: int,
    tag_name: str = Query(..., description="标签名称"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.lookup_space_tag(space_id, tag_name)
    return resp_200(result)


@router.post("/{space_id}/tag")
async def add_space_tags(
    space_id: int,
    tag_name: str = Body(..., embed=True, description="标签名称"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    # 统一走 lookup 响应：正式 Tag 无 review_status 时补成已通过，避免前端误判为待审
    result = await svc.add_space_tag(space_id, tag_name)
    payload = await svc._build_tag_lookup_resp(space_id, result)
    return resp_200(payload)


@router.delete("/{space_id}/tag")
async def delete_space_tags(
    space_id: int,
    tag_id: int = Body(..., embed=True, description="标签ID"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.delete_space_tag(space_id, tag_id)
    return resp_200(result)


@router.post("/{space_id}/tag/delete")
async def delete_space_tags_by_post(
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


@router.put("/{space_id}/folders/{folder_id}")
async def rename_folder(
    space_id: int,
    folder_id: int,
    req: FolderRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    folder = await svc.rename_folder(folder_id, req.name)
    return resp_200(folder)


@router.post("/{space_id}/folders/{folder_id}/rename")
async def rename_folder_by_post(
    space_id: int,
    folder_id: int,
    req: FolderRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    folder = await svc.rename_folder(folder_id, req.name)
    return resp_200(folder)


@router.post("/{space_id}/folders/{folder_id}/move")
async def move_folder(
    space_id: int,
    folder_id: int,
    req: MoveFolderReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    folder = await svc.move_folder(space_id, folder_id, req.target_folder_id)
    return resp_200(folder)


@router.get("/{space_id}/folders/{folder_id}/delete-preflight")
async def preflight_delete_folder(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """What deleting this folder would do to files published or shared elsewhere."""
    return resp_200(await svc.preflight_container_delete(space_id=space_id, folder_id=folder_id))


@router.delete("/{space_id}/folders/{folder_id}")
async def delete_folder(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.delete_folder(space_id, folder_id)
    return resp_200()


@router.post("/{space_id}/folders/{folder_id}/delete")
async def delete_folder_by_post(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.delete_folder(space_id, folder_id)
    return resp_200()


@router.get("/{space_id}/folders/{folder_id}/parent")
async def get_folder_parent(
    space_id: int,
    folder_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.get_folder_file_parent(space_id, folder_id)
    return resp_200(result)


# ──────────────────────────── Files ───────────────────────────────────────────


@router.post("/{space_id}/upload-folder-recommendations")
async def recommend_upload_folders(
    space_id: int,
    req: UploadFolderRecommendationReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    result = await svc.recommend_upload_folders(space_id, req.files)
    return resp_200(result)


@router.post("/{space_id}/files")
async def add_file(
    space_id: int,
    req: FileCreateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.add_file(
        knowledge_id=space_id,
        file_path=req.file_path,
        parent_id=req.parent_id,
        file_category_code=req.file_category_code,
        file_subcategory_code=req.file_subcategory_code,
        business_domain_code=req.business_domain_code,
        manual_tag_ids=req.manual_tag_ids,
        manual_tag_names=req.manual_tag_names,
        upload_batch_key=req.upload_batch_key,
    )
    return resp_200(file_record)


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
        file_category_code=req.file_category_code,
        overwrite=req.overwrite,
    )
    return resp_200(file_record)


@router.put("/{space_id}/files/{file_id}")
async def rename_file(
    space_id: int,
    file_id: int,
    req: FileRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.rename_file(file_id, req.name)
    return resp_200(file_record)


@router.post("/{space_id}/files/{file_id}/rename")
async def rename_file_by_post(
    space_id: int,
    file_id: int,
    req: FileRenameReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.rename_file(file_id, req.name)
    return resp_200(file_record)


@router.post("/{space_id}/files/{file_id}/accept-alias")
async def accept_file_alias(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Accept the AI-generated alias and promote it to the file name."""
    file_record = await svc.accept_alias_rename(space_id, file_id)
    return resp_200(file_record)


@router.post("/{space_id}/files/{file_id}/reject-alias")
async def reject_file_alias(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Reject the AI-generated alias and record it in the file remark."""
    file_record = await svc.reject_alias_rename(space_id, file_id)
    return resp_200(file_record)


@router.put("/{space_id}/files/{file_id}/encoding")
async def update_file_encoding(
    space_id: int,
    file_id: int,
    req: FileEncodingUpdateReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.update_file_encoding(
        file_id,
        req.encoding,
        file_subcategory_code=req.file_subcategory_code,
    )
    return resp_200(file_record)


@router.post("/{space_id}/files/{file_id}/move-folder")
async def move_file_folder(
    space_id: int,
    file_id: int,
    req: MoveFileFolderReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    file_record = await svc.move_file_folder(space_id, file_id, req.target_folder_id)
    return resp_200(file_record)


@router.delete("/{space_id}/files/{file_id}")
async def delete_file(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.delete_file(file_id)
    return resp_200()


@router.post("/{space_id}/files/{file_id}/delete")
async def delete_file_by_post(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.delete_file(file_id)
    return resp_200()


@router.get("/{space_id}/files/{file_id}/preview")
async def get_file_preview(
    space_id: int,
    file_id: int,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    urls = await svc.get_file_preview(file_id)
    return resp_200(urls)


@router.get("/{space_id}/files/{file_id}/download")
async def get_file_download(
    space_id: int,
    file_id: int,
    entry_point: str = Query(default="bisheng_knowledge_list"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    svc: Any = Depends(get_portal_pdf_download_service),
) -> Any:
    request = PortalPdfDownloadRequest(
        space_id=space_id,
        file_id=file_id,
        entry_point=entry_point,
    )
    return await prepare_portal_pdf_download_response(
        service=svc,
        request=request,
        login_user=login_user,
    )


@router.post("/{space_id}/files/{file_id}/tag/recommend")
async def recommend_file_tags(
    space_id: int,
    file_id: int,
    req: FileTagRecommendReq = Body(default_factory=FileTagRecommendReq),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.recommend_file_tags(
        space_id,
        file_id,
        req.exclude_names,
        refresh=req.refresh,
    )
    return resp_200(result)


@router.post("/{space_id}/files/{file_id}/tag")
async def update_file_tags(
    space_id: int,
    file_id: int,
    tag_ids: list[int] = Body(default=[], embed=True, description="标签ID列表"),
    review_tag_ids: list[int] = Body(default=[], embed=True, description="审核标签ID列表"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.update_file_tags(space_id, file_id, tag_ids, review_tag_ids)
    return resp_200(result)


# ──────────────────────────── Batch Ops ───────────────────────────────────────


@router.post("/{space_id}/files/batch-download")
async def batch_download(
    space_id: int,
    req: BatchDownloadReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    url = await svc.batch_download(space_id, req.file_ids, req.folder_ids)
    return resp_200({"url": url})


@router.post("/{space_id}/files/batch-delete")
async def batch_delete(
    space_id: int,
    req: BatchDeleteReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.batch_delete(space_id, req.file_ids, req.folder_ids)
    return resp_200()


@router.post("/{space_id}/files/batch-move")
async def batch_move(
    space_id: int,
    req: BatchMoveReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    await svc.batch_move(space_id, req.file_ids, req.folder_ids, req.target_folder_id)
    return resp_200()


@router.post("/{space_id}/files/batch-tag")
async def batch_update_tags(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="文件ID列表"),
    tag_ids: list[int] = Body(default=[], embed=True, description="标签ID列表"),
    review_tag_ids: list[int] = Body(default=[], embed=True, description="审核标签ID列表"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """批量编辑标签 - 增量模式：在文件现有标签基础上追加。"""
    if not tag_ids and not review_tag_ids:
        return resp_500(500, message="tag_ids or review_tag_ids is required")
    result = await svc.batch_add_file_tags(space_id, file_ids, tag_ids, review_tag_ids)
    return resp_200(result)


@router.post("/{space_id}/files/batch-tag-overwrite")
async def batch_overwrite_tags(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="文件ID列表"),
    tag_ids: list[int] = Body(default=[], embed=True, description="标签ID列表"),
    review_tag_ids: list[int] = Body(default=[], embed=True, description="审核标签ID列表"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """批量编辑标签 - 覆盖模式：每个文件的标签集合替换为传入的 tag_ids/review_tag_ids。"""
    await svc.batch_overwrite_file_tags(space_id, file_ids, tag_ids, review_tag_ids)
    return resp_200()


@router.post("/{space_id}/files/batch-category")
async def batch_update_file_category(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="文件ID列表"),
    file_category_code: str | None = Body(default=None, embed=True, description="一级分类编码"),
    file_subcategory_code: str | None = Body(default=None, embed=True, description="二级分类编码"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """批量修改文件分类（一级/二级）。"""
    if file_category_code is None and file_subcategory_code is None:
        return resp_500(500, message="file_category_code or file_subcategory_code is required")
    result = await svc.batch_update_file_encoding_fields(
        space_id,
        file_ids,
        file_category_code=file_category_code,
        file_subcategory_code=file_subcategory_code,
    )
    return resp_200(result)


@router.post("/{space_id}/files/batch-business-domain")
async def batch_update_file_business_domain(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="文件ID列表"),
    business_domain_code: str = Body(..., embed=True, description="业务域编码"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """批量修改文件业务域。"""
    result = await svc.batch_update_file_encoding_fields(
        space_id,
        file_ids,
        business_domain_code=business_domain_code,
    )
    return resp_200(result)


@router.post("/{space_id}/files/batch-retry")
async def batch_retry_failed_files(
    space_id: int,
    file_ids: list[int] = Body(..., embed=True, description="file or folder ids"),
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
):
    result = await svc.batch_retry_failed_files(space_id, file_ids)
    return resp_200(result)


@router.post("/{space_id}/files/batch-accept-alias")
async def batch_accept_file_alias(
    space_id: int,
    req: BatchAliasActionReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Accept AI-generated aliases for multiple files."""
    result = await svc.batch_accept_alias_rename(space_id, req.file_ids)
    return resp_200(result)


@router.post("/{space_id}/files/batch-reject-alias")
async def batch_reject_file_alias(
    space_id: int,
    req: BatchAliasActionReq,
    svc: KnowledgeSpaceService = Depends(get_knowledge_space_service),
) -> Any:
    """Reject AI-generated aliases for multiple files."""
    result = await svc.batch_reject_alias_rename(space_id, req.file_ids)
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
                if isinstance(one, StreamRetryEvent):
                    yield stream_retry_sse(one)
                else:
                    yield SSEResponse(data=one).to_string()
        except StreamStageError as e:
            logger.exception("chat_file staged stream error")
            yield stream_error_sse(e.error, stage=e.stage, had_output=e.had_output)
        except BaseErrorCode as e:
            logger.exception("chat_file business error")
            yield stream_error_sse(e, stage="document")
        except Exception as e:
            logger.exception("chat_file error")
            yield stream_error_sse(e)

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
    return resp_200(result)


@router.post("/{space_id}/chat/folder/session")
async def create_chat_folder_session(
    space_id: int,
    folder_id: int = Body(default=0, embed=True, description="folder id"),
    svc: KnowledgeSpaceChatService = Depends(get_knowledge_space_chat_service),
):
    result = await svc.create_chat_folder_session(space_id, folder_id)
    return resp_200(result)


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
            async for one in svc.chat_folder(space_id, req.folder_id, req.chat_id, req.query, req.model_id, req.tags):
                if isinstance(one, StreamRetryEvent):
                    yield stream_retry_sse(one)
                else:
                    yield SSEResponse(data=one).to_string()
        except StreamStageError as e:
            logger.exception("chat_folder staged stream error")
            yield stream_error_sse(e.error, stage=e.stage, had_output=e.had_output)
        except BaseErrorCode as e:
            logger.exception("chat_folder business error")
            yield stream_error_sse(e, stage="document")
        except Exception as e:
            logger.exception("chat_folder error")
            yield stream_error_sse(e)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ──────────────────────────── Sensitive-word pre-check ───────────────────────


class SensitiveWordCheckRequest(BaseModel):
    texts: list[str]


@router.post("/{space_id}/sensitive-word-check")
def check_sensitive_words(
    space_id: int,
    req: SensitiveWordCheckRequest,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """Check a list of texts against the knowledge-space sensitive-word policy.
    Returns which texts contain hits. Accessible to any authenticated user.
    """
    from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType
    from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService

    tenant_id = login_user.tenant_id
    results = SensitiveWordPolicyService.check_texts(
        tenant_id=tenant_id,
        business_type=SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE,
        texts=req.texts,
        space_word_boundaries=True,
    )
    violated: list[str] = []
    for text, result in zip(req.texts, results):
        if result.enabled and result.hits:
            violated.append(text)
    return resp_200({"has_violation": bool(violated), "violated_texts": violated})


# ──────────────────────────── File usage stats ────────────────────────────────


@router.get("/{space_id}/files/{file_id}/stats")
async def get_file_stats(
    space_id: int,
    file_id: int,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
) -> Any:
    """当前文件的浏览、下载、收藏成功次数. 取消收藏不回减收藏次数."""
    import asyncio

    from bisheng.common.telemetry.portal_event_service import PortalTelemetryEventService

    views, downloads, favorites = await asyncio.gather(
        PortalTelemetryEventService.count_file_views(file_id),
        PortalTelemetryEventService.count_file_downloads(file_id),
        PortalTelemetryEventService.count_file_favorites(file_id),
    )
    return resp_200({"views": views, "downloads": downloads, "favorites": favorites})
