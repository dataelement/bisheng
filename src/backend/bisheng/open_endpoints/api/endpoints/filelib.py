import json
import os
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from loguru import logger
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from bisheng.api.services import knowledge_imp
from bisheng.api.services.knowledge_imp import text_knowledge
from bisheng.api.v1.schemas import ChunkInput, ExcelRule, KnowledgeFileOne, KnowledgeFileProcess, resp_200
from bisheng.bootstrap.open_api_knowledge import (
    attach_delete_status,
    build_knowledge_space_file_change_service,
    build_knowledge_space_upload_stage_service,
    get_approval_submission_port,
    get_knowledge_document_repository,
    get_knowledge_document_version_repository,
    get_knowledge_file_repository,
    legacy_delete_knowledge_files,
    mark_existing_upload,
    max_file_id,
    open_move_results,
    open_recycle_results,
    reject_name_conflict,
)
from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.errcode.http_error import NotFoundError, ServerError
from bisheng.common.errcode.knowledge import KnowledgeTypeNotSupportedError
from bisheng.common.errcode.knowledge_space import SpaceFileSizeLimitError
from bisheng.common.errcode.open_api import OpenApiAuthDependencyUnavailableError, OpenApiScopeMissingError
from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.common.errcode.tenant_fga import PermissionBackendUnavailableError
from bisheng.common.services import telemetry_service
from bisheng.core.cache.utils import async_file_download, save_download_file, save_uploaded_file
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.logger import trace_id_var
from bisheng.knowledge.domain.models.knowledge import (
    AuthTypeEnum,
    KnowledgeCreate,
    KnowledgeDao,
    KnowledgeRead,
    KnowledgeTypeEnum,
    KnowledgeUpdate,
)
from bisheng.knowledge.domain.models.knowledge_file import QAKnoweldgeDao, QAKnowledgeUpsert
from bisheng.knowledge.domain.parse_eta_types import is_parse_image
from bisheng.knowledge.domain.pdf_parse_eta import staged_pdf_parse
from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_repository import KnowledgeDocumentRepository
from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_version_repository import (
    KnowledgeDocumentVersionRepository,
)
from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import KnowledgeFileRepository
from bisheng.knowledge.domain.schemas.knowledge_space_recycle_schema import (
    OpenRecycleIds,
    OpenRecycleTrash,
)
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.knowledge_space_chat_service import KnowledgeSpaceChatService
from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService
from bisheng.knowledge.domain.services.pdf_page_count import count_pdf_pages_at_path, count_uploaded_parse_pages
from bisheng.knowledge.domain.services.upload_type_policy import require_upload_type
from bisheng.knowledge.domain.upload_file_size import validate_knowledge_upload_file_size
from bisheng.open_api.domain.context import get_current_open_api_principal
from bisheng.open_api.domain.scopes import UPLOAD_ONCE_SCOPE, open_api_scope
from bisheng.open_api.domain.services.upload_confirmation import (
    UploadTarget,
    guard_pending_move,
    request_confirmation,
    resolve_confirmation,
)
from bisheng.open_endpoints.domain.schemas.filelib import (
    APIAddQAParam,
    APIAppendQAParam,
    OpenFileMove,
    OpenSpaceFileTags,
    OpenSpaceFolderCreate,
    OpenSpaceTagCreate,
    OpenUploadTokenRequest,
    QueryQAParam,
    RetrieveChunk,
    RetrieveReq,
    RetrieveResp,
)
from bisheng.open_endpoints.domain.utils import get_open_api_operator, get_open_api_operator_async
from bisheng.role.domain.services.quota_service import QuotaService
from bisheng.utils import calc_data_sha256
from bisheng.utils.util import sync_func_to_async

# build router
router = APIRouter(prefix="/filelib", tags=["OpenAPI", "Knowledge"])


_KB_TYPES = (KnowledgeTypeEnum.NORMAL.value, KnowledgeTypeEnum.QA.value)


def _require_resolved_tenant(login_user, resource=None) -> int:
    tenant_id = getattr(login_user, "tenant_id", None)
    try:
        normalized_tenant_id = int(tenant_id)
    except (TypeError, ValueError):
        raise NotFoundError.http_exception()
    if isinstance(tenant_id, bool) or normalized_tenant_id <= 0:
        raise NotFoundError.http_exception()
    current_tenant_id = get_current_tenant_id()
    if current_tenant_id is None or int(current_tenant_id) != normalized_tenant_id:
        raise NotFoundError.http_exception()
    if resource is not None:
        resource_tenant_id = getattr(resource, "tenant_id", None)
        try:
            normalized_resource_tenant_id = int(resource_tenant_id)
        except (TypeError, ValueError):
            raise NotFoundError.http_exception()
        if normalized_resource_tenant_id != normalized_tenant_id:
            raise NotFoundError.http_exception()
    return normalized_tenant_id


def _qa_with_knowledge_access(qa_id: int, *, login_user, action: str):
    """Resolve a QA row and authorize its owning library before it is exposed or changed."""

    qa = QAKnoweldgeDao.get_qa_knowledge_by_primary_id(qa_id)
    if qa is None:
        raise NotFoundError.http_exception()
    knowledge = KnowledgeService.judge_knowledge_access(login_user, qa.knowledge_id, action)
    return qa, knowledge


def _normalize_qa_knowledge_id(value: object) -> int | None:
    """Normalize legacy QA foreign keys without mapping malformed values to a resource."""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        normalized = value.strip()
        if normalized.isdecimal():
            knowledge_id = int(normalized)
            return knowledge_id if knowledge_id > 0 else None
    return None


def _decode_qa_answers(value: object) -> list[str] | None:
    """Decode the historical JSON field while isolating malformed legacy rows."""

    if isinstance(value, list):
        answers = value
    elif isinstance(value, str):
        try:
            answers = json.loads(value)
        except json.JSONDecodeError:
            return None
    else:
        return None
    if not isinstance(answers, list) or any(not isinstance(answer, str) for answer in answers):
        return None
    return answers


def _reject_remote_sources_for_personal_token(*, file_url: str | None, callback_url: str | None) -> None:
    """个人令牌只能上传文件本身。

    ``file_url`` 会让服务器去请求任意网址、甚至读服务器本地路径，``callback_url`` 会让工作进程向任意地址回发请求；
    这两个能力在 MCP 路径上有域名白名单和公网地址检查，HTTP 路径没有。个人令牌是最低信任的凭据，不给这两个能力。
    服务账号保持原有行为。
    """
    principal = get_current_open_api_principal()
    if principal is None or principal.actor_kind != "natural_person":
        return
    if file_url is not None or callback_url is not None:
        raise HTTPException(
            status_code=400,
            detail="personal tokens may only upload the file itself; file_url and callback_url are not accepted",
        )


def _build_space_service(
    request: Request,
    login_user,
    version_repo: KnowledgeDocumentVersionRepository | None = None,
    doc_repo: KnowledgeDocumentRepository | None = None,
    knowledge_file_repo: KnowledgeFileRepository | None = None,
) -> KnowledgeSpaceService:
    """Build a KnowledgeSpaceService bound to the resolved acting identity.

    Mirrors the v1 DI factory but uses the F030 resolved operator (default
    operator or 代用户) instead of a JWT login. Repos are request-scoped Depends.
    """
    svc = KnowledgeSpaceService(
        request=request,
        login_user=login_user,
        knowledge_file_repo=knowledge_file_repo,
    )
    svc.version_repo = version_repo
    svc.doc_repo = doc_repo
    return svc


@router.post("/", status_code=200)
@open_api_scope("knowledge:write", allow_personal_write=True)
async def create(
    request: Request,
    knowledge: KnowledgeCreate,
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """Create a knowledge resource (F030 facade, dispatch by ``type``).

    Types 0/1 create document or QA libraries through KnowledgeService;
    type 3 creates a knowledge space through KnowledgeSpaceService with the
    workbench embedding model. Type 2 and invalid values are unsupported.
    """
    login_user = await get_open_api_operator_async()
    if knowledge.type in _KB_TYPES:
        # auth_type / is_released only apply to knowledge spaces (AD-07);
        # force defaults so they have no effect on knowledge bases.
        knowledge.auth_type = AuthTypeEnum.PUBLIC
        knowledge.is_released = False
        db_knowledge = await KnowledgeService.acreate_knowledge(request, login_user, knowledge)
        # Enrich to the unified KnowledgeRead (user_name + concrete actions), matching
        # the list/update output. The creator owns the KB → full permission ids.
        result = (await KnowledgeService.aconvert_knowledge_read(login_user, [db_knowledge]))[0]
        return resp_200(result)
    if knowledge.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        space = await space_svc.create_knowledge_space(
            name=knowledge.name,
            description=knowledge.description,
            auth_type=knowledge.auth_type,
            is_released=knowledge.is_released,
        )
        # Spaces use a different permission model than KBs; populate user_name and
        # the creator's effective space actions for a consistent output.
        result = KnowledgeRead(
            **space.model_dump(),
            user_name=login_user.user_name,
            actions=sorted(
                await space_svc._get_effective_actions(
                    "knowledge_space",
                    space.id,
                )
            ),
        )
        return resp_200(result)
    raise KnowledgeTypeNotSupportedError.http_exception()


@router.put("/", status_code=200)
@open_api_scope("knowledge:write", allow_personal_write=True)
async def update_knowledge(
    *,
    request: Request,
    knowledge: KnowledgeUpdate,
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """Update name/description of a knowledge resource (F030, dispatch by row.type)."""
    login_user = await get_open_api_operator_async()
    row = await KnowledgeDao.aquery_by_id(knowledge.knowledge_id)
    if not row:
        raise NotFoundError.http_exception()
    if row.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        # Only name/description are mutable here (AD-06). Preserve is_released
        # (update_knowledge_space defaults it to False) and empty description on
        # missing to match KB semantics / doc (AD-09).
        updated = await space_svc.update_knowledge_space(
            space_id=knowledge.knowledge_id,
            name=knowledge.name,
            description=knowledge.description if knowledge.description is not None else "",
            is_released=row.is_released,
        )
        return resp_200(updated)
    if row.type in _KB_TYPES:
        # update_knowledge is sync and uses run_async_safe internally; run it in a
        # threadpool so it is not invoked on the endpoint's running event loop.
        updated = await run_in_threadpool(KnowledgeService.update_knowledge, request, login_user, knowledge)
        return resp_200(updated)
    raise KnowledgeTypeNotSupportedError.http_exception()


@router.get("/", status_code=200)
@open_api_scope("knowledge:read", pat=True)
async def get_knowledge(
    *,
    request: Request,
    knowledge_type: int = Query(default=KnowledgeTypeEnum.NORMAL.value, alias="type"),
    name: str | None = None,
    uploadable_only: bool = False,
    sort_by: str = Query(default="update_time"),
    page_size: int | None = 10,
    cursor: str | None = Query(default=None),
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """List knowledge resources by ``type`` (F030 cursor pagination, INV-6).

    Identity delegation is supplied only through ``X-On-Behalf-Of``.
    Response is ``PageInfiniteCursorData`` (data/page_size/has_more/next_cursor).
    """
    login_user = await get_open_api_operator_async()
    if uploadable_only:
        if knowledge_type != KnowledgeTypeEnum.SPACE.value:
            raise HTTPException(status_code=400, detail="uploadable_only requires type=3")
        _require_resolved_tenant(login_user)
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        return resp_200(
            await space_svc.list_open_uploadable_spaces(
                name=name,
                page_size=min(max(page_size or 10, 1), 100),
                cursor=cursor,
            )
        )
    if knowledge_type in _KB_TYPES:
        page = await KnowledgeService.get_knowledge(
            request,
            login_user,
            KnowledgeTypeEnum(knowledge_type),
            name=name,
            sort_by=sort_by,
            page_size=page_size,
            cursor=cursor,
        )
        return resp_200(page)
    if knowledge_type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        page = await space_svc.alist_mine_and_joined_cursor(
            name=name,
            page_size=page_size,
            cursor=cursor,
        )
        return resp_200(page)
    raise KnowledgeTypeNotSupportedError.http_exception()


@router.delete("/{knowledge_id}", status_code=200)
@open_api_scope("knowledge:write")
async def delete_knowledge_api(
    *,
    request: Request,
    knowledge_id: int,
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """Delete a knowledge resource (F030, dispatch by row.type).

    Knowledge space (3) → ``KnowledgeSpaceService.delete_space`` (cascade child
    files/folders + ReBAC tuple cleanup + members). Knowledge base (0/1) →
    ``KnowledgeService.delete_knowledge``.
    """
    login_user = await get_open_api_operator_async()
    row = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not row:
        raise NotFoundError.http_exception()
    if row.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        await space_svc.delete_space(knowledge_id)
        return resp_200(message="knowledge deleted successfully")
    if row.type in _KB_TYPES:
        await run_in_threadpool(KnowledgeService.delete_knowledge, request, login_user, knowledge_id)
        return resp_200(message="knowledge deleted successfully")
    raise KnowledgeTypeNotSupportedError.http_exception()


# Empty all knowledge resource contents (keep the resource itself).
@router.delete("/clear/{knowledge_id}", status_code=200)
@open_api_scope("knowledge:write")
async def clear_knowledge_files(
    *,
    request: Request,
    knowledge_id: int,
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """Clear a knowledge resource's contents (F030, dispatch by row.type).

    Knowledge space (3) → ``KnowledgeSpaceService.clear_space`` (remove child
    files/folders + child tuples, keep the space). Knowledge base (0/1) →
    ``KnowledgeService.delete_knowledge(only_clear=True)``.
    """
    login_user = await get_open_api_operator_async()
    row = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not row:
        raise NotFoundError.http_exception()
    if row.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo)
        await space_svc.clear_space(knowledge_id)
        return resp_200(message="knowledge clear successfully")
    if row.type in _KB_TYPES:
        await run_in_threadpool(KnowledgeService.delete_knowledge, request, login_user, knowledge_id, only_clear=True)
        return resp_200(message="knowledge clear successfully")
    raise KnowledgeTypeNotSupportedError.http_exception()


async def _open_space_service(request: Request, knowledge_id: int) -> KnowledgeSpaceService:
    operator = await get_open_api_operator_async()
    _require_resolved_tenant(operator)
    space = await KnowledgeDao.aquery_by_id(knowledge_id)
    if space is None or space.type != KnowledgeTypeEnum.SPACE.value:
        raise NotFoundError.http_exception()
    _require_resolved_tenant(operator, space)
    return _build_space_service(request, operator)


@router.get("/recycle_bin")
@open_api_scope("knowledge:read", pat=True)
async def list_open_space_recycle_bin(
    request: Request,
    knowledge_id: int,
    keyword: str | None = None,
    page_size: int = Query(default=10, ge=1, le=100),
    cursor: str | None = None,
):
    owner = await _open_space_service(request, knowledge_id)
    return resp_200(
        await KnowledgeSpaceRecycleService(owner).list_items(
            knowledge_id,
            keyword=keyword,
            page_size=page_size,
            cursor=cursor,
        )
    )


@router.post("/recycle_bin/trash")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def trash_open_space_items(request: Request, payload: OpenRecycleTrash):
    owner = await _open_space_service(request, payload.knowledge_id)
    return resp_200(await open_recycle_results(owner, payload))


@router.post("/recycle_bin/restore")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def restore_open_space_items(request: Request, payload: OpenRecycleIds):
    owner = await _open_space_service(request, payload.knowledge_id)
    return resp_200(await open_recycle_results(owner, payload, restore=True))


@router.post("/folder/{knowledge_id}")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def create_open_space_folder(request: Request, knowledge_id: int, payload: OpenSpaceFolderCreate):
    svc = await _open_space_service(request, knowledge_id)
    folder = await svc.add_folder(knowledge_id, payload.name, payload.parent_id)
    return resp_200(
        data={
            "id": folder.id,
            "knowledge_id": knowledge_id,
            "parent_id": payload.parent_id,
            "file_name": folder.file_name,
            "file_type": folder.file_type,
            "create_time": folder.create_time,
        }
    )


@router.get("/tag/{knowledge_id}")
@open_api_scope("knowledge:read", pat=True)
async def list_open_space_tags(request: Request, knowledge_id: int):
    svc = await _open_space_service(request, knowledge_id)
    return resp_200(data=[{"id": tag.id, "name": tag.name} for tag in await svc.get_space_tags(knowledge_id)])


@router.post("/tag/{knowledge_id}")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def create_open_space_tag(request: Request, knowledge_id: int, payload: OpenSpaceTagCreate):
    svc = await _open_space_service(request, knowledge_id)
    tag = await svc.add_space_tag(knowledge_id, payload.tag_name)
    return resp_200(data={"id": tag.id, "name": tag.name})


@router.post("/file/tags")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def set_open_space_file_tags(request: Request, payload: OpenSpaceFileTags):
    tag_ids = list(dict.fromkeys(payload.tag_ids))
    if len(tag_ids) > 10 or any(tag_id <= 0 for tag_id in tag_ids):
        raise HTTPException(status_code=400, detail="Supply up to 10 distinct positive tag IDs")
    svc = await _open_space_service(request, payload.knowledge_id)
    updated = await svc.update_file_tags(
        payload.knowledge_id,
        payload.file_id,
        tag_ids,
        expected_tag_ids=payload.expected_tag_ids,
        open_api=True,
    )
    return resp_200(data={"file_id": payload.file_id, "tag_ids": updated})


@router.post("/file/move")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def move_open_space_items(request: Request, payload: OpenFileMove):
    """Move files or folders inside a knowledge space or to another one (used by the expert suite)."""
    owner = await _open_space_service(request, payload.knowledge_id)
    await guard_pending_move(payload)
    return resp_200(await open_move_results(owner, payload))


async def _submit_personal_space_upload(
    request: Request,
    knowledge_id: int,
    parent_id: int | None,
    file: UploadFile | None,
    version_repo: KnowledgeDocumentVersionRepository,
    doc_repo: KnowledgeDocumentRepository,
    confirmation_token: str | None = None,
    decision: str | None = None,
):
    operator = await get_open_api_operator_async()
    _require_resolved_tenant(operator)
    space = await KnowledgeDao.aquery_by_id(knowledge_id)
    if space is None:
        raise NotFoundError.http_exception()
    _require_resolved_tenant(operator, space)
    if space.type != KnowledgeTypeEnum.SPACE.value:
        raise OpenApiScopeMissingError(required="knowledge:write")

    svc = _build_space_service(request, operator, version_repo, doc_repo)
    await svc.authorize_upload_stage(knowledge_id, parent_id)
    target = UploadTarget(
        knowledge_id=knowledge_id, parent_id=parent_id, confirmation_token=confirmation_token, decision=decision
    )
    if confirmation_token is not None or decision is not None:
        if not confirmation_token or decision not in ("replace", "cancel") or file is not None:
            raise HTTPException(400, "Provide a confirmation token and decision without a file")
        answer = await resolve_confirmation(svc, target)
        return resp_200(
            data={**answer, "file_id": answer["id"], "decision": "direct" if decision == "replace" else "cancelled"}
        )
    if file is None:
        raise HTTPException(status_code=400, detail="Personal tokens must upload a multipart file without URLs")
    file_name = (file.filename or "").strip()
    if not file_name or "/" in file_name or "\\" in file_name or file_name in {".", ".."} or not file.size:
        raise HTTPException(status_code=400, detail="A named, non-empty file is required")
    validate_knowledge_upload_file_size(file_name, file.size)
    require_upload_type(file.filename or "")
    max_id_before = await max_file_id()
    stage_service = await build_knowledge_space_upload_stage_service(operator)
    change_service = build_knowledge_space_file_change_service(svc, stage_service, get_approval_submission_port())

    temporary_name = await KnowledgeService.save_upload_file_original_name(file_name)
    try:
        content_hash = await run_in_threadpool(calc_data_sha256, file.file)
        await file.seek(0)
        await save_uploaded_file(file, "bisheng", temporary_name)
        page_count = await count_uploaded_parse_pages(file)
        stage = await stage_service.create_stage(
            space_id=knowledge_id,
            uploader_user_id=operator.user_id,
            file_name=file_name,
            file_size=file.size,
            content_hash=content_hash,
            temporary_object_name=temporary_name,
            **({"pdf_page_count": page_count} if page_count is not None else {}),
        )
    except SpaceFileSizeLimitError:
        try:
            await stage_service.storage.remove_object(stage_service.storage.tmp_bucket, temporary_name)
        except Exception:
            logger.exception("Could not remove temporary object after upload quota rejection")
        raise
    finally:
        await file.close()
    command = await svc.build_file_change_command(
        action="upload",
        space_id=knowledge_id,
        upload_id=stage.upload_id,
        parent_id=parent_id,
        open_api_upload=True,
    )
    result = await change_service.request_change(command)
    resource = result.resource
    if result.decision == "direct" and getattr(resource, "old_file_level_path", None) is not None:
        answer = await request_confirmation(svc, target, resource, file_name)
        return resp_200(data={**answer, "file_id": answer["id"], "decision": "confirmation_required"})
    if isinstance(resource, dict):
        file_id = resource.get("id")
        status = resource.get("status")
        pdf_parse = resource.get("pdf_parse")
    else:
        file_id = getattr(resource, "id", None)
        status = getattr(resource, "status", None)
        pdf_parse = getattr(resource, "pdf_parse", None)
    if file_id is None:
        pdf_parse = staged_pdf_parse(page_count)
    payload = {
        "decision": result.decision,
        "id": file_id,
        "file_id": file_id,
        "file_name": file_name,
        "status": status,
        "approval_instance_id": result.approval_instance_id,
        "change_request_id": result.change_request_id,
        **({"pdf_parse": pdf_parse} if pdf_parse is not None else {}),
    }
    await reject_name_conflict(file_id, max_id_before, content_hash)
    mark_existing_upload(payload, file_id, max_id_before)
    return resp_200(data=payload)


@router.get("/upload_capabilities")
@open_api_scope("knowledge:read", pat=True)
async def get_open_upload_capabilities(
    request: Request,
    knowledge_id: int = Query(gt=0),
    parent_id: int | None = Query(default=None, gt=0),
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
    file_repo: KnowledgeFileRepository = Depends(get_knowledge_file_repository),
):
    from bisheng.knowledge.domain.services.knowledge_upload_capability_service import get_target_upload_capabilities

    operator = await get_open_api_operator_async()
    return resp_200(
        await get_target_upload_capabilities(
            login_user=operator,
            knowledge_id=knowledge_id,
            parent_id=parent_id,
            space_service_factory=lambda: _build_space_service(request, operator, version_repo, doc_repo, file_repo),
        )
    )


@router.post("/upload_token")
@open_api_scope("knowledge:write", allow_personal_write=True)
async def issue_open_upload_token(request: Request, payload: OpenUploadTokenRequest):
    """Issue a one-time upload credential bound to a space, a folder and a size cap (expert suite)."""
    from bisheng.bootstrap.open_api_knowledge import issue_upload_token

    return resp_200(
        await issue_upload_token(
            request,
            knowledge_id=payload.knowledge_id,
            parent_id=payload.parent_id,
            file_size=payload.file_size,
        )
    )


@router.post("/file/{knowledge_id}")
@open_api_scope("knowledge:write", allow_personal_write=True, also_scope=UPLOAD_ONCE_SCOPE)
async def upload_file(
    request: Request,
    knowledge_id: int,
    split_mode: Literal["auto", "custom", "hierarchical"] | None = Form(default="auto"),
    separator: list[str] | None = Form(
        default=None, description="Split text rule, If not passed on, it is the default"
    ),
    separator_rule: list[Literal["before", "after"]] | None = Form(
        default=None, description="Segmentation before or after the segmentation rule;before/after"
    ),
    chunk_size: int | None = Form(default=None, description="Split text length, default if not passed"),
    chunk_overlap: int | None = Form(default=None, description="Split text overlap length, default if not passed"),
    hierarchy_level: int | None = Form(default=3),
    append_title: bool | None = Form(default=False),
    max_chunk_size: int | None = Form(default=1000),
    callback_url: str | None = Form(default=None, description="Return URL"),
    file_url: str | None = Form(default=None, description="File URL"),
    file: UploadFile | None = File(default=None, description="Upload file"),
    background_tasks: BackgroundTasks = None,
    retain_images: int | None = Form(default=1, ge=0, le=1, description="Keep document image: 0 or 1"),
    force_ocr: int | None = Form(default=0, ge=0, le=1, description="Enable OCR: 0 or 1"),
    enable_formula: int | None = Form(default=1, ge=0, le=1, description="LaTeX formula recognition: 0 or 1"),
    filter_page_header_footer: int | None = Form(default=0, ge=0, le=1, description="Filter header/footer: 0 or 1"),
    excel_rule: ExcelRule | None = Form(default={}, description="excel rule"),
    confirmation_token: Annotated[str | None, Form(pattern=r"^[0-9a-f]{32}$")] = None,
    decision: Annotated[Literal["replace", "cancel"] | None, Form()] = None,
    parent_id: int | None = Form(
        default=None, description="Target folder id; knowledge-space only, must exist. Ignored for knowledge bases."
    ),
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
):
    """Upload a file to a knowledge resource (F030 facade, dispatch by row.type).

    Knowledge base (0/1) → existing parse/split/ingest pipeline (``parent_id``
    ignored). Knowledge space (3) → ``KnowledgeSpaceService.add_file`` which
    natively places the file under ``parent_id`` (must exist, else 18010).
    """
    principal = get_current_open_api_principal()
    if principal is not None and principal.actor_kind == "natural_person":
        _reject_remote_sources_for_personal_token(file_url=file_url, callback_url=callback_url)
        if principal.has_scope(UPLOAD_ONCE_SCOPE):
            # One-time upload credential: a plain file upload only, and the first attempt burns it.
            if file is None or confirmation_token is not None or decision is not None:
                raise HTTPException(status_code=400, detail="An upload token can only upload one multipart file")
            from bisheng.bootstrap.open_api_knowledge import enforce_upload_ticket, revoke_upload_credential

            try:
                await enforce_upload_ticket(
                    principal,
                    knowledge_id=knowledge_id,
                    parent_id=parent_id,
                    file_size=file.size,
                )
                return await _submit_personal_space_upload(
                    request,
                    knowledge_id,
                    parent_id,
                    file,
                    version_repo,
                    doc_repo,
                    confirmation_token,
                    decision,
                )
            finally:
                await revoke_upload_credential(principal)
        return await _submit_personal_space_upload(
            request,
            knowledge_id,
            parent_id,
            file,
            version_repo,
            doc_repo,
            confirmation_token,
            decision,
        )
    if confirmation_token is not None or decision is not None:
        raise HTTPException(400, "Upload confirmation requires a personal token")

    # Authorize the destination before inspecting its type policy or reading
    # bytes. The shared registration services repeat these checks at commit.
    loging_user = await get_open_api_operator_async()
    db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not db_knowledge:
        raise NotFoundError.http_exception()
    if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, loging_user, version_repo, doc_repo)
        await space_svc.authorize_upload_stage(knowledge_id, parent_id)
    elif db_knowledge.type in _KB_TYPES:
        await KnowledgeService.permission_service.ensure_knowledge_write_async(
            login_user=loging_user,
            owner_user_id=db_knowledge.user_id,
            knowledge_id=knowledge_id,
        )
        KnowledgeService.ensure_knowledge_upload_tenant_consistency(loging_user, db_knowledge)
    else:
        raise KnowledgeTypeNotSupportedError.http_exception()

    if file:
        file_name = file.filename
        if not file_name:
            raise HTTPException(status_code=400, detail="file name must be not empty")
        require_upload_type(file_name)
        # Cache Local
        file_path = await sync_func_to_async(save_download_file)(file.file, "bisheng", file_name)
    else:
        file_path, file_name = await async_file_download(file_url)
        require_upload_type(file_name)

    # Knowledge space: delegate to the space file-add path (handles parent_id).
    if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, loging_user, version_repo, doc_repo)
        page_count = 1 if is_parse_image(file_name) else None
        if file_name.lower().endswith(".pdf"):
            page_count = await run_in_threadpool(count_pdf_pages_at_path, file_path)
        res = await space_svc.add_file(
            knowledge_id=knowledge_id,
            file_path=[file_path],
            parent_id=parent_id,
            **({"pdf_page_count": page_count} if page_count is not None else {}),
            open_api_upload=True,
        )
        return resp_200(data=res[0])

    if db_knowledge.type not in _KB_TYPES:
        raise KnowledgeTypeNotSupportedError.http_exception()

    # Knowledge base: unchanged parse/split/ingest pipeline (parent_id ignored).
    req_data = KnowledgeFileProcess(
        knowledge_id=knowledge_id,
        split_mode=split_mode,
        separator=separator,
        separator_rule=separator_rule,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        hierarchy_level=hierarchy_level,
        append_title=append_title,
        max_chunk_size=max_chunk_size,
        retain_images=retain_images,
        force_ocr=force_ocr,
        enable_formula=enable_formula,
        filter_page_header_footer=filter_page_header_footer,
        callback_url=callback_url,
        file_list=[KnowledgeFileOne(file_path=file_path, excel_rule=excel_rule)],
    )

    upload_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(loging_user)
    res = await KnowledgeService.aprocess_knowledge_file(
        request=request,
        login_user=loging_user,
        background_tasks=background_tasks,
        req_data=req_data,
        upload_limit_bytes=upload_limit_bytes,
    )
    return resp_200(data=res[0])


@router.delete("/file/{file_id}", status_code=200)
@open_api_scope("knowledge:write")
async def delete_knowledge_file(request: Request, file_id: int):
    """Accept a legacy delete without changing its public success envelope."""
    await legacy_delete_knowledge_files(request, await get_open_api_operator_async(), [file_id])
    return resp_200()


@router.post("/delete_file", status_code=200)
@open_api_scope("knowledge:write")
async def delete_file_batch_api(request: Request, file_ids: list[int]):
    """Bulk delete knowledge file information"""
    await legacy_delete_knowledge_files(request, await get_open_api_operator_async(), file_ids)
    return resp_200()


@router.get("/file/list", status_code=200)
@open_api_scope("knowledge:read", pat=True)
async def get_filelist(
    request: Request,
    knowledge_id: int,
    parent_id: int | None = None,
    keyword: str | None = None,
    status: list[int] = Query(default=None),
    page_size: int = 10,
    file_ids: Annotated[list[int] | None, Query(min_length=1, max_length=100)] = None,
    file_type: Annotated[int | None, Query(ge=0, le=1)] = None,
    include_descendants: bool = False,
    cursor: str | None = Query(default=None),
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
    doc_repo: KnowledgeDocumentRepository = Depends(get_knowledge_document_repository),
    knowledge_file_repo: KnowledgeFileRepository = Depends(get_knowledge_file_repository),
):
    """List files of a knowledge resource (F030 cursor pagination, dispatch by row.type).

    Knowledge base (0/1) → flat cursor list (``aget_knowledge_files_cursor``,
    ``parent_id`` ignored). Knowledge space (3) → hierarchical cursor list
    (``list_space_children``) under ``parent_id`` (root when omitted).
    """
    login_user = await get_open_api_operator_async()
    _require_resolved_tenant(login_user)
    db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not db_knowledge:
        raise NotFoundError.http_exception()
    _require_resolved_tenant(login_user, db_knowledge)

    if keyword and (file_ids is not None or file_type is not None or include_descendants):
        raise HTTPException(status_code=400, detail="keyword cannot be combined with file_ids or file_type")
    if include_descendants and (file_type != 0 or file_ids is not None):
        raise HTTPException(status_code=400, detail="include_descendants requires file_type=0")
    if file_ids is not None and (file_type == 0 or any(file_id <= 0 for file_id in file_ids)):
        raise HTTPException(status_code=400, detail="file_ids must be positive file IDs")
    if include_descendants and status:
        raise HTTPException(status_code=400, detail="status cannot be combined with include_descendants")

    if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
        space_svc = _build_space_service(request, login_user, version_repo, doc_repo, knowledge_file_repo)
        if include_descendants or file_ids is not None:
            page = await space_svc.list_open_space_items(
                knowledge_id,
                parent_id=parent_id,
                file_ids=file_ids,
                page_size=min(max(page_size, 1), 100),
                cursor=cursor,
                file_status=status,
            )
        elif keyword:
            # Keyword search over the space → offset-based search adapted to cursor.
            page = await space_svc.asearch_space_children_cursor(
                knowledge_id,
                parent_id=parent_id,
                keyword=keyword,
                file_status=status,
                page_size=page_size,
                cursor=cursor,
            )
        else:
            # No keyword → native cursor folder listing under parent_id.
            page = await space_svc.list_space_children(
                knowledge_id,
                parent_id=parent_id,
                file_status=status,
                file_type=file_type,
                cursor=cursor,
                page_size=page_size,
            )
        # writeable: whether the acting user can write to the target container.
        writeable = await space_svc.can_write_space_container(knowledge_id, parent_id)
        data = page.model_dump()
        data["writeable"] = writeable
        await attach_delete_status(knowledge_id, data)
        return resp_200(data=data)

    if db_knowledge.type not in _KB_TYPES:
        raise KnowledgeTypeNotSupportedError.http_exception()

    if file_ids is not None or file_type is not None or include_descendants:
        raise HTTPException(status_code=400, detail="File-tree filters require a knowledge space")
    page, writeable = await KnowledgeService.aget_knowledge_files_cursor(
        request,
        login_user,
        knowledge_id,
        file_name=keyword,
        status=status,
        page_size=page_size,
        cursor=cursor,
    )
    data = page.model_dump()
    data["writeable"] = writeable
    return resp_200(data=data)


@router.post("/chunks")
@open_api_scope("knowledge:write")
async def post_chunks(
    request: Request,
    knowledge_id: int = Form(...),
    metadata: str = Form(...),
    split_mode: Literal["auto", "custom", "hierarchical"] | None = Form(default="auto"),
    separator: list[str] | None = Form(default=None),
    separator_rule: list[str] | None = Form(default=None),
    chunk_size: int | None = Form(default=None),
    chunk_overlap: int | None = Form(default=None),
    hierarchy_level: int | None = Form(default=3),
    append_title: bool | None = Form(default=False),
    max_chunk_size: int | None = Form(default=1000),
    file: UploadFile = File(...),
):
    """Upload files to the knowledge base and sync the interface"""
    file_name = file.filename
    if not file_name:
        raise HTTPException(status_code=400, detail="file name must be not empty")
    file_path = await sync_func_to_async(save_download_file)(file.file, "bisheng", file_name)

    login_user = await get_open_api_operator_async()

    req_data = KnowledgeFileProcess(
        knowledge_id=knowledge_id,
        split_mode=split_mode,
        separator=separator,
        separator_rule=separator_rule,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        hierarchy_level=hierarchy_level,
        append_title=append_title,
        max_chunk_size=max_chunk_size,
        file_list=[KnowledgeFileOne(file_path=file_path)],
    )

    upload_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(login_user)
    res = await run_in_threadpool(
        KnowledgeService.sync_process_knowledge_file,
        request,
        login_user,
        req_data,
        upload_limit_bytes=upload_limit_bytes,
    )
    return resp_200(data=res[0])


@router.post("/chunks_string")
@open_api_scope("knowledge:write")
async def post_string_chunks(request: Request, document: ChunkInput):
    """Get knowledge base file information."""

    # String saved to file
    content = "\n\n".join([doc.page_content for doc in document.documents])
    content_bytes = bytes(content, encoding="utf-8")
    file_name = document.documents[0].metadata.get("source")
    file_path = await sync_func_to_async(save_download_file)(content_bytes, "bisheng", file_name)

    login_user = await get_open_api_operator_async()

    req_data = KnowledgeFileProcess(
        knowledge_id=document.knowledge_id,
        separator=["\n\n"],
        separator_rule=["after"],
        file_list=[KnowledgeFileOne(file_path=file_path)],
        extra=json.dumps(document.documents[0].metadata, ensure_ascii=False),
    )

    upload_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(login_user)
    knowledge, failed_files, process_files, _ = await KnowledgeService.asave_knowledge_file(
        login_user,
        req_data,
        upload_limit_bytes=upload_limit_bytes,
    )
    if failed_files:
        return resp_200(data=failed_files[0])

    res = await run_in_threadpool(text_knowledge, knowledge, process_files[0], document.documents)

    return resp_200(data=res)


@router.get("/download_statistic")
@open_api_scope("knowledge:read", modes=("S",))
def download_statistic_file(file_path: str):
    suffix = file_path.split(".")[-1]
    if suffix != "log":
        raise ServerError.http_exception(msg="only .log file supported download")
    dir_path = file_path.replace(".log", "")
    if dir_path.find(".") != -1 or not dir_path.startswith("/app/data"):
        raise ServerError.http_exception(msg="invalid file path, file path must not contain .")

    file_name = os.path.basename(file_path)
    return FileResponse(file_path, filename=file_name)


@router.post("/add_qa")
@open_api_scope("knowledge:write")
def add_qa(*, knowledge_id: int = Body(embed=True), data: list[APIAddQAParam] = Body(embed=True)):
    # Seed the tenant ContextVar (multi-tenant safe) — QAKnowledge is tenant-aware.
    login_user = get_open_api_operator()
    knowledge = KnowledgeService.judge_knowledge_access(login_user, knowledge_id, "edit")
    logger.info("add_qa_data knowledge_id={} size={}", knowledge_id, len(data))
    res = []
    for item in data:
        qa_insert = QAKnowledgeUpsert(
            knowledge_id=knowledge_id,
            questions=[item.question],
            answers=item.answer,
            user_id=login_user.user_id,
            extra_meta=json.dumps(item.extra),
            source=3,
        )

        res.append(knowledge_imp.add_qa(knowledge, qa_insert))

    return resp_200(res)


@router.post("/add_relative_qa")
@open_api_scope("knowledge:write")
def append_qa(*, knowledge_id: int = Body(embed=True), data: APIAppendQAParam = Body(embed=True)):
    # Seed the tenant ContextVar (multi-tenant safe) — QAKnowledge is tenant-aware.
    login_user = get_open_api_operator()
    qa_db, knowledge = _qa_with_knowledge_access(data.id, login_user=login_user, action="edit")
    if qa_db.knowledge_id != knowledge_id:
        raise NotFoundError.http_exception()

    t = qa_db.dict()
    t["answers"] = json.loads(t["answers"])
    qa_insert = QAKnowledgeUpsert.validate(t)
    qa_insert.questions.extend(data.relative_questions)

    return resp_200(knowledge_imp.add_qa(knowledge, qa_insert))


@router.delete("/qa/{qa_id}", status_code=200)
@open_api_scope("knowledge:write")
def delete_qa_data(*, qa_id: int, question: str | None = None):
    """Deleteqa Question to Information"""
    # Seed the tenant ContextVar before any tenant-aware read/write.
    login_user = get_open_api_operator()
    qa, knowledge = _qa_with_knowledge_access(qa_id, login_user=login_user, action="edit")

    if question:
        qa.questions = [q for q in qa.questions if q != question]
        QAKnoweldgeDao.update(qa)
    else:
        QAKnoweldgeDao.delete_batch([qa_id])
        telemetry_service.log_event_sync(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.DELETE_KNOWLEDGE_FILE,
            trace_id=trace_id_var.get(),
        )
    knowledge_imp.delete_vector_data(knowledge, file_ids=[qa_id])
    if question:
        knowledge_imp.QA_save_knowledge(knowledge, qa)
    return resp_200()


@router.post("/update_qa", status_code=200)
@open_api_scope("knowledge:write")
def update_qa(
    *,
    id: int = Body(embed=True),
    question: str | None = Body(default=None, embed=True),
    original_question: str | None = Body(default=None, embed=True),
    answer: list[str] | None = Body(default=None, embed=True),
):
    """Deleteqa Question to Information"""
    # Seed the tenant ContextVar before any tenant-aware read/write.
    login_user = get_open_api_operator()
    qa, knowledge = _qa_with_knowledge_access(id, login_user=login_user, action="edit")

    if original_question and question is None:
        raise HTTPException(status_code=400, detail="question is required with original_question")
    if original_question:
        qa.questions = [question if q == original_question else q for q in qa.questions]
    elif question is not None:
        qa.questions = [question]
    if answer:
        qa.answers = json.dumps(answer, ensure_ascii=False)
    QAKnoweldgeDao.update(qa)

    if question:
        knowledge_imp.delete_vector_data(knowledge, file_ids=[id])
        knowledge_imp.QA_save_knowledge(knowledge, qa)
    return resp_200()


@router.get("/detail_qa", status_code=200)
@open_api_scope("knowledge:read")
def detail_qa(*, id: int):
    """Get questions on information"""
    # Seed the tenant ContextVar before the tenant-aware read.
    login_user = get_open_api_operator()
    qa, _knowledge = _qa_with_knowledge_access(id, login_user=login_user, action="visible")
    return resp_200(qa)


@router.post("/retrieve")
@open_api_scope("knowledge:read", pat=True)
async def retrieve_chunks(
    request: Request,
    req: RetrieveReq,
    version_repo: KnowledgeDocumentVersionRepository = Depends(get_knowledge_document_version_repository),
):
    """Retrieve top-k chunks across one or more knowledge bases (no LLM generation).

    Designed for external retrieval-tool integrations. Delegation is supplied
    only through ``X-On-Behalf-Of``.
    """
    # F030 AD-02: bind the chat service to the resolved acting identity so the
    # existing per-user view_file/view_space filtering in aretrieve_chunks
    # (INV-7) applies to the target user instead of always the default operator.
    login_user = await get_open_api_operator_async()
    chat_svc = KnowledgeSpaceChatService(request=request, login_user=login_user)
    chat_svc.version_repo = version_repo

    kb_filters = None
    if req.filters and req.filters.knowledge_base_filters:
        kb_filters = {
            f.knowledge_base_id: {"tags": f.tags, "tag_match_mode": f.tag_match_mode}
            for f in req.filters.knowledge_base_filters
        }

    try:
        results = await chat_svc.aretrieve_chunks(
            query=req.query,
            knowledge_base_ids=req.knowledge_base_ids,
            kb_filters=kb_filters,
            top_k=req.top_k,
            max_content=req.max_content,
        )
    except (PermissionBackendUnavailableError, PermissionServiceUnavailableError) as exc:
        raise OpenApiAuthDependencyUnavailableError() from exc

    chunks = [
        RetrieveChunk(
            content=doc.page_content,
            knowledge_id=kb_id,
            document_id=int(doc.metadata.get("document_id", 0)),
            document_name=str(doc.metadata.get("document_name", "")),
            chunk_index=int(doc.metadata.get("chunk_index", 0)),
            document_update_time=str(doc.metadata.get("document_update_time", "")),
        )
        for kb_id, doc in results
    ]
    return resp_200(data=RetrieveResp(chunks=chunks, total=len(chunks)))


@router.post("/query_qa", status_code=200)
@open_api_scope("knowledge:read")
def query_qa(QueryQAParam: QueryQAParam):
    """Return visible QA rows while tolerating invalid legacy records."""

    # Seed the tenant ContextVar before the tenant-aware read.
    login_user = get_open_api_operator()
    sources = [1, 2]  # 3 Yes apiInverted
    qa_list = QAKnoweldgeDao.query_by_condition_v1(
        source=sources, create_start=QueryQAParam.timeRange[0], create_end=QueryQAParam.timeRange[1]
    )
    candidates = []
    invalid_resource_count = 0
    for qa in qa_list or []:
        knowledge_id = _normalize_qa_knowledge_id(getattr(qa, "knowledge_id", None))
        if knowledge_id is None:
            invalid_resource_count += 1
            continue
        candidates.append((qa, knowledge_id))

    knowledge_ids = list(dict.fromkeys(knowledge_id for _, knowledge_id in candidates))
    action_map = {}
    if knowledge_ids:
        action_map = KnowledgeService.permission_service.get_knowledge_action_map_sync(
            login_user,
            knowledge_ids,
            ["visible"],
        )

    visible_qa = []
    invalid_answers_count = 0
    for qa, knowledge_id in candidates:
        if "visible" not in action_map.get(knowledge_id, set()):
            continue
        answers = _decode_qa_answers(getattr(qa, "answers", None))
        if answers is None:
            invalid_answers_count += 1
            continue
        qa.answers = answers
        visible_qa.append(qa)

    if invalid_resource_count or invalid_answers_count:
        logger.warning(
            "query_qa filtered legacy rows: invalid_resource_count={} invalid_answers_count={}",
            invalid_resource_count,
            invalid_answers_count,
        )

    return resp_200(visible_qa)
