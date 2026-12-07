import json
import os
import re
from contextlib import nullcontext
from typing import Any

import aiofiles
import requests
from langchain_classic.schema.document import Document
from loguru import logger
from sqlalchemy import func, or_
from sqlmodel import select

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.constants.vectorstore_metadata import KNOWLEDGE_RAG_METADATA_SCHEMA, QA_KNOWLELDGE_METADATA_SCHEMA
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import NotFoundError
from bisheng.common.errcode.knowledge import (
    KnowledgeEtl4lmTimeoutError,
    KnowledgeFileDeleteError,
    KnowledgeFileEmptyError,
    KnowledgeFileFailedError,
    KnowledgeRecommendQuestionError,
    KnowledgeSimilarError,
)
from bisheng.common.schemas.telemetry.event_data_schema import FileParseEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.minio.minio_manager import get_minio_storage, get_minio_storage_sync
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeDao, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import (
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
    ParseType,
    QAKnoweldgeDao,
    QAKnowledge,
    QAKnowledgeUpsert,
    QAStatus,
)
from bisheng.knowledge.domain.repositories.processing_fence_repository import ProcessingCancelled
from bisheng.knowledge.domain.schemas.knowledge_rag_schema import QAKnowledgeMetadata
from bisheng.knowledge.domain.services.knowledge_space_auto_tag_service import KnowledgeSpaceAutoTagService
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.knowledge.domain.services.processing_write_guard import ProcessingWriteGuard
from bisheng.knowledge.rag.knowledge_chunks_pipeline import KnowledgeChunksPipeline
from bisheng.knowledge.rag.knowledge_file_pipeline import KnowledgeFilePipeline
from bisheng.llm.domain.services import LLMService
from bisheng.llm.domain.utils import to_llm_invoke_error
from bisheng.sensitive_word.domain.services.exceptions import ContentSafetyViolation
from bisheng.utils.exceptions import EtlException


def put_images_to_minio(local_image_dir, knowledge_id, doc_id):
    if not os.path.exists(local_image_dir):
        return

    minio_client = get_minio_storage_sync()

    files = list(os.listdir(local_image_dir))
    for file_name in files:
        local_file_name = f"{local_image_dir}/{file_name}"
        object_name = f"{KnowledgeUtils.get_knowledge_file_image_dir(doc_id, knowledge_id)}/{file_name}"
        with open(local_file_name, "rb") as file_obj:
            minio_client.put_object_sync(object_name=object_name, file=file_obj.read(), bucket_name=minio_client.bucket)


async def async_images_to_minio(local_image_dir, knowledge_id, doc_id):
    if not os.path.exists(local_image_dir):
        return

    minio_client = await get_minio_storage()

    files = list(os.listdir(local_image_dir))
    for file_name in files:
        local_file_name = f"{local_image_dir}/{file_name}"
        object_name = f"{KnowledgeUtils.get_knowledge_file_image_dir(doc_id, knowledge_id)}/{file_name}"
        async with aiofiles.open(local_file_name, "rb") as file_obj:
            await minio_client.put_object(
                object_name=object_name, file=await file_obj.read(), bucket_name=minio_client.bucket
            )


def process_file_task(
    knowledge: Knowledge,
    db_files: list[KnowledgeFile],
    preview_cache_keys: list[str] | None = None,
    callback_url: str | None = None,
    enable_auto_tags: bool = False,
):
    """Working with Knowledge Files Tasks"""
    try:
        addEmbedding(
            knowledge.id,
            db_files,
            callback=callback_url,
            preview_cache_keys=preview_cache_keys,
            enable_auto_tags=enable_auto_tags,
        )
    except ProcessingCancelled:
        raise
    except Exception as e:
        logger.exception("process_file_task error")
        new_files = KnowledgeFileDao.select_list([file.id for file in db_files])
        new_files_map = {file.id: file for file in new_files}
        for file in db_files:
            current = new_files_map.get(file.id)
            if current is not None and current.status == KnowledgeFileStatus.PROCESSING.value:
                file.status = KnowledgeFileStatus.FAILED.value
                file.remark = KnowledgeFileFailedError(exception=e).to_json_str()
                if knowledge.type == KnowledgeTypeEnum.SPACE.value:
                    ProcessingWriteGuard(knowledge.id, file.id).repository.persist_file(file)
                else:
                    KnowledgeFileDao.update(file)
        logger.info("update files failed status over")
        raise e


def _save_violation_display(pipeline: KnowledgeFilePipeline, file_id: int, documents) -> None:
    """Segment a rejected file for the detail page and keep it out of the index."""
    try:
        chunks = pipeline.segment_for_display(documents)
        KnowledgeUtils.save_violation_display_chunks(file_id, chunks)
    except Exception:
        logger.opt(exception=True).warning("violation display segments unavailable file={}", file_id)
        KnowledgeUtils.save_violation_display_chunks(file_id, [])


def ensure_violation_display_chunks(db_file: KnowledgeFile) -> None:
    """Build detail segments for a violation file that was rejected before this fix."""
    if KnowledgeUtils.load_violation_display_chunks(db_file.id) is not None:
        return
    try:
        pipeline = KnowledgeFilePipeline(
            invoke_user_id=db_file.user_id or db_file.updater_id or 0,
            db_file=db_file,
            no_summary=True,
        )
        KnowledgeUtils.save_violation_display_chunks(db_file.id, pipeline.load_and_segment_for_display())
    except Exception:
        logger.opt(exception=True).warning("violation display segments unavailable file={}", db_file.id)
        KnowledgeUtils.save_violation_display_chunks(db_file.id, [])


def delete_vector_files(file_ids: list[int], knowledge: Knowledge) -> bool:
    """Delete vector data andesDATA"""
    if not file_ids:
        return True
    logger.info(f"delete_files file_ids={file_ids} knowledge_id={knowledge.id}")
    logger.info("start init Milvus")
    vector_client = KnowledgeRag.init_knowledge_milvus_cleanup_sync(knowledge)
    logger.info("start init ES")
    es_client = KnowledgeRag.init_knowledge_es_cleanup_sync(knowledge)
    # Automatically close purchase order aftercollectionIf it does not exist, it will not
    if vector_client.col:
        vector_client.col.delete(expr=f"document_id in {file_ids}", timeout=10)
    logger.info(f"delete_milvus file_ids={file_ids}")

    if es_client.client.indices.exists(index=knowledge.index_name):
        res = es_client.client.delete_by_query(
            index=knowledge.index_name,
            query={"terms": {"metadata.document_id": file_ids}},
        )
        logger.info(f"act=delete_es file_ids={file_ids} res={res}")

    KnowledgeUtils.delete_violation_display_chunks(file_ids)
    return True


def delete_minio_files(file: KnowledgeFile):
    """Delete Knowledge Base Files inminioStorage on"""

    minio_client = get_minio_storage_sync()

    # Delete source file
    if file.object_name:
        minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=file.object_name)

    # DeletebboxDoc.
    if file.bbox_object_name:
        minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=file.bbox_object_name)

    # Delete ConvertedpdfDoc.
    minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=f"{file.id}")

    # Delete preview file. Prefer the persisted object name because generated
    # previews such as media transcripts and web pages are not always derivable
    # from the user-facing filename.
    preview_object_name = KnowledgeUtils.resolve_preview_object_name(
        file.id, file.file_name, file.preview_file_object_name
    )
    if preview_object_name:
        minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=preview_object_name)
    return True


def delete_knowledge_file_vectors(file_ids: list[int], clear_minio: bool = True):
    """Delete Knowledge File Information"""
    knowledge_files = KnowledgeFileDao.select_list(file_ids=file_ids)

    knowledge_ids = [file.knowledge_id for file in knowledge_files]
    knowledges = KnowledgeDao.get_list_by_ids(knowledge_ids)
    if len(knowledges) > 1:
        raise KnowledgeFileDeleteError()
    knowledge = knowledges[0]
    delete_vector_files(file_ids, knowledge)

    if clear_minio:
        for file in knowledge_files:
            delete_minio_files(file)
    return True


def addEmbedding(
    knowledge_id: int,
    knowledge_files: list[KnowledgeFile],
    callback: str | None = None,
    preview_cache_keys: list[str] | None = None,
    enable_auto_tags: bool = False,
):
    """Adding Files to Vector SumsesCunene"""

    knowledge_info = KnowledgeDao.query_by_id(knowledge_id)
    space_guard = ProcessingWriteGuard(knowledge_id) if knowledge_info.type == KnowledgeTypeEnum.SPACE.value else None
    with space_guard.write() if space_guard else nullcontext():
        logger.info("start init Milvus")
        vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
            knowledge_files[0].updater_id, knowledge=knowledge_info, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
        )
        vector_client = KnowledgeUtils.ensure_milvus_schema_ready(
            invoke_user_id=knowledge_files[0].updater_id,
            knowledge=knowledge_info,
            vector_client=vector_client,
        )
        logger.info("start init ES")
        es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(
            knowledge=knowledge_info, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
        )
    for index, db_file in enumerate(knowledge_files):
        # Try to get chunks of a file from the cache
        db_file.parse_type = ParseType.UN_ETL4LM.value
        preview_cache_key = None
        if preview_cache_keys:
            preview_cache_key = preview_cache_keys[index] if index < len(preview_cache_keys) else None
        status = "failed"
        guard = ProcessingWriteGuard(knowledge_id, db_file.id) if space_guard else None
        try:
            if guard:
                guard.checkpoint()
            logger.info(f"process_file_begin file_id={db_file.id} file_name={db_file.file_name}")
            knowledge_file_pipeline = KnowledgeFilePipeline(
                invoke_user_id=db_file.user_id,
                db_file=db_file,
                preview_cache_key=preview_cache_key,
                need_thumbnail=knowledge_info.type == KnowledgeTypeEnum.SPACE.value,
                vector_store=[vector_client, es_client],
                processing_guard=guard,
            )
            pipeline_result = knowledge_file_pipeline.run()
            # A parse that produced nothing is a FAILED parse, not a successful
            # one with an empty result. Marking it SUCCESS is how an unopenable
            # 28 MB xlsx ended up listed as parsed while its knowledge space
            # answered "没有找到相关内容" to every question: zero chunks reach
            # Milvus/ES, so the file exists everywhere except where it is
            # searched. Whatever the cause — a loader that bailed, a document
            # with no extractable text — the user needs to see it as a failure.
            if not pipeline_result.documents:
                raise KnowledgeFileEmptyError()
            db_file.status = KnowledgeFileStatus.SUCCESS.value
            KnowledgeUtils.delete_violation_display_chunks([db_file.id])

            # TODO[plan-3-async]: trigger SimHash similar-scan after successful parse.
            # addEmbedding runs in a sync Celery worker; async scan is deferred to a
            # dedicated async task or can be triggered via the Plan 3 Task 6 endpoints.
            # Sync similar-scan: avoids event-loop conflicts when the Celery worker
            # thread already participates in an asyncio context.
            # Reads db_file.simhash from memory (freshly written by SimHashTransformer,
            # not yet committed) and stages db_file.similar_status for the upstream
            # KnowledgeFileDao.update(db_file) call to persist.
            try:
                from sqlmodel import col, select

                from bisheng.common.utils.simhash_utils import similarity as _simhash_similarity
                from bisheng.core.database import get_sync_db_session
                from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
                from bisheng.knowledge.domain.models.knowledge_document_version import (
                    KnowledgeDocumentVersion,
                )

                knowledge_conf = settings.get_knowledge()
                vmc = getattr(knowledge_conf, "version_management", None)
                threshold = vmc.simhash_similarity_threshold if vmc else 0.85

                if db_file.simhash:
                    with get_sync_db_session() as session:
                        primary_kf_ids = session.exec(
                            select(KnowledgeDocumentVersion.knowledge_file_id)
                            .join(
                                KnowledgeDocument,
                                KnowledgeDocumentVersion.document_id == KnowledgeDocument.id,
                            )
                            .where(
                                KnowledgeDocument.knowledge_id == db_file.knowledge_id,
                                KnowledgeDocumentVersion.is_primary == True,  # noqa: E712
                                KnowledgeDocumentVersion.knowledge_file_id != db_file.id,
                            )
                        ).all()
                        above_count = 0
                        if primary_kf_ids:
                            candidates = session.exec(
                                select(KnowledgeFile).where(col(KnowledgeFile.id).in_(primary_kf_ids))
                            ).all()
                            for cand in candidates:
                                if cand.simhash and _simhash_similarity(db_file.simhash, cand.simhash) >= threshold:
                                    above_count += 1
                    logger.info(
                        f"similar_scan_sync file_id={db_file.id} "
                        f"simhash={db_file.simhash} "
                        f"candidates={len(primary_kf_ids)} above={above_count} "
                        f"threshold={threshold}"
                    )
                    if above_count > 0:
                        db_file.similar_status = 1
                else:
                    logger.warning(f"similar_scan_sync file_id={db_file.id} skipped: no simhash in memory")
            except Exception:
                logger.opt(exception=True).warning("similar scan (sync) failed")

            if enable_auto_tags:
                with guard.write() if guard else nullcontext():
                    KnowledgeSpaceAutoTagService.apply_after_upload_parse(
                        knowledge=knowledge_info,
                        db_file=db_file,
                        documents=pipeline_result.documents,
                    )
            status = "success"
        except ProcessingCancelled:
            logger.info("File processing cancelled by deletion file={}", db_file.id)
            raise
        except EtlException as e:
            logger.exception(f"process_file_fail file_id={db_file.id} file_name={db_file.file_name}")
            db_file.parse_type = ParseType.ETL4LM.value
            db_file.status = KnowledgeFileStatus.FAILED.value
            if str(e).find("etl4lm server timeout") != -1:
                db_file.remark = KnowledgeEtl4lmTimeoutError(exception=e).to_json_str()
            else:
                db_file.remark = KnowledgeFileFailedError(exception=e).to_json_str()
            status = "parse_failed"
        except ContentSafetyViolation as e:
            logger.warning(f"process_file_sensitive_violation file_id={db_file.id} file_name={db_file.file_name}")
            _save_violation_display(knowledge_file_pipeline, db_file.id, e.documents)
            db_file.status = KnowledgeFileStatus.VIOLATION.value
            db_file.remark = json.dumps(e.to_remark(), ensure_ascii=False)
            status = "failed"
        except BaseErrorCode as e:
            db_file.status = KnowledgeFileStatus.FAILED.value
            db_file.remark = e.to_json_str()
            status = "failed"
        except Exception as e:
            logger.exception(f"process_file_fail file_id={db_file.id} file_name={db_file.file_name}")
            db_file.status = KnowledgeFileStatus.FAILED.value
            db_file.remark = KnowledgeFileFailedError(exception=e).to_json_str()
            status = "failed"
        finally:
            logger.info(f"process_file_end file_id={db_file.id} file_name={db_file.file_name}")
            if guard:
                # Update the existing row only; a stale detached model must
                # never be merged back into a row removed by deletion.
                guard.repository.persist_file(db_file)
            else:
                KnowledgeFileDao.update(db_file)
            telemetry_service.log_event_sync(
                user_id=db_file.user_id,
                event_type=BaseTelemetryTypeEnum.FILE_PARSE,
                trace_id=trace_id_var.get(),
                event_data=FileParseEventData(
                    parse_type=db_file.parse_type, status=status, app_type=ApplicationTypeEnum.KNOWLEDGE_BASE
                ),
            )

            if callback:
                inp = {
                    "file_name": db_file.file_name,
                    "file_status": db_file.status,
                    "file_id": db_file.id,
                    "error_msg": db_file.remark,
                }
                requests.post(url=callback, json=inp, timeout=3)


def add_text_into_vector(
    vector_client,
    es_client,
    db_file: KnowledgeFile,
    texts: list[str],
    metadatas: list[dict],
):
    logger.info(f"add_vectordb file={db_file.id} file_name={db_file.file_name}")
    # Depositmilvus
    vector_client.add_texts(texts=texts, metadatas=metadatas)

    logger.info(f"add_es file={db_file.id} file_name={db_file.file_name}")
    # Deposites
    es_client.add_texts(texts=texts, metadatas=metadatas)


def parse_partitions(partitions: list[Any]) -> dict:
    """Resolve BuildbboxCorrespondence with text"""
    if not partitions:
        return {}
    res = {}
    for part_index, part in enumerate(partitions):
        bboxes = part["metadata"]["extra_data"]["bboxes"]
        indexes = part["metadata"]["extra_data"]["indexes"]
        pages = part["metadata"]["extra_data"]["pages"]
        text = part["text"]
        for index, bbox in enumerate(bboxes):
            key = f"{pages[index]}-" + "-".join([str(int(one)) for one in bbox])
            if index == len(bboxes) - 1:
                val = text[indexes[index][0] :]
            else:
                val = text[indexes[index][0] : indexes[index][1]]
            res[key] = {"text": val, "type": part["type"], "part_id": part_index}
    return res


def upload_preview_file_to_minio(original_file_path: str, preview_file_path: str):
    if os.path.basename(original_file_path).split(".")[0] != os.path.basename(preview_file_path).split(".")[0]:
        logger.error(f"Original and preview file paths do not match: {original_file_path} vs {preview_file_path}")

    minio_client = get_minio_storage_sync()
    object_name = KnowledgeUtils.get_tmp_preview_file_object_name(original_file_path)
    with open(preview_file_path, "rb") as file_obj:
        # Upload preview file tominio
        minio_client.put_object_tmp_sync(object_name=object_name, file=file_obj.read())
    return object_name


async def async_upload_preview_file_to_minio(original_file_path: str, preview_file_path: str):
    if os.path.basename(original_file_path).split(".")[0] != os.path.basename(preview_file_path).split(".")[0]:
        logger.error(f"Original and preview file paths do not match: {original_file_path} vs {preview_file_path}")

    minio_client = await get_minio_storage()
    object_name = KnowledgeUtils.get_tmp_preview_file_object_name(original_file_path)
    async with aiofiles.open(preview_file_path, "rb") as file_obj:
        # Upload preview file tominio
        await minio_client.put_object_tmp(object_name=object_name, file=await file_obj.read())
    return object_name


def parse_document_title(title: str) -> str:
    """
    Parse document titles, removing special characters and extra spaces
    :param title: Original title
    :return: Post-processing title
    """
    # Removing the Thinking Model'sthinkChange Content
    title = re.sub("<think>.*</think>", "", title, flags=re.S).strip()

    # If there is amd The code fast marker removes the code block marker
    if final_title := extract_code_blocks(title):
        title = "\n".join(final_title)
    return title


def text_knowledge(db_knowledge: Knowledge, db_file: KnowledgeFile, documents: list[Document]) -> dict:
    """Write caller-provided text chunks into a document knowledge base.

    Used by the open API ``POST /api/v2/filelib/chunks_string``. The chunks get the
    metadata of the file upload pipeline (see ``KnowledgeChunksPipeline``), and the
    stores are initialized like ``addEmbedding`` does. Any failure is raised; the
    caller removes the unfinished file record.
    """
    vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
        db_file.user_id, knowledge=db_knowledge, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
    )
    vector_client = KnowledgeUtils.ensure_milvus_schema_ready(
        invoke_user_id=db_file.user_id,
        knowledge=db_knowledge,
        vector_client=vector_client,
    )
    es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(
        knowledge=db_knowledge, metadata_schemas=KNOWLEDGE_RAG_METADATA_SCHEMA
    )
    logger.info(f"vector_init_conn_done col={db_knowledge.collection_name} index={db_knowledge.index_name}")

    pipeline = KnowledgeChunksPipeline(
        invoke_user_id=db_file.user_id,
        db_file=db_file,
        documents=documents,
        vector_store=[vector_client, es_client],
    )
    pipeline_result = pipeline.run()
    logger.info(
        f"text_chunks_ingested knowledge_id={db_knowledge.id} file_id={db_file.id} "
        f"chunks={len(pipeline_result.documents)}"
    )

    db_file.status = KnowledgeFileStatus.SUCCESS.value
    db_file = KnowledgeFileDao.update(db_file)
    return db_file.model_dump()


def QA_save_knowledge(db_knowledge: Knowledge, QA: QAKnowledge):
    """Usetext Importknowledge"""

    questions = QA.questions
    answer = json.loads(QA.answers)[0]
    extra = {}
    if QA.extra_meta:
        extra = json.loads(QA.extra_meta) or {}
    extra.update({"answer": answer, "main_question": questions[0]})
    docs = [Document(page_content=question, metadata=extra) for question in questions]
    try:
        vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(
            invoke_user_id=QA.user_id, knowledge=db_knowledge, metadata_schemas=QA_KNOWLELDGE_METADATA_SCHEMA
        )
        es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(knowledge=db_knowledge)
        logger.info(f"vector_init_conn_done col={db_knowledge.collection_name} index={db_knowledge.index_name}")
        # Unificationdocument
        metadata = [
            QAKnowledgeMetadata(
                file_id=QA.id,
                knowledge_id=f"{db_knowledge.id}",
                page=doc.metadata.pop("page", 1),
                source=doc.metadata.pop("source", ""),
                bbox=doc.metadata.pop("bbox", ""),
                title=doc.metadata.pop("title", ""),
                chunk_index=index,
                extra=json.dumps(doc.metadata, ensure_ascii=False),
            ).model_dump()
            for index, doc in enumerate(docs)
        ]
        vector_client.add_texts(texts=[t.page_content for t in docs], metadatas=metadata)
        logger.info("qa_save_knowledge add vector over")
        es_client.add_texts(texts=[t.page_content for t in docs], metadatas=metadata)
        logger.info("qa_save_knowledge add es over")

        QA.status = QAStatus.ENABLED.value
        QA.remark = ""
        KnowledgeFileDao.update(QA)
    except Exception as e:
        logger.exception("QA ingestion failed for qa={}", QA.id)
        QA.status = QAStatus.FAILED.value
        error = e if isinstance(e, BaseErrorCode) else KnowledgeFileFailedError(exception=e)
        QA.remark = error.to_json_str()
        KnowledgeFileDao.update(QA)

    return QA


def add_qa(db_knowledge: Knowledge, data: QAKnowledgeUpsert) -> QAKnowledge:
    """Usetext ImportQAknowledge"""
    if db_knowledge.type != 1:
        raise Exception("knowledge type error")
    if data.knowledge_id != db_knowledge.id:
        raise NotFoundError()
    qa_db = None
    if data.id is not None:
        qa_db = QAKnoweldgeDao.get_qa_knowledge_by_primary_id(data.id)
        if qa_db is None or qa_db.knowledge_id != db_knowledge.id or qa_db.tenant_id != db_knowledge.tenant_id:
            raise NotFoundError()
    # The authenticated parent's owner is authoritative, never a request field.
    data.tenant_id = db_knowledge.tenant_id
    try:
        # Similar question unified insertion
        questions = data.questions
        if questions:
            if qa_db is not None:
                qa_db.questions = questions
                qa_db.answers = data.answers
                qa = QAKnoweldgeDao.update(qa_db)
                # Needs to be deleted before insertion
                delete_vector_data(db_knowledge, [data.id])
            else:
                qa = QAKnoweldgeDao.insert_qa(data)
                telemetry_service.log_event_sync(
                    user_id=qa.user_id, event_type=BaseTelemetryTypeEnum.NEW_KNOWLEDGE_FILE, trace_id=trace_id_var.get()
                )

            # Right.questionTo be performedembedding, and then enter the Knowledge Base
            qa = QA_save_knowledge(db_knowledge, qa)
            return qa
    except Exception as e:
        logger.exception(e)
        raise e


def qa_status_change(qa_db: QAKnowledge, target_status: int, db_knowledge: Knowledge):
    """QA State toggle"""

    if qa_db.status == target_status:
        logger.info("qa status is same, skip")
        return
    if target_status == QAStatus.DISABLED.value:
        delete_vector_data(db_knowledge, [qa_db.id])
        qa_db.status = target_status
        QAKnoweldgeDao.update(qa_db)
    else:
        qa_db.status = QAStatus.PROCESSING.value
        QAKnoweldgeDao.update(qa_db)
        QA_save_knowledge(db_knowledge, qa_db)
    return qa_db


async def list_qa_by_knowledge_id(
    knowledge_id: int,
    page_size: int = 10,
    page_num: int = 1,
    question: str | None = None,
    answer: str | None = None,
    keyword: str | None = None,
    status: int | None = None,
) -> list[Any] | tuple[Any, Any]:
    """Get all under knowledge baseqa"""
    if not knowledge_id:
        return []

    count_sql = select(func.count(QAKnowledge.id)).where(QAKnowledge.knowledge_id == knowledge_id)
    list_sql = select(QAKnowledge).where(QAKnowledge.knowledge_id == knowledge_id)

    if status:
        count_sql = count_sql.where(QAKnowledge.status == status)
        list_sql = list_sql.where(QAKnowledge.status == status)

    if question:
        count_sql = count_sql.where(QAKnowledge.questions.like(f"%{question}%"))
        list_sql = list_sql.where(QAKnowledge.questions.like(f"%{question}%"))

    if answer:
        count_sql = count_sql.where(QAKnowledge.answers.like(f"%{answer}%"))
        list_sql = list_sql.where(QAKnowledge.answers.like(f"%{answer}%"))

    if keyword:
        count_sql = count_sql.where(
            or_(
                QAKnowledge.questions.like(f"%{keyword}%"),
                QAKnowledge.answers.like(f"%{keyword}%"),
            )
        )
        list_sql = list_sql.where(
            or_(
                QAKnowledge.answers.like(f"%{keyword}%"),
                QAKnowledge.questions.like(f"%{keyword}%"),
            )
        )

    list_sql = list_sql.order_by(QAKnowledge.update_time.desc()).limit(page_size).offset((page_num - 1) * page_size)
    count = await QAKnoweldgeDao.total_count(count_sql)
    list_qa = await QAKnoweldgeDao.query_by_condition(list_sql)

    return list_qa, count


def delete_vector_data(knowledge: Knowledge, file_ids: list[int]):
    """Delete vector data, Want to make a general purpose that can be dockedlangchainright of privacyvectorDB"""
    # for qa knowledge!!!
    # <g id="Bold">Medical Treatment:</g>vectordb
    vectore_client = KnowledgeRag.init_knowledge_milvus_cleanup_sync(knowledge)
    # A failed first ingestion may never have created either search index.
    if vectore_client.col is not None:
        res = vectore_client.col.delete(f"file_id in {file_ids}", timeout=10)
        logger.info(f"act=delete_vector file_id={file_ids} res={res}")

    # elastic
    esvectore_client = KnowledgeRag.init_knowledge_es_cleanup_sync(knowledge)
    index_name = knowledge.index_name or knowledge.collection_name

    if esvectore_client and esvectore_client.client.indices.exists(index=index_name):
        res = esvectore_client.client.delete_by_query(
            index=index_name, body={"query": {"terms": {"metadata.file_id": file_ids}}}
        )
        logger.info(f"act=delete_es  res={res}")
    return True


def recommend_question(
    invoke_user_id: int, question: str, answer: str, number: int = 3, tenant_id: int | None = None
) -> list[str]:
    from langchain_classic.chains.llm import LLMChain
    from langchain_core.prompts.prompt import PromptTemplate

    prompt = """- Role: Problem Generation Specialist
        - Background: Users want to generate similar questions based on given questions and answers through artificial intelligence models in order to expand the knowledge base or for educational and testing purposes.
        - Profile: You are a professional data analyst and language modeler who specializes in extracting patterns from existing data and generating new relevant questions.
        - Constrains: Ensure that the generated questions are semantically similar to the original questions, while maintaining diversity and avoiding duplication.
        - Workflow:
        1. Analyze questions and answers entered by users and extract keywords and topics.
        2. Create similar questions based on extracted keywords and topics.
        3. Verify that the generated questions are semantically similar to the original questions and ensure diversity.
        - Examples:
        Question:"What is the capital of France?"
        Answers:"Paris"
        Buat3similar questions:
        - "What is the name of the capital of France?"
        - "Which city is the capital of France?"
        - "What country's capital is Paris?"

        Please usejson Return
        {{"questions": Generated Question List}}

        Here are the questions and answers provided by the user:
        Question:{question}
        Answers:{answer}

        You generated{number}similar questions:
    """
    llm = LLMService.get_knowledge_similar_llm(invoke_user_id, tenant_id=tenant_id)
    if not llm:
        raise KnowledgeSimilarError.http_exception()

    llm_chain = LLMChain(llm=llm, prompt=PromptTemplate.from_template(prompt))
    try:
        gen_question = llm_chain.predict(question=question, answer=answer, number=number)
    except Exception as e:
        logger.exception("recommend_question llm call failed")
        raise to_llm_invoke_error(llm, e) from e
    try:
        code_ret = extract_code_blocks(gen_question)
        if code_ret:
            question_dict = json.loads(code_ret[0])
            return question_dict["questions"]
        elif gen_question:
            question_dict = json.loads(gen_question)
            return question_dict.get("questions", [])
        else:
            logger.info("md_code_extract_error {}", gen_question)
        return []
    except Exception as exc:
        logger.error("recommend_question json.loads error:{}", gen_question)
        raise KnowledgeRecommendQuestionError(exception=exc, message=gen_question)


def extract_code_blocks(markdown_code_block: str):
    # Define regular expression patterns
    pattern = r"```\w*\s*(.*?)```"

    # Use re.DOTALL letting . Ability to match line breaks
    matches = re.findall(pattern, markdown_code_block, re.DOTALL)

    # Remove whitespace at both ends of each code block
    return [match.strip() for match in matches]
