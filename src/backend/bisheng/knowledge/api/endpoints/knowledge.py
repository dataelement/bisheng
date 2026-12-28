import asyncio
import json
import urllib.parse
from datetime import datetime
from io import BytesIO
from pathlib import PurePath
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from loguru import logger
from starlette.concurrency import run_in_threadpool

from bisheng.api.services import knowledge_imp
from bisheng.api.services.knowledge_imp import add_qa
from bisheng.api.v1.schemas import (
    KnowledgeFileProcess,
    KnowledgeFileReProcess,
    UpdateKnowledgeReq,
    UpdatePreviewFileChunk,
    UploadFileResponse,
)
from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import NotFoundError, ServerError, UnAuthorizedError
from bisheng.common.errcode.knowledge import (
    KnowledgeCPEmptyError,
    KnowledgeCPError,
    KnowledgeFileFailedError,
    KnowledgeNotExistError,
    KnowledgeNotQAError,
    KnowledgePreviewError,
    KnowledgeQAError,
    KnowledgeTypeNotSupportedError,
)
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.common.services import telemetry_service
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.cache.utils import save_uploaded_file
from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter, tenant_execution_scope
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.models.role_access import WebMenuResource
from bisheng.knowledge.api.dependencies import get_knowledge_file_service, get_knowledge_service
from bisheng.knowledge.application.knowledge_batch import get_batch_application
from bisheng.knowledge.application.knowledge_processing_commands import KnowledgeProcessingCommands
from bisheng.knowledge.application.legacy_retry import get_legacy_retry_application
from bisheng.knowledge.domain.models.knowledge import (
    KnowledgeDao,
    KnowledgeState,
    KnowledgeTypeEnum,
    KnowledgeUpdate,
)
from bisheng.knowledge.domain.models.knowledge_file import (
    KnowledgeFileDao,
    KnowledgeFileStatus,
    QAKnoweldgeDao,
    QAKnowledgeUpsert,
    QAStatus,
)
from bisheng.knowledge.domain.schemas.knowledge_create_schema import KnowledgeWebCreate
from bisheng.knowledge.domain.schemas.knowledge_schema import (
    AddKnowledgeMetadataFieldsReq,
    BatchAddFileTagsReq,
    ModifyKnowledgeFileMetaDataReq,
    UpdateFileTagsReq,
    UpdateKnowledgeMetadataFieldsReq,
)
from bisheng.knowledge.domain.schemas.processing_job import ProcessingCreateRequest, ProcessingPlanReference
from bisheng.knowledge.domain.services.knowledge_creation_policy import KnowledgeCreationPolicy
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.qa_import_service import QAImportService
from bisheng.knowledge.domain.upload_file_size import validate_knowledge_upload_file_size
from bisheng.knowledge.domain.upload_policy import validate_knowledge_upload_file
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.role.domain.services.quota_service import QuotaResourceType, QuotaService, require_quota
from bisheng.user.domain.models.user import UserDao
from bisheng.utils import calc_data_sha256, generate_uuid
from bisheng.worker.knowledge.qa import insert_qa_celery

# build router
router = APIRouter(prefix="/knowledge", tags=["Knowledge"])

FILE_PREVIEW_PERMISSION_ACTION = None
FILE_DOWNLOAD_PERMISSION_ACTION = "download"


@router.post("/upload")
async def upload_file(*, login_user: UserPayload = Depends(UserPayload.get_login_user), file: UploadFile = File(...)):
    try:
        from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

        tenant_id = get_current_tenant_id()
        # Match the exact built-in type: bool and int subclasses are not tenant IDs.
        if type(tenant_id) not in (int,) or tenant_id <= 0:
            raise NotFoundError.http_exception()
        file_name = PurePath((file.filename or "upload").replace("\\", "/")).name[-80:]
        # Generic attachment staging (chat / workflow file inputs accept their own
        # per-node formats): size only. Knowledge-space staging is the id-scoped
        # route below, and registration re-applies both rules to the stored object.
        validate_knowledge_upload_file_size(file_name, file.size)
        suffix = PurePath(file_name).suffix
        object_name = f"uploads/{tenant_id}/{login_user.user_id}/{generate_uuid()}{suffix}"
        minio = await get_minio_storage()
        file_path = await save_uploaded_file(file, "bisheng", object_name)
        await PreviewSourceService.bind_owned_object(
            bucket=minio.tmp_bucket, object_name=object_name, login_user=login_user
        )
        preview_upload_ref = await PreviewSourceService.issue(
            user_id=login_user.user_id,
            knowledge_id=0,
            object_name=object_name,
            file_path=str(file_path),
            file_name=file_name,
        )

        if not isinstance(file_path, str):
            file_path = str(file_path)

        from bisheng.workstation.domain.services.media_cover_service import WorkstationMediaCoverService

        cover_filepath = await WorkstationMediaCoverService.cover_for_uploaded_video(file, file_name)

        return resp_200(
            UploadFileResponse(
                file_path=file_path,
                file_name=file_name,
                cover_filepath=cover_filepath,
                preview_upload_ref=preview_upload_ref,
            )
        )

    except BaseErrorCode:
        raise
    except Exception as e:
        logger.error(f"File upload failed: {e}")
        raise ServerError(msg=f"File upload failed: {e}")

    finally:
        await file.close()


@router.post("/upload/{knowledge_id}")
@require_quota(QuotaResourceType.KNOWLEDGE_SPACE_FILE)
async def upload_knowledge_file(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int,
    file: UploadFile = File(...),
):
    """Knowledge base upload file"""

    try:
        from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        tenant_id = get_current_tenant_id()
        # Match the exact built-in type: bool and int subclasses are not tenant IDs.
        if not knowledge or type(tenant_id) not in (int,) or tenant_id <= 0 or knowledge.tenant_id != tenant_id:
            raise NotFoundError.http_exception()
        is_space = knowledge.type == KnowledgeTypeEnum.SPACE.value
        # Space upload is staging only; add_file authorizes the actual folder or
        # space target, which this endpoint does not receive.
        if not is_space:
            await KnowledgeService.permission_service.ensure_knowledge_write_async(
                login_user=login_user, owner_user_id=knowledge.user_id, knowledge_id=knowledge.id
            )
        file_name = PurePath((file.filename or "upload").replace("\\", "/")).name[-80:]
        validate_knowledge_upload_file(file_name, file.size)

        # Stage an unguessable object belonging to this tenant and uploader.
        object_name = f"uploads/{tenant_id}/{login_user.user_id}/{generate_uuid()}{PurePath(file_name).suffix}"
        minio = await get_minio_storage()
        file_path = await save_uploaded_file(file, "bisheng", object_name)
        await PreviewSourceService.bind_owned_object(
            bucket=minio.tmp_bucket, object_name=object_name, login_user=login_user
        )

        if not isinstance(file_path, str):
            file_path = str(file_path)

        await file.seek(0)

        # Calculate file md5
        file_md5 = await asyncio.to_thread(calc_data_sha256, file.file)

        # Check for duplicate files
        repeat_file = await KnowledgeFileDao.get_repeat_file(
            knowledge_id=knowledge_id, file_name=file_name, md5_=file_md5
        )

        preview_upload_ref = await PreviewSourceService.issue(
            user_id=login_user.user_id,
            knowledge_id=knowledge_id,
            object_name=object_name,
            file_path=file_path,
            file_name=file_name,
        )
        ret = UploadFileResponse(file_path=file_path, file_name=file_name, preview_upload_ref=preview_upload_ref)
        if repeat_file:
            ret.repeat = True
            ret.repeat_update_time = repeat_file.update_time
            ret.repeat_file_name = repeat_file.file_name

        return resp_200(ret)

    except (BaseErrorCode, HTTPException):
        raise
    except Exception as e:
        raise ServerError(msg=f"File upload failed: {e}")

    finally:
        await file.close()


class FilePreviewRequest(KnowledgeFileProcess):
    processing_plan: ProcessingPlanReference | None = None


@router.post("/preview")
async def preview_file_chunk(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    background_tasks: BackgroundTasks,
    req_data: FilePreviewRequest,
):
    """Get a chunked preview of a file"""

    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise NotFoundError.http_exception()
    preview_scope = None
    if reference := req_data.processing_plan:
        if len(req_data.file_list) != 1:
            raise KnowledgePreviewError()
        item = req_data.file_list[0]
        if not item.preview_file_id or item.preview_source != "original" or item.preview_upload_ref:
            raise KnowledgePreviewError()
        rule = await KnowledgeProcessingCommands().afile_preview_rule(
            req_data.knowledge_id, item.preview_file_id, reference, identity=login_user
        )
        preview_scope = [
            tenant_id,
            login_user.user_id,
            req_data.knowledge_id,
            item.preview_file_id,
            reference.confirmation_id,
        ]
        req_data = KnowledgeFileProcess(
            **rule.model_dump(), file_list=[item.model_copy(update={"excel_rule": rule.excel_rule})]
        )
    preview_file_id = generate_uuid()
    redis_key = f"preview_file:{preview_file_id}"
    redis_client = await get_redis_client()
    owner = {"processing_scope": preview_scope} if preview_scope else {}
    await redis_client.aset(redis_key, {"status": "processing", **owner})

    async def exec_task():
        try:
            with tenant_execution_scope(tenant_id):
                parse_type, file_share_url, res, partitions = await KnowledgeService.get_preview_file_chunk(
                    request, login_user, req_data, isolated=bool(preview_scope)
                )
            await redis_client.aset(
                redis_key,
                {
                    "status": "completed",
                    **owner,
                    "data": {
                        **({"preview_id": preview_file_id} if preview_scope else {}),
                        "parse_type": parse_type,
                        "file_url": file_share_url,
                        "chunks": [one.model_dump() for one in res],
                        "partitions": partitions,
                    },
                },
                expiration=300 if preview_scope else 3600,
            )
        except BaseErrorCode as exc:
            logger.exception(f"Preview file chunk error: {exc}")
            await redis_client.aset(
                redis_key,
                {
                    "status": "error",
                    **owner,
                    "code": exc.code,
                    "message": exc.message,
                    "data": {
                        "exception": str(exc),
                        **exc.kwargs,
                    },
                },
            )
        except Exception as exc:
            logger.exception(f"Preview file chunk error: {exc}")
            await redis_client.aset(
                redis_key,
                {
                    "status": "error",
                    **owner,
                    "code": KnowledgePreviewError.Code,
                    "message": str(exc) or KnowledgePreviewError.Msg,
                    "data": {
                        "exception": str(exc),
                    },
                },
            )

    background_tasks.add_task(exec_task)
    return resp_200(data={"preview_file_id": preview_file_id})


@router.get("/preview/status")
async def get_preview_file_status(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    preview_file_id: str = Query(..., description="Preview the file returned by the interfaceID"),
):
    redis_key = f"preview_file:{preview_file_id}"
    redis_client = await get_redis_client()
    file_status = await redis_client.aget(redis_key)
    if not file_status:
        raise KnowledgePreviewError.http_exception()
    if scope := file_status.get("processing_scope"):
        if scope[:2] != [get_current_tenant_id(), login_user.user_id]:
            raise KnowledgePreviewError.http_exception()
        file_status = {key: value for key, value in file_status.items() if key != "processing_scope"}
    elif file_status.get("status") == "completed":
        await redis_client.aexpire_key(redis_key, 10)
    return resp_200(data=file_status)


@router.put("/preview")
async def update_preview_file_chunk(
    *, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), req_data: UpdatePreviewFileChunk
):
    """Updating a chunked preview of a file"""

    res = await KnowledgeService.update_preview_file_chunk(request, login_user, req_data)
    return resp_200(res)


@router.delete("/preview")
async def delete_preview_file_chunk(
    *, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), req_data: UpdatePreviewFileChunk
):
    """Delete a chunked preview of a file"""

    res = await KnowledgeService.delete_preview_file_chunk(request, login_user, req_data)
    return resp_200(res)


@router.post("/process")
async def process_knowledge_file(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    background_tasks: BackgroundTasks,
    req_data: KnowledgeFileProcess,
):
    """Uploading Files to the Knowledge Base"""

    upload_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(login_user)
    res = await KnowledgeService.aprocess_knowledge_file(
        request,
        login_user,
        background_tasks,
        req_data,
        upload_limit_bytes=upload_limit_bytes,
        trusted_uploads_only=True,
    )
    return resp_200(res)


# Modify Segment Reprocessing
@router.post("/process/rebuild")
async def rebuild_knowledge_file(
    *, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), req_data: KnowledgeFileReProcess
):
    """Reprocessing Knowledge Base Files"""

    res = await KnowledgeService.rebuild_knowledge_file(
        request, login_user, req_data, processing_commands=KnowledgeProcessingCommands()
    )
    return resp_200(res)


@router.post("/create")
async def create_knowledge(
    *, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), knowledge: KnowledgeWebCreate
):
    """Create Knowledge Base."""
    if knowledge.type == KnowledgeTypeEnum.PRIVATE.value:
        raise KnowledgeTypeNotSupportedError()
    context = await KnowledgeCreationPolicy.prepare(login_user, expected_tenant_id=knowledge.expected_tenant_id)
    with tenant_execution_scope(context.tenant_id), strict_tenant_filter():
        if knowledge.type in {KnowledgeTypeEnum.NORMAL.value, KnowledgeTypeEnum.SPACE.value}:
            from bisheng.knowledge.application.legacy_documents import LegacyDocumentsApplication

            db_knowledge = await LegacyDocumentsApplication().acreate(
                request=request,
                identity=login_user,
                command=knowledge,
                web_creation_context=context,
            )
        else:
            db_knowledge = await KnowledgeService.acreate_knowledge(
                request, login_user, knowledge, web_creation_context=context
            )
    return resp_200(db_knowledge)


@router.post("/copy")
async def copy_knowledge(
    *,
    request: Request,
    background_tasks: BackgroundTasks,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True),
    knowledge_name: str = Body(default=None, embed=True),
):
    """Copy Knowledge Base."""
    knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not knowledge:
        return KnowledgeNotExistError.return_resp()

    if knowledge.type == KnowledgeTypeEnum.SPACE.value:
        from uuid import uuid4

        from bisheng.knowledge.application.space_copy import SpaceCopyApplication

        app = SpaceCopyApplication()
        plan = await app.aprecheck(
            knowledge_id, name=knowledge_name or f"{knowledge.name} Copy"[:200], identity=login_user
        )
        result = await app.aconfirm(
            knowledge_id,
            ProcessingCreateRequest(
                confirmation_id=plan.confirmation_id, plan_digest=plan.plan_digest, idempotency_key=str(uuid4())
            ),
            identity=login_user,
        )
        from bisheng.knowledge.application.legacy_documents import LegacyDocumentsApplication

        return resp_200(LegacyDocumentsApplication.view(result["knowledge"]))
    await UserPayload.assert_effective_web_menu_contains(login_user.user_id, WebMenuResource.CREATE_KNOWLEDGE.value)
    try:
        await KnowledgeService.permission_service.ensure_knowledge_read_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )
    except UnAuthorizedError:
        return UnAuthorizedError.return_resp()

    knowledge_count = await KnowledgeFileDao.async_count_file_by_filters(
        knowledge_id,
        status=[KnowledgeFileStatus.PROCESSING.value, KnowledgeFileStatus.WAITING.value],
    )
    if knowledge.state != KnowledgeState.PUBLISHED.value or knowledge_count > 0:
        return KnowledgeCPError.return_resp()
    knowledge = await KnowledgeService.copy_knowledge(request, background_tasks, login_user, knowledge, knowledge_name)
    return resp_200(knowledge)


@router.post("/qa/copy")
async def copy_qa_knowledge(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True),
    knowledge_name: str = Body(default=None, embed=True),
):
    """
    SalinQAThe knowledge base upon.
    :param request:
    :param login_user:
    :param knowledge_id:
    :param knowledge_name: new knowledge name
    :return:
    """

    qa_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
    if not qa_knowledge:
        return KnowledgeNotExistError.return_resp()

    await UserPayload.assert_effective_web_menu_contains(login_user.user_id, WebMenuResource.CREATE_KNOWLEDGE.value)
    try:
        await KnowledgeService.permission_service.ensure_knowledge_read_async(
            login_user=login_user,
            owner_user_id=qa_knowledge.user_id,
            knowledge_id=qa_knowledge.id,
        )
    except UnAuthorizedError:
        return UnAuthorizedError.return_resp()

    if qa_knowledge.type != KnowledgeTypeEnum.QA.value:
        return KnowledgeNotQAError.return_resp()

    qa_knowledge_count = await QAKnoweldgeDao.async_count_by_id(qa_id=qa_knowledge.id)

    if qa_knowledge.state != KnowledgeState.PUBLISHED.value:
        return KnowledgeCPError.return_resp()
    if qa_knowledge_count == 0:
        return KnowledgeCPEmptyError.return_resp()

    knowledge = await KnowledgeService.copy_qa_knowledge(request, login_user, qa_knowledge, knowledge_name)

    return resp_200(knowledge)


@router.get("", status_code=200)
async def get_knowledge(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    action: Literal["visible"] = Query(default="visible"),
    name: str | None = None,
    knowledge_type: int = Query(default=KnowledgeTypeEnum.NORMAL.value, alias="type"),
    sort_by: Literal["create_time", "update_time", "name"] = Query(default="update_time"),
    preferred_ids: str | None = Query(
        default=None,
        description=(
            "Comma-separated knowledge ids to pin to the top of the global "
            "sort (before sort_by). Used by workstation plus-menu so admin-"
            "configured KBs surface on page 1 regardless of name. Ignored "
            "when `cursor` is set."
        ),
    ),
    page_size: int | None = 10,
    cursor: str | None = Query(
        default=None,
        description="F027 cursor-based pagination token from the previous response's "
        "`next_cursor`. Omit (or pass empty) to fetch the first page.",
    ),
    has_abnormal: bool | None = Query(
        default=None,
        description=(
            "F064: when true, only return document knowledge bases that have at least "
            "one FILE in FAILED / TIMEOUT / VIOLATION. Ignored unless true. "
            "QA type returns an empty page."
        ),
    ),
):
    """List knowledge bases with cursor-based pagination (F027).

    Response shape (PageInfiniteCursorData): ``{data, page_size, has_more, next_cursor}``.
    The legacy ``total`` field has been removed (AC-01); use ``has_more`` to drive
    infinite-scroll loading on the client.
    """
    knowledge_type = KnowledgeTypeEnum(knowledge_type)
    pinned: list[int] | None = None
    if preferred_ids:
        parsed: list[int] = []
        for raw in preferred_ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed.append(int(raw))
            except ValueError:
                continue
        pinned = parsed or None
    if knowledge_type in {KnowledgeTypeEnum.NORMAL, KnowledgeTypeEnum.SPACE}:
        from bisheng.knowledge.application.legacy_documents import LegacyDocumentsApplication

        result = await LegacyDocumentsApplication().alist(
            identity=login_user,
            name=name,
            sort_by=sort_by,
            cursor=cursor,
            page_size=page_size,
            preferred_ids=pinned,
            has_abnormal=has_abnormal,
            legacy_view=knowledge_type is KnowledgeTypeEnum.NORMAL,
        )
        return resp_200(data=result)
    result = await KnowledgeService.get_knowledge(
        request,
        login_user,
        knowledge_type,
        name=name,
        sort_by=sort_by,
        cursor=cursor,
        page_size=page_size,
        action=action,
        preferred_ids=pinned,
        has_abnormal=has_abnormal,
    )
    return resp_200(data=result)


@router.get("/info", status_code=200)
def get_knowledge_info(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: list[int] = Query(...),
):
    """Based on Knowledge BaseIDRead Knowledge Base Information."""
    res = KnowledgeService.get_knowledge_info(request, login_user, knowledge_id)
    from bisheng.knowledge.application.legacy_documents import LegacyDocumentsApplication

    return resp_200(data=[LegacyDocumentsApplication.view(row) for row in res])


@router.put("/", status_code=200)
def update_knowledge(
    *, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), knowledge: KnowledgeUpdate
):
    res = KnowledgeService.update_knowledge(request, login_user, knowledge)
    from bisheng.knowledge.application.legacy_documents import LegacyDocumentsApplication

    return resp_200(data=LegacyDocumentsApplication.view(res))


@router.delete("/", status_code=200)
async def delete_knowledge(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True),
):
    """Delete Knowledge Base Information."""

    from bisheng.knowledge.application.deletion_compatibility import delete_legacy_resource

    await delete_legacy_resource(request=request, identity=login_user, knowledge_id=knowledge_id)
    return resp_200(message="Delete successful")


# Personal Knowledge Base Information Acquisition
@router.get("/personal_knowledge_info", status_code=200)
def get_personal_knowledge_info(*, request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Keep the legacy response without reviving retired personal knowledge."""
    return resp_200(data=[])


@router.get("/file_list/{knowledge_id}", status_code=200)
async def get_filelist(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_name: str | None = None,
    file_ids: list[int] = Query(default=None),
    knowledge_id: int = 0,
    page_size: int = 10,
    page_num: int = 1,
    status: list[int] = Query(default=None),
):
    """Get knowledge base file information."""
    data, total, flag = await KnowledgeService.aget_knowledge_files(
        request,
        login_user,
        knowledge_id,
        file_name,
        status,
        page_num,
        page_size,
        file_ids,
    )

    return resp_200(
        {
            "data": data,
            "total": total,
            "writeable": flag,
        }
    )


@router.get("/qa/list/{qa_knowledge_id}", status_code=200)
async def get_QA_list(
    *,
    qa_knowledge_id: int,
    page_size: int = 10,
    page_num: int = 1,
    question: str | None = None,
    answer: str | None = None,
    keyword: str | None = None,
    status: int | None = None,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Get knowledge base file information."""
    await KnowledgeService.ajudge_qa_knowledge_view(login_user, qa_knowledge_id)

    qa_list, total_count = await knowledge_imp.list_qa_by_knowledge_id(
        qa_knowledge_id, page_size, page_num, question, answer, keyword, status
    )
    user_list = UserDao.get_user_by_ids([qa.user_id for qa in qa_list])
    user_map = {user.user_id: user.user_name for user in user_list}
    data = [jsonable_encoder(qa) for qa in qa_list]
    for qa in data:
        qa["questions"] = qa["questions"][0]
        qa["answers"] = json.loads(qa["answers"])[0]
        qa["user_name"] = user_map.get(qa["user_id"], qa["user_id"])

    return resp_200(
        {
            "data": data,
            "total": total_count,
            "writeable": await KnowledgeService.permission_service.check_action_async(
                login_user=login_user,
                knowledge_id=qa_knowledge_id,
                action="edit",
            ),
        }
    )


@router.post("/retry", status_code=200)
async def retry(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    req_data: dict,
    retry_application=Depends(get_legacy_retry_application),
):
    """Failed Retry"""
    from bisheng.knowledge.domain.schemas.processing_job import JobAccepted

    result = await KnowledgeService.retry_files(request, login_user, req_data, retry_application=retry_application)
    return resp_200(result) if isinstance(result, JobAccepted) else resp_200()


@router.delete("/file/{file_id}", status_code=200)
async def delete_knowledge_file(
    *, request: Request, file_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)
):
    """Delete Knowledge File Information"""
    from bisheng.knowledge.application.deletion_compatibility import delete_legacy_files

    await delete_legacy_files(request=request, identity=login_user, file_ids=[file_id])
    return resp_200(message="Delete successful")


@router.get("/chunk", status_code=200)
def get_knowledge_chunk(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Query(..., description="The knowledge base uponID"),
    file_ids: list[int] = Query(default=[], description="Doc.ID"),
    keyword: str = Query(default="", description="Keywords"),
    page: int = Query(default=1, description="Page"),
    limit: int = Query(default=10, description="Number of bars per page Number of bars per page"),
):
    """Get Knowledge Base Block Content"""
    # In order to resolvekeywordParameters are sometimes not carried outurldecoderight of privacybug
    if keyword.startswith("%"):
        keyword = urllib.parse.unquote(keyword)
    res, total = KnowledgeService.get_knowledge_chunks(
        request, login_user, knowledge_id, file_ids, keyword, page, limit
    )
    return resp_200(data={"data": res, "total": total})


@router.put("/chunk", status_code=200)
def update_knowledge_chunk(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True, description="The knowledge base uponID"),
    file_id: int = Body(..., embed=True, description="Doc.ID"),
    chunk_index: int = Body(..., embed=True, description="Chunked index number"),
    text: str = Body(..., embed=True, description="Chunked content"),
    bbox: str = Body(default="", embed=True, description="Block box selection position"),
):
    """Update Knowledge Base Chunk Content"""
    KnowledgeService.update_knowledge_chunk(request, login_user, knowledge_id, file_id, chunk_index, text, bbox)
    return resp_200()


@router.delete("/chunk", status_code=200)
def delete_knowledge_chunk(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True, description="The knowledge base uponID"),
    file_id: int = Body(..., embed=True, description="Doc.ID"),
    chunk_index: int = Body(..., embed=True, description="Chunked index number"),
):
    """Delete Knowledge Base Chunk Content"""
    KnowledgeService.delete_knowledge_chunk(request, login_user, knowledge_id, file_id, chunk_index)
    return resp_200()


@router.get("/file_share")
async def get_file_share_url(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_id: int = Query(description="File UniqueID"),
):
    original_url, preview_url = await KnowledgeService.aget_file_share_with_auth(login_user, file_id, request=request)
    return resp_200(data={"original_url": original_url, "preview_url": preview_url})


@router.get("/file_bbox")
async def get_file_bbox(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_id: int = Query(description="File UniqueID"),
):
    """Serve layout data only to callers allowed to download that file.

    The sibling ``file_share`` route already enforces a knowledge_file
    download check; this one read the MinIO object by id without any.
    """
    file = await KnowledgeFileDao.query_by_id(file_id)
    if not file:
        raise NotFoundError()
    await require_business_action(
        login_user,
        resource_type="knowledge_file",
        resource_id=file_id,
        action="download",
    )
    res = await run_in_threadpool(KnowledgeService.get_file_bbox, request, login_user, file_id)
    return resp_200(data=res)


def _audit_qa(login_user: UserPayload, event_type: str, knowledge, note: str) -> None:
    from bisheng.api.services.audit_log import AuditLogService

    AuditLogService.record(
        operator_id=login_user.user_id,
        operator_name=login_user.user_name,
        system_id="knowledge",
        event_type=event_type,
        object_type="knowledge",
        object_id=str(knowledge.id),
        object_name=knowledge.name,
        note=note,
    )


@router.post("/qa/add", status_code=200)
def qa_add(*, QACreate: QAKnowledgeUpsert, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Add knowledge base information."""
    QACreate.user_id = login_user.user_id
    db_knowledge = KnowledgeService.judge_qa_knowledge_write(login_user, QACreate.knowledge_id)
    if QACreate.id:
        existing = QAImportService.bound_rows([QACreate.id])[0]
        if existing.knowledge_id != db_knowledge.id:
            raise NotFoundError()

    db_q = QAKnoweldgeDao.get_qa_knowledge_by_name(QACreate.questions, QACreate.knowledge_id, exclude_id=QACreate.id)
    # create repeat question or update
    if (db_q and not QACreate.id) or (db_q and QACreate.id and db_q.id != QACreate.id):
        raise KnowledgeQAError.http_exception()

    saved = add_qa(db_knowledge=db_knowledge, data=QACreate)
    _audit_qa(
        login_user,
        "update_qa" if QACreate.id else "create_qa",
        db_knowledge,
        f"库={db_knowledge.id};条目={getattr(saved, 'id', QACreate.id)};来源=页面;结果=成功",
    )
    return resp_200()


@router.post("/qa/status_switch", status_code=200)
def qa_status_switch(
    *,
    status: int = Body(embed=True),
    id: int = Body(embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Modify Knowledge Base Information."""
    qa_db = QAImportService.bound_rows([id])[0]
    db_knowledge = KnowledgeService.judge_qa_knowledge_write(login_user, qa_db.knowledge_id)
    if qa_db.status == status:
        return resp_200()
    previous_status = qa_db.status

    new_qa_db = knowledge_imp.qa_status_change(qa_db, status, db_knowledge)
    if not new_qa_db:
        return resp_200()
    if new_qa_db.status != status:
        try:
            return UnifiedResponseModel.model_validate_json(new_qa_db.remark)
        except ValueError:
            logger.exception("Invalid ingestion failure record for qa={}", id)
            return KnowledgeFileFailedError.return_resp()
    _audit_qa(
        login_user,
        "enable_qa" if status == QAStatus.ENABLED.value else "disable_qa",
        db_knowledge,
        f"库={qa_db.knowledge_id};条目={id};原状态={previous_status};目标状态={status};结果=成功",
    )
    return resp_200()


@router.get("/qa/detail", status_code=200)
def qa_detail(*, id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Add knowledge base information."""
    qa_knowledge = QAKnoweldgeDao.get_qa_knowledge_by_primary_id(id)
    if not qa_knowledge:
        raise NotFoundError()
    KnowledgeService.judge_qa_knowledge_view(login_user, qa_knowledge.knowledge_id)
    qa_knowledge.answers = json.loads(qa_knowledge.answers)[0]
    return resp_200(data=qa_knowledge)


@router.post("/qa/append", status_code=200)
def qa_append(
    *,
    ids: list[int] = Body(..., embed=True),
    question: str = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Add knowledge base information."""
    qa_list = QAImportService.bound_rows(ids)
    knowledge = KnowledgeService.judge_qa_knowledge_write(login_user, qa_list[0].knowledge_id)

    for q in qa_list:
        if question in q.questions:
            raise KnowledgeQAError.http_exception()
    for qa in qa_list:
        qa.questions.append(question)
        knowledge_imp.add_qa(knowledge, qa)
    _audit_qa(
        login_user,
        "update_qa",
        knowledge,
        f"库={knowledge.id};数量={len(qa_list)};来源=相似问;字段=问题;结果=成功",
    )
    return resp_200()


@router.delete("/qa/delete", status_code=200)
def qa_delete(*, ids: list[int] = Body(embed=True), login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Delete Knowledge File Information"""
    qa_list = QAImportService.bound_rows(ids)

    knowledge = KnowledgeService.judge_qa_knowledge_write(login_user, qa_list[0].knowledge_id)
    validated_ids = [row.id for row in qa_list]

    knowledge_imp.delete_vector_data(knowledge, validated_ids)
    QAKnoweldgeDao.delete_batch(validated_ids, knowledge_id=knowledge.id, tenant_id=knowledge.tenant_id)
    _audit_qa(login_user, "delete_qa", knowledge, f"库={knowledge.id};数量={len(ids)};来源=页面;结果=成功")
    telemetry_service.log_event_sync(
        user_id=login_user.user_id, event_type=BaseTelemetryTypeEnum.DELETE_KNOWLEDGE_FILE, trace_id=trace_id_var.get()
    )
    return resp_200()


@router.post("/qa/auto_question")
def qa_auto_question(
    *,
    number: int = Body(default=3, embed=True),
    ori_question: str = Body(default="", embed=True),
    answer: str = Body(default="", embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Automatically generate questions from large models"""
    questions = knowledge_imp.recommend_question(login_user.user_id, ori_question, number=number, answer=answer)
    return resp_200(data={"questions": questions})


@router.get("/qa/export/template", status_code=200)
async def get_export_url():
    data = [{"Question": "", "Answer": "", "Similar question 1": "", "Similar question 2": ""}]
    df = pd.DataFrame(data)
    bio = BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Sheet1", index=False)
    file_name = "qa_export_template.xlsx"
    bio.seek(0)
    file = UploadFile(filename=file_name, file=bio)
    file_path = await save_uploaded_file(file, "bisheng", file_name, clear_host=True)
    await file.close()
    return resp_200({"url": file_path})


@router.get("/qa/export/{qa_knowledge_id}", status_code=200)
async def get_qa_export_url(
    *,
    qa_knowledge_id: int,
    question: str | None = None,
    answer: str | None = None,
    keyword: str | None = None,
    status: int | None = None,
    max_lines: int | None = 10000,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    # Query the current knowledge base, whether there are write permissions
    db_knowledge = await KnowledgeService.ajudge_qa_knowledge_write(login_user, qa_knowledge_id)

    has_filter = any(value is not None and value != "" for value in (question, answer, keyword, status))

    page_num = 1
    total_num = 0
    page_size = max_lines if max_lines and max_lines > 0 else 10000
    file_list = []
    file_pr = generate_uuid()
    file_index = 1
    while True:
        qa_list, total_count = await knowledge_imp.list_qa_by_knowledge_id(
            qa_knowledge_id, page_size, page_num, question, answer, keyword=keyword, status=status
        )

        data = [jsonable_encoder(qa) for qa in qa_list]
        qa_dict_list = []
        all_title = ["Question", "Answer"]
        for qa in data:
            qa_dict_list.append({"Question": qa["questions"][0], "Answer": json.loads(qa["answers"])[0]})
            for index, similar_question in enumerate(qa["questions"]):
                if index == 0:
                    continue
                key = f"Similar question {index}"
                if key not in all_title:
                    all_title.append(key)
                qa_dict_list[-1][key] = similar_question
        if len(qa_dict_list) != 0:
            df = pd.DataFrame(qa_dict_list)
        else:
            df = pd.DataFrame([{"Question": "", "Answer": "", "Similar question 1": "", "Similar question 2": ""}])
        df = df[all_title]
        bio = BytesIO()
        with pd.ExcelWriter(bio, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Sheet1", index=False)
            # QA values are literal text, including formulas and Excel error literals.
            for row in writer.sheets["Sheet1"].iter_rows(min_row=2):
                for cell in row:
                    if cell.data_type in {"f", "e"}:
                        cell.data_type = "s"
        file_name = f"{file_pr}_{file_index}.xlsx"
        file_index = file_index + 1
        bio.seek(0)
        file_io = UploadFile(filename=file_name, file=bio)
        file_path = await save_uploaded_file(file_io, "bisheng", file_name, clear_host=True)
        await file_io.close()
        file_list.append(file_path)
        total_num += len(qa_list)
        if len(qa_list) < page_size or total_num >= total_count:
            break
        page_num += 1

    filtered = "有" if has_filter else "无"
    _audit_qa(
        login_user,
        "export_qa",
        db_knowledge,
        f"库={qa_knowledge_id};数量={total_num};筛选={filtered};结果=成功",
    )
    return resp_200({"file_list": file_list})


def convert_excel_value(value: Any):
    if value is None or value == "":
        return ""
    if str(value) == "nan" or str(value) == "null":
        return ""
    return str(value)


@router.post("/qa/preview/{qa_knowledge_id}", status_code=200)
async def preview_qa_import_file(
    *,
    qa_knowledge_id: int,
    file_url: str = Body(..., embed=True),
    preview_upload_ref: str | None = Body(default=None, embed=True),
    size: int | None = Body(default=0, embed=True),
    offset: int | None = Body(default=0, embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await KnowledgeService.ajudge_qa_knowledge_write(login_user, qa_knowledge_id)
    source = await QAImportService.source(
        login_user=login_user, file_url=file_url, preview_upload_ref=preview_upload_ref
    )
    df = await QAImportService.dataframe(source)
    columns = df.columns.to_list()
    if "Question" not in columns or "Answer" not in columns:
        raise HTTPException(status_code=500, detail="file must have 'Question' Or 'Answer' column")
    data = df.T.to_dict().values()
    insert_data = []
    for dd in data:
        d = QAKnowledgeUpsert(
            user_id=login_user.user_id,
            knowledge_id=qa_knowledge_id,
            answers=[convert_excel_value(dd["Answer"])],
            questions=[convert_excel_value(dd["Question"])],
            source=4,
            create_time=datetime.now(),
            update_time=datetime.now(),
        )
        for key, value in dd.items():
            if key.startswith("Similar question") and convert_excel_value(value):
                d.questions.append(convert_excel_value(value))
        insert_data.append(d)
    try:
        if size > 0 and offset >= 0:
            if offset >= len(insert_data):
                insert_data = []
            else:
                insert_data = insert_data[offset:size]
    except Exception as e:
        raise HTTPException(status_code=500, detail=e)
    return resp_200({"result": insert_data})


@router.post("/qa/import/{qa_knowledge_id}", status_code=200)
async def post_import_file(
    *,
    qa_knowledge_id: int,
    file_list: list[str] = Body(..., embed=True),
    preview_upload_refs: list[str] | None = Body(default=None, embed=True),
    background_tasks: BackgroundTasks,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    # Query the current knowledge base, whether there are write permissions
    db_knowledge = await KnowledgeService.ajudge_qa_knowledge_write(login_user, qa_knowledge_id)
    if not preview_upload_refs or len(file_list) != len(preview_upload_refs):
        raise NotFoundError()
    # Resolve the entire capability set before parsing or importing any file.
    sources = [
        await QAImportService.source(login_user=login_user, file_url=url, preview_upload_ref=ref)
        for url, ref in zip(file_list, preview_upload_refs, strict=True)
    ]

    insert_result = []
    imported_count = 0
    error_result = []
    for source in sources:
        df = await QAImportService.dataframe(source)
        columns = df.columns.to_list()
        if "Question" not in columns or "Answer" not in columns:
            insert_result.append(0)
            continue
        data = df.T.to_dict().values()
        insert_data = []
        have_data = []
        all_questions = set()
        for index, dd in enumerate(data):
            tmp_questions = set()
            dd_question = convert_excel_value(dd["Question"])
            dd_answer = convert_excel_value(dd["Answer"])
            QACreate = QAKnowledgeUpsert(
                user_id=login_user.user_id,
                knowledge_id=qa_knowledge_id,
                answers=[dd_answer],
                questions=[dd_question],
                source=4,
                status=QAStatus.PROCESSING.value,
            )
            tmp_questions.add(QACreate.questions[0])
            for key, value in dd.items():
                if key.startswith("Similar question"):
                    if tmp_value := convert_excel_value(value):
                        if tmp_value not in tmp_questions:
                            QACreate.questions.append(tmp_value)
                            tmp_questions.add(tmp_value)

            db_q = QAKnoweldgeDao.get_qa_knowledge_by_name(QACreate.questions, QACreate.knowledge_id)
            if (db_q and not QACreate.id) or len(tmp_questions & all_questions) > 0 or not dd_question or not dd_answer:
                have_data.append(index)
            else:
                insert_data.append(QACreate)
                all_questions = all_questions | tmp_questions
        result = QAKnoweldgeDao.batch_insert_qa(insert_data)
        imported_count += len(result)

        telemetry_service.log_event_sync(
            user_id=login_user.user_id, event_type=BaseTelemetryTypeEnum.NEW_KNOWLEDGE_FILE, trace_id=trace_id_var.get()
        )

        # async task add qa into milvus and es
        for one in result:
            insert_qa_celery.delay(one.id)

        error_result.append(have_data)

    _audit_qa(
        login_user,
        "create_qa",
        db_knowledge,
        f"库={qa_knowledge_id};数量={imported_count};来源=导入;结果=成功",
    )
    return resp_200({"errors": error_result})


@router.get("/status", status_code=200)
def get_knowledge_status(*, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Retired personal-space state is no longer a dependency of chat."""
    return resp_200({"status": "success"})


@router.post("/update_knowledge", status_code=200)
def update_knowledge_model(
    *, login_user: UserPayload = Depends(UserPayload.get_login_user), req_data: UpdateKnowledgeReq
):
    """Save actual model configuration and references before task dispatch."""
    confirmation = (
        ProcessingCreateRequest(
            confirmation_id=req_data.confirmation_id,
            plan_digest=req_data.plan_digest,
            idempotency_key=req_data.idempotency_key,
        )
        if all((req_data.confirmation_id, req_data.plan_digest, req_data.idempotency_key))
        else None
    )
    result = KnowledgeService.update_knowledge_model(
        login_user=login_user,
        knowledge_id=req_data.knowledge_id,
        model_id=req_data.model_id,
        name=req_data.knowledge_name,
        description=req_data.description,
        confirmation=confirmation,
        processing_commands=KnowledgeProcessingCommands(),
    )
    return resp_200(result if confirmation is not None else None)


@router.post(
    "/file/batch_download", description="Batch download knowledge base files", response_model=UnifiedResponseModel
)
async def batch_download_knowledge_files(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    batch_application=Depends(get_batch_application),
    knowledge_id: int = Body(..., embed=True, description="Knowledge base ID"),
    file_ids: list[int] = Body(..., embed=True, description="List of file IDs to download"),
):
    """Batch download files from a document knowledge base.

    - **1 file**: returns a presigned URL pointing directly to the original object in MinIO.
    - **≥ 2 files**: packs all files into a ZIP archive (named ``{kb_name}{YYYYMMDD_HHMM}.zip``),
      uploads it to the MinIO tmp bucket, and returns a presigned URL valid for **7 days**.

    The caller must have at least read (``KNOWLEDGE``) access to the knowledge base.
    """
    download_url = await KnowledgeService.batch_download_files(
        login_user=login_user,
        knowledge_id=knowledge_id,
        file_ids=file_ids,
        batch_application=batch_application,
    )
    return resp_200(data={"url": download_url})


@router.get("/{knowledge_id}/tags", description="获取知识库下所有标签", response_model=UnifiedResponseModel)
async def get_knowledge_tags(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int,
    keyword: str = Query(default=None, description="标签名称模糊搜索"),
    page: int = Query(default=1, ge=1, description="页码"),
    limit: int = Query(default=10, ge=1, le=100, description="每页数量"),
):
    tags, total = await KnowledgeService.get_knowledge_tags(
        login_user,
        knowledge_id,
        keyword,
        page,
        limit,
    )
    return resp_200(data={"data": tags, "total": total})


@router.post("/tags", description="创建知识库标签", response_model=UnifiedResponseModel)
async def add_knowledge_tag(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True, description="Knowledge base ID"),
    tag_name: str = Body(..., embed=True, description="标签名称"),
):
    tag = await KnowledgeService.add_knowledge_tag(login_user, knowledge_id, tag_name)
    return resp_200(data=tag)


@router.put("/tags/{tag_id}", description="编辑知识库标签名", response_model=UnifiedResponseModel)
async def update_knowledge_tag(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tag_id: int,
    knowledge_id: int = Body(..., embed=True),
    tag_name: str = Body(..., embed=True, description="新的标签名称"),
):
    tag = await KnowledgeService.update_knowledge_tag(login_user, knowledge_id, tag_id, tag_name)
    return resp_200(data=tag)


@router.delete("/tags/{tag_id}", description="删除知识库标签", response_model=UnifiedResponseModel)
async def delete_knowledge_tag(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tag_id: int,
    knowledge_id: int = Body(..., embed=True),
):
    await KnowledgeService.delete_knowledge_tag(login_user, knowledge_id, tag_id)
    return resp_200()


@router.post("/file/tags", description="设置文件标签(全量替换)", response_model=UnifiedResponseModel)
async def update_file_tags(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    req_data: UpdateFileTagsReq,
):
    await KnowledgeService.update_file_tags(login_user, req_data.knowledge_id, req_data.file_id, req_data.tag_ids)
    return resp_200()


@router.post("/file/tags/batch", description="批量给文件追加标签", response_model=UnifiedResponseModel)
async def batch_add_file_tags(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    batch_application=Depends(get_batch_application),
    req_data: BatchAddFileTagsReq,
):
    await KnowledgeService.batch_add_file_tags(
        login_user, req_data.knowledge_id, req_data.file_ids, req_data.tag_ids, batch_application=batch_application
    )
    return resp_200()


@router.get(
    "/file/info/{file_id}", description="Get knowledge base file information", response_model=UnifiedResponseModel
)
async def get_knowledge_file_info(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_id: int,
    knowledge_file_service=Depends(get_knowledge_file_service),
):
    """
    Get knowledge base file information
    Args:
        login_user:
        file_id:
        knowledge_file_service:

    Returns:

    """

    knowledge_file_info_res = await knowledge_file_service.get_knowledge_file_info(login_user, file_id)
    return resp_200(data=knowledge_file_info_res)


# Adding Metadata Fields to the Knowledge Base
@router.post(
    "/add_metadata_fields",
    description="Adding Metadata Fields to the Knowledge Base",
    response_model=UnifiedResponseModel,
)
async def add_metadata_fields(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    req_data: AddKnowledgeMetadataFieldsReq,
    knowledge_service=Depends(get_knowledge_service),
):
    """
    Adding Metadata Fields to the Knowledge Base
    """

    knowledge_model = await knowledge_service.add_metadata_fields(login_user, req_data)

    return resp_200(data=knowledge_model)


# Modify Knowledge Base Metadata Fields
@router.put(
    "/update_metadata_fields", description="Modify Knowledge Base Metadata Fields", response_model=UnifiedResponseModel
)
async def update_metadata_fields(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    req_data: UpdateKnowledgeMetadataFieldsReq,
    knowledge_service=Depends(get_knowledge_service),
    background_tasks: BackgroundTasks,
):
    """
    Modify Knowledge Base Metadata Fields
    Args:
        login_user:
        req_data:
        knowledge_service:
        background_tasks:

    Returns:
        UnifiedResponseModel
    """

    knowledge_model = await knowledge_service.update_metadata_fields(login_user, req_data, background_tasks)

    return resp_200(data=knowledge_model)


# Delete Knowledge Base Metadata Field
@router.delete(
    "/delete_metadata_fields", description="Delete Knowledge Base Metadata Field", response_model=UnifiedResponseModel
)
async def delete_metadata_fields(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    knowledge_id: int = Body(..., embed=True, description="The knowledge base uponID"),
    field_names: list[str] = Body(..., embed=True, description="List of field names to delete"),
    knowledge_service=Depends(get_knowledge_service),
    background_tasks: BackgroundTasks,
):
    """
    Delete Knowledge Base Metadata Field
    Args:
        login_user:
        knowledge_id:
        field_names:
        knowledge_service:
        background_tasks:

    Returns:
        UnifiedResponseModel
    """

    knowledge_model = await knowledge_service.delete_metadata_fields(
        login_user, knowledge_id, field_names, background_tasks
    )

    return resp_200(data=knowledge_model)


# Modify Knowledge Base File User Custom Metadata
@router.put(
    "/file/user_metadata",
    description="Modify Knowledge Base File User Custom Metadata",
    response_model=UnifiedResponseModel,
)
async def modify_file_user_metadata(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    req_data: ModifyKnowledgeFileMetaDataReq,
    knowledge_file_service=Depends(get_knowledge_file_service),
):
    """
    Modify Knowledge Base File User Custom Metadata
    Args:
        login_user:
        req_data:
        knowledge_file_service:

    Returns:
        UnifiedResponseModel
    """

    knowledge_file_model = await knowledge_file_service.modify_file_user_metadata(login_user, req_data)

    return resp_200(data=knowledge_file_model)
