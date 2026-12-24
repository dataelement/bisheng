import asyncio
import json
import math
import os
import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from time import perf_counter
from typing import Any
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Request
from loguru import logger
from pymilvus import Collection, MilvusException
from starlette.concurrency import run_in_threadpool

from bisheng.api.services.knowledge_imp import (
    KnowledgeUtils,
    delete_knowledge_file_vectors,
    delete_minio_files,
    delete_vector_files,
    process_file_task,
    text_knowledge,
)
from bisheng.api.v1.schema.knowledge import KnowledgeFileResp
from bisheng.api.v1.schemas import (
    ExcelRule,
    FileChunk,
    FileProcessBase,
    KnowledgeFileOne,
    KnowledgeFileProcess,
    KnowledgeFileReProcess,
    UpdatePreviewFileChunk,
)
from bisheng.common.constants.vectorstore_metadata import KNOWLEDGE_RAG_METADATA_SCHEMA
from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.http_error import NotFoundError, ServerError, UnAuthorizedError
from bisheng.common.errcode.knowledge import (
    KnowledgeChunkError,
    KnowledgeExistError,
    KnowledgeFileFailedError,
    KnowledgeInvalidCursorError,
    KnowledgeNoEmbeddingError,
    KnowledgeNotExistError,
    KnowledgeNotQAError,
    KnowledgeOperationConfirmationRequiredError,
    KnowledgeOperationPlanConflictError,
    KnowledgeTagExistError,
    KnowledgeTagNotExistError,
    KnowledgeTenantMismatchError,
    KnowledgeTypeNotSupportedError,
)
from bisheng.common.errcode.knowledge_space import SpaceFileSizeLimitError
from bisheng.common.errcode.permission import PermissionEnumerationIncompleteError
from bisheng.common.schemas.api import PageInfiniteCursorData
from bisheng.common.services.metric_log import emit_metric
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.core.cache.utils import async_file_download, file_download
from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage, get_minio_storage_sync
from bisheng.database.models.group_resource import (
    ResourceTypeEnum,
)
from bisheng.database.models.tag import Tag, TagBusinessTypeEnum, TagDao
from bisheng.knowledge.application.model_reference import (
    KnowledgeModelRebuildCommand,
    KnowledgeModelReferenceApplication,
)
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import (
    Knowledge,
    KnowledgeCreate,
    KnowledgeDao,
    KnowledgeRead,
    KnowledgeState,
    KnowledgeTypeEnum,
    KnowledgeUpdate,
)
from bisheng.knowledge.domain.models.knowledge_file import (
    FileType,
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
    ParseType,
    QAKnoweldgeDao,
)
from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import KnowledgeFileRepository
from bisheng.knowledge.domain.repositories.interfaces.knowledge_repository import KnowledgeRepository
from bisheng.knowledge.domain.repositories.knowledge_version_read_repository import KnowledgeVersionReadRepository
from bisheng.knowledge.domain.schemas.knowledge_schema import (
    AddKnowledgeMetadataFieldsReq,
    UpdateKnowledgeMetadataFieldsReq,
)
from bisheng.knowledge.domain.schemas.processing_diagnostics import file_processing_conflict
from bisheng.knowledge.domain.services.knowledge_audit_telemetry_service import KnowledgeAuditTelemetryService
from bisheng.knowledge.domain.services.knowledge_index_results import require_es_write, require_milvus_write
from bisheng.knowledge.domain.services.knowledge_metadata_service import KnowledgeMetadataService
from bisheng.knowledge.domain.services.knowledge_permission_service import (
    KnowledgeContainerPermissionRecord,
    KnowledgeFilePermissionRecord,
    KnowledgePermissionService,
)
from bisheng.knowledge.domain.services.knowledge_processing_guard import require_space_processing_idle
from bisheng.llm.domain.const import LLMModelType
from bisheng.llm.domain.utils import to_llm_invoke_error
from bisheng.permission.application.access import (
    get_f048_resource_adapter,
    get_f048_runtime,
)
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    require_business_action,
)
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import resolve_permission_actor
from bisheng.resource_reference.application.contracts import canonical_target_id
from bisheng.resource_reference.application.source_sync import notify_reference_sync, notify_reference_sync_sync
from bisheng.user.domain.models.user import UserDao
from bisheng.utils import generate_knowledge_index_name, generate_uuid
from bisheng.utils.async_utils import run_async_safe

_KNOWLEDGE_LIST_ACTIONS = [
    "visible",
    "edit",
    "delete",
    "manage_permission",
]
_KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE = 100

# Upper bound on the number of visible knowledge-library ids OpenFGA may return
# for a regular user. Mirrors ``_JOINED_VISIBLE_MAX_RESULTS`` in
# ``knowledge_space_service`` so the visible-first flows share the same
# capacity envelope; the permission runtime emits ``capacity_80_percent``
# telemetry as the population approaches this ceiling so a tenant nearing it
# is flagged before the enumeration hits the schema-level 5 000 hard cap.
_LIBRARY_VISIBLE_MAX_RESULTS = 5000


@dataclass(frozen=True, slots=True)
class PreparedUpload:
    local_path: str = field(repr=False)
    download_name: str
    original_file_name: str
    md5: str
    file_size: int
    split_rule: str = field(repr=False)
    file_info: KnowledgeFileOne = field(repr=False)
    # False when the body came from a server-resolved PreviewSource: the
    # client-supplied file_path is then never used to delete objects.
    cleanup_source: bool = True


def _download_label(name: str, fallback: str) -> str:
    """Keep display names to one component in object keys and ZIP entries."""
    label = re.sub(r"[/\\:\x00-\x1f\x7f]", "_", name or "")
    return label if label.strip(" .") else fallback


class KnowledgeService(KnowledgeUtils):
    """Service class for managing knowledge domain operations."""

    permission_service = KnowledgePermissionService()
    audit_telemetry_service = KnowledgeAuditTelemetryService()
    version_read_repository = KnowledgeVersionReadRepository()

    def __init__(
        self,
        knowledge_repository: "KnowledgeRepository",
        knowledge_file_repository: "KnowledgeFileRepository",
        permission_service: KnowledgePermissionService = None,
        audit_telemetry_service: KnowledgeAuditTelemetryService = None,
        metadata_service: KnowledgeMetadataService = None,
        f048_permission_adapter=None,
    ):
        self.knowledge_repository = knowledge_repository
        self.knowledge_file_repository = knowledge_file_repository
        self.permission_service = permission_service or self.__class__.permission_service
        self.audit_telemetry_service = audit_telemetry_service or self.__class__.audit_telemetry_service
        self.f048_permission_adapter = f048_permission_adapter
        self.metadata_service = metadata_service or KnowledgeMetadataService(
            knowledge_repository=self.knowledge_repository,
            knowledge_file_repository=self.knowledge_file_repository,
            permission_service=self.permission_service,
        )

    async def resolve_permission_target(
        self,
        *,
        resource_id: str,
        actor,
        action: str,
    ):
        """Load a library through its business adapter before F048 checks."""

        if self.f048_permission_adapter is None:
            raise RuntimeError("F048 knowledge-library adapter is not configured")
        return await self.f048_permission_adapter.resolve_permission_target(
            resource_type="knowledge_library",
            resource_id=resource_id,
            actor=actor,
            action=action,
        )

    async def add_metadata_fields(self, login_user: UserPayload, add_metadata_fields: AddKnowledgeMetadataFieldsReq):
        return await self.metadata_service.add_metadata_fields(login_user, add_metadata_fields)

    async def update_metadata_fields(
        self,
        login_user: UserPayload,
        update_metadata_fields: UpdateKnowledgeMetadataFieldsReq,
        background_tasks: BackgroundTasks,
    ):
        return await self.metadata_service.update_metadata_fields(
            login_user=login_user,
            update_metadata_fields=update_metadata_fields,
            background_tasks=background_tasks,
        )

    async def delete_metadata_fields(
        self, login_user: UserPayload, knowledge_id: int, field_names: list[str], background_tasks: BackgroundTasks
    ):
        return await self.metadata_service.delete_metadata_fields(
            login_user=login_user,
            knowledge_id=knowledge_id,
            field_names=field_names,
            background_tasks=background_tasks,
        )

    @classmethod
    def ensure_knowledge_upload_tenant_consistency(cls, login_user: UserPayload, knowledge: Knowledge) -> None:
        current_tid = get_current_tenant_id()
        knowledge_tid = knowledge.tenant_id
        if knowledge_tid is None or current_tid in (None, knowledge_tid):
            return

        logger.warning(
            "reject knowledge upload across tenant boundary: knowledge_id={} knowledge_tenant_id={} "
            "current_tenant_id={} user_id={}",
            knowledge.id,
            knowledge_tid,
            current_tid,
            login_user.user_id,
        )
        raise KnowledgeTenantMismatchError.http_exception()

    @staticmethod
    def _new_library_permission_record(
        knowledge: Knowledge,
        *,
        context: str,
    ) -> KnowledgeContainerPermissionRecord:
        if knowledge.id is None or knowledge.tenant_id is None or knowledge.user_id is None:
            raise NotFoundError(msg="knowledge not found")
        return KnowledgeContainerPermissionRecord(
            tenant_id=int(knowledge.tenant_id),
            resource_type="knowledge_library",
            resource_id=str(knowledge.id),
            status=KnowledgeState(knowledge.state).name,
            kind=KnowledgeTypeEnum(knowledge.type).name,
            owner_user_id=int(knowledge.user_id),
            permission_version=0,
            context_version=context,
        )

    @classmethod
    async def _project_library_created(
        cls,
        login_user: UserPayload,
        knowledge: Knowledge,
    ) -> None:
        adapter = await get_f048_resource_adapter("knowledge_library")
        await adapter.authorize_created(
            record=cls._new_library_permission_record(
                knowledge,
                context=f"created:knowledge_library:{knowledge.id}",
            ),
            actor=await resolve_permission_actor(login_user),
        )

    @staticmethod
    def _new_library_file_permission_record(
        knowledge: Knowledge,
        file: KnowledgeFile,
    ) -> KnowledgeFilePermissionRecord:
        if knowledge.id is None or knowledge.tenant_id is None or file.id is None or file.user_id is None:
            raise NotFoundError(msg="knowledge file not found")
        ancestors = tuple(part for part in (file.file_level_path or "").split("/") if part)
        if ancestors:
            parent_type = "folder"
            parent_id = ancestors[-1]
        else:
            parent_type = "knowledge_library"
            parent_id = str(knowledge.id)
        resource_type = "folder" if file.file_type == FileType.DIR.value else "knowledge_file"
        return KnowledgeFilePermissionRecord(
            tenant_id=int(knowledge.tenant_id),
            resource_type=resource_type,
            resource_id=str(file.id),
            status=("ACTIVE" if resource_type == "folder" else KnowledgeFileStatus(file.status).name),
            owner_user_id=int(file.user_id),
            permission_version=0,
            context_version=f"created:{resource_type}:{file.id}",
            parent_type=parent_type,
            parent_id=parent_id,
            mode="INHERIT",
            ancestor_ids=ancestors,
        )

    @classmethod
    async def _project_library_file_created(
        cls,
        login_user: UserPayload,
        *,
        knowledge: Knowledge,
        file: KnowledgeFile,
    ) -> None:
        record = cls._new_library_file_permission_record(knowledge, file)
        adapter = await get_f048_resource_adapter(record.resource_type)
        await adapter.authorize_created(
            record=record,
            actor=await resolve_permission_actor(login_user),
        )

    @classmethod
    async def _project_file_ids_deletion(
        cls,
        login_user: UserPayload,
        file_ids: list[int],
    ) -> None:
        actor = await resolve_permission_actor(login_user)
        for file_id in dict.fromkeys(file_ids):
            row = await KnowledgeFileDao.query_by_id(file_id)
            if row is None:
                raise NotFoundError(msg="knowledge file not found")
            resource_type = "folder" if row.file_type == FileType.DIR.value else "knowledge_file"
            adapter = await get_f048_resource_adapter(resource_type)
            record = await adapter.load_permission_record(
                resource_type=resource_type,
                resource_id=str(file_id),
            )
            if record is None:
                raise NotFoundError(msg="knowledge file not found")
            await adapter.project_delete(record=record, actor=actor)

    @classmethod
    async def _load_library_permission_record(
        cls,
        knowledge_id: int,
    ) -> KnowledgeContainerPermissionRecord:
        adapter = await get_f048_resource_adapter("knowledge_library")
        record = await adapter.load_permission_record(
            resource_type="knowledge_library",
            resource_id=str(knowledge_id),
        )
        if record is None:
            raise NotFoundError(msg="knowledge not found")
        return record

    @classmethod
    async def _project_library_copy(
        cls,
        login_user: UserPayload,
        *,
        source: KnowledgeContainerPermissionRecord,
        target: Knowledge,
    ) -> None:
        adapter = await get_f048_resource_adapter("knowledge_library")
        await adapter.project_copy(
            source=source,
            target=cls._new_library_permission_record(
                target,
                context=f"copied:knowledge_library:{target.id}",
            ),
            actor=await resolve_permission_actor(login_user),
            new_owner_user_id=login_user.user_id,
        )

    @classmethod
    async def _project_library_deletion(
        cls,
        login_user: UserPayload,
        *,
        knowledge_id: int,
        include_container: bool,
    ) -> None:
        actor = await resolve_permission_actor(login_user)
        after_id: int | None = None
        while True:
            rows = await KnowledgeFileDao.alist_by_knowledge_id_cursor(
                knowledge_id,
                after_id=after_id,
                limit=_KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE,
            )
            if not rows:
                break
            for row in rows:
                resource_type = "folder" if row.file_type == FileType.DIR.value else "knowledge_file"
                adapter = await get_f048_resource_adapter(resource_type)
                record = await adapter.load_permission_record(
                    resource_type=resource_type,
                    resource_id=str(row.id),
                )
                if record is None:
                    raise NotFoundError(msg="knowledge file not found")
                await adapter.project_delete(record=record, actor=actor)
            after_id = int(rows[-1].id)
            if len(rows) < _KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE:
                break

        if include_container:
            container = await cls._load_library_permission_record(knowledge_id)
            adapter = await get_f048_resource_adapter("knowledge_library")
            await adapter.project_delete(
                record=container,
                actor=actor,
            )

    async def list_metadata_fields(self, default_user, knowledge_id):
        return await self.metadata_service.list_metadata_fields(default_user, knowledge_id)

    @classmethod
    async def _get_writable_knowledge(cls, login_user: UserPayload, knowledge_id: int) -> Knowledge:
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise NotFoundError(msg="knowledge not found")
        await cls.permission_service.ensure_knowledge_write_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )
        return knowledge

    @classmethod
    async def _get_readable_knowledge(cls, login_user: UserPayload, knowledge_id: int) -> Knowledge:
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise NotFoundError(msg="knowledge not found")
        await cls.permission_service.ensure_knowledge_read_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )
        return knowledge

    @staticmethod
    def _deduplicate_tag_ids(tag_ids: list[int]) -> list[int]:
        return list(dict.fromkeys(tag_ids))

    @classmethod
    async def _validate_knowledge_tag_ids(cls, knowledge_id: int, tag_ids: list[int]) -> None:
        if not tag_ids:
            return

        tags = await TagDao.aget_tags_by_ids(tag_ids)
        if len(tags) != len(tag_ids):
            raise KnowledgeTagNotExistError()

        for tag in tags:
            if tag.business_type != TagBusinessTypeEnum.KNOWLEDGE or tag.business_id != str(knowledge_id):
                raise KnowledgeTagNotExistError()

    @classmethod
    def get_all_knowledge_by_time_range(
        cls, start_data: datetime, end_data: datetime, page: int = 1, page_size: int = 10
    ):
        """Get all the knowledge bases created in a certain timeframe"""

        return KnowledgeDao.get_knowledge_by_time_range(start_data, end_data, page, page_size)

    @classmethod
    def get_first_knowledge(cls) -> Knowledge | None:
        return KnowledgeDao.get_first_knowledge()

    @classmethod
    async def get_knowledge(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_type: KnowledgeTypeEnum,
        name: str = None,
        sort_by: str = "update_time",
        cursor: str | None = None,
        page_size: int = 10,
        action: str = "visible",
        preferred_ids: list[int] | None = None,
        has_abnormal: bool | None = None,
    ) -> PageInfiniteCursorData[KnowledgeRead]:
        """List knowledge libraries with cursor-based pagination (F027).

        Strategy — F048 visible-first:
          * Super admins and tenant admins skip the permission system entirely
            and scan the business DB directly; every returned row receives only
            the minimal ``visible`` marker, matching regular-user list rows.
            The premise is that these identities are effectively unrestricted,
            and enumerating "all libraries in a tenant" through OpenFGA is both
            wasteful and prone to trip the 5 000-object visible enumeration cap.
          * Regular users first ask OpenFGA for the small set of libraries
            they can see (``list_visible_objects``), then run the historical
            keyset scan under an ``id IN (:visible_ids)`` filter. ``visible``
            is the superset of every concrete action, so the pre-filter is
            sufficient for the ``visible`` admission check.
            Other requested actions still use the per-page BatchCheck.
          * ``sort_by`` ∈ {``update_time``, ``create_time``} → true keyset
            cursor with key ``[sort_value, id]``; ``sort_by="name"`` still
            uses a pseudo-cursor (offset internally, AD-15) with key
            ``[page_num]``. ``has_more`` is detected by fetching
            ``page_size + 1`` rows; the ``total`` field is no longer computed.
        """
        if knowledge_type == KnowledgeTypeEnum.PRIVATE:
            raise KnowledgeTypeNotSupportedError()
        total_start = perf_counter()

        # ---- 1. Decode cursor (branch on sort_by) ----
        if sort_by not in {"create_time", "update_time", "name"}:
            sort_by = "update_time"
        is_name_sort = sort_by == "name"
        context = f"knowledge|sort_by={sort_by}"
        try:
            decoded = decode_cursor(
                cursor,
                expected_key_len=1 if is_name_sort else 2,
                expected_context=context,
            )
        except CursorDecodeError as exc:
            # Surface to the API layer as a stable business error code (10991).
            raise KnowledgeInvalidCursorError(exception=exc)

        if is_name_sort:
            page_num = decoded[0] if decoded else 1
            keyset_cursor = None
        else:
            page_num = None
            keyset_cursor = decoded  # None for first page, else [sort_value, id]

        page_size = max(int(page_size or 1), 1)
        fetch_limit = page_size + 1

        # F064: QA libraries do not carry parse-status files. A "only abnormal"
        # filter on type=QA is defined as an empty page, not a file-table scan.
        if has_abnormal and knowledge_type is not KnowledgeTypeEnum.NORMAL:
            return PageInfiniteCursorData(
                data=[],
                page_size=page_size,
                has_more=False,
                next_cursor=None,
            )

        # ---- 2. Decide strategy: admin bypass vs visible-first ----
        actor = await resolve_permission_actor(login_user)
        is_admin = actor.super_admin or actor.current_tenant_id in actor.tenant_admin_tenant_ids
        if actor.data_scope != DATA_SCOPE_ALL:
            # F066: a narrowed token must not take the admin bypass — the
            # visible-first enumeration intersects with the holder-created set
            # and the per-page action checks stay on.
            is_admin = False

        visible_ids: list[int] | None
        fga_elapsed_ms = 0.0
        if is_admin:
            # Skip F048 enumeration only within the current tenant. The visible
            # tenant set may also contain Root for explicitly shared resources.
            visible_ids = None
        else:
            fga_started = perf_counter()
            try:
                visible = await (await get_f048_runtime()).list_visible_objects(
                    actor,
                    resource_type="knowledge_library",
                    max_results=_LIBRARY_VISIBLE_MAX_RESULTS,
                )
            except PermissionEnumerationIncompleteError:
                fga_elapsed_ms = (perf_counter() - fga_started) * 1000
                emit_metric(
                    "permission_visible_list",
                    tenant=actor.current_tenant_id,
                    resource_type="knowledge_library",
                    strategy="visible_ids_first_knowledge_list",
                    candidate_count=0,
                    visible_count=0,
                    scanned_count=0,
                    scan_amplification=0,
                    stream_completed=False,
                    capacity=_LIBRARY_VISIBLE_MAX_RESULTS,
                    db_elapsed_ms=0,
                    fga_elapsed_ms=fga_elapsed_ms,
                    total_elapsed_ms=(perf_counter() - total_start) * 1000,
                    alert="stream_incomplete",
                )
                raise
            fga_elapsed_ms = (perf_counter() - fga_started) * 1000
            try:
                visible_ids = [int(resource_id) for resource_id in visible.object_ids]
            except (TypeError, ValueError) as exc:
                raise PermissionEnumerationIncompleteError(
                    msg="Knowledge-library visible enumeration returned an invalid resource ID",
                    exception=exc,
                ) from exc

        # ---- 3. Bounded business scan (id_in for regular users, unfiltered for admins) ----
        action_map: dict[int, set[str]] = {}
        res: list[Knowledge] = []
        filter_start = perf_counter()
        # ``action`` values other than "visible" still require a per-page
        # BatchCheck: visible is the superset of concrete actions. Admin
        # bypass skips this because every action is granted.
        needs_action_check = (not is_admin) and action != "visible"

        empty_visible_set = visible_ids is not None and not visible_ids
        if empty_visible_set:
            # No visible resources → short-circuit to empty page without hitting
            # the DB. Keyset cursor is also meaningless in this branch.
            pass
        elif is_name_sort:
            page_start = (page_num - 1) * page_size
            target_authorized = page_start + fetch_limit
            candidate_page = 1
            authorized: list[Knowledge] = []
            while len(authorized) < target_authorized:
                with strict_tenant_filter() if is_admin else nullcontext():
                    batch = await KnowledgeDao.aget_all_knowledge(
                        name,
                        knowledge_type,
                        sort_by,
                        page=candidate_page,
                        limit=_KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE,
                        preferred_ids=preferred_ids,
                        id_in=visible_ids,
                        has_abnormal=has_abnormal,
                    )
                if not batch:
                    break
                if needs_action_check:
                    batch_action_map = await cls.permission_service.get_knowledge_action_map_async(
                        login_user,
                        [int(one.id) for one in batch],
                        [action],
                    )
                    authorized.extend(one for one in batch if action in batch_action_map.get(int(one.id), set()))
                else:
                    authorized.extend(batch)
                if len(batch) < _KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE:
                    break
                candidate_page += 1
            res = authorized[page_start : page_start + fetch_limit]
        else:
            candidate_cursor = list(keyset_cursor) if keyset_cursor else None
            while len(res) < fetch_limit:
                with strict_tenant_filter() if is_admin else nullcontext():
                    batch = await KnowledgeDao.aget_all_knowledge(
                        name,
                        knowledge_type,
                        sort_by,
                        limit=_KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE,
                        preferred_ids=preferred_ids,
                        cursor=candidate_cursor,
                        id_in=visible_ids,
                        has_abnormal=has_abnormal,
                    )
                if not batch:
                    break
                if needs_action_check:
                    batch_action_map = await cls.permission_service.get_knowledge_action_map_async(
                        login_user,
                        [int(one.id) for one in batch],
                        [action],
                    )
                    res.extend(one for one in batch if action in batch_action_map.get(int(one.id), set()))
                else:
                    res.extend(batch)
                if len(res) >= fetch_limit or len(batch) < _KNOWLEDGE_PERMISSION_SCAN_BATCH_SIZE:
                    break
                last_db = batch[-1]
                candidate_cursor = [
                    (last_db.create_time if sort_by == "create_time" else last_db.update_time),
                    last_db.id,
                ]
        db_elapsed_ms = (perf_counter() - filter_start) * 1000
        logger.debug(
            "[perf][knowledge.list.filter] user_id={} action={} type={} sort_by={} page_size={} rows={} took_ms={:.2f}",
            login_user.user_id,
            action,
            knowledge_type.value,
            sort_by,
            page_size,
            len(res),
            db_elapsed_ms,
        )

        # ---- 4. has_more probe + truncate ----
        has_more = len(res) > page_size
        if has_more:
            res = res[:page_size]

        # ---- 5. Build the minimal list action map ----
        # Every surviving row is already known to be visible: regular users
        # came from the complete visible-id enumeration, while administrators
        # use the reviewed tenant-scoped list bypass. Management actions are
        # loaded for one resource only when its row menu is opened. Keeping
        # that work out of the list avoids actions x rows target resolution and
        # OpenFGA BatchCheck amplification.
        action_map = {int(one.id): {"visible"} for one in res}

        # ---- 6. Enrich + build response ----
        enrich_start = perf_counter()
        result_data = await cls.aconvert_knowledge_read(
            login_user,
            res,
            action_map=action_map,
        )
        logger.debug(
            "[perf][knowledge.list.enrich] user_id={} action={} type={} rows={} took_ms={:.2f}",
            login_user.user_id,
            action,
            knowledge_type.value,
            len(result_data),
            (perf_counter() - enrich_start) * 1000,
        )

        # ---- 7. Compute next_cursor (None if has_more is False) ----
        next_cursor: str | None = None
        if has_more and result_data:
            last = result_data[-1]
            if is_name_sort:
                next_cursor = encode_cursor((page_num + 1,), context=context)
            elif sort_by == "create_time":
                next_cursor = encode_cursor((last.create_time, last.id), context=context)
            else:  # update_time
                next_cursor = encode_cursor((last.update_time, last.id), context=context)

        # ---- 8. Telemetry: visible-first amplification ----
        if not is_admin:
            visible_count = len(visible_ids) if visible_ids is not None else 0
            emit_metric(
                "permission_visible_list",
                tenant=actor.current_tenant_id,
                resource_type="knowledge_library",
                strategy="visible_ids_first_knowledge_list",
                candidate_count=visible_count,
                visible_count=visible_count,
                scanned_count=len(result_data),
                scan_amplification=(visible_count / max(len(result_data), 1)) if visible_count else 0,
                stream_completed=True,
                capacity=_LIBRARY_VISIBLE_MAX_RESULTS,
                db_elapsed_ms=db_elapsed_ms,
                fga_elapsed_ms=fga_elapsed_ms,
                total_elapsed_ms=(perf_counter() - total_start) * 1000,
                returned_count=len(result_data),
                alert=("capacity_80_percent" if visible_count >= _LIBRARY_VISIBLE_MAX_RESULTS * 0.8 else None),
            )

        logger.debug(
            "[perf][knowledge.list.total] user_id={} action={} type={} sort_by={} page_size={} rows={} "
            "has_more={} took_ms={:.2f} strategy={}",
            login_user.user_id,
            action,
            knowledge_type.value,
            sort_by,
            page_size,
            len(result_data),
            has_more,
            (perf_counter() - total_start) * 1000,
            "admin_bypass" if is_admin else "visible_ids_first",
        )
        return PageInfiniteCursorData(
            data=result_data,
            page_size=page_size,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    @classmethod
    async def aconvert_knowledge_read(
        cls,
        login_user: UserPayload,
        knowledge_list: list[Knowledge],
        action_map: dict[int, set[str]] | None = None,
    ) -> list[KnowledgeRead]:
        """异步组装列表项；避免在 async 路由里调用 sync access_check（_run_async_safe 易死锁/10s 超时）。"""
        if not knowledge_list:
            return []
        db_user_ids = {one.user_id for one in knowledge_list}
        db_user_info = UserDao.get_user_by_ids(list(db_user_ids))
        db_user_dict = {one.user_id: one.user_name for one in db_user_info}
        if action_map is None:
            action_map = await cls.permission_service.get_knowledge_action_map_async(
                login_user,
                [int(one.id) for one in knowledge_list],
                _KNOWLEDGE_LIST_ACTIONS,
            )
        document_ids = [int(one.id) for one in knowledge_list if one.type == KnowledgeTypeEnum.NORMAL.value]
        abnormal_ids = await KnowledgeFileDao.async_exists_abnormal_files_batch(document_ids)

        def _row(one: Knowledge) -> KnowledgeRead:
            actions = sorted(action_map.get(int(one.id), set()))
            copiable = "edit" in actions
            return KnowledgeRead(
                **one.model_dump(),
                user_name=db_user_dict.get(one.user_id, str(one.user_id)),
                copiable=copiable,
                actions=actions,
                has_abnormal_files=int(one.id) in abnormal_ids,
            )

        return [_row(one) for one in knowledge_list]

    @classmethod
    def convert_knowledge_read(cls, login_user: UserPayload, knowledge_list: list[Knowledge]) -> list[KnowledgeRead]:
        action_map = cls.permission_service.get_knowledge_action_map_sync(
            login_user,
            [int(one.id) for one in knowledge_list],
            _KNOWLEDGE_LIST_ACTIONS,
        )
        db_user_ids = {one.user_id for one in knowledge_list}
        db_user_info = UserDao.get_user_by_ids(list(db_user_ids))
        db_user_dict = {one.user_id: one.user_name for one in db_user_info}
        res = []

        for one in knowledge_list:
            actions = sorted(action_map.get(int(one.id), set()))
            res.append(
                KnowledgeRead(
                    **one.model_dump(),
                    user_name=db_user_dict.get(one.user_id, str(one.user_id)),
                    copiable="edit" in actions,
                    actions=actions,
                )
            )
        return res

    @classmethod
    def get_knowledge_info(
        cls, request: Request, login_user: UserPayload, knowledge_id: list[int]
    ) -> list[KnowledgeRead]:
        del request
        db_knowledge = KnowledgeDao.get_list_by_ids(knowledge_id)
        action_map = cls.permission_service.get_knowledge_action_map_sync(
            login_user,
            [int(one.id) for one in db_knowledge],
            ["visible"],
        )
        filter_knowledge = [one for one in db_knowledge if "visible" in action_map.get(int(one.id), set())]
        if not filter_knowledge:
            return []

        return cls.convert_knowledge_read(login_user, filter_knowledge)

    @classmethod
    def create_knowledge(cls, request: Request, login_user: UserPayload, knowledge: KnowledgeCreate) -> Knowledge:
        from bisheng.llm.domain.share_fallback import get_model_by_id_with_share_fallback

        knowledge_type = (
            knowledge.type if isinstance(knowledge.type, KnowledgeTypeEnum) else KnowledgeTypeEnum(knowledge.type)
        )
        if knowledge_type == KnowledgeTypeEnum.PRIVATE:
            raise KnowledgeTypeNotSupportedError()
        repeat_knowledge = KnowledgeDao.get_knowledge_by_name(
            knowledge.name,
            login_user.user_id,
            knowledge_type,
        )
        if repeat_knowledge:
            raise KnowledgeExistError.http_exception()

        db_knowledge = Knowledge.model_validate(knowledge)

        # CorrectionembeddingModels
        if not db_knowledge.model:
            raise KnowledgeNoEmbeddingError.http_exception()
        try:
            embedding_model_id = int(str(db_knowledge.model).strip())
        except (TypeError, ValueError):
            raise KnowledgeNoEmbeddingError.http_exception()
        # System-default embedding may live on Root and be shared down via
        # tenant_system_model_config — read with the share fallback so child
        # tenants don't trip the tenant filter on Root-owned rows.
        embed_info = get_model_by_id_with_share_fallback(embedding_model_id)
        if not embed_info:
            raise KnowledgeNoEmbeddingError.http_exception()
        if embed_info.model_type != LLMModelType.EMBEDDING.value:
            raise KnowledgeNoEmbeddingError.http_exception()

        return cls.create_knowledge_base(request, login_user, db_knowledge)

    @classmethod
    async def acreate_knowledge(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge: KnowledgeCreate,
        *,
        web_creation_context=None,
    ) -> Knowledge:
        from bisheng.llm.domain.share_fallback import aget_model_by_id_with_share_fallback

        knowledge_type = (
            knowledge.type if isinstance(knowledge.type, KnowledgeTypeEnum) else KnowledgeTypeEnum(knowledge.type)
        )
        if knowledge_type == KnowledgeTypeEnum.PRIVATE:
            raise KnowledgeTypeNotSupportedError()
        repeat_knowledge = await KnowledgeDao.aget_knowledge_by_name(
            knowledge.name,
            login_user.user_id,
            knowledge_type,
        )
        if repeat_knowledge:
            raise KnowledgeExistError.http_exception()

        db_knowledge = Knowledge.model_validate(knowledge)
        if not db_knowledge.model:
            raise KnowledgeNoEmbeddingError.http_exception()
        try:
            embedding_model_id = int(str(db_knowledge.model).strip())
        except (TypeError, ValueError):
            raise KnowledgeNoEmbeddingError.http_exception()
        embed_info = await aget_model_by_id_with_share_fallback(embedding_model_id)
        if not embed_info:
            raise KnowledgeNoEmbeddingError.http_exception()
        if embed_info.model_type != LLMModelType.EMBEDDING.value:
            raise KnowledgeNoEmbeddingError.http_exception()

        if web_creation_context is not None:
            from bisheng.knowledge.domain.services.knowledge_creation_policy import KnowledgeCreationPolicy

            login_user = await KnowledgeCreationPolicy.revalidate(web_creation_context)
        return await cls.acreate_knowledge_base(request, login_user, db_knowledge)

    @classmethod
    def create_knowledge_base(
        cls, request, login_user: UserPayload, db_knowledge: Knowledge, skip_hook: bool = False
    ) -> Knowledge:
        # generate index_name and collection_name
        db_knowledge.index_name = generate_knowledge_index_name()
        db_knowledge.collection_name = db_knowledge.index_name

        db_knowledge.user_id = login_user.user_id
        db_knowledge.tenant_id = get_current_tenant_id()

        def project_created(actual):
            if not skip_hook:
                run_async_safe(cls._project_library_created(login_user, actual), timeout=60)

        # Project the flushed business row before its normal commit.
        with get_sync_db_session() as session:
            KnowledgeModelReferenceApplication.create(
                session, db_knowledge, login_user=login_user, project_created=project_created
            )
            session.commit()
            notify_reference_sync_sync(get_current_tenant_id(), "knowledge", str(db_knowledge.id))

        # qa knowledge builds its index lazily on first Q&A add (different schema)
        cls._init_knowledge_indices_sync(login_user.user_id, db_knowledge)

        # Handling the next steps in creating a Knowledge Base
        if not skip_hook:
            cls.create_knowledge_hook(request, login_user, db_knowledge)
        return db_knowledge

    @classmethod
    def _init_knowledge_indices_sync(cls, invoke_user_id: int, db_knowledge: Knowledge, raise_on_error=False) -> None:
        """Create the Milvus collection + ES index for a (non-QA) knowledge resource.

        Shared by knowledge creation and by clear (only_clear), where the prior
        ``delete_knowledge_file_in_vector`` drops both stores — recreating empty
        indices keeps the resource queryable (returns empty results instead of an
        ``index_not_found`` 500).

        QA knowledge bases use a **different metadata schema** and build their
        index lazily on first Q&A add (via ``QA_save_knowledge``), so they are
        explicitly skipped here — never recreate a QA index with the document
        ``KNOWLEDGE_RAG_METADATA_SCHEMA``.
        """
        if db_knowledge.type == KnowledgeTypeEnum.QA.value:
            return
        try:
            vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
                invoke_user_id, knowledge=db_knowledge, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
            )
            cls.ensure_milvus_schema_ready(
                invoke_user_id=invoke_user_id,
                knowledge=db_knowledge,
                vector_client=vector_client,
            )
            es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(
                knowledge=db_knowledge, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
            )
            es_client._store._create_index_if_not_exists()
        except Exception:
            logger.exception("init knowledge index error knowledge_id={}", db_knowledge.id)
            if raise_on_error:
                raise

    @classmethod
    async def acreate_knowledge_base(
        cls, request, login_user: UserPayload, db_knowledge: Knowledge, skip_hook: bool = False
    ) -> Knowledge:
        db_knowledge.index_name = generate_knowledge_index_name()
        db_knowledge.collection_name = db_knowledge.index_name
        db_knowledge.user_id = login_user.user_id
        db_knowledge.tenant_id = get_current_tenant_id()

        async def project_created(actual):
            if not skip_hook:
                await cls._project_library_created(login_user, actual)

        async with get_async_db_session() as session:
            await KnowledgeModelReferenceApplication.acreate(
                session, db_knowledge, login_user=login_user, project_created=project_created
            )
            await session.commit()
            await notify_reference_sync(get_current_tenant_id(), "knowledge", str(db_knowledge.id))

        if db_knowledge.type != KnowledgeTypeEnum.QA.value:
            try:
                vector_client = await KnowledgeRag.init_knowledge_milvus_vectorstore(
                    login_user.user_id,
                    knowledge=db_knowledge,
                    metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA,
                )
                await run_in_threadpool(
                    cls.ensure_milvus_schema_ready,
                    login_user.user_id,
                    db_knowledge,
                    vector_client,
                )
                es_client = await KnowledgeRag.init_knowledge_es_vectorstore(
                    knowledge=db_knowledge,
                    metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA,
                )
                await run_in_threadpool(es_client._store._create_index_if_not_exists)
            except Exception:
                logger.exception("create knowledge index name error")

        if not skip_hook:
            await run_in_threadpool(
                cls.audit_telemetry_service.audit_create_knowledge,
                login_user,
                request,
                db_knowledge,
            )
            await run_in_threadpool(
                cls.audit_telemetry_service.telemetry_new_knowledge,
                login_user,
                db_knowledge,
            )
        return db_knowledge

    @classmethod
    def create_knowledge_hook(cls, request: Request, login_user: UserPayload, knowledge: Knowledge):
        # The permission mirror is no longer built here: it now runs right after
        # the insert, so a failure can still take the row back out. What is left
        # is the reporting, which must not decide whether the resource exists.
        cls.audit_telemetry_service.audit_create_knowledge(login_user, request, knowledge)
        cls.audit_telemetry_service.telemetry_new_knowledge(login_user, knowledge)

        return True

    @classmethod
    def update_knowledge(cls, request: Request, login_user: UserPayload, knowledge: KnowledgeUpdate) -> KnowledgeRead:
        db_knowledge = KnowledgeDao.query_by_id(knowledge.knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()

        try:
            cls.permission_service.ensure_knowledge_write_sync(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=db_knowledge.id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        if knowledge.name and knowledge.name != db_knowledge.name:
            repeat_knowledge = KnowledgeDao.get_knowledge_by_name(
                knowledge.name,
                db_knowledge.user_id,
                db_knowledge.type,
            )
            if repeat_knowledge and repeat_knowledge.id != db_knowledge.id:
                raise KnowledgeExistError.http_exception()
            db_knowledge.name = knowledge.name
        db_knowledge.description = knowledge.description
        db_knowledge = KnowledgeDao.update_one(db_knowledge)
        user = UserDao.get_user(db_knowledge.user_id)
        res = KnowledgeRead(
            **db_knowledge.model_dump(),
            user_name=user.user_name if user else db_knowledge.user_id,
        )
        return res

    @classmethod
    def delete_knowledge(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        only_clear: bool = False,
    ):
        with get_sync_db_session() as session:
            prepared = KnowledgeModelReferenceApplication.prepare_removal(
                session, knowledge_id, login_user=login_user, only_clear=only_clear
            )
            knowledge = prepared.row
            # Preserve the existing projection -> external cleanup -> SQL
            # finalize order. Files, QA pairs and Knowledge share this transaction.
            run_async_safe(
                cls._project_library_deletion(login_user, knowledge_id=knowledge_id, include_container=not only_clear),
                timeout=300,
            )
            cls.delete_knowledge_file_in_vector(knowledge)
            cls.delete_knowledge_file_in_minio(knowledge_id)
            KnowledgeModelReferenceApplication.apply_removal(session, prepared)
            session.commit()
            notify_reference_sync_sync(get_current_tenant_id(), "knowledge", str(knowledge_id))

        # Clear dropped the Milvus collection + ES index above; recreate empty
        # indices so the cleared (still-existing) resource stays queryable instead
        # of returning index_not_found. QA is skipped (lazy, different schema).
        if only_clear:
            cls._init_knowledge_indices_sync(login_user.user_id, knowledge)

        cls.audit_telemetry_service.telemetry_delete_knowledge(login_user)

        if not only_clear:
            cls.delete_knowledge_hook(request, login_user, knowledge)
        return True

    @classmethod
    def update_knowledge_model(
        cls,
        *,
        login_user,
        knowledge_id,
        model_id,
        name=None,
        description=None,
        confirmation=None,
        processing_commands=None,
    ):
        """Legacy metadata/QA semantics; SPACE model changes use real PROC."""
        with get_sync_db_session() as session:
            candidate = KnowledgeModelReferenceApplication.repository.get(session, knowledge_id)
            advanced = (
                candidate is not None
                and candidate.type == KnowledgeTypeEnum.SPACE.value
                and str(candidate.model) != str(model_id)
            )
        if advanced:
            if confirmation is None or processing_commands is None:
                raise KnowledgeOperationConfirmationRequiredError()
            return run_async_safe(
                processing_commands.alegacy_model_confirm(
                    knowledge_id, confirmation, identity=login_user, name=name, description=description
                ),
                timeout=60,
            )
        command = None
        repository = KnowledgeModelReferenceApplication.repository
        with get_sync_db_session() as session:
            candidate = repository.get(session, knowledge_id)
            if candidate is None:
                raise KnowledgeNotExistError()
            selected = canonical_target_id(model_id)
            current = KnowledgeModelReferenceApplication.current_model_id(candidate)
            if current == selected:
                old = KnowledgeModelReferenceApplication._facts(candidate)
                row = repository.get(session, knowledge_id, for_update=True)
                if row is None or KnowledgeModelReferenceApplication._facts(row) != old:
                    raise KnowledgeOperationPlanConflictError(reason="knowledge_model_configuration_changed")
                KnowledgeModelReferenceApplication._user(login_user)
                run_async_safe(KnowledgeModelReferenceApplication._authorize(login_user, row))
                if name is not None:
                    row.name = name
                row.description = description
                repository.save(session, row)
            else:
                prepared = KnowledgeModelReferenceApplication.prepare_model_change(
                    session, knowledge_id, selected, login_user=login_user
                )
                row = prepared.row
                if name is not None:
                    row.name = name
                row.description = description
                KnowledgeModelReferenceApplication.apply_model_change(session, prepared)
                if prepared.changed:
                    command = KnowledgeModelRebuildCommand(
                        row.id,
                        row.type,
                        prepared.operation_id,
                        row.model_config_revision,
                        row.index_generation,
                        row.tenant_id,
                        login_user.user_id,
                    )
            session.commit()
            notify_reference_sync_sync(get_current_tenant_id(), "knowledge", str(knowledge_id))
        if command is not None:
            # A queue failure cannot roll back already committed business
            # configuration. Operators retry this same operation/revision.
            cls._dispatch_model_rebuild(command)
        return row

    @staticmethod
    def _dispatch_model_rebuild(command: KnowledgeModelRebuildCommand):
        if command.type == KnowledgeTypeEnum.QA.value:
            from bisheng.worker.knowledge.qa import rebuild_qa_knowledge_celery as task
        else:
            from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_celery as task
        task.apply_async(
            args=(command.knowledge_id, None, command.actor_user_id),
            kwargs={
                "operation_id": command.operation_id,
                "expected_model_config_revision": command.expected_model_config_revision,
                "expected_index_generation": command.expected_index_generation,
            },
            headers={"tenant_id": command.tenant_id},
        )

    @classmethod
    def delete_knowledge_file_in_vector(cls, knowledge: Knowledge, del_es: bool = True):
        vector_client = KnowledgeRag.init_knowledge_milvus_cleanup_sync(knowledge)
        if isinstance(vector_client.col, Collection):
            logger.info(f"delete_vector col={knowledge.collection_name} knowledge_id={knowledge.id}")
            if knowledge.collection_name.startswith("col"):
                # Singularcollection, simply delete it
                vector_client.col.drop()
            else:
                raise ValueError("knowledge.collection_name must start with 'col' not support partition mode")
        if del_es:
            index_name = knowledge.index_name or knowledge.collection_name  # Compatible with older versions
            es_client = KnowledgeRag.init_knowledge_es_cleanup_sync(knowledge)
            res = es_client.client.indices.delete(index=index_name, ignore=[400, 404])
            logger.info(f"act=delete_es index={index_name} res={res}")

    @classmethod
    def delete_knowledge_hook(cls, request: Request, login_user: UserPayload, knowledge: Knowledge):
        logger.info(f"delete_knowledge_hook id={knowledge.id}, user: {login_user.user_id}")

        cls.audit_telemetry_service.audit_delete_knowledge(login_user, request, knowledge)

    @classmethod
    def delete_knowledge_file_in_minio(cls, knowledge_id: int):
        # <g id="Bold">Qn,</g>1000records to deleteminioDoc.
        count = KnowledgeFileDao.count_file_by_knowledge_id(knowledge_id)
        if count == 0:
            return
        page_size = 1000
        page_num = math.ceil(count / page_size)

        minio_client = get_minio_storage_sync()

        for i in range(page_num):
            file_list = KnowledgeFileDao.get_file_simple_by_knowledge_id(knowledge_id, i + 1, page_size)
            for file in file_list:
                minio_client.remove_object_sync(object_name=str(file[0]))
                for object_name in file[1:]:
                    if not object_name:
                        continue
                    minio_client.remove_object_sync(object_name=object_name)

    @classmethod
    def get_upload_file_original_name(cls, file_name: str) -> str:
        """
        SetujuuuidFile name, get the original name of the uploaded file
        """
        if not file_name:
            raise ServerError.http_exception("file_name is empty")
        # FROMredisGet within
        uuid_file_name = file_name.split(".")[0]
        original_file_name = get_redis_client_sync().get(f"file_name:{uuid_file_name}") or file_name
        return original_file_name

    @classmethod
    async def save_upload_file_original_name(cls, original_file_name: str) -> str:
        """
        Save the original name of the uploaded file toredisGenerate oneuuidFile name
        """
        if not original_file_name:
            raise ServerError.http_exception("original_file_name is empty")
        file_ext = original_file_name.split(".")[-1]
        # Generate a uniqueuuidas akey
        uuid_file_name = generate_uuid()
        redis_client = await get_redis_client()
        await redis_client.aset(f"file_name:{uuid_file_name}", original_file_name, expiration=86400)
        return f"{uuid_file_name}.{file_ext}"

    @classmethod
    async def get_preview_file_chunk(
        cls, request: Request, login_user: UserPayload, req_data: KnowledgeFileProcess
    ) -> (str, str, list[FileChunk], Any):
        """
        0Parse Mode: uns or local
        1: Converted file path
        2: After dicingchunkVertical
        3: ocrIdentifiedbbox
        """
        knowledge = await KnowledgeDao.aquery_by_id(req_data.knowledge_id)
        await cls.permission_service.ensure_knowledge_write_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )

        from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

        # Public preview entry: the client-supplied path must resolve through a
        # server-issued upload reference or an authorized existing file.
        if len(req_data.file_list) != 1:
            raise NotFoundError.http_exception()
        source = await PreviewSourceService.resolve(
            item=req_data.file_list[0], login_user=login_user, knowledge_id=req_data.knowledge_id
        )
        return await cls.parse_staged_file(login_user, req_data, source=source)

    @classmethod
    async def parse_staged_file(
        cls, login_user, req_data: KnowledgeFileProcess, *, cache_key: str | None = None, source=None
    ):
        """Parse only after the calling entry has verified its own business target.

        ``source`` is the PreviewSource resolved by the public preview entry; staged
        SPACE uploads pass none because their receipt already owns the server path.
        """
        legacy_cache = cache_key is None
        file_path = source.cache_path if source is not None else req_data.file_list[0].file_path
        excel_rule = req_data.file_list[0].excel_rule
        file_rule = FileProcessBase(
            knowledge_id=req_data.knowledge_id,
            split_mode=req_data.split_mode,
            separator=req_data.separator,
            separator_rule=req_data.separator_rule,
            chunk_size=req_data.chunk_size,
            chunk_overlap=req_data.chunk_overlap,
            hierarchy_level=req_data.hierarchy_level,
            append_title=req_data.append_title,
            max_chunk_size=req_data.max_chunk_size,
            force_ocr=req_data.force_ocr,
            enable_formula=req_data.enable_formula,
            filter_page_header_footer=req_data.filter_page_header_footer,
            retain_images=req_data.retain_images,
            excel_rule=excel_rule,
        )
        cache_key = cache_key or cls.preview_cache_key_for_split_rule(req_data.knowledge_id, file_path, file_rule)
        legacy_cache_key = cls.legacy_preview_cache_key(req_data.knowledge_id, file_path)

        redis_client = await get_redis_client()

        # Attempt to fetch from cache
        if req_data.cache and legacy_cache:
            used_cache_key = cache_key
            cache_value = await cls.async_get_preview_cache(cache_key)
            if not cache_value and legacy_cache_key != cache_key:
                cache_value = await cls.async_get_preview_cache(legacy_cache_key)
                if cache_value:
                    used_cache_key = legacy_cache_key
            if cache_value:
                parse_type = await redis_client.aget(f"{used_cache_key}_parse_type")
                file_share_url = await redis_client.aget(f"{used_cache_key}_file_path")
                partitions = await redis_client.aget(f"{used_cache_key}_partitions")
                res = []

                # Sort by segment order
                cache_value = dict(sorted(cache_value.items(), key=lambda x: int(x[0])))

                for key, val in cache_value.items():
                    res.append(FileChunk(text=val["text"], metadata=val["metadata"]))
                return parse_type, file_share_url, res, partitions

        if source is not None:
            from bisheng.core.cache.utils import save_download_file

            def download_source():
                minio = get_minio_storage_sync()
                response = minio.download_object_sync(source.bucket, source.object_name)
                try:
                    return save_download_file(response, "bisheng", os.path.basename(source.object_name))
                finally:
                    response.close()
                    response.release_conn()

            filepath = await run_in_threadpool(download_source)
            file_name = source.file_name
        else:
            filepath, file_name = await async_file_download(file_path)
            file_name = cls.get_upload_file_original_name(file_name)
        file_ext = file_name.split(".")[-1].lower()

        # Split text using PreviewFilePipeline
        from bisheng.knowledge.rag.preview_file_pipeline import PreviewFilePipeline

        pipeline = PreviewFilePipeline(
            invoke_user_id=login_user.user_id,
            local_file_path=filepath,
            knowledge_id=req_data.knowledge_id,
            file_name=file_name,
            file_rule=file_rule,
        )
        result = await pipeline.arun()
        if not result.documents:
            raise ValueError("File resolution is empty")

        parse_type = type(pipeline.loader).__name__ if pipeline.loader else "local"
        partitions = {}
        if hasattr(pipeline.loader, "bbox_list") and pipeline.loader.bbox_list:
            for text_bbox in pipeline.loader.bbox_list:
                bbox_key = "-".join([str(int(one)) for one in text_bbox.bbox])
                partitions[f"{text_bbox.page}-{bbox_key}"] = text_bbox.model_dump()

        texts = [doc.page_content for doc in result.documents]
        metadatas = [doc.metadata for doc in result.documents]

        if len(texts) == 0:
            raise ValueError("File resolution is empty")
        res = []
        cache_map = {}
        for index, val in enumerate(texts):
            metadata_dict = metadatas[index] if isinstance(metadatas[index], dict) else metadatas[index].model_dump()
            cache_map[index] = {"text": val, "metadata": metadata_dict}
            res.append(FileChunk(text=val, metadata=metadata_dict))

        # Default is the address of the source file
        minio_client = await get_minio_storage()

        from bisheng.knowledge.domain.upload_file_size import MEDIA_FILE_EXTENSIONS

        file_share_url = minio_client.clear_minio_share_host(source.share_url if source is not None else file_path)
        preview_exts = {
            "doc",
            "docx",
            "wps",
            "xls",
            "xlsx",
            "et",
            "ppt",
            "pptx",
            "dps",
            "ofd",
        } | MEDIA_FILE_EXTENSIONS
        if file_ext.lower() in preview_exts:
            new_file_name = KnowledgeUtils.get_tmp_preview_file_object_name(filepath)
            if await minio_client.object_exists(minio_client.tmp_bucket, new_file_name):
                file_share_url = await minio_client.get_share_link(new_file_name, minio_client.tmp_bucket)

        # Deposit Cache
        await cls.async_save_preview_cache(cache_key, mapping=cache_map)
        if legacy_cache:
            await cls.async_bind_preview_cache_key(req_data.knowledge_id, file_path, cache_key)
        await redis_client.aset(f"{cache_key}_parse_type", parse_type)
        await redis_client.aset(f"{cache_key}_file_path", file_share_url)
        await redis_client.aset(f"{cache_key}_partitions", partitions)
        return parse_type, file_share_url, res, partitions

    @classmethod
    async def update_preview_file_chunk(
        cls, request: Request, login_user: UserPayload, req_data: UpdatePreviewFileChunk
    ):
        knowledge = await KnowledgeDao.aquery_by_id(req_data.knowledge_id)
        await cls.permission_service.ensure_knowledge_write_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )

        await cls._authorize_preview_cache_identity(login_user, req_data.knowledge_id, req_data.file_path)
        cache_key = await cls.async_resolve_preview_cache_key(req_data.knowledge_id, req_data.file_path)
        chunk_info = await cls.async_get_preview_cache(cache_key, req_data.chunk_index)
        if not chunk_info:
            raise NotFoundError.http_exception()
        chunk_info["text"] = req_data.text
        chunk_info["metadata"]["bbox"] = req_data.bbox
        await cls.async_save_preview_cache(cache_key, chunk_index=req_data.chunk_index, value=chunk_info)

    @classmethod
    async def _authorize_preview_cache_identity(cls, login_user, knowledge_id: int, file_path: str):
        if not file_path.startswith("knowledge-preview-file:"):
            return
        from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

        parts = file_path.split(":")
        if len(parts) != 3 or not parts[1].isdigit() or parts[2] not in {"original", "converted"}:
            raise NotFoundError.http_exception()
        item = KnowledgeFileOne(file_path=file_path, preview_file_id=int(parts[1]), preview_source=parts[2])
        await PreviewSourceService.resolve(item=item, login_user=login_user, knowledge_id=knowledge_id)

    @classmethod
    async def delete_preview_file_chunk(
        cls, request: Request, login_user: UserPayload, req_data: UpdatePreviewFileChunk
    ):
        knowledge = await KnowledgeDao.aquery_by_id(req_data.knowledge_id)
        await cls.permission_service.ensure_knowledge_write_async(
            login_user=login_user, owner_user_id=knowledge.user_id, knowledge_id=knowledge.id
        )
        await cls._authorize_preview_cache_identity(login_user, req_data.knowledge_id, req_data.file_path)
        cache_key = await cls.async_resolve_preview_cache_key(req_data.knowledge_id, req_data.file_path)
        await run_in_threadpool(cls.delete_preview_cache, cache_key, chunk_index=req_data.chunk_index)

    @classmethod
    def save_knowledge_file(
        cls,
        login_user: UserPayload,
        req_data: KnowledgeFileProcess,
        *,
        upload_limit_bytes: int | None = None,
    ):
        """Process uploaded files, Uploaded to only minio and mysql.

        ``upload_limit_bytes`` is the per-user knowledge-space cap in bytes
        (``None`` = no cap). Resolve it in the async route layer via
        ``QuotaService.get_knowledge_space_upload_limit_bytes`` and pass it
        in — avoids spinning up a private event loop in the sync threadpool
        worker, which would clash with the SQLAlchemy AsyncEngine bound to
        the FastAPI main loop.
        """
        knowledge = KnowledgeDao.query_by_id(req_data.knowledge_id)
        if not knowledge:
            raise NotFoundError.http_exception()
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=None, identity=login_user)
            return run_async_safe(owner.astage(req_data), timeout=3600)
        try:
            cls.permission_service.ensure_knowledge_write_sync(
                login_user=login_user,
                owner_user_id=knowledge.user_id,
                knowledge_id=knowledge.id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()
        cls.ensure_knowledge_upload_tenant_consistency(login_user, knowledge)
        failed_files = []
        # Process each file
        process_files = []
        created_file_ids = []
        preview_cache_keys = []
        split_rule_dict = req_data.model_dump(include=set(list(FileProcessBase.model_fields.keys())))
        limit_bytes = upload_limit_bytes
        current_total_file_size = int(KnowledgeFileDao.get_user_upload_total_file_size(login_user.user_id))
        try:
            for one in req_data.file_list:
                # Upload source files, create data records
                db_file = cls.process_one_file(
                    login_user, knowledge, one, split_rule_dict, processing_rule_request=req_data
                )
                # Duplicate file data using asynchronous tasks to execute
                if db_file.status != KnowledgeFileStatus.FAILED.value:
                    if getattr(db_file, "id", None):
                        created_file_ids.append(db_file.id)
                    current_total_file_size += int(db_file.file_size or 0)
                    if limit_bytes is not None and current_total_file_size > limit_bytes:
                        raise SpaceFileSizeLimitError()
                    # Get a preview cache of this filekey
                    cache_key = cls.preview_cache_key_for_split_rule(
                        req_data.knowledge_id,
                        one.file_path,
                        json.loads(db_file.split_rule),
                    )
                    preview_cache_keys.append(cache_key)
                    process_files.append(db_file)
                else:
                    failed_file_info = db_file.model_dump()
                    failed_file_info["file_path"] = one.file_path
                    failed_files.append(failed_file_info)
        except Exception:
            if created_file_ids:
                try:
                    run_async_safe(
                        cls._project_file_ids_deletion(
                            login_user,
                            created_file_ids,
                        ),
                        timeout=300,
                    )
                    KnowledgeFileDao.delete_batch(created_file_ids)
                except Exception as cleanup_exc:
                    logger.warning(f"Failed to cleanup files after upload quota error: {cleanup_exc}")
            raise
        return knowledge, failed_files, process_files, preview_cache_keys

    @classmethod
    async def _resolve_trusted_uploads(cls, login_user: UserPayload, req_data: KnowledgeFileProcess) -> list:
        """Resolve every item to a server-issued upload before any file is read."""
        from bisheng.knowledge.domain.services.preview_source_service import PreviewSourceService

        sources = []
        for item in req_data.file_list:
            # Processing accepts uploads only, not references to existing files.
            if not item.preview_upload_ref or item.preview_file_id:
                raise NotFoundError.http_exception()
            sources.append(
                await PreviewSourceService.resolve(item=item, login_user=login_user, knowledge_id=req_data.knowledge_id)
            )
        return sources

    @classmethod
    async def asave_knowledge_file(
        cls,
        login_user: UserPayload,
        req_data: KnowledgeFileProcess,
        *,
        upload_limit_bytes: int | None = None,
        trusted_uploads_only: bool = False,
    ):
        """Async upload path for request-driven file ingestion."""
        knowledge = await KnowledgeDao.aquery_by_id(req_data.knowledge_id)
        if not knowledge:
            raise NotFoundError.http_exception()
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            sources = await cls._resolve_trusted_uploads(login_user, req_data) if trusted_uploads_only else None
            owner = LegacyFilesApplication(request=None, identity=login_user)
            return await owner.astage(req_data, trusted_sources=sources)
        try:
            await cls.permission_service.ensure_knowledge_write_async(
                login_user=login_user,
                owner_user_id=knowledge.user_id,
                knowledge_id=knowledge.id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()
        cls.ensure_knowledge_upload_tenant_consistency(login_user, knowledge)

        sources = await cls._resolve_trusted_uploads(login_user, req_data) if trusted_uploads_only else None

        failed_files = []
        process_files = []
        created_file_ids = []
        preview_cache_keys = []
        split_rule_dict = req_data.model_dump(include=set(list(FileProcessBase.model_fields.keys())))
        limit_bytes = upload_limit_bytes
        current_total_file_size = int(await KnowledgeFileDao.aget_user_upload_total_file_size(login_user.user_id))
        try:
            for index, one in enumerate(req_data.file_list):
                db_file = await run_in_threadpool(
                    cls.process_one_file,
                    login_user,
                    knowledge,
                    one,
                    split_rule_dict,
                    processing_rule_request=req_data,
                    **({"trusted_source": sources[index]} if sources is not None else {}),
                )
                if db_file.status != KnowledgeFileStatus.FAILED.value:
                    if getattr(db_file, "id", None):
                        created_file_ids.append(db_file.id)
                    current_total_file_size += int(db_file.file_size or 0)
                    if limit_bytes is not None and current_total_file_size > limit_bytes:
                        raise SpaceFileSizeLimitError()
                    cache_key = cls.preview_cache_key_for_split_rule(
                        req_data.knowledge_id,
                        one.file_path,
                        json.loads(db_file.split_rule),
                    )
                    preview_cache_keys.append(cache_key)
                    process_files.append(db_file)
                else:
                    failed_file_info = db_file.model_dump()
                    failed_file_info["file_path"] = one.file_path
                    failed_files.append(failed_file_info)
        except Exception:
            if created_file_ids:
                try:
                    await cls._project_file_ids_deletion(
                        login_user,
                        created_file_ids,
                    )
                    await KnowledgeFileDao.adelete_batch(created_file_ids)
                except Exception as cleanup_exc:
                    logger.warning(f"Failed to cleanup files after upload quota error: {cleanup_exc}")
            raise
        return knowledge, failed_files, process_files, preview_cache_keys

    @classmethod
    async def aingest_text_chunks(
        cls,
        login_user: UserPayload,
        knowledge: Knowledge,
        db_file: KnowledgeFile,
        documents: list,
    ) -> dict:
        """Write caller-provided text chunks for a new file record (open API chunks_string).

        On failure the file record is removed with its vectors, objects and
        permission tuples, and a business error is raised: the caller must not see
        a success response or keep a half-written file.
        """
        try:
            return await run_in_threadpool(text_knowledge, knowledge, db_file, documents)
        except Exception as exc:
            logger.exception(f"text_chunks_ingest_failed knowledge_id={knowledge.id} file_id={db_file.id}")
            await cls._adiscard_unfinished_file(login_user, knowledge, db_file)
            if isinstance(exc, BaseErrorCode):
                raise
            raise KnowledgeFileFailedError(exception=exc) from exc

    @classmethod
    async def _adiscard_unfinished_file(cls, login_user: UserPayload, knowledge: Knowledge, db_file: KnowledgeFile):
        """Remove a file whose synchronous ingestion failed. Each step is best effort."""
        file_id = int(db_file.id)
        try:
            # A partial write can leave chunks in one store (e.g. Milvus succeeded, ES failed).
            await run_in_threadpool(delete_vector_files, [file_id], knowledge)
        except Exception:
            logger.opt(exception=True).warning(f"discard_unfinished_file vectors file_id={file_id}")
        try:
            await run_in_threadpool(delete_minio_files, db_file)
        except Exception:
            logger.opt(exception=True).warning(f"discard_unfinished_file minio file_id={file_id}")
        try:
            # Needs the DB row, so it runs before the row is deleted.
            await cls._project_file_ids_deletion(login_user, [file_id])
        except Exception:
            logger.opt(exception=True).warning(f"discard_unfinished_file permission file_id={file_id}")
        try:
            await KnowledgeFileDao.adelete_batch([file_id])
        except Exception:
            # Keep the ingestion error as the response; this failure is only logged.
            logger.opt(exception=True).warning(f"discard_unfinished_file record file_id={file_id}")

    @classmethod
    def process_knowledge_file(
        cls,
        request: Request,
        login_user: UserPayload,
        background_tasks: BackgroundTasks,
        req_data: KnowledgeFileProcess,
        *,
        upload_limit_bytes: int | None = None,
    ) -> list[KnowledgeFile]:
        """Process uploaded files"""
        knowledge = KnowledgeDao.query_by_id(req_data.knowledge_id)
        if knowledge is not None and knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=request, identity=login_user)
            return run_async_safe(owner.aprocess(req_data), timeout=3600)

        knowledge, failed_files, process_files, preview_cache_keys = cls.save_knowledge_file(
            login_user, req_data, upload_limit_bytes=upload_limit_bytes
        )

        # Asynchronous processing of file parsing and warehousing, To voters if approvedcache_keyIf data can be obtained, use thecachefor inbound operations
        from bisheng.worker.knowledge import scheduler as file_scheduler

        for index, one in enumerate(process_files):
            file_scheduler.enqueue_or_dispatch(
                user_id=one.user_id,
                file_id=one.id,
                file_name=one.file_name,
                preview_cache_key=preview_cache_keys[index],
                callback_url=req_data.callback_url,
            )

        cls.upload_knowledge_file_hook(request, login_user, knowledge, process_files)
        return failed_files + process_files

    @classmethod
    async def aprocess_knowledge_file(
        cls,
        request: Request,
        login_user: UserPayload,
        background_tasks: BackgroundTasks,
        req_data: KnowledgeFileProcess,
        *,
        upload_limit_bytes: int | None = None,
        trusted_uploads_only: bool = False,
    ) -> list[KnowledgeFile]:

        knowledge = await KnowledgeDao.aquery_by_id(req_data.knowledge_id)
        if knowledge is not None and knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            # SPACE rows are registered by the native owner; the request-driven
            # entry still accepts only server-issued upload references.
            sources = await cls._resolve_trusted_uploads(login_user, req_data) if trusted_uploads_only else None
            owner = LegacyFilesApplication(request=request, identity=login_user)
            return await owner.aprocess(req_data, **({"trusted_sources": sources} if sources is not None else {}))

        knowledge, failed_files, process_files, preview_cache_keys = await cls.asave_knowledge_file(
            login_user, req_data, upload_limit_bytes=upload_limit_bytes, trusted_uploads_only=trusted_uploads_only
        )

        from bisheng.worker.knowledge import scheduler as file_scheduler

        for index, one in enumerate(process_files):
            file_scheduler.enqueue_or_dispatch(
                user_id=one.user_id,
                file_id=one.id,
                file_name=one.file_name,
                preview_cache_key=preview_cache_keys[index],
                callback_url=req_data.callback_url,
            )

        await run_in_threadpool(cls.upload_knowledge_file_hook, request, login_user, knowledge, process_files)
        return failed_files + process_files

    @classmethod
    def sync_process_knowledge_file(
        cls,
        request: Request,
        login_user: UserPayload,
        req_data: KnowledgeFileProcess,
        *,
        upload_limit_bytes: int | None = None,
    ) -> list[KnowledgeFile]:
        """Sync uploaded files"""
        knowledge = KnowledgeDao.query_by_id(req_data.knowledge_id)
        if knowledge is not None and knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=request, identity=login_user)
            return run_async_safe(owner.aprocess(req_data, inline=True), timeout=3600)

        knowledge, failed_files, process_files, preview_cache_keys = cls.save_knowledge_file(
            login_user, req_data, upload_limit_bytes=upload_limit_bytes
        )

        if process_files:
            process_file_task(
                knowledge=knowledge,
                db_files=process_files,
                preview_cache_keys=preview_cache_keys,
                callback_url=req_data.callback_url,
            )

            process_files = KnowledgeFileDao.select_list([f.id for f in process_files])

        cls.upload_knowledge_file_hook(request, login_user, knowledge, process_files)
        return failed_files + process_files

    @classmethod
    async def rebuild_knowledge_file(
        cls, request: Request, login_user: UserPayload, req_data: KnowledgeFileReProcess, *, processing_commands=None
    ):
        """
        Rebuild Knowledge Base Files
        :param request:
        :param login_user:
        :param req_data:
        :return:
        """
        knowledge = await KnowledgeDao.async_query_by_id(req_data.knowledge_id)
        if not knowledge:
            raise NotFoundError.http_exception()
        try:
            await cls.permission_service.ensure_knowledge_write_async(
                login_user=login_user,
                owner_user_id=knowledge.user_id,
                knowledge_id=knowledge.id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        db_file = await KnowledgeFileDao.query_by_id(req_data.kb_file_id)

        if not db_file or db_file.knowledge_id != knowledge.id:
            raise NotFoundError.http_exception()
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.domain.schemas.processing_job import ProcessingCreateRequest

            if processing_commands is None or not all(
                (req_data.confirmation_id, req_data.plan_digest, req_data.idempotency_key)
            ):
                raise KnowledgeOperationConfirmationRequiredError()
            command = ProcessingCreateRequest(
                confirmation_id=req_data.confirmation_id,
                plan_digest=req_data.plan_digest,
                idempotency_key=req_data.idempotency_key,
            )
            return await processing_commands.alegacy_file_confirm(
                knowledge.id, command, identity=login_user, file_id=db_file.id
            )

        db_file = await cls.process_rebuild_file(db_file, req_data, login_user.user_id, login_user.user_name)

        return db_file.model_dump()

    @classmethod
    async def retry_files(
        cls,
        request: Request,
        login_user: UserPayload,
        req_data: dict,
        *,
        retry_application=None,
    ):

        db_file_retry = req_data.get("file_objs")
        if not db_file_retry:
            return []
        id2input = {file.get("id"): file for file in db_file_retry}
        file_ids = list(id2input.keys())
        db_files: list[KnowledgeFile] = await KnowledgeFileDao.aget_file_by_ids(file_ids=file_ids)
        if not db_files:
            return []
        knowledge = await KnowledgeDao.aquery_by_id(db_files[0].knowledge_id)
        if not knowledge:
            raise NotFoundError.http_exception()
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            if retry_application is None:
                raise RuntimeError("SPACE legacy retry application is not configured")
            result = await retry_application.aretry(
                request=request,
                identity=login_user,
                req_data=req_data,
                space_id=knowledge.id,
            )
            if not isinstance(result, tuple):
                return result
            actual_space, files, paths = result
            cls.upload_knowledge_file_hook(request, login_user, actual_space, files)
            for path in paths:
                await cls.update_folder_update_time(path)
            return []
        await cls.permission_service.ensure_knowledge_write_async(
            login_user=login_user,
            owner_user_id=knowledge.user_id,
            knowledge_id=knowledge.id,
        )

        req_data["knowledge_id"] = knowledge.id

        tmp, file_level_path = await cls.process_retry_files(db_files, id2input, login_user)

        cls.upload_knowledge_file_hook(request, login_user, knowledge, tmp)
        for one in file_level_path:
            await cls.update_folder_update_time(one)
        return []

    @classmethod
    def upload_knowledge_file_hook(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge: Knowledge,
        file_list: list[KnowledgeFile],
    ):
        logger.info(f"act=upload_knowledge_file_hook user={login_user.user_name} knowledge_id={knowledge.id}")
        # Nothing uploaded (empty retry, every file failed): no update-time bump and no audit row.
        if not file_list:
            return
        KnowledgeDao.update_knowledge_update_time(knowledge)
        cls.audit_telemetry_service.audit_upload_knowledge_file(login_user, request, knowledge, file_list)

    @classmethod
    def prepare_one_file(
        cls,
        login_user: UserPayload,
        knowledge: Knowledge,
        file_info: KnowledgeFileOne,
        split_rule: dict,
        file_kwargs: dict | None = None,
        processing_rule_request: FileProcessBase | None = None,
        *,
        ordinary_overrides_only: bool = False,
        trusted_source=None,
    ) -> PreparedUpload:
        """Stage the original local file and resolve its actual saved rules.

        This has no registration, permission projection or object-write side
        effects. The existing writer consumes exactly this prepared snapshot.
        """
        # download original file
        if trusted_source is None:
            filepath, file_name = file_download(file_info.file_path)
        else:
            # Only the server-resolved object is read; the client path is never fetched.
            from bisheng.core.cache.utils import save_download_file

            response = get_minio_storage_sync().download_object_sync(trusted_source.bucket, trusted_source.object_name)
            try:
                filepath = save_download_file(response, "bisheng", os.path.basename(trusted_source.object_name))
            finally:
                response.close()
                response.release_conn()
            file_name = os.path.basename(trusted_source.object_name)
        md5_ = os.path.splitext(os.path.basename(filepath))[0].split("_")[0]

        # Get file size inbytes）
        file_size = os.path.getsize(filepath)

        original_file_name = (
            trusted_source.file_name if trusted_source is not None else cls.get_upload_file_original_name(file_name)
        )
        actual_snapshot = None
        if processing_rule_request is not None:
            from bisheng.knowledge.application.file_processing_adapter import (
                _AUDIO_EXTENSIONS,
                _VIDEO_EXTENSIONS,
                capture_legacy_processing_overrides,
                legacy_rule_from_snapshot,
            )

            if ordinary_overrides_only and (
                file_name.rsplit(".", 1)[-1].lower() in _AUDIO_EXTENSIONS | _VIDEO_EXTENSIONS
                or (file_kwargs or {}).get("file_source") in {"web_link", "audio_transcript", "video_transcript"}
            ):
                processing_rule_request = FileProcessBase(knowledge_id=knowledge.id)

            file_overrides = (
                capture_legacy_processing_overrides(
                    FileProcessBase(knowledge_id=knowledge.id, excel_rule=file_info.excel_rule)
                )
                if file_info.excel_rule is not None
                else None
            )
            actual_snapshot = cls.processing_snapshot_for_legacy_request(
                processing_rule_request,
                knowledge=knowledge,
                file_name=file_name,
                file_source=(file_kwargs or {}).get("file_source"),
                file_overrides=file_overrides,
            )
            actual_rule = legacy_rule_from_snapshot(actual_snapshot, space_id=knowledge.id)
            split_rule = actual_rule.model_dump(mode="json")
            # The old writer always applies a per-file ExcelRule below. Feed
            # it the resolved value without mutating the caller's raw input.
            file_info = file_info.model_copy(update={"excel_rule": actual_rule.excel_rule})
        if not file_info.excel_rule:
            file_info.excel_rule = ExcelRule()
        split_rule["excel_rule"] = file_info.excel_rule.model_dump()
        if actual_snapshot is not None:
            split_rule["_effective_processing"] = actual_snapshot.model_dump(mode="json")
        return PreparedUpload(
            filepath,
            file_name,
            original_file_name,
            md5_,
            file_size,
            json.dumps(split_rule),
            file_info,
            cleanup_source=trusted_source is None,
        )

    @classmethod
    def stage_prepared_duplicate(
        cls,
        *,
        prepared: PreparedUpload,
        repeat_files: tuple[KnowledgeFile, ...] | list[KnowledgeFile],
    ) -> KnowledgeFile:
        """Stage the original duplicate response without preparing or persisting it again."""
        minio_client = get_minio_storage_sync()
        # Preserve the existing precedence: content duplicates win over name-only duplicates.
        db_file = next((file for file in repeat_files if file.md5 == prepared.md5), repeat_files[0])
        old_name = db_file.file_name
        file_type = prepared.download_name.rsplit(".", 1)[-1]
        obj_name = f"tmp/{db_file.id}.{file_type}"
        db_file.object_name = obj_name
        db_file.remark = json.dumps({"new_name": prepared.original_file_name, "old_name": old_name}, ensure_ascii=False)
        # Keep the old row unchanged in SQL; the client still chooses overwrite.
        minio_client.put_object_tmp_sync(db_file.object_name, prepared.local_path)
        if prepared.cleanup_source:
            cls.remove_unused_file(prepared.file_info.file_path)
        db_file.status = KnowledgeFileStatus.FAILED.value
        db_file.split_rule = prepared.split_rule
        db_file.file_size = prepared.file_size
        return db_file

    @classmethod
    def process_one_file(
        cls,
        login_user: UserPayload,
        knowledge: Knowledge,
        file_info: KnowledgeFileOne,
        split_rule: dict,
        file_kwargs: dict = None,
        skip_dedup: bool = False,
        processing_rule_request: FileProcessBase | None = None,
        trusted_source=None,
    ) -> KnowledgeFile:
        """Process uploaded files"""
        prepared = cls.prepare_one_file(
            login_user,
            knowledge,
            file_info,
            split_rule,
            file_kwargs=file_kwargs,
            processing_rule_request=processing_rule_request,
            trusted_source=trusted_source,
        )
        filepath = prepared.local_path
        original_file_name, md5_, file_size = prepared.original_file_name, prepared.md5, prepared.file_size
        str_split_rule, file_info = prepared.split_rule, prepared.file_info
        repeat_files = KnowledgeFileDao.get_file_by_condition(
            knowledge_id=knowledge.id,
            md5_=md5_,
            file_name=original_file_name,
            current_versions_only=True,
        )
        # ``skip_dedup``: callers that have already resolved a guaranteed-unique
        # filename (e.g. F028 conversation export → import, which appends "(N)")
        # force a fresh insert. Otherwise re-importing the same conversation
        # collides on content md5 here and is silently rejected as a duplicate.
        if repeat_files and not skip_dedup:
            return cls.stage_prepared_duplicate(prepared=prepared, repeat_files=repeat_files)

        minio_client = get_minio_storage_sync()
        # Insert new data, upload the original file tominio
        db_file = KnowledgeFile(
            knowledge_id=knowledge.id,
            tenant_id=knowledge.tenant_id,
            file_name=original_file_name,
            file_size=file_size,
            md5=md5_,
            split_rule=str_split_rule,
            user_id=login_user.user_id,
            user_name=login_user.user_name,
            updater_id=login_user.user_id,
            updater_name=login_user.user_name,
            **file_kwargs if file_kwargs else {},
        )
        db_file = KnowledgeFileDao.add_file(db_file)
        permission_projected = False
        try:
            if knowledge.type in {
                KnowledgeTypeEnum.NORMAL.value,
                KnowledgeTypeEnum.QA.value,
            }:
                run_async_safe(
                    cls._project_library_file_created(
                        login_user,
                        knowledge=knowledge,
                        file=db_file,
                    ),
                    timeout=60,
                )
                permission_projected = True
            cls.audit_telemetry_service.telemetry_new_knowledge_file(login_user)
            # Saving original files
            db_file.object_name = KnowledgeUtils.get_knowledge_file_object_name(db_file.id, db_file.file_name)
            minio_client.put_object_sync(
                bucket_name=minio_client.bucket, object_name=db_file.object_name, file=filepath
            )
            if trusted_source is None:
                cls.remove_unused_file(file_info.file_path)

            logger.info("upload_original_file path={}", db_file.object_name)
            KnowledgeFileDao.update(db_file)
        except Exception:
            if permission_projected:
                run_async_safe(
                    cls._project_file_ids_deletion(
                        login_user,
                        [int(db_file.id)],
                    ),
                    timeout=60,
                )
            KnowledgeFileDao.delete_batch([int(db_file.id)])
            raise
        return db_file

    @classmethod
    def remove_unused_file(cls, file_path: str):
        """Remove unused files in minio"""
        minio_client = get_minio_storage_sync()
        minio_share_host = minio_client.get_minio_share_host()
        if file_path.startswith(minio_share_host):
            url_obj = urlparse(file_path)
            bucket_name, object_name = url_obj.path.replace(minio_share_host, "", 1).lstrip("/").split("/", 1)
            minio_client.remove_object_sync(bucket_name=bucket_name, object_name=object_name)

    @classmethod
    def get_knowledge_files_title(cls, db_knowledge: Knowledge, files: list[KnowledgeFile]) -> dict[str, str]:
        """Adoption of documentsidGet file title"""
        if not files:
            return {}
        files = [one for one in files if one.status == KnowledgeFileStatus.SUCCESS.value]
        if not files:
            return {}
        file_title_map: dict[str, str] = {}
        try:
            es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(knowledge=db_knowledge)
            search_data = {
                "size": len(files),
                "sort": [
                    {
                        "metadata.chunk_index": {
                            "order": "asc",
                            "missing": 0,
                            "unmapped_type": "long",
                        }
                    }
                ],
                "post_filter": {"terms": {"metadata.document_id": [one.id for one in files]}},
                "collapse": {"field": "metadata.document_id"},
            }
            es_res = es_client.client.search(index=db_knowledge.index_name, body=search_data)
            for one in es_res["hits"]["hits"]:
                file_title_map[str(one["_source"]["metadata"]["document_id"])] = one["_source"]["metadata"]["abstract"]
        except Exception as e:
            # maybe es index not exist so ignore this error
            logger.warning(f"act=get_knowledge_files error={e!s}")
            pass
        return file_title_map

    @classmethod
    def get_knowledge_files(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_name: str = None,
        status: list[int] = None,
        page: int = 1,
        page_size: int = 10,
        file_ids: list[int] = None,
    ) -> (list[KnowledgeFileResp], int, bool):
        db_knowledge = KnowledgeDao.query_by_id(knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()
        if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=request, identity=login_user)
            result, writeable = run_async_safe(
                owner.alist(
                    knowledge=db_knowledge,
                    decorate=cls._adecorate_knowledge_files,
                    keyword=file_name,
                    status=status,
                    file_ids=file_ids,
                    page=page,
                    page_size=page_size,
                ),
                timeout=300,
            )
            return result[0], result[1], writeable

        try:
            cls.permission_service.ensure_knowledge_read_sync(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=knowledge_id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        res = KnowledgeFileDao.get_file_by_filters(knowledge_id, file_name, status, page, page_size, file_ids)
        total = KnowledgeFileDao.count_file_by_filters(knowledge_id, file_name, status)

        # get file title from es
        finally_res = []
        file_title_map = cls.get_knowledge_files_title(db_knowledge, res)
        file_tags_map = (
            TagDao.get_tags_by_resource(
                ResourceTypeEnum.KNOWLEDGE_FILE,
                [str(one.id) for one in res],
            )
            if res
            else {}
        )
        for index, one in enumerate(res):
            finally_res.append(KnowledgeFileResp(**one.model_dump()))

            finally_res[index].title = file_title_map.get(str(one.id), "")
            finally_res[index].tags = file_tags_map.get(str(one.id), [])

        return (
            finally_res,
            total,
            cls.permission_service.check_action_sync(
                login_user=login_user,
                knowledge_id=knowledge_id,
                action="edit",
            ),
        )

    @classmethod
    async def aget_knowledge_files(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_name: str = None,
        status: list[int] = None,
        page: int = 1,
        page_size: int = 10,
        file_ids: list[int] = None,
    ) -> (list[KnowledgeFileResp], int, bool):
        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()
        if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=request, identity=login_user)
            result, writeable = await owner.alist(
                knowledge=db_knowledge,
                decorate=cls._adecorate_knowledge_files,
                keyword=file_name,
                status=status,
                file_ids=file_ids,
                page=page,
                page_size=page_size,
            )
            return result[0], result[1], writeable

        try:
            await cls.permission_service.ensure_knowledge_read_async(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=knowledge_id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        extra_file_ids = None
        if file_name:
            all_tags = await TagDao.asearch_tags(
                file_name, business_type=TagBusinessTypeEnum.KNOWLEDGE, business_id=str(knowledge_id)
            )
            if all_tags:
                tag_ids = [one.id for one in all_tags]
                extra_file_ids = await TagDao.aget_resources_by_tags(
                    tag_ids, resource_type=ResourceTypeEnum.KNOWLEDGE_FILE
                )
                extra_file_ids = [int(one.resource_id) for one in extra_file_ids]

        res = await KnowledgeFileDao.aget_file_by_filters(
            knowledge_id,
            file_name,
            status,
            page=page,
            page_size=page_size,
            file_ids=file_ids,
            extra_file_ids=extra_file_ids,
        )
        total = await KnowledgeFileDao.acount_file_by_filters(
            knowledge_id,
            file_name,
            status,
            file_ids=file_ids,
            extra_file_ids=extra_file_ids,
        )

        finally_res = await cls._adecorate_knowledge_files(db_knowledge, res)

        writeable = await cls.permission_service.check_action_async(
            login_user=login_user,
            knowledge_id=knowledge_id,
            action="edit",
        )
        return finally_res, total, writeable

    @classmethod
    async def _adecorate_knowledge_files(
        cls, db_knowledge: Knowledge, res: list[KnowledgeFile]
    ) -> list[KnowledgeFileResp]:
        """Decorate raw file rows with title/tags and flag 24h-stuck files as TIMEOUT.

        Shared by ``aget_knowledge_files`` (offset) and
        ``aget_knowledge_files_cursor`` (F030 cursor) so both stay in sync.
        """
        file_title_map = await asyncio.to_thread(
            cls.get_knowledge_files_title,
            db_knowledge,
            res,
        )
        file_tags_map = (
            await asyncio.to_thread(
                TagDao.get_tags_by_resource,
                ResourceTypeEnum.SPACE_FILE
                if db_knowledge.type == KnowledgeTypeEnum.SPACE.value
                else ResourceTypeEnum.KNOWLEDGE_FILE,
                [str(one.id) for one in res],
            )
            if res
            else {}
        )

        finally_res = []
        for index, one in enumerate(res):
            finally_res.append(KnowledgeFileResp(**one.model_dump()))

            finally_res[index].title = file_title_map.get(str(one.id), "")
            finally_res[index].tags = file_tags_map.get(str(one.id), [])

        return finally_res

    @classmethod
    async def aget_knowledge_files_cursor(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_name: str = None,
        status: list[int] = None,
        page_size: int = 10,
        cursor: str | None = None,
        file_ids: list[int] = None,
    ) -> tuple[PageInfiniteCursorData[KnowledgeFileResp], bool]:
        """Cursor-paginated knowledge-base file list (F030 AD-13, INV-6).

        Keyset cursor over ``id DESC``: cursor key = ``[last_id]`` of the
        previous page; the next page reads rows with ``id < last_id``. Fetch
        ``page_size + 1`` rows to probe ``has_more``; **no total count**
        (INV-6: never scan all batches for total).

        The former pseudo-cursor stored a page number and computed the offset
        from ``page_size + 1``, so each page boundary skipped one row, and the
        query had no ORDER BY. The context signature changed with the key
        meaning, so an old page-number cursor fails with 10991 instead of
        being read as an id.
        """
        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()
        if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
            from bisheng.knowledge.application.legacy_files import LegacyFilesApplication

            owner = LegacyFilesApplication(request=request, identity=login_user)
            return await owner.alist(
                knowledge=db_knowledge,
                decorate=cls._adecorate_knowledge_files,
                keyword=file_name,
                status=status,
                file_ids=file_ids,
                page_size=page_size,
                cursor=cursor,
                use_cursor=True,
            )

        context = "filelib_file|kb|id_desc"
        try:
            decoded = decode_cursor(cursor, expected_key_len=1, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeInvalidCursorError(exception=exc)
        after_id = decoded[0] if decoded else None
        if after_id is not None and (isinstance(after_id, bool) or not isinstance(after_id, int) or after_id < 1):
            raise KnowledgeInvalidCursorError()

        try:
            await cls.permission_service.ensure_knowledge_read_async(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=knowledge_id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        extra_file_ids = None
        if file_name:
            all_tags = await TagDao.asearch_tags(
                file_name, business_type=TagBusinessTypeEnum.KNOWLEDGE, business_id=str(knowledge_id)
            )
            if all_tags:
                tag_ids = [one.id for one in all_tags]
                extra_resources = await TagDao.aget_resources_by_tags(
                    tag_ids, resource_type=ResourceTypeEnum.KNOWLEDGE_FILE
                )
                extra_file_ids = [int(one.resource_id) for one in extra_resources]

        # "fetch one extra" probe for has_more; no count query (INV-6).
        res = await KnowledgeFileDao.aget_file_by_filters_keyset(
            knowledge_id,
            file_name,
            status,
            file_ids=file_ids,
            extra_file_ids=extra_file_ids,
            after_id=after_id,
            limit=page_size + 1,
        )
        has_more = len(res) > page_size
        if has_more:
            res = res[:page_size]

        finally_res = await cls._adecorate_knowledge_files(db_knowledge, res)
        next_cursor = encode_cursor((res[-1].id,), context=context) if has_more else None

        writeable = await cls.permission_service.check_action_async(
            login_user=login_user,
            knowledge_id=knowledge_id,
            action="edit",
        )
        page_data = PageInfiniteCursorData(
            data=finally_res,
            page_size=page_size,
            has_more=has_more,
            next_cursor=next_cursor,
        )
        return page_data, writeable

    @classmethod
    def _purge_files_from_scheduler(cls, files: list[KnowledgeFile]) -> None:
        """Remove deleted files from the fair-scheduler queue/inflight/payload.

        Without this, files deleted while still WAITING linger as "ghost"
        entries in the per-user Redis queue and get dispatched against a
        non-existent DB row. Best-effort: a Redis hiccup here must not fail
        the delete (the scheduler self-heals via release_file/reconcile).
        """
        from bisheng.common.services.config_service import settings

        if not settings.knowledge_file_worker.fair_scheduler_enabled:
            return
        try:
            from bisheng.worker.knowledge.scheduler import FileScheduler

            sched = FileScheduler()
            for f in files:
                if f.user_id is not None:
                    sched.purge_file(user_id=f.user_id, file_id=f.id)
        except Exception:
            logger.exception("file_scheduler: purge on delete failed; relying on self-heal")

    @classmethod
    def delete_knowledge_file(cls, request: Request, login_user: UserPayload, file_ids: list[int]):
        from bisheng.worker.knowledge import file_worker

        knowledge_file = KnowledgeFileDao.select_list(file_ids)
        if not knowledge_file or {file.id for file in knowledge_file} != set(file_ids):
            raise NotFoundError.http_exception()
        db_knowledge = KnowledgeDao.query_by_id(knowledge_file[0].knowledge_id)
        if db_knowledge is None or any(file.knowledge_id != db_knowledge.id for file in knowledge_file):
            raise NotFoundError.http_exception()
        action_map = run_async_safe(
            batch_check_business_actions(
                login_user,
                resource_type="knowledge_file",
                resource_ids=[int(file.id) for file in knowledge_file],
                actions=("delete",),
            ),
            timeout=60,
        )
        if any("delete" not in action_map.get(str(file.id), frozenset()) for file in knowledge_file):
            raise UnAuthorizedError.http_exception()

        run_async_safe(
            cls._project_file_ids_deletion(
                login_user,
                [int(file.id) for file in knowledge_file],
            ),
            timeout=300,
        )

        # <g id="Bold">Medical Treatment:</g>vectordb
        delete_knowledge_file_vectors(file_ids)
        KnowledgeFileDao.delete_batch(file_ids)
        cls._purge_files_from_scheduler(knowledge_file)
        cls.audit_telemetry_service.telemetry_delete_knowledge_file(login_user)

        # Delete Audit Log for Knowledge Base Files
        cls.delete_knowledge_file_hook(request, login_user, db_knowledge.id, knowledge_file)

        # 5Minutes to check if the file was actually deleted
        file_worker.delete_knowledge_file_celery.apply_async(
            args=(file_ids, knowledge_file[0].knowledge_id, True), countdown=300
        )

        return True

    @classmethod
    def delete_knowledge_file_hook(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_list: list[KnowledgeFile],
    ):
        logger.info(f"act=delete_knowledge_file_hook user={login_user.user_name} knowledge_id={knowledge_id}")
        cls.audit_telemetry_service.audit_delete_knowledge_file(login_user, request, knowledge_id, file_list)

    @classmethod
    def judge_knowledge_access(
        cls,
        login_user: UserPayload,
        knowledge_id: int,
        action: str,
    ) -> Knowledge:
        db_knowledge = KnowledgeDao.query_by_id(knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()

        try:
            cls.permission_service.ensure_action_sync(
                login_user=login_user,
                knowledge_id=knowledge_id,
                action=action,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()
        return db_knowledge

    @classmethod
    async def ajudge_knowledge_access(
        cls,
        login_user: UserPayload,
        knowledge_id: int,
        action: str,
    ) -> Knowledge:
        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise NotFoundError.http_exception()

        try:
            await cls.permission_service.ensure_action_async(
                login_user=login_user,
                knowledge_id=knowledge_id,
                action=action,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()
        return db_knowledge

    @classmethod
    def _violation_display_chunks(
        cls,
        knowledge_id: int,
        file_ids: list[int],
        keyword: str | None,
        page: int | None,
        limit: int | None,
    ):
        """Return detail-only segments for violation files that have no index rows.

        None means the request is not a violation-file read, so the caller keeps
        the empty index result. Retrieval never reads this store.
        """
        from bisheng.api.services.knowledge_imp import ensure_violation_display_chunks
        from bisheng.knowledge.domain.schemas.knowledge_rag_schema import Metadata

        files = KnowledgeFileDao.get_file_by_ids(file_ids)
        by_id = {one.id: one for one in files}
        selected = [by_id.get(file_id) for file_id in file_ids]
        if any(
            one is None or one.knowledge_id != knowledge_id or one.status != KnowledgeFileStatus.VIOLATION.value
            for one in selected
        ):
            return None
        rows = []
        for one in selected:
            stored = KnowledgeUtils.load_violation_display_chunks(one.id)
            if stored is None:
                ensure_violation_display_chunks(one)
                stored = KnowledgeUtils.load_violation_display_chunks(one.id) or []
            for item in stored:
                text = item.get("text") or ""
                if keyword and keyword not in text:
                    continue
                rows.append(
                    FileChunk(
                        text=text,
                        parse_type=one.parse_type,
                        metadata=Metadata(
                            document_id=one.id,
                            document_name=one.file_name,
                            knowledge_id=knowledge_id,
                            chunk_index=item.get("chunk_index") or 0,
                            bbox=item.get("bbox") or "",
                            page=item.get("page") or 0,
                        ),
                    )
                )
        page_size = limit or 10
        start = max((page or 1) - 1, 0) * page_size
        return rows[start : start + page_size], len(rows)

    @classmethod
    def _readable_chunk_file_ids(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge,
        file_ids: list[int] | None,
    ) -> list[int] | None:
        """Files whose segment text this caller may read.

        A named file that is hidden, missing, or outside a knowledge space is
        rejected before any index or violation-text read. An unscoped read is
        limited to the files this caller can see.

        ``None`` means "the container grant is the whole decision". Only SPACE
        containers carry the per-file F048 records this filter is built on; a
        document library created before the unification may have none at all,
        and filtering it by that empty set would hide text the container grant
        already covers. Its index is per container too, so leaving the read
        unscoped cannot reach another library's text.
        """
        from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
            KnowledgeFileVisibilityService,
        )

        requested = [int(one) for one in (file_ids or [])]
        if knowledge.type != KnowledgeTypeEnum.SPACE.value:
            # A named file still selects which segments to show; it just is not
            # a permission decision here.
            return sorted(set(requested)) if requested else None
        candidates = requested or KnowledgeFileDao.list_document_ids(knowledge.id)
        if not candidates:
            return []
        visible = run_async_safe(
            KnowledgeFileVisibilityService(request, login_user).post_filter_visible_files(
                knowledge.id, candidates, business_read=True
            ),
            timeout=60,
        )
        allowed = {int(one) for one in visible}
        if requested and any(one not in allowed for one in requested):
            raise UnAuthorizedError.http_exception()
        return sorted(allowed)

    @classmethod
    def get_knowledge_chunks(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_ids: list[int] = None,
        keyword: str = None,
        page: int = None,
        limit: int = None,
    ) -> (list[FileChunk], int):
        db_knowledge = cls.judge_knowledge_access(
            login_user,
            knowledge_id,
            "visible",
        )
        requested_file_ids = [int(one) for one in (file_ids or [])]
        readable_file_ids = cls._readable_chunk_file_ids(request, login_user, db_knowledge, requested_file_ids)
        if readable_file_ids is not None and not readable_file_ids:
            return [], 0

        es_client, index_name = KnowledgeRag.open_stored_chunk_index_sync(db_knowledge, login_user=login_user)

        search_data = {
            "from": (page - 1) * limit,
            "size": limit,
            "sort": [
                {
                    "metadata.document_id": {
                        "order": "desc",
                        "missing": 0,
                        "unmapped_type": "long",
                    }
                },
                {
                    "metadata.chunk_index": {
                        "order": "asc",
                        "missing": 0,
                        "unmapped_type": "long",
                    }
                },
            ],
        }
        if readable_file_ids is not None:
            search_data["post_filter"] = {"terms": {"metadata.document_id": readable_file_ids}}
        if keyword:
            search_data["query"] = {"match_phrase": {"text": keyword}}
        try:
            res = es_client.client.search(index=index_name, body=search_data)
        except Exception as e:
            logger.warning(f"act=get_knowledge_chunks error={e!s}")
            raise KnowledgeChunkError.http_exception()

        # A content-safety rejection never writes the retrieval index. Segments
        # kept for the detail view live outside that index and are not searchable.
        if requested_file_ids and res["hits"]["total"]["value"] == 0:
            scope = requested_file_ids if readable_file_ids is None else readable_file_ids
            display = cls._violation_display_chunks(knowledge_id, scope, keyword, page, limit)
            if display is not None:
                return display

        # Query the file information corresponding to the next block
        file_ids = set()
        result = []
        for one in res["hits"]["hits"]:
            file_ids.add(one["_source"]["metadata"]["document_id"])
        file_map = {}
        if file_ids:
            file_list = KnowledgeFileDao.get_file_by_ids(list(file_ids))
            file_map = {one.id: one for one in file_list}
        readable = None if readable_file_ids is None else set(readable_file_ids)
        for one in res["hits"]["hits"]:
            file_id = one["_source"]["metadata"]["document_id"]
            if readable is not None and int(file_id) not in readable:
                continue
            file_info = file_map.get(file_id, None)
            # Filter document summary contents of file names and summaries
            result.append(
                FileChunk(
                    text=KnowledgeUtils.split_chunk_metadata(one["_source"]["text"]),
                    metadata=one["_source"]["metadata"],
                    parse_type=file_info.parse_type if file_info else None,
                )
            )
        return result, res["hits"]["total"]["value"]

    @classmethod
    def update_chunk_updater_info(cls, vector_client, es_client, db_knowledge, file_id, login_user):
        # Product Requirements！！！！！！！
        logger.debug(f"start update_milvus_chunk_updater_info user={login_user.user_name}")
        output_fields = [s.name for s in vector_client.col.schema.fields]
        iterator = vector_client.col.query_iterator(
            expr=f"document_id == {file_id}",
            output_fields=output_fields,
            timeout=10,
        )
        update_time = int(datetime.now().timestamp())
        while True:
            result = iterator.next()
            if not result:
                iterator.close()
                break
            for record in result:
                if not record.get("pk") or not record.get("vector"):
                    raise ValueError("milvus chunk pk field or vector field is None")
                record["updater"] = login_user.user_name
                record["update_time"] = update_time
                result = vector_client.col.upsert(record)
                require_milvus_write(result, attribute="upsert_count", expected=1)
        logger.debug("update_milvus_chunk_updater_info over")

        res = es_client.client.update_by_query(
            index=db_knowledge.index_name,
            body={
                "query": {
                    "bool": {
                        "must": {"match": {"metadata.document_id": file_id}},
                    }
                },
                "script": {
                    "source": "ctx._source.metadata.updater=params.updater;ctx._source.metadata.update_time=params.update_time;",
                    "params": {"updater": login_user.user_name, "update_time": update_time},
                },
            },
            conflicts="proceed",
        )
        require_es_write(res, action="updated")
        logger.debug(f"update_es_chunk_updater_info: {res}")

    @classmethod
    def _chunk_target(cls, knowledge, file_id):
        require_space_processing_idle(knowledge, operation="chunk_write")
        file = KnowledgeFileDao.query_by_id_sync(file_id)
        if file is None or file.knowledge_id != knowledge.id or file.file_type != 1:
            raise NotFoundError.http_exception()
        if file.status in {1, 4, 5}:
            raise file_processing_conflict("chunk_file_processing", file.status)
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            anchor = run_async_safe(
                cls.version_read_repository.aget_anchor(tenant_id=get_current_tenant_id(), file_id=file_id),
                timeout=60,
            )
            if anchor is None or anchor.space.id != knowledge.id:
                raise NotFoundError.http_exception()
        current = KnowledgeDao.query_by_id(knowledge.id)
        if current is None:
            raise NotFoundError.http_exception()
        require_space_processing_idle(current, operation="chunk_write")
        if (current.model_config_revision, current.index_generation) != (
            knowledge.model_config_revision,
            knowledge.index_generation,
        ):
            raise KnowledgeOperationPlanConflictError(reason="chunk_configuration_changed")
        return current

    @classmethod
    def update_knowledge_chunk(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_id: int,
        chunk_index: int,
        text: str,
        bbox: str,
    ):
        db_knowledge = cls.judge_knowledge_access(
            login_user,
            knowledge_id,
            "edit",
        )
        db_knowledge = cls._chunk_target(db_knowledge, file_id)
        run_async_safe(
            require_business_action(login_user, resource_type="knowledge_file", resource_id=file_id, action="visible"),
            timeout=60,
        )

        logger.info(f"act=update_vector knowledge_id={knowledge_id} document_id={file_id} chunk_index={chunk_index}")
        vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(login_user.user_id, db_knowledge)
        # search metadata
        output_fields = [s.name for s in vector_client.col.schema.fields if s.name != "vector"]
        res = vector_client.col.query(
            expr=f"document_id == {file_id} && chunk_index == {chunk_index}",
            output_fields=output_fields,
            timeout=10,
        )
        metadata = []
        pk = []
        for one in res:
            pk.append(one.pop("pk"))
            metadata.append(one)
        if not metadata:
            raise ValueError("chunk not found in vector db")
        # insert data
        logger.info(f"act=add_vector {knowledge_id}")
        new_metadata = metadata[0]
        new_metadata["bbox"] = bbox
        new_text = KnowledgeUtils.aggregate_chunk_metadata(text, new_metadata)
        try:
            res = vector_client.add_texts([new_text], [new_metadata], timeout=10)
            if not isinstance(res, list) or len(res) != 1:
                raise KnowledgeFileFailedError(exception="chunk_vector_write_incomplete")
        except MilvusException:
            raise
        except Exception as e:
            # add_texts embeds the text first; anything that is not a Milvus error is the embedding model
            logger.exception("update chunk embedding failed")
            raise to_llm_invoke_error(vector_client.embedding_func, e) from e
        # delete data
        logger.info(f"act=delete_vector pk={pk}")
        res = vector_client.col.delete(f"pk in {pk}", timeout=10)
        require_milvus_write(res, attribute="delete_count", expected=len(pk))
        logger.info(f"act=update_vector_over {res}")

        cls._chunk_target(db_knowledge, file_id)
        logger.info(f"act=update_es knowledge_id={knowledge_id} document_id={file_id} chunk_index={chunk_index}")
        es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(db_knowledge)
        res = es_client.client.update_by_query(
            index=db_knowledge.index_name,
            body={
                "query": {
                    "bool": {
                        "must": {"match": {"metadata.document_id": file_id}},
                        "filter": {"match": {"metadata.chunk_index": chunk_index}},
                    }
                },
                "script": {
                    "source": "ctx._source.text=params.text;ctx._source.metadata.bbox=params.bbox;",
                    "params": {"text": new_text, "bbox": bbox},
                },
            },
        )
        require_es_write(res, action="updated")
        logger.info(f"act=update_es_chunk_over {res}")

        # update metadata updater and update_time
        cls.update_chunk_updater_info(vector_client, es_client, db_knowledge, file_id, login_user)

        cls._chunk_target(db_knowledge, file_id)
        KnowledgeFileDao.update_file_updater(file_id, login_user.user_id, login_user.user_name)

        return True

    @classmethod
    def delete_knowledge_chunk(
        cls,
        request: Request,
        login_user: UserPayload,
        knowledge_id: int,
        file_id: int,
        chunk_index: int,
    ):
        db_knowledge = cls.judge_knowledge_access(
            login_user,
            knowledge_id,
            "edit",
        )
        db_knowledge = cls._chunk_target(db_knowledge, file_id)
        run_async_safe(
            require_business_action(login_user, resource_type="knowledge_file", resource_id=file_id, action="visible"),
            timeout=60,
        )

        logger.info(f"act=delete_vector knowledge_id={knowledge_id} document_id={file_id} chunk_index={chunk_index}")
        vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(login_user.user_id, db_knowledge)
        res = vector_client.col.delete(
            expr=f"document_id == {file_id} && chunk_index == {chunk_index}",
            timeout=10,
        )
        require_milvus_write(res, attribute="delete_count")
        cls._chunk_target(db_knowledge, file_id)
        logger.info(f"act=delete_vector_over {res}")

        logger.info(
            f"act=delete_es knowledge_id={knowledge_id} document_id={file_id} chunk_index={chunk_index} res={res}"
        )
        es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(db_knowledge)
        res = es_client.client.delete_by_query(
            index=db_knowledge.index_name,
            query={
                "bool": {
                    "must": {"match": {"metadata.document_id": file_id}},
                    "filter": {"match": {"metadata.chunk_index": chunk_index}},
                }
            },
            conflicts="proceed",
        )
        require_es_write(res, action="deleted")
        logger.info(f"act=delete_es_over {res}")

        cls.update_chunk_updater_info(vector_client, es_client, db_knowledge, file_id, login_user)

        cls._chunk_target(db_knowledge, file_id)
        KnowledgeFileDao.update_file_updater(file_id, login_user.user_id, login_user.user_name)

        return True

    @classmethod
    def get_file_share_with_auth(cls, login_user: UserPayload, file_id: int) -> tuple[str, str]:
        """Get the original download address of the file with authentication"""
        file = KnowledgeFileDao.query_by_id_sync(file_id)
        if not file:
            raise NotFoundError(msg="file not found")
        run_async_safe(
            require_business_action(
                login_user,
                resource_type="knowledge_file",
                resource_id=file_id,
                action="download",
            ),
            timeout=60,
        )
        return cls.get_file_share_url(file=file)

    @classmethod
    async def aget_file_share_with_auth(
        cls, login_user: UserPayload, file_id: int, request: Request = None
    ) -> tuple[str, str]:
        """Async permission-safe variant of ``get_file_share_with_auth``.

        The endpoint serves both knowledge bases and knowledge spaces. Knowledge
        spaces (``KnowledgeTypeEnum.SPACE``) use a dedicated membership/permission
        model, so the knowledge-base ACL check must not be applied to them.
        """
        file = await KnowledgeFileDao.query_by_id(file_id)
        if not file:
            raise NotFoundError(msg="file not found")
        del request
        await require_business_action(
            login_user,
            resource_type="knowledge_file",
            resource_id=file_id,
            action="download",
        )
        return await run_in_threadpool(cls.get_file_share_url, file=file)

    @classmethod
    def get_file_share_url(cls, file_id: int = None, file: KnowledgeFile = None) -> tuple[str, str]:
        """Get the original download address of the file And Corresponding preview file download address"""
        if file is None:
            file = KnowledgeFileDao.query_by_id_sync(file_id)
        if not file:
            raise NotFoundError(msg="file not found")
        minio_client = get_minio_storage_sync()
        original_object_name = cls.resolve_source_object_name(file.id, file.file_name, file.object_name)
        preview_object_name = cls.resolve_preview_object_name(file.id, file.file_name, file.preview_file_object_name)
        if file.preview_file_object_name:
            original_url = cls.get_file_share_url_with_empty(original_object_name)
            preview_url = cls.get_file_share_url_with_empty(preview_object_name)
        # 130File parsing prior to version
        elif file.parse_type in [ParseType.LOCAL.value, ParseType.UNS.value]:
            original_url = cls.get_file_share_url_with_empty(original_object_name)
            preview_url = ""
            if minio_client.object_exists_sync(object_name=str(file.id)):
                preview_url = minio_client.get_share_link_sync(str(file.id))
        else:
            original_url = cls.get_file_share_url_with_empty(original_object_name)
            preview_url = ""
            if preview_object_name:
                preview_url = cls.get_file_share_url_with_empty(preview_object_name)
        return original_url, preview_url

    @classmethod
    def get_file_share_url_with_empty(cls, object_name: str) -> str:
        """
        Get a shared link to a file
        :param object_name: Files inminioObject name in
        :return: File sharing link
        """

        minio_client = get_minio_storage_sync()
        if minio_client.object_exists_sync(minio_client.bucket, object_name):
            return minio_client.get_share_link_sync(object_name)
        return ""

    @classmethod
    def get_file_bbox(cls, request: Request, login_user: UserPayload, file_id: int) -> Any:
        file_info = KnowledgeFileDao.select_list([file_id])
        file_info = file_info[0]
        if not file_info.bbox_object_name:
            return None

        minio_client = get_minio_storage_sync()

        # download bbox file
        resp = minio_client.get_object_sync(bucket_name=minio_client.bucket, object_name=file_info.bbox_object_name)
        return json.loads(resp.decode("utf-8"))

    @classmethod
    async def copy_knowledge(
        cls,
        request,
        background_tasks: BackgroundTasks,
        login_user: UserPayload,
        knowledge: Knowledge,
        knowledge_name: str = None,
    ) -> Any:
        return await cls._reserve_and_dispatch_copy(request, login_user, knowledge, knowledge_name, qa=False)

    @classmethod
    async def copy_qa_knowledge(cls, request, login_user, qa_knowledge, knowledge_name=None):
        return await cls._reserve_and_dispatch_copy(request, login_user, qa_knowledge, knowledge_name, qa=True)

    @classmethod
    async def _reserve_and_dispatch_copy(cls, request, login_user, source, name, *, qa):
        from bisheng.common.errcode.knowledge import KnowledgeCPError
        from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter, tenant_execution_scope
        from bisheng.knowledge.domain.repositories.copy_repository import CopyRepository

        tenant_id = int(source.tenant_id)
        if get_current_tenant_id() != tenant_id:
            raise KnowledgeCPError(msg="Copy source is outside the verified target tenant")
        source_permission = await cls._load_library_permission_record(int(source.id))
        values = source.model_dump(exclude={"id", "create_time", "update_time", "copy_source_id", "copy_target_id"})
        values.update(
            user_id=login_user.user_id,
            tenant_id=tenant_id,
            name=(name or f"{source.name} Copy")[:200],
            index_name=generate_knowledge_index_name(),
        )
        values["collection_name"] = values["index_name"]
        target = await CopyRepository.reserve(source, Knowledge(**values))
        try:
            with tenant_execution_scope(tenant_id), strict_tenant_filter():
                await cls._project_library_copy(login_user, source=source_permission, target=target)
                if not qa:
                    await run_in_threadpool(cls._init_knowledge_indices_sync, login_user.user_id, target, True)
                await run_in_threadpool(cls.audit_telemetry_service.audit_create_knowledge, login_user, request, target)
                await run_in_threadpool(cls.audit_telemetry_service.telemetry_new_knowledge, login_user, target)
                if qa:
                    from bisheng.worker.knowledge.qa import copy_qa_knowledge_celery

                    copy_qa_knowledge_celery.apply_async(
                        kwargs={
                            "source_knowledge_id": source.id,
                            "target_knowledge_id": target.id,
                            "login_user_id": login_user.user_id,
                            "tenant_id": tenant_id,
                        },
                        headers={"tenant_id": tenant_id},
                    )
                else:
                    from bisheng.worker.knowledge.file_worker import file_copy_celery

                    file_copy_celery.apply_async(
                        args=[
                            {
                                "source_knowledge_id": source.id,
                                "target_id": target.id,
                                "login_user_id": login_user.user_id,
                                "tenant_id": tenant_id,
                            }
                        ],
                        headers={"tenant_id": tenant_id},
                    )
        except Exception as exc:
            logger.exception(
                "Knowledge copy pending inspection source={} target={} tenant={}", source.id, target.id, tenant_id
            )
            raise KnowledgeCPError(
                msg="Knowledge copy requires inspection",
                source_id=source.id,
                target_id=target.id,
                state="PENDING_INSPECTION",
            ) from exc
        return target

    @classmethod
    def judge_qa_batch_write(cls, login_user: UserPayload, qa_ids: list[int]):
        """Resolve the complete batch and its one authorized vector collection."""
        rows = QAKnoweldgeDao.select_list(qa_ids)
        if len({row.knowledge_id for row in rows}) != 1:
            raise NotFoundError()
        knowledge = cls.judge_qa_knowledge_write(login_user, rows[0].knowledge_id)
        return knowledge, rows

    @classmethod
    def judge_qa_knowledge_write(cls, login_user: UserPayload, qa_knowledge_id: int) -> Knowledge:
        db_knowledge = KnowledgeDao.query_by_id(qa_knowledge_id)
        # Query the current knowledge base, whether there are write permissions
        if not db_knowledge:
            raise NotFoundError()
        try:
            cls.permission_service.ensure_knowledge_write_sync(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=qa_knowledge_id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        if db_knowledge.type != KnowledgeTypeEnum.QA.value:
            raise KnowledgeNotQAError()
        return db_knowledge

    @classmethod
    async def ajudge_qa_knowledge_write(cls, login_user: UserPayload, qa_knowledge_id: int) -> Knowledge:
        db_knowledge = await KnowledgeDao.aquery_by_id(qa_knowledge_id)
        if not db_knowledge:
            raise NotFoundError()
        try:
            await cls.permission_service.ensure_knowledge_write_async(
                login_user=login_user,
                owner_user_id=db_knowledge.user_id,
                knowledge_id=qa_knowledge_id,
            )
        except UnAuthorizedError:
            raise UnAuthorizedError.http_exception()

        if db_knowledge.type != KnowledgeTypeEnum.QA.value:
            raise KnowledgeNotQAError()
        return db_knowledge

    @classmethod
    def judge_qa_knowledge_view(cls, login_user: UserPayload, qa_knowledge_id: int) -> Knowledge:
        db_knowledge = KnowledgeDao.query_by_id(qa_knowledge_id)
        if not db_knowledge:
            raise NotFoundError()
        if db_knowledge.type != KnowledgeTypeEnum.QA.value:
            raise KnowledgeNotQAError()
        if not cls.permission_service.check_action_sync(
            login_user,
            qa_knowledge_id,
            "visible",
        ):
            raise UnAuthorizedError.http_exception()
        return db_knowledge

    @classmethod
    async def ajudge_qa_knowledge_view(cls, login_user: UserPayload, qa_knowledge_id: int) -> Knowledge:
        db_knowledge = await KnowledgeDao.aquery_by_id(qa_knowledge_id)
        if not db_knowledge:
            raise NotFoundError()
        if db_knowledge.type != KnowledgeTypeEnum.QA.value:
            raise KnowledgeNotQAError()
        if not await cls.permission_service.check_action_async(
            login_user,
            qa_knowledge_id,
            "visible",
        ):
            raise UnAuthorizedError.http_exception()
        return db_knowledge

    @classmethod
    async def batch_download_files(
        cls,
        login_user: UserPayload,
        knowledge_id: int,
        file_ids: list[int],
        *,
        batch_application=None,
    ) -> str:
        """Batch download knowledge-base files.

        Business rules (from M2 spec):
        - 1 file  → return a MinIO presigned URL directly pointing to the original object.
        - ≥2 files → pack into a ZIP archive named ``{knowledge_name}{YYYYMMDD_HHMM}.zip``,
          upload to the MinIO *tmp* bucket, and return a presigned URL valid for 7 days.

        Permission: every returned file must allow the concrete ``download`` action.
        """
        import tempfile
        import zipfile
        from pathlib import Path

        if not file_ids:
            raise NotFoundError(msg="file_ids must not be empty")

        # ── 1. Load business-owned candidates ───────────────────────────────────
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise NotFoundError(msg="knowledge not found")
        if knowledge.type == KnowledgeTypeEnum.SPACE.value:
            if batch_application is None:
                raise RuntimeError("ordinary batch application is not configured")
            from bisheng.knowledge.domain.schemas.knowledge_batch import BatchCommand

            result = await batch_application.aordinary(
                identity=login_user,
                space_id=knowledge_id,
                command=BatchCommand(operation="download", items=[{"id": ident, "type": "file"} for ident in file_ids]),
            )
            if any(row["state"] == "failed" for row in result["items"]):
                from bisheng.common.errcode.knowledge import KnowledgeOperationPlanChangedError

                raise KnowledgeOperationPlanChangedError(reason="batch_download_partial_failure", result=result)
            return result["url"]
        db_files: list[KnowledgeFile] = KnowledgeFileDao.select_list(file_ids)
        # Keep only files that actually belong to this knowledge base
        db_files = [f for f in db_files if f.knowledge_id == knowledge_id]
        if not db_files:
            raise NotFoundError(msg="no valid files found")

        # ── 2. Exact download permission for every returned original ─────────────
        action_map = await batch_check_business_actions(
            login_user,
            resource_type="knowledge_file",
            resource_ids=[int(file.id) for file in db_files],
            actions=("download",),
        )
        if any("download" not in action_map.get(str(file.id), frozenset()) for file in db_files):
            raise UnAuthorizedError()

        minio_client = get_minio_storage_sync()

        # ── 3. Single-file shortcut: return presigned URL directly ───────────────
        if len(db_files) == 1:
            file = db_files[0]
            object_name = file.object_name
            if not object_name:
                raise NotFoundError(msg="file has no stored object")
            share_url = minio_client.get_share_link_sync(object_name)
            cls._audit_download(login_user, knowledge, len(db_files))
            return share_url

        # ── 4. Multi-file: pack into ZIP, upload to tmp bucket, return URL ───────
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        zip_name = f"{_download_label(knowledge.name, 'download')}{timestamp}.zip"
        zip_uuid = generate_uuid()

        with tempfile.TemporaryDirectory() as tmp_dir:
            # Business names are display labels only. Stage a complete file before
            # adding it so an interrupted download cannot leave a partial entry.
            zip_path = Path(tmp_dir) / f"{zip_uuid}.zip"
            source = Path(tmp_dir) / "source"
            used_names: dict[str, int] = {}
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for file in db_files:
                    object_name = file.object_name
                    if not object_name:
                        continue
                    resp = None
                    try:
                        resp = minio_client.download_object_sync(object_name=object_name)
                        with source.open("wb") as fh:
                            for chunk in resp.stream(65536):
                                fh.write(chunk)
                    except Exception as exc:
                        logger.warning("Batch download skipped file_id={} error={}", file.id, type(exc).__name__)
                        continue
                    finally:
                        if resp is not None:
                            try:
                                resp.close()
                                resp.release_conn()
                            except Exception as exc:
                                logger.warning(
                                    "Batch download cleanup failed file_id={} error={}", file.id, type(exc).__name__
                                )

                    label = _download_label(file.file_name, f"file-{file.id}")
                    entry = label
                    counter = used_names.get(label, 0)
                    if counter:
                        stem, suffix = os.path.splitext(label)
                        while entry in used_names:
                            counter += 1
                            entry = f"{stem} ({counter}){suffix}"
                        used_names[label] = counter
                    used_names[entry] = 1
                    zf.write(source, arcname=entry)

            # ── 5. Upload ZIP to MinIO tmp bucket ────────────────────────────────
            minio_object_name = f"download/{zip_uuid}/{zip_name}"
            await minio_client.put_object_tmp(minio_object_name, zip_path, content_type="application/zip")
            share_url = await minio_client.get_share_link(
                minio_object_name,
                bucket=minio_client.tmp_bucket,
                clear_host=True,
                expire_days=7,
            )

        cls._audit_download(login_user, knowledge, len(db_files))
        return share_url

    @staticmethod
    def _audit_download(login_user, knowledge, count: int) -> None:
        from bisheng.api.services.audit_log import AuditLogService

        AuditLogService.record(
            operator_id=login_user.user_id,
            operator_name=login_user.user_name,
            system_id="knowledge",
            event_type="download_file",
            object_type="knowledge",
            object_id=str(knowledge.id),
            object_name=knowledge.name,
            note=f"来源=文档库；文件={count}；结果=成功",
        )

    # ──────────────────────────── Tags ───────────────────────────────────
    @classmethod
    async def get_knowledge_tags(
        cls,
        login_user: UserPayload,
        knowledge_id: int,
        keyword: str | None = None,
        page: int = 1,
        limit: int = 10,
    ) -> tuple[list[Tag], int]:
        await cls._get_readable_knowledge(login_user=login_user, knowledge_id=knowledge_id)
        keyword = keyword.strip() if keyword else None
        tags = await TagDao.asearch_tags(
            keyword=keyword,
            page=page,
            limit=limit,
            business_type=TagBusinessTypeEnum.KNOWLEDGE,
            business_id=str(knowledge_id),
        )
        total = await TagDao.acount_tags(
            keyword=keyword,
            business_type=TagBusinessTypeEnum.KNOWLEDGE,
            business_id=str(knowledge_id),
        )
        return tags, total

    @classmethod
    async def add_knowledge_tag(cls, login_user: UserPayload, knowledge_id: int, tag_name: str) -> Tag:
        await cls._get_writable_knowledge(login_user=login_user, knowledge_id=knowledge_id)

        existing_tags = await TagDao.get_tags_by_business(
            business_type=TagBusinessTypeEnum.KNOWLEDGE, business_id=str(knowledge_id), name=tag_name
        )
        if any(t.name == tag_name for t in existing_tags):
            raise KnowledgeTagExistError()

        new_tag = Tag(
            name=tag_name,
            user_id=login_user.user_id,
            business_type=TagBusinessTypeEnum.KNOWLEDGE,
            business_id=str(knowledge_id),
        )
        return await TagDao.ainsert_tag(new_tag)

    @classmethod
    async def update_knowledge_tag(cls, login_user: UserPayload, knowledge_id: int, tag_id: int, tag_name: str) -> Tag:
        await cls._get_writable_knowledge(login_user=login_user, knowledge_id=knowledge_id)

        tag = await TagDao.get_tag(tag_id)
        if not tag or tag.business_id != str(knowledge_id) or tag.business_type != TagBusinessTypeEnum.KNOWLEDGE:
            raise KnowledgeTagNotExistError()

        return await TagDao.aupdate_tag(tag_id, name=tag_name)

    @classmethod
    async def delete_knowledge_tag(cls, login_user: UserPayload, knowledge_id: int, tag_id: int):
        await cls._get_writable_knowledge(login_user=login_user, knowledge_id=knowledge_id)
        return await TagDao.delete_business_tag(
            tag_id, business_id=str(knowledge_id), business_type=TagBusinessTypeEnum.KNOWLEDGE
        )

    @classmethod
    async def update_file_tags(cls, login_user: UserPayload, knowledge_id: int, file_id: int, tag_ids: list[int]):
        """设置单文件的标签 (全量替换)"""
        tag_ids = cls._deduplicate_tag_ids(tag_ids)

        await cls._get_writable_knowledge(login_user=login_user, knowledge_id=knowledge_id)

        file_record = await KnowledgeFileDao.query_by_id(file_id)
        if not file_record or file_record.knowledge_id != knowledge_id:
            raise NotFoundError(msg="文档不存在")

        await cls._validate_knowledge_tag_ids(knowledge_id, tag_ids)

        resource_id = str(file_id)
        resource_type = ResourceTypeEnum.KNOWLEDGE_FILE
        await TagDao.aupdate_resource_tags(tag_ids, resource_id, resource_type, login_user.user_id)

    @classmethod
    async def batch_add_file_tags(
        cls,
        login_user: UserPayload,
        knowledge_id: int,
        file_ids: list[int],
        tag_ids: list[int],
        *,
        batch_application=None,
    ):
        """批量添加标签到文档"""
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if knowledge is not None and knowledge.type == KnowledgeTypeEnum.SPACE.value:
            if batch_application is None:
                raise RuntimeError("ordinary batch application is not configured")
            from bisheng.knowledge.domain.schemas.knowledge_batch import BatchCommand

            if not file_ids or not tag_ids:
                return
            await batch_application.aordinary(
                identity=login_user,
                space_id=knowledge_id,
                command=BatchCommand(
                    operation="tag", items=[{"id": ident, "type": "file"} for ident in file_ids], tag_ids=tag_ids
                ),
            )
            return
        tag_ids = cls._deduplicate_tag_ids(tag_ids)

        await cls._get_writable_knowledge(login_user=login_user, knowledge_id=knowledge_id)

        if not file_ids or not tag_ids:
            return

        await cls._validate_knowledge_tag_ids(knowledge_id, tag_ids)

        files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        valid_file_ids = [f.id for f in files if f.knowledge_id == knowledge_id]
        if not valid_file_ids:
            return

        resource_type = ResourceTypeEnum.KNOWLEDGE_FILE
        for file_id in valid_file_ids:
            await TagDao.add_tags(tag_ids, str(file_id), resource_type, login_user.user_id)

    @classmethod
    async def apply_tag_pre_filter(cls, tag_ids: list[int], knowledge_id: int) -> list[str] | None:
        """
        根据标签 ID 获取 document_id (知识库文件的 file_id 的字符串列表)，用于传入向量检索的 filter_expr。
        返回 None 表示无需过滤（未指定标签）。
        返回 [] 表示指定了标签但没有找到任何文件（检索应返回空）。
        """
        if not tag_ids:
            return None

        links = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.KNOWLEDGE_FILE)

        # We need the resource IDs from links, but we must verify they belong to knowledge_id
        # To avoid extra DB queries, if we assume tags are already scoped to knowledge_id,
        # we can just return the resource_ids. But to be safe, let's filter valid file ids.
        if not links:
            return []

        resource_ids = list({link.resource_id for link in links})

        # Verify the resources actually belong to this knowledge base
        file_ids = [int(rid) for rid in resource_ids if rid.isdigit()]
        if not file_ids:
            return []

        files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        valid_file_ids = [str(f.id) for f in files if f.knowledge_id == knowledge_id]

        return valid_file_ids
