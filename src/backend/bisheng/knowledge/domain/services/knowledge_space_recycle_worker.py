"""Durable recycle execution. Broker messages only wake persisted work."""

from datetime import timedelta

from loguru import logger
from sqlalchemy import delete, exists, update
from sqlmodel import col, select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.core.ai import FakeEmbeddings
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.tag import TagLink
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeState
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleEntry as Entry,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleIndexState as IndexState,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleMember as Member,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    RecycleState,
)
from bisheng.knowledge.domain.models.knowledge_space_upload_stage import KnowledgeSpaceUploadStage
from bisheng.knowledge.domain.parse_eta_types import supports_parse_eta
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
from bisheng.knowledge.domain.services.knowledge_space_recycle_index import (
    MilvusRecycleWriteUncertain,
    RecycleIndexWriteBlocked,
    count_milvus_chunks,
    index_file_lock,
    index_space_rebuild_lock,
    milvus_visibility_confirmed,
    set_recycled,
)
from bisheng.knowledge.domain.services.knowledge_space_recycle_service import (
    audit_entry,
    dispatch_recycle,
    next_purge_day,
    original_parent_block,
    publish_trash,
    utc_now,
)

INDEX_BATCH = 30
QUEUE_TIMEOUT = timedelta(minutes=30)


async def _entry(session, tenant_id, entry_id, *, lock=False):
    query = select(Entry).where(Entry.tenant_id == tenant_id, Entry.id == entry_id)
    return (await session.exec(query.with_for_update() if lock else query)).first()


def _clear_inflight(state):
    state.inflight_version = None
    state.inflight_hidden = None
    state.inflight_count = None
    state.inflight_since = None


async def _ack_index(tenant_id: int, file_id: int, version: int, *, succeeded: bool):
    async with get_async_db_session() as session:
        async with session.begin():
            state = await session.get(IndexState, (tenant_id, file_id), with_for_update=True)
            if state is None or state.inflight_version != version:
                return
            if succeeded:
                state.applied_version = max(state.applied_version, version)
            _clear_inflight(state)
            session.add(state)


async def sync_file_index(tenant_id: int, space: Knowledge, file_id: int) -> bool:
    async with index_file_lock(space, file_id):
        async with get_async_db_session() as session:
            if await repo.space_is_deleting(session, tenant_id, space.id):
                return False
            current_space = await repo.get_space(session, tenant_id, space.id)
            if current_space is None:
                return False
            state = await session.get(IndexState, (tenant_id, file_id))
            if state is None or state.applied_version == state.version:
                return False
            prior = state.inflight_version
            if prior is not None:
                confirmed = state.inflight_count is not None and await milvus_visibility_confirmed(
                    space, file_id, bool(state.inflight_hidden), prior, state.inflight_count,
                )
                if not confirmed:
                    raise RuntimeError(f"Previous index write for file {file_id} has an unknown result")
                # If a crash occurred after the Milvus write, ES can be verified or
                # repaired independently by the adapter before completing any newer version.
                await set_recycled(space, file_id, bool(state.inflight_hidden), prior)
                await _ack_index(tenant_id, file_id, prior, succeeded=True)
            if current_space.state == KnowledgeState.REBUILDING.value:
                return False

        expected_count = await count_milvus_chunks(space, file_id)
        async with get_async_db_session() as session:
            async with session.begin():
                current_space = await repo.get_space(session, tenant_id, space.id, lock=True)
                if (
                    current_space is None or current_space.state == KnowledgeState.REBUILDING.value
                    or await repo.space_is_deleting(session, tenant_id, space.id)
                ):
                    return False
                state = await session.get(IndexState, (tenant_id, file_id), with_for_update=True)
                if state is None or state.applied_version == state.version:
                    return False
                version, hidden = state.version, state.desired_hidden
                state.inflight_version, state.inflight_hidden = version, hidden
                state.inflight_count, state.inflight_since = expected_count, utc_now()
                session.add(state)
        try:
            await set_recycled(space, file_id, hidden, version)
        except MilvusRecycleWriteUncertain:
            # A timed-out remote command is not fenced by a new Celery delivery.
            # Keep the durable attempt and its temporary search exclusion.
            raise
        except Exception:
            await _ack_index(tenant_id, file_id, version, succeeded=False)
            raise
        await _ack_index(tenant_id, file_id, version, succeeded=True)
        return True


async def _pending_for_entry(session, entry: Entry) -> list[int]:
    query = (
        select(IndexState.resource_id)
        .join(Member, and_member_index())
        .where(Member.tenant_id == entry.tenant_id, Member.entry_id == entry.id,
               IndexState.version != IndexState.applied_version)
        .order_by(col(IndexState.resource_id)).limit(INDEX_BATCH)
    )
    return list((await session.exec(query)).all())


def and_member_index():
    return (col(Member.tenant_id) == col(IndexState.tenant_id)) & (col(Member.resource_id) == col(IndexState.resource_id))


async def _finish_approval(session, request_id, success, message=None):
    if request_id is not None:
        from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import finish_recycle_approval

        await finish_recycle_approval(request_id, succeeded=success, error_message=message, session=session)


def _trash_approval_id(entry: Entry) -> int | None:
    prefix = "approval:trash:"
    if entry.operation_key.startswith(prefix):
        return int(entry.operation_key.removeprefix(prefix))
    return None


async def _commit_queued_trash(tenant_id: int, space_id: int, entry_id: int) -> None:
    async with get_async_db_session() as session:
        async with session.begin():
            await repo.get_space(session, tenant_id, space_id, lock=True)
            entry = await _entry(session, tenant_id, entry_id, lock=True)
            if entry is None or entry.state != RecycleState.DELETING:
                return
            if await repo.space_is_deleting(session, tenant_id, space_id) or utc_now() - entry.created_at > QUEUE_TIMEOUT:
                entry.state = RecycleState.DELETE_FAILED
                entry.error_message = "The recycle operation is no longer available."
                await repo.release_members(session, entry)
                outcome = False
            else:
                await publish_trash(session, entry, source=entry.operation_source)
                outcome = True
            await _finish_approval(session, _trash_approval_id(entry), outcome, entry.error_message)


async def _finish_restore(tenant_id: int, space_id: int, entry_id: int) -> None:
    outcome = None
    resume = []
    async with get_async_db_session() as session:
        async with session.begin():
            await repo.get_space(session, tenant_id, space_id, lock=True)
            entry = await _entry(session, tenant_id, entry_id, lock=True)
            if entry is None or entry.state != RecycleState.RESTORING:
                return
            request_id = entry.restore_request_id
            parent_id = entry.original_parent_id
            parent = await session.get(KnowledgeFile, parent_id) if parent_id is not None else None
            locked_parent = parent_id is not None and (await session.exec(
                repo.member_query(tenant_id, space_id).where(Member.resource_id == parent_id),
            )).first() is not None
            deleting_space = await repo.space_is_deleting(session, tenant_id, space_id)
            blocker = original_parent_block(entry, parent, locked_parent)
            if not blocker and await repo.restore_name_conflicts(session, tenant_id, entry, parent):
                blocker = "original_name_conflict"
            expired_operation = entry.operation_at and utc_now() - entry.operation_at > QUEUE_TIMEOUT
            if blocker or deleting_space or expired_operation:
                # Pending exclusion stays active as the attempted visible
                # version is reversed. Ordinary lists continue to hide it.
                entry.state = RecycleState.TRASHED
                entry.error_message = blocker or "Restore could not be completed."
                await repo.set_index_goal(session, entry, hidden=True)
                outcome = False
            elif not await _pending_for_entry(session, entry):
                members = await repo.entry_members(session, entry)
                file_ids = [member.resource_id for member in members if member.file_type == FileType.FILE.value]
                if file_ids:
                    rows = (await session.exec(repo.file_rows(tenant_id, space_id).where(
                        col(KnowledgeFile.id).in_(file_ids),
                        col(KnowledgeFile.status).in_((KnowledgeFileStatus.PROCESSING, KnowledgeFileStatus.WAITING)),
                    ))).all()
                    for row in rows:
                        row.status = KnowledgeFileStatus.WAITING.value
                        session.add(row)
                        resume.append((row.user_id, row.id, row.file_name))
                entry.state = RecycleState.RESTORED
                await repo.release_members(session, entry)
                audit_entry(session, entry, "restore", entry.requested_by, entry.operation_source)
                outcome = True
            if outcome is not None:
                await _finish_approval(session, request_id, outcome, entry.error_message)
    if resume:
        from bisheng.worker.knowledge.scheduler import enqueue_or_dispatch

        for user_id, file_id, name in resume:
            pdf_tracking = {"track_pdf": True, "reuse_pdf_page_count": True} if supports_parse_eta(name) else {}
            enqueue_or_dispatch(
                user_id=user_id,
                file_id=file_id,
                file_name=name,
                preview_cache_key=None,
                callback_url=None,
                idempotency_key=f"recycle-restore:{entry_id}:{file_id}",
                **pdf_tracking,
            )


async def _delete_file_index(space: Knowledge, file_id: int) -> None:
    index_name = space.index_name or space.collection_name
    if index_name:
        es = KnowledgeRag.init_es_vectorstore(index_name)
        async with es.client as client:
            if await client.indices.exists(index=index_name):
                query = {"term": {"metadata.document_id": file_id}}
                response = await client.delete_by_query(index=index_name, query=query, refresh=True)
                if response.get("failures") or (await client.count(index=index_name, query=query))["count"]:
                    raise RuntimeError("Elasticsearch recycle purge did not remove all file segments")
    if space.collection_name:
        milvus = await KnowledgeRag.init_knowledge_milvus_vectorstore(
            0, knowledge=space, embeddings=FakeEmbeddings(),
        )
        if milvus.col is not None:
            await milvus.aclient.delete(collection_name=space.collection_name, filter=f"document_id == {file_id}")
            if await count_milvus_chunks(space, file_id):
                raise RuntimeError("Milvus recycle purge did not remove all file segments")


async def _remove_objects(names: set[str], *, temporary=False):
    storage = await get_minio_storage()
    bucket = storage.tmp_bucket if temporary else storage.bucket
    for name in sorted(names):
        await storage.remove_object(bucket_name=bucket, object_name=name)
        if await storage.object_exists(bucket_name=bucket, object_name=name):
            raise RuntimeError("Recycle purge could not verify object deletion")


def _objects(row: KnowledgeFile) -> set[str]:
    return {str(value) for value in (row.object_name, row.preview_file_object_name, row.bbox_object_name,
                                    row.thumbnails, row.id if row.file_type == FileType.FILE.value else None)
            if value}


async def _clean_formal_rows(session, tenant_id, space_id, ids):
    if not ids:
        return
    file_ids = (await session.exec(select(KnowledgeFile.id).where(
        KnowledgeFile.tenant_id == tenant_id, KnowledgeFile.knowledge_id == space_id,
        col(KnowledgeFile.id).in_(ids),
    ))).all()
    if not file_ids:
        return
    versions = (await session.exec(select(KnowledgeDocumentVersion).join(
        KnowledgeDocument, col(KnowledgeDocumentVersion.document_id) == col(KnowledgeDocument.id),
    ).where(
        KnowledgeDocument.knowledge_id == space_id,
        col(KnowledgeDocumentVersion.knowledge_file_id).in_(file_ids),
    ))).all()
    document_ids = {version.document_id for version in versions}
    version_ids = [version.id for version in versions]
    if version_ids:
        document_scope = (KnowledgeDocument.knowledge_id == space_id, col(KnowledgeDocument.id).in_(document_ids))
        await session.exec(update(KnowledgeDocument).where(
            *document_scope, col(KnowledgeDocument.primary_version_id).in_(version_ids),
        ).values(primary_version_id=None))
        await session.exec(delete(KnowledgeDocumentVersion).where(col(KnowledgeDocumentVersion.id).in_(version_ids)))
        # No document instances are reused here. Avoid implicit multi-row RETURNING INTO on DM8.
        await session.exec(delete(KnowledgeDocument).where(
            *document_scope,
            ~exists(select(KnowledgeDocumentVersion.id).where(
                KnowledgeDocumentVersion.document_id == KnowledgeDocument.id,
            )).correlate(KnowledgeDocument),
        ).execution_options(synchronize_session=False))
    await session.exec(delete(TagLink).where(
        TagLink.tenant_id == tenant_id, TagLink.resource_type == ResourceTypeEnum.SPACE_FILE.value,
        col(TagLink.resource_id).in_([str(resource_id) for resource_id in file_ids]),
    ))
    await session.exec(delete(KnowledgeFile).where(
        KnowledgeFile.tenant_id == tenant_id, KnowledgeFile.knowledge_id == space_id,
        col(KnowledgeFile.id).in_(file_ids),
    ))
    await session.exec(delete(IndexState).where(
        IndexState.tenant_id == tenant_id, IndexState.space_id == space_id,
        col(IndexState.resource_id).in_(file_ids),
    ))


async def _purge_entry(tenant_id: int, space: Knowledge, entry_id: int) -> None:
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    async with get_async_db_session() as session:
        entry = await _entry(session, tenant_id, entry_id)
        if entry is None or entry.state != RecycleState.PURGING or await repo.space_is_deleting(session, tenant_id, space.id):
            return
        members = await repo.entry_members(session, entry)
        ids = [member.resource_id for member in members]
        rows = (await session.exec(repo.file_rows(tenant_id, space.id).where(col(KnowledgeFile.id).in_(ids)))).all()
    actor = UserPayload(user_id=entry.requested_by or entry.deleter_id, user_name=entry.deleter_name, tenant_id=tenant_id)
    owner = KnowledgeSpaceService(request=None, login_user=actor)
    resource_types = [("folder" if member.file_type == FileType.DIR.value else "knowledge_file", member.resource_id)
                      for member in members]
    permission_records = await owner._load_resource_permission_records(resource_types)
    for row in rows:
        async with index_file_lock(space, row.id):
            async with get_async_db_session() as session:
                live_file = await _drain_file_write(session, tenant_id, space, row.id)
            if row.file_type == FileType.FILE.value:
                await _delete_file_index(space, row.id)
            await _remove_objects(_objects(live_file or row))
    await owner._project_resource_deletes(permission_records)
    async with get_async_db_session() as session:
        async with session.begin():
            await repo.get_space(session, tenant_id, space.id, lock=True)
            entry = await _entry(session, tenant_id, entry_id, lock=True)
            if entry is None or entry.state != RecycleState.PURGING:
                return
            await _clean_formal_rows(session, tenant_id, space.id, ids)
            await repo.release_members(session, entry)
            entry.state = RecycleState.PURGED
            entry.error_message = None
            entry.next_attempt_at = None
            audit_entry(session, entry, "purge", entry.requested_by or 0, entry.operation_source)
    if resource_types:
        owner._dispatch_knowledge_chat_rehome(source_space_id=space.id, resources=resource_types, reason="delete")


async def _purge_space(tenant_id: int, space: Knowledge, entry_id: int) -> None:
    from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import cancel_space_restore_requests
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    async with get_async_db_session() as session:
        entry = await _entry(session, tenant_id, entry_id)
        if entry is None or entry.state != RecycleState.SPACE_PURGING:
            return
        rows = (await session.exec(repo.file_rows(tenant_id, space.id))).all()
        staged = (await session.exec(select(KnowledgeSpaceUploadStage).where(
            KnowledgeSpaceUploadStage.tenant_id == tenant_id, KnowledgeSpaceUploadStage.space_id == space.id,
        ))).all()
    await cancel_space_restore_requests(space.id, operator_id=entry.deleter_id, operator_name=entry.deleter_name)
    for row in rows:
        # Existing writers drain while the durable space marker stops all new writes.
        async with index_file_lock(space, row.id):
            async with get_async_db_session() as session:
                live_file = await _drain_file_write(session, tenant_id, space, row.id)
            await _remove_objects(_objects(live_file or row))
    for stage in staged:
        await _remove_objects({stage.object_name})
        await _remove_objects({stage.object_name}, temporary=True)
    index_name = space.index_name or space.collection_name
    if index_name:
        es = KnowledgeRag.init_es_vectorstore(index_name)
        async with es.client as client:
            if await client.indices.exists(index=index_name):
                await client.indices.delete(index=index_name)
                if await client.indices.exists(index=index_name):
                    raise RuntimeError("Space Elasticsearch index remains after deletion")
    if space.collection_name:
        milvus = await KnowledgeRag.init_knowledge_milvus_vectorstore(0, knowledge=space, embeddings=FakeEmbeddings())
        if await milvus.aclient.has_collection(collection_name=space.collection_name):
            await milvus.aclient.drop_collection(collection_name=space.collection_name)
            if await milvus.aclient.has_collection(collection_name=space.collection_name):
                raise RuntimeError("Space Milvus collection remains after deletion")
    actor = UserPayload(user_id=entry.deleter_id, user_name=entry.deleter_name, tenant_id=tenant_id)
    owner = KnowledgeSpaceService(request=None, login_user=actor)
    await owner.finish_recycle_space_delete(space)
    async with get_async_db_session() as session:
        async with session.begin():
            await repo.get_space(session, tenant_id, space.id, lock=True)
            current_ids = (await session.exec(
                select(KnowledgeFile.id).where(KnowledgeFile.tenant_id == tenant_id, KnowledgeFile.knowledge_id == space.id),
            )).all()
            current_stage_ids = (await session.exec(select(KnowledgeSpaceUploadStage.id).where(
                KnowledgeSpaceUploadStage.tenant_id == tenant_id, KnowledgeSpaceUploadStage.space_id == space.id,
            ))).all()
            if set(current_ids) - {row.id for row in rows} or set(current_stage_ids) - {stage.id for stage in staged}:
                raise RuntimeError("Additional files appeared during space deletion")
            audit_entry(session, entry, "space_delete", entry.deleter_id, entry.operation_source)
            ids = [row.id for row in rows]
            for offset in range(0, len(ids), 500):
                await _clean_formal_rows(session, tenant_id, space.id, ids[offset:offset + 500])
            for table in (KnowledgeSpaceUploadStage, Member, IndexState, Entry):
                await session.exec(delete(table).where(table.tenant_id == tenant_id, table.space_id == space.id))
            await session.exec(delete(Knowledge).where(Knowledge.tenant_id == tenant_id, Knowledge.id == space.id))


async def _drain_file_write(session, tenant_id: int, space: Knowledge, file_id: int):
    async with session.begin():
        live_file = await session.get(KnowledgeFile, file_id)
        state = await session.get(IndexState, (tenant_id, file_id), with_for_update=True)
        if state and state.inflight_version is not None:
            if not await milvus_visibility_confirmed(
                space, file_id, bool(state.inflight_hidden), state.inflight_version, state.inflight_count,
            ):
                raise RuntimeError("A pending index write must be reconciled before purge")
            _clear_inflight(state)
    return live_file


async def process_entry(tenant_id: int, entry_id: int) -> None:
    async with get_async_db_session() as session:
        entry = await _entry(session, tenant_id, entry_id)
        if entry is None:
            return
        space = await repo.get_space(session, tenant_id, entry.space_id)
        if space is None:
            return
    try:
        # Recycle entry IDs use the negative range of the shared lock namespace.
        async with index_file_lock(space, -entry_id):
            if entry.state == RecycleState.SPACE_PURGING:
                async with index_space_rebuild_lock(space):
                    await _purge_space(tenant_id, space, entry_id)
                return
            if entry.state == RecycleState.PURGING:
                await _purge_entry(tenant_id, space, entry_id)
                return
            if entry.state == RecycleState.DELETING:
                await _commit_queued_trash(tenant_id, space.id, entry_id)
            if entry.state == RecycleState.RESTORING:
                await _finish_restore(tenant_id, space.id, entry_id)
            async with get_async_db_session() as session:
                entry = await _entry(session, tenant_id, entry_id)
                if entry is None:
                    return
                file_ids = await _pending_for_entry(session, entry)
            progress = 0
            for file_id in file_ids:
                try:
                    progress += int(await sync_file_index(tenant_id, space, file_id))
                except RecycleIndexWriteBlocked:
                    continue
                except Exception:
                    logger.exception("Recycle index sync failed file_id={}", file_id)
            if progress and entry.state == RecycleState.RESTORING:
                async with get_async_db_session() as session, session.begin():
                    current = await _entry(session, tenant_id, entry_id, lock=True)
                    if current is not None and current.state == RecycleState.RESTORING:
                        current.operation_at = utc_now()
            if entry.state == RecycleState.RESTORING:
                await _finish_restore(tenant_id, space.id, entry_id)
            if progress and len(file_ids) == INDEX_BATCH:
                dispatch_recycle(tenant_id, entry_id, countdown=2)
    except RecycleIndexWriteBlocked:
        return
    except Exception as error:
        logger.exception("Recycle cleanup did not finish for entry {}", entry_id)
        async with get_async_db_session() as session:
            async with session.begin():
                current = await _entry(session, tenant_id, entry_id, lock=True)
                if current and current.state in (RecycleState.PURGING, RecycleState.SPACE_PURGING):
                    current.error_message = type(error).__name__
                    now = utc_now()
                    current.next_attempt_at = (
                        next_purge_day(now) if current.operation_source == "SYSTEM" else now + timedelta(minutes=5)
                    )
                    if current.state == RecycleState.PURGING:
                        current.state = RecycleState.PURGE_FAILED
