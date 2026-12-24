import json

from langchain_elasticsearch import ElasticsearchStore
from loguru import logger
from pymilvus import Collection, MilvusException

from bisheng.api.services.knowledge_imp import (
    KnowledgeUtils,
    delete_knowledge_file_vectors,
    delete_vector_files,
    process_file_task,
)
from bisheng.api.v1.schemas import FileProcessBase
from bisheng.common.errcode.knowledge import KnowledgeFileFailedError
from bisheng.core.ai import FakeEmbeddings
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeDao, KnowledgeState, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import (
    OPEN_API_UPLOAD_KEY,
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
)
from bisheng.knowledge.domain.parse_eta_types import supports_parse_eta
from bisheng.knowledge.domain.services.knowledge_file_parse_eta_service import observe_pdf_parse, record_pdf_parse_enqueue
from bisheng.knowledge.domain.services.knowledge_space_recycle_index import (
    IndexFileLockBusy,
    RecycleIndexWriteBlocked,
    ensure_index_writable_sync,
)
from bisheng.utils import generate_uuid
from bisheng.worker.main import bisheng_celery
from bisheng_langchain.vectorstores import Milvus


@bisheng_celery.task(acks_late=True)
def file_copy_celery(param: json) -> str:
    """Copy a Knowledge Base file to another Knowledge Base
    1. mysqlCopy of
    2. Copying Files
    3. Replication of vectors
    """

    source_knowledge_id = param.get("source_knowledge_id")
    target_id = param.get("target_id")
    login_user_id = param.get("login_user_id")
    logger.info(
        "file_copy_celery start source_id={} target_id={}",
        source_knowledge_id,
        target_id,
    )
    page_size = 20
    page_num = 1
    source_knowledge = KnowledgeDao.query_by_id(source_knowledge_id)
    target_knowledge = KnowledgeDao.query_by_id(target_id)

    target_list: list[KnowledgeFile] = KnowledgeFileDao.get_file_by_condition(target_id)  # All files
    if target_list:
        target_list = [t.md5 for t in target_list]
    while True:
        if source_knowledge.type == KnowledgeTypeEnum.NORMAL.value:
            files = KnowledgeFileDao.get_file_by_filters(source_knowledge_id, page=page_num, page_size=page_size)

            if not files:
                # No more documents Buatmilvus collection And es index
                create_milvus_col_and_es_index(source_knowledge, target_knowledge)
                break

            for one in files:
                if target_list and one.md5 in target_list:
                    # Duplicate Tasks Prevent Duplicate Writes
                    continue
                try:
                    copy_normal(
                        one,
                        source_knowledge,
                        target_knowledge,
                        login_user_id,
                    )
                except Exception as e:
                    logger.error(f"copy file error: {one.file_name} {e}")
        page_num += 1
        if not files or len(files) < page_size:
            break
    # Recovery status
    logger.info("file_copy_celery end")
    target_knowledge.state = 1
    KnowledgeDao.update_state(
        knowledge_id=source_knowledge.id, state=KnowledgeState.PUBLISHED, update_time=source_knowledge.update_time
    )
    KnowledgeDao.update_one(target_knowledge)
    return "copy task done"


def copy_normal(
    one: KnowledgeFile,
    source_knowledge: Knowledge,
    target_knowledge: Knowledge,
    op_user_id: int,
):
    one_dict = one.model_dump()
    one_dict.pop("id")
    one_dict.pop("update_time")
    one_dict["user_id"] = op_user_id
    one_dict["knowledge_id"] = target_knowledge.id
    one_dict["status"] = KnowledgeFileStatus.PROCESSING.value

    source_file_pdf = one.id
    source_file = one.object_name
    source_file_ext = one.object_name.split(".")[-1]
    bbox_file = one.bbox_object_name

    knowledge_new = KnowledgeFile(**one_dict)
    knowledge_new = KnowledgeFileDao.add_file(knowledge_new)

    # migrate file
    try:
        target_source_file = KnowledgeUtils.get_knowledge_file_object_name(knowledge_new.id, knowledge_new.file_name)

        minio_client = get_minio_storage_sync()

        # Copy source file
        if minio_client.object_exists_sync(minio_client.bucket, source_file):
            minio_client.copy_object_sync(
                source_bucket=minio_client.bucket,
                source_object=source_file,
                dest_object=target_source_file,
                dest_bucket=minio_client.bucket,
            )
        knowledge_new.object_name = target_source_file

        # Copy GeneratedpdfDoc.
        if minio_client.object_exists_sync(minio_client.bucket, f"{source_file_pdf}"):
            minio_client.copy_object_sync(
                source_bucket=minio_client.bucket,
                source_object=f"{source_file_pdf}",
                dest_object=f"{knowledge_new.id}",
                dest_bucket=minio_client.bucket,
            )

        # Copies:bboxDoc.
        if minio_client.object_exists_sync(object_name=bbox_file):
            target_bbox_file = KnowledgeUtils.get_knowledge_bbox_file_object_name(knowledge_new.id)
            minio_client.copy_object_sync(
                source_bucket=minio_client.bucket,
                source_object=bbox_file,
                dest_object=target_bbox_file,
                dest_bucket=minio_client.bucket,
            )
            knowledge_new.bbox_object_name = target_bbox_file

        preview_file = None
        target_preview_file = None
        # Copy preview file
        if source_file_ext in ["doc", "ppt", "pptx"]:
            preview_file = KnowledgeUtils.get_knowledge_preview_file_object_name(one.id, one.file_name)
            target_preview_file = KnowledgeUtils.get_knowledge_preview_file_object_name(
                knowledge_new.id, knowledge_new.file_name
            )
        if preview_file and target_preview_file:
            if minio_client.object_exists_sync(minio_client.bucket, preview_file):
                minio_client.copy_object_sync(
                    source_bucket=minio_client.bucket,
                    source_object=preview_file,
                    dest_object=target_preview_file,
                    dest_bucket=minio_client.bucket,
                )

    except Exception as e:
        logger.exception(f"copy_file_error file_id={knowledge_new.id}")
        knowledge_new.remark = KnowledgeFileFailedError(exception=e).to_json_str()
        knowledge_new.status = KnowledgeFileStatus.FAILED.value
        KnowledgeFileDao.update(knowledge_new)
        return

    # copy vector
    try:
        if one.status == KnowledgeFileStatus.SUCCESS.value:
            copy_vector(source_knowledge, target_knowledge, one.id, knowledge_new.id)
            knowledge_new.status = KnowledgeFileStatus.SUCCESS.value
        else:
            knowledge_new.status = one.status
        KnowledgeFileDao.update(knowledge_new)
    except Exception as e:
        logger.exception(e)
        logger.error("source={} new={} e={}", one.id, knowledge_new.id, e)
        knowledge_new.remark = KnowledgeFileFailedError(exception=e).to_json_str()
        knowledge_new.status = KnowledgeFileStatus.FAILED.value
        KnowledgeFileDao.update(knowledge_new)


def copy_vector(
    source_konwledge: Knowledge,
    target_knowledge: Knowledge,
    source_file_id: int,
    target_file_id: int,
):
    # migrate vectordb
    embedding = FakeEmbeddings()
    source_col = source_konwledge.collection_name
    source_milvus = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
        0, knowledge=source_konwledge, embeddings=embedding
    )
    # Saat Inies Exclusion:vector
    fields = [s.name for s in source_milvus.col.schema.fields if s.name != "pk"]
    source_data = source_milvus.col.query(
        expr=f"document_id=={source_file_id} && knowledge_id=={source_konwledge.id}",
        output_fields=fields,
    )
    for data in source_data:
        data["knowledge_id"] = target_knowledge.id
        data["document_id"] = target_file_id
    milvus_db = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(0, knowledge=target_knowledge, embeddings=embedding)
    # Create a new one for the first time collection
    if milvus_db.col is None:
        new_col = Collection(
            name=target_knowledge.collection_name,
            schema=source_milvus.col.schema,
            using=source_milvus.alias,
            consistency_level=source_milvus.consistency_level,
        )
        milvus_db = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
            0, knowledge=target_knowledge, embeddings=embedding
        )

    if milvus_db:
        insert_milvus(source_data, fields, milvus_db)

    es_db = KnowledgeRag.init_knowledge_es_vectorstore_sync(knowledge=target_knowledge)
    if es_db:
        insert_es(source_data, es_db, index_name=target_knowledge.index_name)


def create_milvus_col_and_es_index(source_konwledge: Knowledge, target_knowledge: Knowledge):
    embedding = FakeEmbeddings()
    source_col = source_konwledge.collection_name
    source_milvus = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
        0, knowledge=source_konwledge, embeddings=embedding
    )
    milvus_db = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(0, knowledge=target_knowledge, embeddings=embedding)
    if milvus_db.col is None and source_milvus.col is not None:
        new_col = Collection(
            name=target_knowledge.collection_name,
            schema=source_milvus.col.schema,
            using=source_milvus.alias,
            consistency_level=source_milvus.consistency_level,
        )
        new_col.load()

    # Buates index
    es_db = KnowledgeRag.init_knowledge_es_vectorstore_sync(knowledge=target_knowledge)

    es_db.client.indices.create(index=target_knowledge.index_name, ignore=400)


def insert_milvus(li: list, fields: list, target: Milvus):
    total_count = len(li)
    batch_size = 1000
    res_list = []
    for i in range(0, total_count, batch_size):
        # Grab end index
        end = min(i + batch_size, total_count)
        # Convert dict to list of lists batch for insertion
        insert_list = [[data[x] for data in li[i:end]] for x in fields]
        # Insert into the collection.
        try:
            res: Collection
            res = target.col.insert(insert_list, timeout=100)
            res_list.extend(res.primary_keys)
        except MilvusException as e:
            logger.error("Failed to insert batch starting at entity: %s/%s", i, total_count)
            raise e
    logger.info("copy_done pk_size={}", len(res_list))


def insert_es(li: list, target: ElasticsearchStore, index_name: str):
    from elasticsearch.helpers import bulk

    res_list = []
    ids = [generate_uuid() for _ in li]
    requests = []
    for i, data in enumerate(li):
        text = data.pop("text")
        data.pop("vector", "")  # es Exclusion:vector
        metadata = data
        request = {
            "_op_type": "index",
            "_index": index_name,
            "text": text,
            "metadata": metadata,
            "_id": ids[i],
        }
        requests.append(request)
    bulk(target.client, requests)

    target.client.indices.refresh(index=index_name)
    logger.info("copy_es_done pk_size={}", len(res_list))


@bisheng_celery.task(acks_late=True, max_retries=None)
def parse_knowledge_file_celery(
    file_id: int,
    preview_cache_key: str | None = None,
    callback_url: str | None = None,
):
    request = getattr(parse_knowledge_file_celery, "request", None)
    dispatch_key = getattr(request, "id", None)
    queue = (getattr(request, "delivery_info", None) or {}).get("routing_key")
    if _parse_knowledge_file_task_body(
        file_id, preview_cache_key, callback_url, dispatch_key=dispatch_key, queue=queue,
    ) is False:
        raise parse_knowledge_file_celery.retry(countdown=15)


def _parse_knowledge_file_task_body(
    file_id: int,
    preview_cache_key: str | None = None,
    callback_url: str | None = None,
    *,
    dispatch_key: str | None = None,
    queue: str | None = None,
):
    """Asynchronously parse one incoming file."""
    from bisheng.common.services.config_service import settings
    from bisheng.worker.knowledge import scheduler as file_scheduler

    trace_id_var.set(f"parse_file_{file_id}")
    logger.info(
        "parse_knowledge_file_celery start preview_cache_key={}, callback_url={}",
        preview_cache_key,
        callback_url,
    )

    fair_enabled = settings.knowledge_file_worker.fair_scheduler_enabled
    # The lock is an execution invariant, not a fair-scheduler feature. Direct
    # dispatch can also redeliver or crash after broker acceptance, and its
    # parser accepts PROCESSING rows; without this guard two tasks can parse the
    # same file concurrently.
    sched = file_scheduler.FileScheduler()
    conf = settings.knowledge_file_worker.fair_scheduler
    lock_token = sched.acquire_parse_lock(file_id=str(file_id), ttl_seconds=conf.parse_lock_ttl_seconds)
    if lock_token is None:
        if sched.parse_lock_owner(file_id=str(file_id)) in ("index", None):
            return False
        logger.warning(
            "parse_knowledge_file_celery: file_id={} already being parsed; skipping duplicate",
            file_id,
        )
        return
    stop_heartbeat = file_scheduler.start_parse_heartbeat(sched, file_id=str(file_id), token=lock_token, conf=conf)

    knowledge = None
    try:
        tracking = {"dispatch_key": dispatch_key, "queue": queue} if dispatch_key is not None else {}
        knowledge = _parse_knowledge_file(file_id, preview_cache_key, callback_url, **tracking)
    except RecycleIndexWriteBlocked:
        logger.info("Parsing paused by recycle operation for file_id={}", file_id)
    except Exception as e:
        logger.error("parse_knowledge_file_celery error: {}", str(e))
    finally:
        try:
            if stop_heartbeat is not None:
                stop_heartbeat()
            db_file = KnowledgeFileDao.get_file_by_ids([file_id])
            if not db_file and knowledge:
                logger.debug("delete_knowledge_file_celery file_id={}", file_id)
                # File was deleted during parsing; clean up the vector data.
                # Note: original code had [db_file[0].id] here which would crash when
                # db_file is empty — fixed to use file_id directly.
                delete_vector_files([file_id], knowledge)

            if fair_enabled:
                if db_file:
                    sched.complete_file(user_id=str(db_file[0].user_id), file_id=str(file_id))
                else:
                    # DB row is gone (file deleted mid-parse) or invisible under
                    # the current tenant context. Release the in-flight slot
                    # anyway, otherwise it leaks and the queue's global
                    # concurrency counter never gets the slot back.
                    sched.release_file(file_id=str(file_id))
                file_scheduler.trigger_dispatch_task.delay()
        except Exception:
            logger.exception(
                "file_scheduler: parse completion bookkeeping failed for file_id={}",
                file_id,
            )
        finally:
            # Always release the token-checked lock last, including direct mode.
            if lock_token is not None:
                sched.release_parse_lock(file_id=str(file_id), token=lock_token)


def _parse_knowledge_file(
    file_id: int, preview_cache_key: str = None, callback_url: str = None, *,
    dispatch_key: str | None = None, queue: str | None = None,
):
    db_file = KnowledgeFileDao.get_file_by_ids([file_id])
    if not db_file:
        logger.error("file_id={} not found in db", file_id)
        return None
    db_file = db_file[0]
    if db_file.status not in [KnowledgeFileStatus.PROCESSING.value, KnowledgeFileStatus.WAITING.value]:
        logger.error(
            "file_id={} status={} not processing, skip parse",
            file_id,
            db_file.status,
        )
        return None
    db_knowledge = KnowledgeDao.query_by_id(db_file.knowledge_id)
    if not db_knowledge:
        logger.error("knowledge_id={} not found", db_file.knowledge_id)
        return None
    # The normal parse task already holds the shared file lock. Recheck after
    # acquiring it, so a task queued before a recycle cannot publish later.
    if db_knowledge.type == KnowledgeTypeEnum.SPACE.value:
        ensure_index_writable_sync(db_knowledge, file_id)
    if db_file.status == KnowledgeFileStatus.WAITING.value:
        db_file.status = KnowledgeFileStatus.PROCESSING.value
        KnowledgeFileDao.update_file_status([db_file.id], KnowledgeFileStatus.PROCESSING)

    if db_knowledge.type != KnowledgeTypeEnum.SPACE.value or not supports_parse_eta(db_file.file_name):
        dispatch_key = None
    with observe_pdf_parse(file_id, dispatch_key, queue=queue):
        # Get Splitting Rules
        split_rule = json.loads(db_file.split_rule)
        open_api_upload = split_rule.pop(OPEN_API_UPLOAD_KEY, False) is True
        FileProcessBase(**split_rule)
        logger.debug("parse_knowledge_file_celery_start", file_id)
        process_file_task(
            db_knowledge,
            db_files=[db_file],
            callback_url=callback_url,
            preview_cache_keys=[preview_cache_key],
            enable_auto_tags=not open_api_upload,
        )
    logger.debug("parse_knowledge_file_celery_over", file_id)
    return db_knowledge


@bisheng_celery.task(acks_late=True, max_retries=None)
def retry_knowledge_file_celery(
    file_id: int, preview_cache_key: str = None, callback_url: str = None, *, recount_pdf_pages: bool = False,
):
    """Re-parse a file: clear old vectors, then either parse inline (legacy)
    or re-enqueue through the fair scheduler (when enabled).
    """
    from bisheng.common.services.config_service import settings
    from bisheng.worker.knowledge import scheduler as file_scheduler

    trace_id_var.set(f"retry_knowledge_file_{file_id}")
    logger.info("retry_knowledge_file_celery start file_id={}", file_id)
    try:
        delete_knowledge_file_vectors(file_ids=[file_id], clear_minio=False)
    except IndexFileLockBusy as exc:
        raise retry_knowledge_file_celery.retry(countdown=15, exc=exc)
    except RecycleIndexWriteBlocked:
        logger.info("Index retry paused while file_id={} is locked", file_id)
        return
    except Exception as e:
        logger.exception("retry_knowledge_file_celery delete vectors error: {}", str(e))
        KnowledgeFileDao.update_file_status(
            [file_id],
            KnowledgeFileStatus.FAILED,
            KnowledgeFileFailedError(exception=e).to_json_str(),
        )
        return

    request = getattr(retry_knowledge_file_celery, "request", None)
    dispatch_key = getattr(request, "id", None)
    if settings.knowledge_file_worker.fair_scheduler_enabled:
        db_file = KnowledgeFileDao.get_file_by_ids([file_id])
        if not db_file:
            logger.warning("retry_knowledge_file_celery file_id={} disappeared", file_id)
            return
        row = db_file[0]
        KnowledgeFileDao.update_file_status([file_id], KnowledgeFileStatus.WAITING)
        tracking = {}
        parse_task_id = f"pdf-retry:{dispatch_key}" if dispatch_key else None
        if parse_task_id and supports_parse_eta(row.file_name) and record_pdf_parse_enqueue(
            file_id=file_id, dispatch_key=parse_task_id, queue=file_scheduler.decide_queue(row.file_name),
            reuse_page_count=not recount_pdf_pages,
        ):
            tracking["idempotency_key"] = parse_task_id
        file_scheduler.enqueue_or_dispatch(
            user_id=row.user_id,
            file_id=file_id,
            file_name=row.file_name,
            preview_cache_key=preview_cache_key,
            callback_url=callback_url,
            **tracking,
        )
        return

    # Legacy mode still parses inline, through the same serialized entry point.
    queue = (getattr(request, "delivery_info", None) or {}).get("routing_key") or file_scheduler.KNOWLEDGE_QUEUE
    if dispatch_key is not None and not record_pdf_parse_enqueue(
        file_id=file_id, dispatch_key=dispatch_key, queue=queue,
        reuse_page_count=not recount_pdf_pages, queue_observed=False,
    ):
        dispatch_key = None
    if _parse_knowledge_file_task_body(
        file_id, preview_cache_key, callback_url, dispatch_key=dispatch_key, queue=queue,
    ) is False:
        raise retry_knowledge_file_celery.retry(countdown=15)


@bisheng_celery.task(acks_late=True)
def delete_knowledge_file_celery(file_ids: list[int], knowledge_id: int, clear_minio: bool = True):
    """Asynchronous deletion of knowledge files and their vectors"""
    trace_id_var.set(f"delete_knowledge_file_{file_ids}")
    logger.info("delete_knowledge_file_celery start file_ids={}", file_ids)
    try:
        knowledge = KnowledgeDao.query_by_id(knowledge_id)
        if not knowledge:
            logger.warning(f"knowledge_id={knowledge_id} is deleted, skip delete file")
            return
        delete_vector_files(file_ids, knowledge)
    except Exception as e:
        logger.error("delete_knowledge_file_celery error: {}", str(e))
