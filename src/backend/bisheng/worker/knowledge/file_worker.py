import json
import re
from copy import deepcopy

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
from bisheng.common.constants.vectorstore_metadata import KNOWLEDGE_RAG_METADATA_SCHEMA
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.knowledge import (
    KnowledgeFileEmptyError,
    KnowledgeFileFailedError,
    KnowledgeOperationPlanConflictError,
    KnowledgePreviewError,
    KnowledgeUnificationError,
    ResourceReferenceInvalidError,
)
from bisheng.core.ai import FakeEmbeddings
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeDao, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import (
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
)
from bisheng.knowledge.domain.repositories.processing_fence_repository import ProcessingCancelled
from bisheng.knowledge.domain.repositories.upload_preview_repository import FROZEN_PREFIX
from bisheng.knowledge.domain.schemas.processing_settings import EffectiveProcessingSnapshot
from bisheng.knowledge.domain.services.processing_write_guard import ProcessingWriteGuard, guarded_processing
from bisheng.knowledge.rag.knowledge_file_pipeline import (
    FILE_PROCESSING_PATCH_FIELDS,
    FileProcessingResult,
    KnowledgeFilePipeline,
    PreparedFileProcessing,
    physical_processing_source_digest,
)
from bisheng.knowledge.rag.pipeline.types import PipelineConfig, PipelineStage
from bisheng.llm.domain import LLMService
from bisheng.sensitive_word.domain.services.exceptions import ContentSafetyViolation
from bisheng.utils import generate_uuid
from bisheng.worker.main import bisheng_celery
from bisheng_langchain.vectorstores import Milvus


def _processing_source(file_id, space_id):
    rows = KnowledgeFileDao.get_file_by_ids([file_id])
    if (
        not rows
        or rows[0].tenant_id != get_current_tenant_id()
        or rows[0].knowledge_id != space_id
        or rows[0].file_type != 1
    ):
        raise ResourceReferenceInvalidError(reason="processing_file_source_changed")
    return rows[0]


def _processing_model(space_id, expected_model_config_revision, expected_index_generation):
    from bisheng.worker.knowledge.rebuild_knowledge_worker import _require_processing_model

    return _require_processing_model(
        space_id,
        operation_id=None,
        expected_model_config_revision=expected_model_config_revision,
        expected_index_generation=expected_index_generation,
    )


def prepare_processing_file(
    file_id,
    *,
    space_id,
    invoke_user_id,
    kind,
    processing_snapshot,
    expected_model_config_revision,
    expected_index_generation,
) -> PreparedFileProcessing:
    _processing_model(space_id, expected_model_config_revision, expected_index_generation)
    version = processing_snapshot.get("schema_version")
    fields = {"schema_version", "mode", "original_status", "effective_processing", "source_revision"}
    cache_key = None
    if version == 2:
        fields.update({"frozen_preview_id", "chunk_count"})
        preview_id = processing_snapshot.get("frozen_preview_id")
        count = processing_snapshot.get("chunk_count")
        if (
            kind != "file_reprocess"
            or not isinstance(preview_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", preview_id)
            or type(count) is not int
            or count < 1
        ):
            raise KnowledgeOperationPlanConflictError(reason="processing_file_snapshot_invalid")
        cache_key = FROZEN_PREFIX + preview_id
    if (
        kind not in {"file_reprocess", "file_resplit"}
        or processing_snapshot.get("mode") != kind
        or type(version) is not int
        or version not in (1, 2)
        or set(processing_snapshot) != fields
    ):
        raise KnowledgeOperationPlanConflictError(reason="processing_file_snapshot_invalid")
    effective = EffectiveProcessingSnapshot.model_validate(processing_snapshot["effective_processing"])
    source = _processing_source(file_id, space_id)
    digest = physical_processing_source_digest(source)
    detached = KnowledgeFile.model_validate(deepcopy(source.model_dump()))
    detached.simhash = None
    detached.similar_status = 0
    documents, status, code = (), 2, None
    pipeline = KnowledgeFilePipeline(
        invoke_user_id=invoke_user_id,
        db_file=detached,
        effective_processing=effective,
        preview_cache_key=cache_key,
        need_thumbnail=True,
        processing_guard=ProcessingWriteGuard(space_id, file_id),
    )
    try:
        result = pipeline.run(PipelineConfig(stop_at=PipelineStage.TRANSFORMER))
        documents = tuple(result.documents or ())
        if cache_key:
            if len(documents) != processing_snapshot["chunk_count"]:
                raise KnowledgePreviewError()
            # The normal safety pass runs before the splitter replaces the text.
            for check in pipeline._init_content_safety_transformers():
                check.transform_documents(documents)
        if not documents:
            raise KnowledgeFileEmptyError()
    except (KnowledgeUnificationError, ProcessingCancelled):
        raise
    except ContentSafetyViolation as error:
        logger.opt(exception=True).warning("Knowledge processing safety rejection file={}", file_id)
        try:
            documents = tuple(pipeline.segment_for_display(error.documents))
        except Exception:
            logger.opt(exception=True).warning("violation display segments unavailable file={}", file_id)
            documents = ()
        status, code = 7, KnowledgeFileFailedError.Code
    except BaseErrorCode as error:
        logger.opt(exception=True).warning("Knowledge processing parse rejected file={} code={}", file_id, error.Code)
        status, code = 3, error.Code
    except Exception:
        logger.exception("Knowledge processing parse failed file={}", file_id)
        status, code = 3, KnowledgeFileFailedError.Code
    patch = {name: deepcopy(getattr(detached, name)) for name in FILE_PROCESSING_PATCH_FIELDS}
    return PreparedFileProcessing(
        file_id,
        source.tenant_id,
        space_id,
        expected_model_config_revision,
        expected_index_generation,
        digest,
        processing_snapshot["source_revision"],
        documents,
        patch,
        status,
        code,
    )


@guarded_processing(file_arg="prepared.file_id")
def write_processing_file(
    prepared, *, space_id, invoke_user_id, expected_model_config_revision, expected_index_generation
) -> FileProcessingResult:
    knowledge, admitted, scope = _processing_model(space_id, expected_model_config_revision, expected_index_generation)
    if not isinstance(prepared, PreparedFileProcessing) or (
        prepared.space_id,
        prepared.tenant_id,
        prepared.model_config_revision,
        prepared.index_generation,
    ) != (space_id, get_current_tenant_id(), expected_model_config_revision, expected_index_generation):
        raise KnowledgeOperationPlanConflictError(reason="processing_file_prepared_changed")
    source = _processing_source(prepared.file_id, space_id)
    if physical_processing_source_digest(source) != prepared.physical_source_digest:
        raise KnowledgeOperationPlanConflictError(reason="processing_file_source_changed")
    if prepared.status != 2:
        if prepared.status == KnowledgeFileStatus.VIOLATION.value:
            KnowledgeUtils.save_violation_display_chunks(prepared.file_id, prepared.documents)
        return FileProcessingResult(
            prepared.file_id,
            prepared.source_revision,
            prepared.status,
            len(prepared.documents) if prepared.status == KnowledgeFileStatus.VIOLATION.value else 0,
            deepcopy(prepared.file_patch),
            prepared.error_code,
        )
    embedding = LLMService.get_bisheng_knowledge_embedding_sync(
        model_id=admitted.model_id, invoke_user_id=invoke_user_id
    )
    vector = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
        invoke_user_id=invoke_user_id,
        knowledge=knowledge,
        embeddings=embedding,
        metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA,
        **scope,
    )
    es = KnowledgeRag.init_knowledge_es_vectorstore_sync(
        knowledge=knowledge, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA, **scope
    )

    def clear():
        if vector.col is not None:
            vector.col.delete(f"document_id == {int(prepared.file_id)} && knowledge_id == {int(space_id)}")
        if es.client.indices.exists(index=knowledge.index_name):
            es.client.delete_by_query(
                index=knowledge.index_name, query={"terms": {"metadata.document_id": [prepared.file_id]}}
            )

    clear()
    try:
        vector.add_documents(deepcopy(list(prepared.documents)))
        es.add_documents(deepcopy(list(prepared.documents)))
    except (KnowledgeUnificationError, ProcessingCancelled):
        raise
    except Exception:
        logger.exception("Knowledge processing ingest failed file={}", prepared.file_id)
        clear()  # Mandatory cleanup failure remains a global, recoverable failure.
        return FileProcessingResult(
            prepared.file_id,
            prepared.source_revision,
            3,
            len(prepared.documents),
            deepcopy(prepared.file_patch),
            KnowledgeFileFailedError.Code,
        )
    KnowledgeUtils.delete_violation_display_chunks([prepared.file_id])
    return FileProcessingResult(
        prepared.file_id, prepared.source_revision, 2, len(prepared.documents), deepcopy(prepared.file_patch)
    )


@bisheng_celery.task(acks_late=True)
def file_copy_celery(param: json) -> str:
    """Copy a Knowledge Base file to another Knowledge Base
    1. mysqlCopy of
    2. Copying Files
    3. Replication of vectors
    """

    from bisheng.knowledge.application.copy_execution import claim_copy, copy_execution_scope
    from bisheng.knowledge.domain.repositories.copy_repository import CopyRepository

    source_knowledge_id, target_id, login_user_id = (
        param["source_knowledge_id"],
        param["target_id"],
        param["login_user_id"],
    )
    tenant_id = param.get("tenant_id")
    with copy_execution_scope(tenant_id):
        pair = claim_copy(tenant_id, source_knowledge_id, target_id, login_user_id)
        if pair is None:
            return "duplicate copy ignored"
        source_knowledge, target_knowledge = pair
        try:
            page_size = 20
            page_num = 1

            target_list: list[KnowledgeFile] = KnowledgeFileDao.get_file_by_condition(target_id)  # All files
            if target_list:
                target_list = [t.md5 for t in target_list]
            while True:
                if source_knowledge.type == KnowledgeTypeEnum.NORMAL.value:
                    files = KnowledgeFileDao.get_file_by_filters(
                        source_knowledge_id, page=page_num, page_size=page_size
                    )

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
                        except Exception:
                            logger.exception("Copy file failed id={}", one.id)
                            raise
                page_num += 1
                if not files or len(files) < page_size:
                    create_milvus_col_and_es_index(source_knowledge, target_knowledge)
                    break
            from bisheng.knowledge.application.copy_execution import assert_copy_actor

            assert_copy_actor(tenant_id, source_knowledge, login_user_id)
            CopyRepository.finish(tenant_id, source_knowledge_id, target_id, succeeded=True)
        except Exception:
            logger.exception("Copy failed source={} target={}", source_knowledge_id, target_id)
            CopyRepository.finish(tenant_id, source_knowledge_id, target_id, succeeded=False)
            raise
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
        raise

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
        raise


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
            logger.error("Failed to insert batch starting at entity: {}/{}", i, total_count)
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


@bisheng_celery.task(acks_late=True)
def parse_knowledge_file_celery(file_id: int, preview_cache_key: str = None, callback_url: str = None):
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
    sched = file_scheduler.FileScheduler() if fair_enabled else None
    lock_token = None
    stop_heartbeat = None
    if fair_enabled:
        conf = settings.knowledge_file_worker.fair_scheduler
        lock_token = sched.acquire_parse_lock(file_id=str(file_id), ttl_seconds=conf.parse_lock_ttl_seconds)
        if lock_token is None:
            # Idempotency guard: another worker is already parsing this file.
            # A duplicate task can arrive via acks_late broker redelivery (this
            # worker OOM-killed mid-parse) or a reconcile re-enqueue while the
            # file is still parsing. Parsing it again means N threads loading the
            # same file + LLM + Milvus/ES at once → memory blowup. Skip entirely;
            # do NOT touch completion bookkeeping (the holder owns that).
            logger.warning(
                "parse_knowledge_file_celery: file_id={} already being parsed; skipping duplicate",
                file_id,
            )
            return
        stop_heartbeat = file_scheduler.start_parse_heartbeat(sched, file_id=str(file_id), token=lock_token, conf=conf)

    knowledge = None
    try:
        knowledge = _parse_knowledge_file(file_id, preview_cache_key, callback_url)
    except ProcessingCancelled:
        logger.info("Parsing cancelled by deletion file={}", file_id)
    except Exception as e:
        logger.error("parse_knowledge_file_celery error: {}", str(e))
    finally:
        if stop_heartbeat is not None:
            stop_heartbeat()
        db_file = KnowledgeFileDao.get_file_by_ids([file_id])
        if not db_file and knowledge and knowledge.type != KnowledgeTypeEnum.SPACE.value:
            logger.debug("delete_knowledge_file_celery file_id={}", file_id)
            # File was deleted during parsing; clean up the vector data.
            # Note: original code had [db_file[0].id] here which would crash when
            # db_file is empty — fixed to use file_id directly.
            delete_vector_files([file_id], knowledge)

        if fair_enabled:
            try:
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
                    "file_scheduler: complete_file/trigger failed for file_id={}",
                    file_id,
                )
            finally:
                # Always release the parse lock last so a duplicate can't slip in
                # between completion and release.
                if lock_token is not None:
                    sched.release_parse_lock(file_id=str(file_id), token=lock_token)


def _parse_knowledge_file(file_id: int, preview_cache_key: str = None, callback_url: str = None):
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
    guard = (
        ProcessingWriteGuard(db_file.knowledge_id, file_id)
        if db_knowledge.type == KnowledgeTypeEnum.SPACE.value
        else None
    )
    if guard:
        guard.checkpoint()
    if db_file.status == KnowledgeFileStatus.WAITING.value:
        db_file.status = KnowledgeFileStatus.PROCESSING.value
        if guard:
            guard.repository.persist_file(db_file)
        else:
            KnowledgeFileDao.update_file_status([db_file.id], KnowledgeFileStatus.PROCESSING)

    # Get Splitting Rules
    file_rule = FileProcessBase(**json.loads(db_file.split_rule))
    logger.debug("parse_knowledge_file_celery_start", file_id)
    process_file_task(
        db_knowledge,
        db_files=[db_file],
        callback_url=callback_url,
        preview_cache_keys=[preview_cache_key],
        enable_auto_tags=True,
    )
    logger.debug("parse_knowledge_file_celery_over", file_id)
    return db_knowledge


@bisheng_celery.task(acks_late=True)
def retry_knowledge_file_celery(file_id: int, preview_cache_key: str = None, callback_url: str = None):
    """Re-parse a file: clear old vectors, then either parse inline (legacy)
    or re-enqueue through the fair scheduler (when enabled).
    """
    from bisheng.common.services.config_service import settings
    from bisheng.worker.knowledge import scheduler as file_scheduler

    trace_id_var.set(f"retry_knowledge_file_{file_id}")
    logger.info("retry_knowledge_file_celery start file_id={}", file_id)

    rows = KnowledgeFileDao.get_file_by_ids([file_id])
    if not rows:
        return
    guard = ProcessingWriteGuard(rows[0].knowledge_id, file_id)
    try:
        with guard.write():
            delete_knowledge_file_vectors(file_ids=[file_id], clear_minio=False)
    except ProcessingCancelled:
        logger.info("Retry cancelled by deletion file={}", file_id)
        return
    except Exception as e:
        logger.exception("retry_knowledge_file_celery delete vectors error: {}", str(e))
        KnowledgeFileDao.update_file_status(
            [file_id],
            KnowledgeFileStatus.FAILED,
            KnowledgeFileFailedError(exception=e).to_json_str(),
        )
        return

    if settings.knowledge_file_worker.fair_scheduler_enabled:
        db_file = KnowledgeFileDao.get_file_by_ids([file_id])
        if not db_file:
            logger.warning("retry_knowledge_file_celery file_id={} disappeared", file_id)
            return
        row = db_file[0]
        row.status = KnowledgeFileStatus.WAITING.value
        guard.repository.persist_file(row)
        file_scheduler.enqueue_or_dispatch(
            user_id=row.user_id,
            file_id=file_id,
            file_name=row.file_name,
            preview_cache_key=preview_cache_key,
            callback_url=callback_url,
        )
        return

    # Legacy path — parse inline as before.
    knowledge = None
    try:
        knowledge = _parse_knowledge_file(file_id, preview_cache_key, callback_url)
    except Exception as e:
        logger.error("retry_knowledge_file_celery error: {}", str(e))
    finally:
        db_file = KnowledgeFileDao.get_file_by_ids([file_id])
        if not db_file and knowledge and knowledge.type != KnowledgeTypeEnum.SPACE.value:
            logger.debug("delete_knowledge_file_celery file_id={}", file_id)
            delete_vector_files([file_id], knowledge)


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
