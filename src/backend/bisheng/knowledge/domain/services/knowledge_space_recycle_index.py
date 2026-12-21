"""Apply recycle visibility to both search indexes without re-embedding chunks."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager

from langchain_core.documents import Document
from sqlmodel import col, select

from bisheng.common.constants.vectorstore_metadata import RECYCLE_INDEX_METADATA_KEY
from bisheng.common.errcode.knowledge_space import SpaceFileChangeConflictError
from bisheng.core.ai import FakeEmbeddings
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleIndexState
from bisheng.utils.async_utils import run_async_safe

_ES_HIDDEN = "metadata.is_trashed"
_ES_VERSION = "metadata.recycle_visibility_version"
_MILVUS_METADATA = f'user_metadata["{RECYCLE_INDEX_METADATA_KEY}"]'
_MILVUS_HIDDEN = f'{_MILVUS_METADATA}["is_trashed"]'
_MILVUS_VERSION = f'{_MILVUS_METADATA}["version"]'
_BATCH_SIZE = 128
_RPC_TIMEOUT = 30


class MilvusRecycleWriteUncertain(RuntimeError):
    """A write was dispatched without an exact acknowledgment."""

    def __init__(self, message: str, *, expected_count: int):
        super().__init__(message)
        self.expected_count = expected_count


class RecycleIndexWriteBlocked(SpaceFileChangeConflictError):
    """A concurrent file writer or recycle operation holds the write guard."""


class IndexFileLockBusy(RecycleIndexWriteBlocked):
    """Another writer currently holds the shared index lock."""


async def ensure_index_writable(knowledge: Knowledge, file_id: int) -> None:
    if getattr(knowledge, "type", None) != KnowledgeTypeEnum.SPACE.value:
        return
    from bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository import is_recycle_locked

    if await is_recycle_locked(tenant_id=int(knowledge.tenant_id), space_id=int(knowledge.id), resource_id=int(file_id)):
        raise RecycleIndexWriteBlocked()


def ensure_index_writable_sync(knowledge: Knowledge, file_id: int) -> None:
    if getattr(knowledge, "type", None) == KnowledgeTypeEnum.SPACE.value:
        run_async_safe(ensure_index_writable(knowledge, file_id))


def ensure_space_index_writable_sync(knowledge: Knowledge) -> None:
    if getattr(knowledge, "type", None) != KnowledgeTypeEnum.SPACE.value:
        return
    from bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository import space_is_deleting

    async def check() -> None:
        async with get_async_db_session() as session:
            if await space_is_deleting(session, int(knowledge.tenant_id), int(knowledge.id)):
                raise RecycleIndexWriteBlocked()

    run_async_safe(check())


def ensure_space_rebuild_ready_sync(knowledge: Knowledge) -> None:
    """Keep collection replacement away from an unacknowledged Milvus write."""
    async def check() -> None:
        state = KnowledgeSpaceRecycleIndexState
        query = select(state.resource_id).where(
            state.tenant_id == knowledge.tenant_id,
            state.space_id == knowledge.id,
            col(state.inflight_version).is_not(None),
        ).limit(1)
        async with get_async_db_session() as session:
            if (await session.exec(query)).first() is not None:
                raise IndexFileLockBusy()

    run_async_safe(check())


def prepare_index_documents(knowledge: Knowledge, file_id: int, documents: list[Document]) -> None:
    """Fence parsing immediately before publication and stamp any restored chunks."""
    async def current_version() -> int:
        await ensure_index_writable(knowledge, file_id)
        async with get_async_db_session() as session:
            state = await session.get(KnowledgeSpaceRecycleIndexState, (knowledge.tenant_id, file_id))
            if state is None:
                return 0
            if state.desired_hidden or state.version != state.applied_version:
                raise RecycleIndexWriteBlocked()
            return state.version

    version = run_async_safe(current_version())
    if not version:
        return
    for document in documents:
        metadata = dict(document.metadata.get("user_metadata") or {})
        metadata[RECYCLE_INDEX_METADATA_KEY] = {"is_trashed": False, "version": version}
        document.metadata["user_metadata"] = metadata


def _acquire_index_lock(key: str):
    from bisheng.common.services.config_service import settings
    from bisheng.worker.knowledge.scheduler import FileScheduler, start_parse_heartbeat

    scheduler = FileScheduler()
    config = settings.knowledge_file_worker.fair_scheduler
    token = scheduler.acquire_parse_lock(file_id=key, ttl_seconds=config.parse_lock_ttl_seconds, owner="index")
    if token is None:
        raise IndexFileLockBusy()
    try:
        stop = start_parse_heartbeat(scheduler, file_id=key, token=token, conf=config)
    except Exception:
        scheduler.release_parse_lock(file_id=key, token=token)
        raise

    def release() -> None:
        try:
            stop()
        finally:
            scheduler.release_parse_lock(file_id=key, token=token)

    return release


@contextmanager
def _sync_index_lock(knowledge: Knowledge, key: str):
    if getattr(knowledge, "type", None) != KnowledgeTypeEnum.SPACE.value:
        yield
        return
    release = _acquire_index_lock(key)
    try:
        yield
    finally:
        release()


@asynccontextmanager
async def _async_index_lock(knowledge: Knowledge, key: str):
    if getattr(knowledge, "type", None) != KnowledgeTypeEnum.SPACE.value:
        yield
        return
    acquiring = asyncio.create_task(asyncio.to_thread(_acquire_index_lock, key))
    try:
        release = await asyncio.shield(acquiring)
    except asyncio.CancelledError:
        result, = await asyncio.gather(acquiring, return_exceptions=True)
        if callable(result):
            await asyncio.to_thread(result)
        raise
    try:
        yield
    finally:
        await asyncio.to_thread(release)


def index_file_lock_sync(knowledge: Knowledge, file_id: int):
    return _sync_index_lock(knowledge, str(file_id))


def index_file_lock(knowledge: Knowledge, file_id: int):
    """Acquire the index writer lock, including for already-recycled files."""
    return _async_index_lock(knowledge, str(file_id))


def index_space_rebuild_lock_sync(knowledge: Knowledge):
    return _sync_index_lock(knowledge, f"space-rebuild:{knowledge.id}")


def index_space_rebuild_lock(knowledge: Knowledge):
    """Serialize destructive whole-space operations without blocking ordinary file writers."""
    return _async_index_lock(knowledge, f"space-rebuild:{knowledge.id}")


@contextmanager
def protected_index_file(knowledge: Knowledge, file_id: int):
    """Protect synchronous active-file changes against a concurrent recycle."""
    with index_file_lock_sync(knowledge, file_id):
        ensure_index_writable_sync(knowledge, file_id)
        yield


@asynccontextmanager
async def protected_index_file_async(knowledge: Knowledge, file_id: int):
    """Protect active-file metadata writes against a concurrent recycle."""
    async with index_file_lock(knowledge, file_id):
        await ensure_index_writable(knowledge, file_id)
        yield


def recycle_index_conditions() -> tuple[str, list[dict]]:
    """Filters shared by knowledge-space recall, including pre-feature rows."""
    milvus = f"(user_metadata is null or not exists {_MILVUS_HIDDEN} or {_MILVUS_HIDDEN} == false)"
    return milvus, [{"bool": {"must_not": [{"term": {_ES_HIDDEN: True}}]}}]


def milvus_metadata_from_es(source: dict) -> dict:
    """Copy ES metadata to Milvus without inferring extra collection fields."""
    metadata = dict(source)
    metadata.pop("pk", None)
    version = metadata.pop("recycle_visibility_version", None)
    hidden = metadata.pop("is_trashed", None)
    if version is not None:
        user_metadata = dict(metadata.get("user_metadata") or {})
        user_metadata[RECYCLE_INDEX_METADATA_KEY] = {"is_trashed": hidden is True, "version": version}
        metadata["user_metadata"] = user_metadata
    return metadata


def _milvus_expected(file_id: int, hidden: bool, version: int) -> str:
    return (
        f"document_id == {file_id} and {_MILVUS_VERSION} == {version} "
        f"and {_MILVUS_HIDDEN} == {str(hidden).lower()}"
    )


def _milvus_count(collection, expr: str) -> int:
    rows = collection.query(
        expr=expr,
        output_fields=["count(*)"],
        consistency_level="Strong",
        timeout=_RPC_TIMEOUT,
    )
    return int(rows[0]["count(*)"])


def _set_milvus_visibility(collection, *, file_id: int, hidden: bool, version: int) -> None:
    file_expr = f"document_id == {file_id}"
    expected_count = _milvus_count(collection, file_expr)
    fields = [field.name for field in collection.schema.fields]
    iterator = collection.query_iterator(
        expr=file_expr,
        output_fields=fields,
        batch_size=_BATCH_SIZE,
        consistency_level="Strong",
        timeout=_RPC_TIMEOUT,
    )
    try:
        while batch := iterator.next():
            changed = []
            for row in batch:
                metadata = dict(row.get("user_metadata") or {})
                previous = metadata.get(RECYCLE_INDEX_METADATA_KEY)
                if isinstance(previous, dict):
                    if int(previous.get("version") or 0) > version:
                        raise RuntimeError("Milvus already contains a newer visibility version")
                    if previous.get("version") == version and previous.get("is_trashed") is hidden:
                        continue
                metadata[RECYCLE_INDEX_METADATA_KEY] = {"is_trashed": hidden, "version": version}
                changed.append({**row, "user_metadata": metadata})
            if not changed:
                continue
            try:
                result = collection.upsert(changed, timeout=_RPC_TIMEOUT)
            except Exception as exc:
                # AutoID upserts can allocate replacement PKs. Blindly replaying
                # a timed-out write against the old IDs could duplicate a chunk.
                raise MilvusRecycleWriteUncertain(
                    "Milvus visibility upsert did not acknowledge", expected_count=expected_count,
                ) from exc
            if result.upsert_count != len(changed):
                raise MilvusRecycleWriteUncertain(
                    "Milvus visibility upsert acknowledged an incomplete batch", expected_count=expected_count,
                )
    finally:
        iterator.close()

    if not _milvus_visibility_confirmed(
        collection, file_id=file_id, hidden=hidden, version=version, expected=expected_count,
    ):
        raise RuntimeError("Milvus visibility verification did not observe all chunks at the requested version")


def _milvus_visibility_confirmed(
    collection, *, file_id: int, hidden: bool, version: int, expected: int | None = None,
) -> bool:
    actual = _milvus_count(collection, f"document_id == {file_id}")
    if expected is not None and actual != expected:
        return False
    return _milvus_count(collection, _milvus_expected(file_id, hidden, version)) == actual


async def _set_es_visibility(client, *, index_name: str, file_id: int, hidden: bool, version: int) -> None:
    if not await client.indices.exists(index=index_name):
        return
    file_query = {"term": {"metadata.document_id": file_id}}
    result = await client.update_by_query(
        index=index_name,
        query=file_query,
        script={
            "lang": "painless",
            "source": """
                def metadata = ctx._source.metadata;
                def previous = metadata.recycle_visibility_version;
                def parsed = metadata.user_metadata == null ? null : metadata.user_metadata[params.system_key];
                if (parsed instanceof Map && parsed.version instanceof Number &&
                    (previous == null || parsed.version > previous)) {
                    previous = parsed.version;
                }
                if (previous != null && previous > params.version) {
                    ctx.op = 'noop';
                } else {
                    metadata.is_trashed = params.hidden;
                    metadata.recycle_visibility_version = params.version;
                }
            """,
            "params": {"hidden": hidden, "version": version, "system_key": RECYCLE_INDEX_METADATA_KEY},
        },
        refresh=True,
        conflicts="proceed",
        wait_for_completion=True,
    )
    if result.get("failures") or result.get("timed_out"):
        raise RuntimeError("Elasticsearch visibility update failed")
    # Verify shard coverage; a successful HTTP status can still be partial.
    exact = {
        "bool": {"filter": [file_query, {"term": {_ES_HIDDEN: hidden}}, {"term": {_ES_VERSION: version}}]}
    }
    total = await client.count(index=index_name, query=file_query)
    confirmed = await client.count(index=index_name, query=exact)
    if (
        total.get("_shards", {}).get("failed")
        or confirmed.get("_shards", {}).get("failed")
        or confirmed["count"] != total["count"]
    ):
        raise RuntimeError("Elasticsearch visibility verification did not observe all chunks at the requested version")


def _milvus_collection(knowledge: Knowledge):
    if not knowledge.collection_name:
        return None
    vector_store = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
        0, knowledge=knowledge, embeddings=FakeEmbeddings(),
    )
    return vector_store.col


def _sync_milvus_visibility(knowledge: Knowledge, file_id: int, hidden: bool, version: int) -> None:
    collection = _milvus_collection(knowledge)
    if collection is not None:
        _set_milvus_visibility(collection, file_id=file_id, hidden=hidden, version=version)


async def count_milvus_chunks(knowledge: Knowledge, file_id: int) -> int:
    collection = await asyncio.to_thread(_milvus_collection, knowledge)
    if collection is None:
        return 0
    return await asyncio.to_thread(_milvus_count, collection, f"document_id == {int(file_id)}")


async def milvus_visibility_confirmed(
    knowledge: Knowledge, file_id: int, hidden: bool, version: int, expected_count: int,
) -> bool:
    """Read back the attempted target after an uncertain Milvus write."""
    collection = await asyncio.to_thread(_milvus_collection, knowledge)
    if collection is None:
        return expected_count == 0
    return await asyncio.to_thread(
        _milvus_visibility_confirmed, collection, file_id=file_id, hidden=hidden, version=version, expected=expected_count,
    )


async def set_recycled(knowledge: Knowledge, file_id: int, hidden: bool, version: int) -> None:
    """Confirm both materialized states while the caller holds the file write lock."""
    file_id, version = int(file_id), int(version)
    if file_id <= 0 or version <= 0:
        raise ValueError("Recycle visibility requires a positive file ID and version")
    index_name = knowledge.index_name or knowledge.collection_name
    if index_name:
        store = KnowledgeRag.init_es_vectorstore(index_name)
        # This adapter creates the client for one operation.
        async with store.client:
            await _set_es_visibility(store.client, index_name=index_name, file_id=file_id, hidden=hidden, version=version)
    write = asyncio.create_task(asyncio.to_thread(_sync_milvus_visibility, knowledge, file_id, hidden, version))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        # The blocking Milvus write still owns this file until its RPC finishes.
        await asyncio.gather(write, return_exceptions=True)
        raise
