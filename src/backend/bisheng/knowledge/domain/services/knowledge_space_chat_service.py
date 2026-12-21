import asyncio
import json
from collections.abc import AsyncIterator
from copy import deepcopy
from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.vectorstores import VectorStore
from loguru import logger

from bisheng.api.services.workstation import WorkStationService
from bisheng.api.v1.schema.chat_schema import ChatMessageHistoryResponse
from bisheng.api.v1.schemas import ChatResponse, KnowledgeSpaceConfig
from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_prompt_helper import (
    annotate_rag_documents_with_citations,
    cache_citation_registry_items,
    collect_rag_citation_registry_items,
    save_message_citations,
    select_registry_items_for_persistence,
    strip_unregistered_citation_markers,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import NotFoundError
from bisheng.common.errcode.knowledge import KnowledgeTypeNotSupportedError
from bisheng.common.errcode.workstation import LLMRateLimitError
from bisheng.common.utils.title_generator import generate_conversation_title_async
from bisheng.core.prompts.manager import get_prompt_manager
from bisheng.core.vectorstore.multi_retriever import MultiRetriever
from bisheng.database.constants import MessageCategory
from bisheng.database.models.flow import FlowType
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao
from bisheng.database.models.tag import TagBusinessTypeEnum, TagDao
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFileDao
from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao
from bisheng.knowledge.domain.repositories.interfaces.knowledge_chat_session_repository import (
    KnowledgeChatSessionRepository,
)
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.knowledge.rag.version_filter import build_primary_only_filter
from bisheng.llm.domain import LLMService
from bisheng.llm.domain.services.model_rate_limit import (
    ClaimedAttempt,
    ModelCallContext,
    ModelCallEntry,
    ModelCallResumeMode,
    ModelRateLimitService,
)
from bisheng.llm.domain.utils import extract_reasoning_content
from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool
from bisheng.utils import generate_uuid

_background_tasks: set[asyncio.Task[Any]] = set()

# How long the round may wait for the title before finalizing without it. Kept
# short on purpose: the answer is already on screen by then and the input stays
# locked until the closing event, so this is dead time the user can feel. It only
# ever applies to the first round of a conversation, and since the title starts
# generating before retrieval it is normally ready well before the wait begins.
SESSION_TITLE_WAIT_SECONDS = 2.0


class _OpenApiRecallChannel(VectorStore):
    """Feed a COFCO-projected score batch into the existing multi-KB retriever."""

    def __init__(self, recall: asyncio.Task, channel: int):
        self.recall, self.channel = recall, channel

    async def asimilarity_search_with_relevance_scores(self, query, **kwargs):
        return (await self.recall)[self.channel]

    def similarity_search(self, query, k=4, **kwargs):
        raise NotImplementedError("Async retrieval-only source")

    @classmethod
    def from_texts(cls, texts, embedding, metadatas=None, **kwargs):
        raise NotImplementedError("Retrieval-only source")


class KnowledgeSpaceChatService:
    """Service class for handling Knowledge Space AI Chat operations"""

    def __init__(self, request: Request, login_user: UserPayload):
        self.request = request
        self.login_user = login_user
        self.chat_session_repo: KnowledgeChatSessionRepository | None = None

    def _chat_session_repository(self) -> KnowledgeChatSessionRepository:
        if self.chat_session_repo is None:
            raise RuntimeError("KnowledgeChatSessionRepository is not configured")
        return self.chat_session_repo

    def _permission_service(self):
        from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

        if not hasattr(self, "_knowledge_space_permission_service"):
            self._knowledge_space_permission_service = KnowledgeSpaceService(self.request, self.login_user)
        return self._knowledge_space_permission_service

    def _visibility_service(self):
        """F029: lazy KnowledgeFileVisibilityService for the two-layer view_file filter."""
        from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
            KnowledgeFileVisibilityService,
        )

        if not hasattr(self, "_knowledge_file_visibility_service"):
            svc = KnowledgeFileVisibilityService(self.request, self.login_user)
            svc.version_repo = getattr(self, "version_repo", None)
            self._knowledge_file_visibility_service = svc
        return self._knowledge_file_visibility_service

    def _qa_filter_conf(self):
        """F029 retrieval-loop config (multipliers, base k)."""
        try:
            from bisheng.common.services.config_service import settings

            return settings.knowledge_qa_filter
        except (AttributeError, ImportError):
            from bisheng.core.config.settings import KnowledgeQAFilterConf

            return KnowledgeQAFilterConf()

    async def _require_space_view_permission(self, space_id: int):
        svc = self._permission_service()
        await svc._require_read_permission(space_id)
        await svc._require_action("knowledge_space", space_id, "visible")

    async def _require_folder_view_permission(self, space_id: int, folder_id: int):
        svc = self._permission_service()
        return await svc._require_folder_action(
            space_id,
            folder_id,
            "visible",
        )

    async def _require_file_view_permission(self, space_id: int, file_id: int):
        svc = self._permission_service()
        file_record = await svc._require_file_action(
            file_id,
            "visible",
            space_id=space_id,
        )
        # A file parked behind a pending change request is not chattable either.
        await self._visibility_service().require_file_change_visible(
            space_id=space_id,
            resource_id=file_id,
        )
        return file_record

    @staticmethod
    async def _prepare_rag_citation_context(
        documents: list[Document],
    ) -> tuple[str, list[CitationRegistryItemSchema]]:
        annotated_documents = annotate_rag_documents_with_citations(documents)
        citation_items = collect_rag_citation_registry_items(annotated_documents)
        await cache_citation_registry_items(citation_items)
        context = "\n".join(KnowledgeUtils.format_retrieved_chunk(doc) for doc in annotated_documents)
        return context, citation_items

    @classmethod
    def generate_flow_id_for_file(cls, knowledge_id: int, file_id: int) -> str:
        """Generate a unique flow_id representation for a single file chat"""
        return f"space_{knowledge_id}_file_{file_id}"

    @classmethod
    def generate_flow_id_for_folder(cls, knowledge_id: int, folder_id: int = 0) -> str:
        """Generate a unique flow_id representation for a folder chat"""
        return f"space_{knowledge_id}_folder_{folder_id}"

    async def chat_single_file(
        self,
        knowledge_id: int,
        file_id: int,
        query: str,
        model_id: int,
        call_context: ModelCallContext | None = None,
    ) -> AsyncIterator[ChatResponse]:
        """Single file RAG query"""
        # Verify file exists and is a file
        file_record = await self._require_file_view_permission(knowledge_id, file_id)
        # F029/AC-09: trace that the view_file gate passed; the document_id == file_id
        # filter on the retriever guarantees no chunks from other files can leak.
        logger.debug(
            "chat_single_file: view_file check passed | file_id={} space_id={}",
            file_id,
            knowledge_id,
        )

        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise NotFoundError(msg="Knowledge space not found for chat")

        flow_id = self.generate_flow_id_for_file(knowledge_id, file_id)

        session = await self._chat_session_repository().find_first_by_effective_entry(
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            session = await MessageSessionDao.async_insert_one(
                MessageSession(
                    chat_id=generate_uuid(),
                    flow_id=flow_id,
                    flow_name=file_record.file_name,
                    flow_type=FlowType.KNOLEDGE_SPACE.value,
                    user_id=self.login_user.user_id,
                )
            )
        milvus_vector = await KnowledgeRag.init_knowledge_milvus_vectorstore(self.login_user.user_id, knowledge=space)
        vector_retriever = milvus_vector.as_retriever(
            search_kwargs={"k": 100, "param": {"ef": 110}, "expr": f"document_id == {file_id}"}
        )
        es_vector = await KnowledgeRag.init_knowledge_es_vectorstore(knowledge=space)
        es_retriever = es_vector.as_retriever(search_kwargs={"filter": [{"term": {"metadata.document_id": file_id}}]})
        async for one in self.space_rag(
            session,
            vector_retriever,
            es_retriever,
            query,
            model_id,
            None,
            recovery_metadata={"mode": "file", "space_id": knowledge_id, "file_id": file_id},
            call_context=call_context,
        ):
            yield one

    async def recover_attempt(
        self,
        attempt: ClaimedAttempt,
        question_message: ChatMessage,
    ) -> AsyncIterator[ChatResponse]:
        try:
            question = json.loads(question_message.message or "{}")
            extra = json.loads(question_message.extra or "{}")
            recovery = extra["recovery_request"]
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise NotFoundError(msg="Knowledge chat recovery metadata is unavailable") from exc
        context = ModelCallContext(
            tenant_id=self.login_user.tenant_id,
            user_id=self.login_user.user_id,
            model_id=attempt.model_id,
            entry=ModelCallEntry.KNOWLEDGE,
            execution_id=attempt.execution_id,
            attempt_id=attempt.attempt_id,
            subject_type="chat_message",
            subject_id=str(question_message.id),
            resume_mode=ModelCallResumeMode.READ_ONLY_REINVOKE,
            action=attempt.action,
        )
        if recovery.get("mode") == "file":
            async for event in self.chat_single_file(
                int(recovery["space_id"]),
                int(recovery["file_id"]),
                str(question.get("query", "")),
                attempt.model_id,
                call_context=context,
            ):
                yield event
            return
        if recovery.get("mode") == "folder":
            async for event in self.chat_folder(
                int(recovery["space_id"]),
                int(recovery.get("folder_id", 0)),
                str(recovery["chat_id"]),
                str(question.get("query", "")),
                attempt.model_id,
                question.get("tags"),
                recovery.get("selected_ids"),
                call_context=context,
            ):
                yield event
            return
        raise NotFoundError(msg="Knowledge chat recovery mode is unavailable")

    async def space_rag(
        self,
        session,
        vector_retriever,
        es_retriever,
        query: str,
        model_id: int,
        tags: Any = None,
        recovery_metadata: dict[str, Any] | None = None,
        call_context: ModelCallContext | None = None,
    ) -> AsyncIterator[ChatResponse]:
        title_task = self._start_session_title_task(session, query)
        retriever_tool = KnowledgeRetrieverTool(
            vector_retriever=vector_retriever,
            elastic_retriever=es_retriever,
            max_content=(await self.get_space_llm_config(model_id=model_id))[1].max_chunk_size,
            sort_by_source_and_index=True,
        )
        finally_docs: list[Document] = await retriever_tool.ainvoke(query)
        async for event in self._render_rag_response(
            session,
            finally_docs,
            query,
            model_id,
            tags,
            recovery_metadata=recovery_metadata,
            call_context=call_context,
            title_task=title_task,
        ):
            yield event

    @staticmethod
    async def generate_conversation(user_id: int, chat_id: str, question: str) -> str | None:
        """Name a conversation after its question and persist the name.

        The answer is deliberately not an input: the question already carries the
        topic, and waiting for a reply that may never arrive would only delay the
        name.
        """
        llm_conf = await LLMService.get_workbench_llm()
        if not llm_conf or not llm_conf.chat_title_llm or not llm_conf.chat_title_llm.id:
            logger.debug("not found chat title llm")
            return None
        llm = await LLMService.get_bisheng_llm(
            model_id=llm_conf.chat_title_llm.id,
            app_id=ApplicationTypeEnum.DAILY_CHAT.value,
            app_name="knowledge_sapce_chat_title",
            app_type=ApplicationTypeEnum.DAILY_CHAT,
            user_id=user_id,
        )
        title = await generate_conversation_title_async(question=question, llm=llm)
        await MessageSessionDao.update_session_name(chat_id, title)
        return title

    def _start_session_title_task(self, session, query: str) -> asyncio.Task[str | None] | None:
        """Start naming the conversation as soon as the question is known.

        The title is derived from the question alone, so it does not have to wait
        for the answer: starting here lets it be generated while retrieval and the
        answer stream are still running, and by the time the round finishes it is
        usually ready to travel back on the closing event. Returns ``None`` when
        the conversation already has a name.
        """
        if session.name:
            return None
        title_task = asyncio.create_task(
            self.generate_conversation(
                user_id=self.login_user.user_id,
                chat_id=session.chat_id,
                question=query,
            )
        )
        _background_tasks.add(title_task)
        title_task.add_done_callback(_background_tasks.discard)
        return title_task

    @staticmethod
    async def _resolve_session_title(title_task: asyncio.Task[str | None] | None) -> str | None:
        """Collect the generated title if it lands before the round is finalized.

        ``asyncio.wait`` rather than ``wait_for``: a timeout must leave the task
        running, otherwise a slow title model would lose the name entirely instead
        of just missing this round's closing event.
        """
        if title_task is None:
            return None
        done, _ = await asyncio.wait({title_task}, timeout=SESSION_TITLE_WAIT_SECONDS)
        if title_task not in done:
            return None
        try:
            return title_task.result()
        except Exception:
            # Naming a conversation is cosmetic; the answer itself is already
            # streamed and persisted, so a failure here must not fail the round.
            logger.exception("conversation title generation failed")
            return None

    async def single_file_history(
        self, knowledge_id: int, file_id: int, page_size: int = 20
    ) -> list[ChatMessageHistoryResponse]:
        await self._require_file_view_permission(knowledge_id, file_id)
        flow_id = self.generate_flow_id_for_file(knowledge_id, file_id)

        session = await self._chat_session_repository().find_first_by_effective_entry(
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            return []
        return await ChatSessionService.get_chat_history(session.chat_id, session.flow_id, page_size=page_size)

    async def clear_file_history(self, knowledge_id: int, file_id: int) -> bool:
        await self._require_file_view_permission(knowledge_id, file_id)
        flow_id = self.generate_flow_id_for_file(knowledge_id, file_id)
        session = await self._chat_session_repository().find_first_by_effective_entry(
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            return True
        await ChatMessageDao.adelete_by_user_chat_id(chat_id=session.chat_id, user_id=self.login_user.user_id)
        return True

    async def get_chat_folder_session(self, space_id: int, folder_id: int) -> list[MessageSession]:
        """Query sessions for a specific folder_id"""
        if folder_id:
            await self._require_folder_view_permission(space_id, folder_id)
        else:
            await self._require_space_view_permission(space_id)

        flow_id = self.generate_flow_id_for_folder(space_id, folder_id)

        session = await self._chat_session_repository().list_by_effective_entry(
            flow_id,
            self.login_user.user_id,
        )
        return session

    async def create_chat_folder_session(self, space_id: int, folder_id: int) -> MessageSession:
        await self._require_space_view_permission(space_id)
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise NotFoundError(msg="Knowledge space not found for chat")
        flow_name = space.name
        if folder_id:
            folder_record = await self._require_folder_view_permission(space_id, folder_id)
            flow_name = f"{flow_name}-{folder_record.file_name}"
        flow_id = self.generate_flow_id_for_folder(space_id, folder_id)
        session = await MessageSessionDao.async_insert_one(
            MessageSession(
                chat_id=generate_uuid(),
                flow_id=flow_id,
                flow_type=FlowType.KNOLEDGE_SPACE.value,
                flow_name=f"Knowledge Space Dir: {flow_name}",
                user_id=self.login_user.user_id,
            )
        )
        return session

    async def delete_chat_folder_session(self, space_id: int, folder_id: int, chat_id: str) -> bool:
        if folder_id:
            await self._require_folder_view_permission(space_id, folder_id)
        else:
            await self._require_space_view_permission(space_id)
        flow_id = self.generate_flow_id_for_folder(space_id, folder_id)
        session = await self._chat_session_repository().get_by_chat_and_effective_entry(
            chat_id,
            flow_id,
            self.login_user.user_id,
        )
        if session:
            await MessageSessionDao.delete_session(chat_id=chat_id)
        return True

    async def get_chat_folder_history(
        self, space_id: int, folder_id: int, chat_id: str, page_size: int = 20
    ) -> list[ChatMessageHistoryResponse]:
        if folder_id:
            await self._require_folder_view_permission(space_id, folder_id)
        else:
            await self._require_space_view_permission(space_id)
        flow_id = self.generate_flow_id_for_folder(space_id, folder_id)
        session = await self._chat_session_repository().get_by_chat_and_effective_entry(
            chat_id,
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            return []
        return await ChatSessionService.get_chat_history(chat_id, session.flow_id, page_size=page_size)

    async def delete_chat_folder_history(self, space_id: int, folder_id: int, chat_id: str) -> bool:
        if folder_id:
            await self._require_folder_view_permission(space_id, folder_id)
        else:
            await self._require_space_view_permission(space_id)
        flow_id = self.generate_flow_id_for_folder(space_id, folder_id)
        session = await self._chat_session_repository().get_by_chat_and_effective_entry(
            chat_id,
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            return True
        await ChatMessageDao.adelete_by_user_chat_id(chat_id=session.chat_id, user_id=self.login_user.user_id)
        return True

    async def _build_folder_search_kwargs(
        self,
        knowledge_id: int,
        target_file_ids: list[int] | None,
    ) -> tuple[dict | None, dict | None]:
        """Compute Milvus and ES search_kwargs with primary-version-only filtering.

        Args:
            knowledge_id: the knowledge space id being queried.
            target_file_ids: None means "whole space"; a list (possibly empty) means
                "specific files" derived from folder/tag resolution.

        Returns:
            (milvus_search_kwargs, es_search_kwargs)
            Both are None when target_file_ids is non-None but empty (caller should
            skip retriever construction).
        """
        # Fetch non-primary file ids once, used in both branches.
        excluded = sorted(await self._visibility_service()._non_primary_ids(knowledge_id))

        if target_file_ids is None:
            # Branch A: whole-space query — apply not-in filter when exclusions exist.
            milvus_expr, es_filter = build_primary_only_filter(excluded)
            milvus_kwargs: dict = {"k": 100, "param": {"ef": 110}}
            es_kwargs: dict = {"k": 100}
            if milvus_expr is not None:
                milvus_kwargs["expr"] = milvus_expr
            if es_filter:
                es_kwargs["filter"] = es_filter
            return milvus_kwargs, es_kwargs

        # Branch B: specific files — remove non-primary ids from the target set.
        excluded_set = set(excluded)
        effective_target = [fid for fid in target_file_ids if fid not in excluded_set]

        if not effective_target:
            # All candidates are non-primary or the set was already empty.
            return None, None

        # The in-clause already restricts to primary files; no must_not needed.
        milvus_kwargs = {
            "k": 100,
            "param": {"ef": 110},
            "expr": f"document_id in {effective_target}",
        }
        es_kwargs = {
            "k": 100,
            "filter": [{"terms": {"metadata.document_id": effective_target}}],
        }
        return milvus_kwargs, es_kwargs

    async def _retrieve_and_filter(
        self,
        *,
        space,
        query: str,
        candidate_file_ids: list[int] | None,
        max_content: int,
        sort_by_source_and_index: bool = True,
    ) -> list[Document]:
        """F029: two-layer view_file filter retrieval loop (AD-01 / AD-03).

        Returns docs whose ``document_id`` belongs to a file the current user
        has ``view_file`` on. Caps at two retrieval attempts; emits one
        structured ``permission_filter`` log line per attempt (AC-27).
        """
        visibility = self._visibility_service()
        conf = self._qa_filter_conf()

        index_filter = await visibility.build_index_prefilter(space.id, candidate_file_ids)
        if index_filter.is_empty:
            logger.info(
                "permission_filter | space_id={} strategy=empty accessible_ids_size={} "
                "prefilter_candidate_size=0 retrieval_attempts=0 post_filter_dropped_count=0",
                space.id,
                index_filter.accessible_size,
            )
            return []

        base_milvus_expr = index_filter.milvus_expr
        base_es_filter = index_filter.es_filter or []
        multipliers = (
            conf.retrieval_initial_multiplier,
            conf.retrieval_expansion_multiplier,
        )

        survivors: list[Document] = []
        for attempt_idx, multiplier in enumerate(multipliers, start=1):
            base_k = 100  # current retrieval default; multiplier scales it
            milvus_kwargs: dict[str, Any] = {
                "k": base_k * multiplier,
                "param": {"ef": 110},
            }
            if base_milvus_expr:
                milvus_kwargs["expr"] = base_milvus_expr
            if index_filter.recycle_aware:
                milvus_kwargs["consistency_level"] = "Strong"
            es_kwargs: dict[str, Any] = {"k": base_k * multiplier}
            if base_es_filter:
                es_kwargs["filter"] = base_es_filter

            milvus_vector = await KnowledgeRag.init_knowledge_milvus_vectorstore(
                self.login_user.user_id, knowledge=space
            )
            es_vector = await KnowledgeRag.init_knowledge_es_vectorstore(knowledge=space)
            vector_retriever = milvus_vector.as_retriever(search_kwargs=milvus_kwargs)
            es_retriever = es_vector.as_retriever(search_kwargs=es_kwargs)

            retriever_tool = KnowledgeRetrieverTool(
                vector_retriever=vector_retriever,
                elastic_retriever=es_retriever,
                max_content=max_content,
                sort_by_source_and_index=sort_by_source_and_index,
            )
            projected_query = await visibility.project_mutation_retrieval_query(
                space_id=space.id,
                query=query,
            )
            docs: list[Document] = await retriever_tool.ainvoke(projected_query)
            docs = await visibility.project_mutation_retrieval_names(space_id=space.id, documents=docs)

            unique_file_ids = {
                int(d.metadata.get("document_id"))
                for d in docs
                if d.metadata and d.metadata.get("document_id") is not None
            }
            permitted = await visibility.post_filter_retrievable_files(space.id, unique_file_ids)
            survivors = [d for d in docs if int(d.metadata.get("document_id", -1)) in permitted]
            dropped = len(docs) - len(survivors)

            logger.info(
                "permission_filter | space_id={} strategy={} accessible_ids_size={} "
                "prefilter_candidate_size={} retrieval_attempts={} "
                "post_filter_dropped_count={}",
                space.id,
                index_filter.strategy,
                index_filter.accessible_size,
                len(docs),
                attempt_idx,
                dropped,
            )

            if survivors:
                break  # AD-03: stop on first non-empty attempt

        return survivors

    async def _render_rag_response(
        self,
        session,
        finally_docs: list[Document],
        query: str,
        model_id: int,
        tags: Any = None,
        call_context: ModelCallContext | None = None,
        recovery_metadata: dict[str, Any] | None = None,
        title_task: asyncio.Task[str | None] | None = None,
    ) -> AsyncIterator[ChatResponse]:
        """F029: prompt rendering + LLM streaming, given pre-fetched docs.

        Extracted from ``space_rag`` so ``chat_folder`` can drive retrieval via
        ``_retrieve_and_filter`` while reusing the unchanged prompt + stream path.
        """
        llm, space_conf = await self.get_space_llm_config(model_id=model_id)
        history = await self.get_history(chat_id=session.chat_id, limit=4)
        if call_context is not None and history:
            # Recovery reuses the last persisted user question; do not include it
            # twice when rebuilding the prompt.
            history = history[:-1]
        if call_context is None:
            attempt_id = str(uuid4())
            question_message = await ChatMessageDao.ainsert_one(
                ChatMessage(
                    category=MessageCategory.QUESTION,
                    message=json.dumps(
                        {"query": query, "tags": tags, "model_id": model_id},
                        ensure_ascii=False,
                    ),
                    extra=json.dumps(
                        {
                            "recovery_request": recovery_metadata or {},
                        }
                    ),
                    chat_id=session.chat_id,
                    flow_id=session.flow_id,
                    user_id=self.login_user.user_id,
                    type="end",
                    is_bot=False,
                )
            )
            yield ChatResponse(
                category=MessageCategory.QUESTION,
                is_bot=False,
                type="over",
                message={"create_time": question_message.create_time},
            )
            execution_id = str(question_message.id)
            call_context = ModelCallContext(
                tenant_id=self.login_user.tenant_id,
                user_id=self.login_user.user_id,
                model_id=model_id,
                entry=ModelCallEntry.KNOWLEDGE,
                execution_id=execution_id,
                attempt_id=attempt_id,
                subject_type="chat_message",
                subject_id=str(question_message.id),
                resume_mode=ModelCallResumeMode.READ_ONLY_REINVOKE,
            )
        rate_limit_service = ModelRateLimitService()
        states = await rate_limit_service.list_model_states(self.login_user.tenant_id, [model_id])
        observed_status_version = states[model_id].status_version
        logger.debug(f"retrieved_finally_docs: {len(finally_docs)}")
        file_content, citation_items = await self._prepare_rag_citation_context(finally_docs)

        prompt_service = await get_prompt_manager()

        if space_conf.system_prompt:
            inputs = [
                SystemMessage(content=space_conf.system_prompt.format(cur_date=datetime.now().strftime("%Y-%m-%d"))),
                HumanMessage(
                    content=space_conf.user_prompt.format(retrieved_file_content=file_content, question=query)
                ),
            ]
        else:
            prompt_obj = prompt_service.render_prompt(
                namespace="knowledge_space",
                prompt_name="rag_prompt",
                cur_date=datetime.now().strftime("%Y-%m-%d"),
                retrieved_file_content=file_content,
                question=query,
            )
            inputs = [SystemMessage(content=prompt_obj.prompt.system), HumanMessage(content=prompt_obj.prompt.user)]
        answer = ""
        reasoning_content = ""
        if history:
            history.append(inputs[1])
            history.insert(0, inputs[0])
            inputs = history

        logger.info(
            "space_rag llm inputs | chat_id={} model_id={} retrieved_chunks={} | messages={}",
            session.chat_id,
            model_id,
            len(finally_docs),
            [{"role": m.type, "content": m.content} for m in inputs],
        )

        try:
            async for one in llm.astream(inputs):
                chunk_reasoning_content = extract_reasoning_content(one)
                yield ChatResponse(
                    category=MessageCategory.STREAM,
                    message={
                        "content": one.content,
                        "reasoning_content": chunk_reasoning_content,
                    },
                    type="stream",
                )
                reasoning_content += chunk_reasoning_content
                answer += one.content
        except Exception as exc:
            observation = await rate_limit_service.observe_call_failure(call_context, exc)
            if observation is None:
                raise
            raise LLMRateLimitError(
                execution_id=observation.execution_id,
                attempt_id=observation.attempt_id,
                error_type="rate_limit",
                rate_limit_state=(
                    observation.rate_limit_state.value if observation.rate_limit_state is not None else None
                ),
                busy_until=(observation.busy_until.isoformat() if observation.busy_until is not None else None),
                status_version=observation.status_version,
                recovery_subject_id=observation.subject_id,
                model_id=observation.model_id,
            ) from exc

        # Resolve citations before persisting: markers the registry did not keep
        # must not reach the stored answer, so the strip has to run first.
        cited_items = select_registry_items_for_persistence(citation_items, answer)
        answer = strip_unregistered_citation_markers(answer, cited_items)

        answer_message = await ChatMessageDao.ainsert_one(
            ChatMessage(
                category=MessageCategory.ANSWER,
                message=json.dumps({"content": answer, "reasoning_content": reasoning_content}, ensure_ascii=False),
                extra="{}",
                chat_id=session.chat_id,
                flow_id=session.flow_id,
                user_id=self.login_user.user_id,
                type="end",
                is_bot=True,
            )
        )
        await rate_limit_service.observe_call_success(call_context, observed_status_version)
        await save_message_citations(
            message_id=answer_message.id,
            items=cited_items,
            chat_id=session.chat_id,
            flow_id=session.flow_id,
        )
        end_message: dict[str, Any] = {
            "content": answer,
            "reasoning_content": reasoning_content,
            # Real persisted answer ChatMessage id: the client renders the
            # streamed answer under a temporary placeholder id; sending the
            # real id on the end event lets it swap in immediately so
            # like/dislike writes to the right row (previously a like clicked
            # before a page refresh was lost, since it hit the placeholder id).
            "message_id": answer_message.id,
            "create_time": answer_message.create_time,
        }
        # Generated conversation title, when it is ready in time: the history list
        # is only fetched when the panel mounts, so without this the freshly named
        # conversation kept showing the "new chat" placeholder until the user
        # navigated away and back.
        session_name = await self._resolve_session_title(title_task)
        if session_name:
            end_message["session_name"] = session_name

        yield ChatResponse(
            category=MessageCategory.STREAM,
            message=end_message,
            citations=cited_items,
            type="end",
        )

    async def _expand_selected_scope(self, space_id: int, selected_ids: list[int]) -> list[int]:
        """Resolve the rows the user ticked into the concrete files to answer from.

        A ticked file stands for itself; a ticked folder stands for its whole
        subtree, however deep. Ids that do not belong to this space are dropped —
        they arrive straight from the client. The result may legitimately be empty
        (e.g. only empty folders were ticked), which the caller must keep as an
        empty scope rather than falling back to "everything".
        """
        records = await KnowledgeFileDao.aget_file_by_ids(list(set(selected_ids)))
        file_ids: set[int] = set()
        folder_prefixes: list[str] = []
        for record in records:
            if record.knowledge_id != space_id:
                continue
            if record.file_type == FileType.DIR.value:
                folder_prefixes.append(f"{record.file_level_path}/{record.id}")
            else:
                file_ids.add(record.id)

        for child in await SpaceFileDao.get_children_by_prefixes(space_id, folder_prefixes):
            if child.file_type != FileType.DIR.value:
                file_ids.add(child.id)

        return list(file_ids)

    async def chat_folder(
        self,
        knowledge_id: int,
        folder_id: int,
        chat_id: str,
        query: str,
        model_id: int,
        tags: list[dict] | None = None,
        selected_ids: list[int] | None = None,
        call_context: ModelCallContext | None = None,
    ) -> AsyncIterator[ChatResponse]:
        """Folder RAG query.

        Scope precedence: the content the user ticked in the file list wins over the
        folder they are standing in; a tag only ever narrows whichever of those is in
        force, never widens it.
        """
        await self._require_space_view_permission(knowledge_id)
        space = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not space:
            raise NotFoundError(msg="Knowledge space not found for chat")

        file_record = None
        if folder_id:
            file_record = await self._require_folder_view_permission(knowledge_id, folder_id)
            if not file_record or file_record.knowledge_id != knowledge_id or file_record.file_type != 0:
                raise NotFoundError(msg="Invalid folder for chat")

        flow_id = self.generate_flow_id_for_folder(knowledge_id, folder_id)
        session = await self._chat_session_repository().get_by_chat_and_effective_entry(
            chat_id,
            flow_id,
            self.login_user.user_id,
        )
        if not session:
            raise NotFoundError(msg="Folder session not found")

        title_task = self._start_session_title_task(session, query)

        target_file_ids = None

        if selected_ids:
            target_file_ids = await self._expand_selected_scope(space.id, selected_ids)
        elif folder_id:
            assert file_record is not None
            file_level_path = file_record.file_level_path + f"/{file_record.id}"

            folder_files = await SpaceFileDao.get_children_by_prefix(space.id, file_level_path)
            target_file_ids = [one.id for one in folder_files]

        if tags:
            tag_file_ids = await TagDao.aget_resources_by_tags(
                [one.get("id") for one in tags], resource_type=ResourceTypeEnum.SPACE_FILE
            )
            tag_file_ids = [int(one.resource_id) for one in tag_file_ids]

            if target_file_ids is not None:
                target_file_ids = list(set(target_file_ids) & set(tag_file_ids))
            else:
                target_file_ids = tag_file_ids

        # F029: two-layer view_file filter retrieval (AD-01 / AD-02 / AD-03).
        # `_retrieve_and_filter` consults KnowledgeFileVisibilityService for
        # both the index-layer IN/NOT-IN/none strategy and the result-layer
        # view_file post-filter, returning only chunks from files the user can
        # see in the list UI.
        _, space_conf = await self.get_space_llm_config(model_id=model_id)
        finally_docs = await self._retrieve_and_filter(
            space=space,
            query=query,
            candidate_file_ids=target_file_ids,
            max_content=space_conf.max_chunk_size,
        )

        async for one in self._render_rag_response(
            session,
            finally_docs,
            query,
            model_id,
            tags,
            title_task=title_task,
            call_context=call_context,
            recovery_metadata={
                "mode": "folder",
                "space_id": knowledge_id,
                "folder_id": folder_id,
                "chat_id": chat_id,
                "selected_ids": selected_ids or [],
            },
        ):
            yield one

    async def get_space_llm_config(self, model_id: int) -> tuple[BaseChatModel, KnowledgeSpaceConfig]:
        """
        Get chat configuration (model and prompts)

        Returns:
            tuple: (model_id, subscription_config)
        """
        llm = await LLMService.get_bisheng_llm(
            model_id=model_id,
            app_id=ApplicationTypeEnum.KNOWLEDGE_SPACE.value,
            app_name=ApplicationTypeEnum.KNOWLEDGE_SPACE.value,
            app_type=ApplicationTypeEnum.KNOWLEDGE_SPACE,
            user_id=self.login_user.user_id,
        )

        # Get subscription configuration
        config = await WorkStationService.get_knowledge_space_config()
        if config is None:
            config = KnowledgeSpaceConfig()

        return llm, config

    async def _resolve_kb_target_file_ids(
        self,
        knowledge_id: int,
        tag_names: list[str],
    ) -> list[int] | None:
        """Map a list of tag names (scoped to a knowledge space) to file ids.

        Returns ``None`` when no tag filter is requested (caller treats as
        whole-space). Returns an empty list when tags are provided but resolve
        to no files (caller short-circuits and skips this KB).
        """
        if not tag_names:
            return None

        resolved_tag_ids: list[int] = []
        for tag_name in tag_names:
            tags = await TagDao.get_tags_by_business(
                business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE,
                business_id=str(knowledge_id),
                name=tag_name,
            )
            resolved_tag_ids.extend([t.id for t in tags])
        if not resolved_tag_ids:
            return []

        tag_links = await TagDao.aget_resources_by_tags(
            resolved_tag_ids,
            resource_type=ResourceTypeEnum.SPACE_FILE,
        )
        return [int(link.resource_id) for link in tag_links]

    async def aretrieve_chunks(
        self,
        *,
        query: str,
        knowledge_base_ids: list[int],
        kb_filters: dict[int, dict[str, Any]] | None = None,
        top_k: int = 10,
        max_content: int = 15000,
    ) -> list[tuple[int, Document]]:
        """Retrieve chunks across one or more knowledge bases without LLM generation.

        Args:
            query: User question.
            knowledge_base_ids: Knowledge space ids to search.
            kb_filters: Optional ``{kb_id: {"tags": [name, ...], "tag_match_mode": "ANY"}}``
                entries used to narrow each KB by tag. ``tag_match_mode`` other than
                ``"ANY"`` raises HTTP 400.
            top_k: Hard cap on returned chunks across all KBs.
            max_content: Per-KB combined-content size limit handed to KnowledgeRetrieverTool.

        Returns:
            Up to ``top_k`` ``(knowledge_id, Document)`` pairs.
        """
        if not knowledge_base_ids:
            raise HTTPException(status_code=400, detail="knowledge_base_ids must not be empty")

        kb_id_set = set(knowledge_base_ids)
        filters_by_kb: dict[int, dict[str, Any]] = {}
        if kb_filters:
            for kb_id, spec in kb_filters.items():
                if kb_id not in kb_id_set:
                    raise HTTPException(
                        status_code=400,
                        detail=f"filter references kb_id {kb_id} not present in knowledge_base_ids",
                    )
                mode = (spec or {}).get("tag_match_mode", "ANY")
                if mode != "ANY":
                    raise HTTPException(
                        status_code=400,
                        detail="tag_match_mode=ALL is not yet supported",
                    )
                filters_by_kb[kb_id] = spec

        target_ids = list(dict.fromkeys(knowledge_base_ids))
        if len(target_ids) == 1:
            kb_id = target_ids[0]
            ranked = await self._aretrieve_chunks_dispatch(
                kb_id,
                query=query,
                tag_names=(filters_by_kb.get(kb_id) or {}).get("tags") or [],
                max_content=max_content,
            )
        else:
            ranked = await self._aretrieve_chunks_multi(target_ids, query, filters_by_kb, max_content)

        ranked = ranked[:top_k]
        await self._attach_document_update_time(ranked)
        return ranked

    async def _aretrieve_chunks_multi(
        self, target_ids: list[int], query: str, filters_by_kb: dict[int, dict[str, Any]], max_content: int
    ) -> list[tuple[int, Document]]:
        """Keep this branch's gates/projections, then fuse two global rankings."""
        from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

        visibility = self._visibility_service()
        sources = []
        # COFCO passes one version repository/AsyncSession to the chat service.
        # Its business gates and index filters must be prepared sequentially.
        for kb_id in target_ids:
            kb = await KnowledgeDao.aquery_by_id(kb_id)
            if not kb:
                raise NotFoundError(msg=f"Knowledge resource {kb_id} not found")
            tags = (filters_by_kb.get(kb_id) or {}).get("tags") or []
            if kb.type == KnowledgeTypeEnum.SPACE.value:
                await self._require_space_view_permission(kb_id)
                file_ids = await self._resolve_kb_target_file_ids(kb_id, tags)
            elif kb.type == KnowledgeTypeEnum.NORMAL.value:
                await KnowledgeService.permission_service.ensure_knowledge_use_async(
                    login_user=self.login_user, owner_user_id=kb.user_id, knowledge_id=kb_id
                )
                file_ids = await self._resolve_kb_file_ids_by_tags(kb_id, tags)
            else:
                raise KnowledgeTypeNotSupportedError()
            if tags and not file_ids:
                continue
            index_filter = await visibility.build_index_prefilter(kb_id, file_ids)
            if index_filter.is_empty:
                continue
            # These are the COFCO factories; no beta1 facade or F118 identity
            # arguments are introduced into this older retrieval chain.
            milvus = await KnowledgeRag.init_knowledge_milvus_vectorstore(self.login_user.user_id, knowledge=kb)
            es = await KnowledgeRag.init_knowledge_es_vectorstore(knowledge=kb)
            sources.append((kb_id, index_filter, milvus, es))
        if not sources:
            return []

        projection_lock = asyncio.Lock()
        recalls = [
            asyncio.create_task(self._aretrieve_scored_kb(kb_id, index_filter, milvus, es, query, projection_lock))
            for kb_id, index_filter, milvus, es in sources
        ]
        try:
            multi = [
                MultiRetriever(
                    vectors=[_OpenApiRecallChannel(recall, channel) for recall in recalls],
                    search_kwargs=[{} for _ in recalls],
                )
                for channel in (0, 1)
            ]
            vector_docs = await multi[0].ainvoke(query)
            keyword_docs = await multi[1].ainvoke(query)
        finally:
            # Fail the complete request, without leaving tasks on a closing DB
            # session when another KB's transport or permission check fails.
            for recall in recalls:
                if not recall.done():
                    recall.cancel()
            outcomes = await asyncio.gather(*recalls, return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
                    logger.opt(exception=outcome).error("open_api multi-KB recall failed")

        retriever = KnowledgeRetrieverTool(
            vector_retriever=multi[0],
            elastic_retriever=multi[1],
            # Defer length limits until after global RRF; the API's budget is
            # per KB, whereas the generic tool has one combined budget.
            max_content=sum(len(doc.page_content) for doc in [*vector_docs, *keyword_docs]),
            sort_by_source_and_index=False,
        )
        fused = retriever._rrf_rerank(vector_docs, keyword_docs, query)
        lengths: dict[int, int] = {}
        result: list[tuple[int, Document]] = []
        for doc in fused:
            kb_id = doc.metadata["knowledge_id"]
            used = lengths.get(kb_id, 0)
            if used > max_content:  # Same whole-chunk cutoff as KnowledgeRetrieverTool.
                continue
            lengths[kb_id] = used + len(doc.page_content)
            result.append((kb_id, doc))
        return result

    async def _aretrieve_scored_kb(
        self, kb_id: int, index_filter, milvus: VectorStore, es: VectorStore, query: str, projection_lock: asyncio.Lock
    ) -> list[list[tuple[Document, float]]]:
        """Preserve native scores through F029/F046 filters and OLD-name views."""
        visibility = self._visibility_service()
        conf = self._qa_filter_conf()
        for attempt, multiplier in enumerate(
            (conf.retrieval_initial_multiplier, conf.retrieval_expansion_multiplier), start=1
        ):
            vector_kwargs: dict[str, Any] = {"k": 100 * multiplier, "param": {"ef": 110}}
            keyword_kwargs: dict[str, Any] = {"k": 100 * multiplier}
            if index_filter.milvus_expr:
                vector_kwargs["expr"] = index_filter.milvus_expr
            if index_filter.recycle_aware:
                vector_kwargs["consistency_level"] = "Strong"
            if index_filter.es_filter:
                keyword_kwargs["filter"] = deepcopy(index_filter.es_filter)
            async with projection_lock:
                projected_query = await visibility.project_mutation_retrieval_query(space_id=kb_id, query=query)
            vector_rows = await milvus.asimilarity_search_with_relevance_scores(projected_query, **vector_kwargs)
            keyword_rows = await es.asimilarity_search_with_relevance_scores(projected_query, **keyword_kwargs)
            rows = [*vector_rows, *keyword_rows]
            documents = [
                doc.model_copy(update={"metadata": {**doc.metadata, "knowledge_id": kb_id}}) for doc, _ in rows
            ]
            async with projection_lock:
                # F046 can expose the old file name/body while rename/move is
                # pending. Project copies, keeping each native score paired.
                documents = await visibility.project_mutation_retrieval_names(space_id=kb_id, documents=documents)
                permitted = await visibility.post_filter_retrievable_files(
                    kb_id,
                    {
                        int(doc.metadata["document_id"])
                        for doc in documents
                        if doc.metadata.get("document_id") is not None
                    },
                )
            projected_rows = [(doc, score) for doc, (_, score) in zip(documents, rows, strict=True)]
            split = len(vector_rows)
            channels = [
                [(doc, score) for doc, score in channel if int(doc.metadata.get("document_id", -1)) in permitted]
                for channel in (projected_rows[:split], projected_rows[split:])
            ]
            logger.info(
                "permission_filter | space_id={} strategy={} accessible_ids_size={} "
                "prefilter_candidate_size={} retrieval_attempts={} post_filter_dropped_count={}",
                kb_id,
                index_filter.strategy,
                index_filter.accessible_size,
                len(rows),
                attempt,
                len(rows) - sum(map(len, channels)),
            )
            if any(channels):
                break
        return channels

    async def _attach_document_update_time(self, results: list[tuple[int, Document]]) -> None:
        """Annotate each chunk's metadata with its source file's latest update time.

        The metadata ``document_id`` equals the ``KnowledgeFile`` id, so a single
        batched lookup resolves the update time for every distinct document. The
        value is formatted as ``YYYY-MM-DD HH:mm:ss``; documents without a record
        or update time get an empty string.
        """
        document_ids = {
            int(doc.metadata.get("document_id", 0)) for _, doc in results if doc.metadata.get("document_id")
        }
        document_ids.discard(0)
        if not document_ids:
            return

        files = await KnowledgeFileDao.aget_file_by_ids(list(document_ids))
        update_time_by_id = {f.id: f.update_time.strftime("%Y-%m-%d %H:%M:%S") if f.update_time else "" for f in files}
        for _, doc in results:
            doc_id = int(doc.metadata.get("document_id", 0))
            doc.metadata["document_update_time"] = update_time_by_id.get(doc_id, "")

    async def _aretrieve_chunks_for_kb(
        self,
        kb_id: int,
        *,
        query: str,
        tag_names: list[str],
        max_content: int,
    ) -> list[tuple[int, Document]]:
        """Retrieve chunks for a single knowledge base. Raises NotFoundError if missing."""
        await self._require_space_view_permission(kb_id)
        space = await KnowledgeDao.aquery_by_id(kb_id)
        if not space:
            raise NotFoundError(msg=f"Knowledge base {kb_id} not found")

        target_file_ids = await self._resolve_kb_target_file_ids(kb_id, tag_names)
        if tag_names and not target_file_ids:
            return []

        # F030 OpenAPI retrieval must share the exact same two-layer visibility
        # path as knowledge-space chat. Besides ReBAC and primary-version
        # filtering, this composes F046's unpublished/deletion hard deny at
        # both index and result layers. Keeping the final post-filter is
        # essential because stale Milvus/ES chunks can outlive a DB cutover.
        docs = await self._retrieve_and_filter(
            space=space,
            query=query,
            candidate_file_ids=target_file_ids,
            max_content=max_content,
            sort_by_source_and_index=False,
        )
        return [(kb_id, d) for d in docs]

    async def _aretrieve_chunks_dispatch(
        self,
        kb_id: int,
        *,
        query: str,
        tag_names: list[str],
        max_content: int,
    ) -> list[tuple[int, Document]]:
        """F030: route a single id to the space or document-knowledge-base path.

        Knowledge space (type=3) keeps the view_space/view_file-gated path; a
        **document** knowledge base (type=0) uses KB read permission + whole-KB
        (or tag-filtered) retrieval.

        QA knowledge base (type=1) is **not yet supported**: QA stores data with a
        different schema (page_content=question, answer in metadata.extra, file_id
        instead of document_id) and needs answer-oriented recall — routing it
        through the document path would return mismatched results. It is rejected
        with KnowledgeTypeNotSupportedError until a dedicated QA recall path lands.
        Personal KB (type=2) is likewise not exposed.
        """
        row = await KnowledgeDao.aquery_by_id(kb_id)
        if not row:
            raise NotFoundError(msg=f"Knowledge resource {kb_id} not found")
        if row.type == KnowledgeTypeEnum.SPACE.value:
            return await self._aretrieve_chunks_for_kb(kb_id, query=query, tag_names=tag_names, max_content=max_content)
        if row.type == KnowledgeTypeEnum.NORMAL.value:
            return await self._aretrieve_chunks_for_knowledge_base(
                row, query=query, tag_names=tag_names, max_content=max_content
            )
        # QA (type=1) / personal (type=2) / illegal types are not retrievable here.
        raise KnowledgeTypeNotSupportedError()

    async def _aretrieve_chunks_for_knowledge_base(
        self,
        kb,
        *,
        query: str,
        tag_names: list[str],
        max_content: int,
    ) -> list[tuple[int, Document]]:
        """Retrieve chunks for a document/QA knowledge base (type 0/1, F030).

        Uses knowledge-base read permission (not view_space) and retrieves across
        the whole KB, or only files carrying the requested tags. No folder /
        version-primary logic (those are knowledge-space-only concepts).
        """
        from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

        kb_id = kb.id
        # KB-level use permission (raises UnAuthorizedError on denial → surfaced
        # by the endpoint's BaseErrorCode handler).
        await KnowledgeService.permission_service.ensure_knowledge_use_async(
            login_user=self.login_user,
            owner_user_id=kb.user_id,
            knowledge_id=kb_id,
        )

        target_file_ids = await self._resolve_kb_file_ids_by_tags(kb_id, tag_names)
        if tag_names and not target_file_ids:
            return []

        docs = await self._retrieve_and_filter(
            space=kb,
            query=query,
            candidate_file_ids=target_file_ids,
            max_content=max_content,
            sort_by_source_and_index=False,
        )
        return [(kb_id, d) for d in docs]

    async def _resolve_kb_file_ids_by_tags(
        self,
        knowledge_id: int,
        tag_names: list[str],
    ) -> list[int] | None:
        """Map tag names (scoped to a knowledge base) to file ids.

        ``None`` = no tag filter (whole KB). Empty list = tags given but no files
        match (caller short-circuits and skips this KB).
        """
        if not tag_names:
            return None
        resolved_tag_ids: list[int] = []
        for tag_name in tag_names:
            tags = await TagDao.get_tags_by_business(
                business_type=TagBusinessTypeEnum.KNOWLEDGE,
                business_id=str(knowledge_id),
                name=tag_name,
            )
            resolved_tag_ids.extend([t.id for t in tags])
        if not resolved_tag_ids:
            return []
        tag_links = await TagDao.aget_resources_by_tags(
            resolved_tag_ids,
            resource_type=ResourceTypeEnum.KNOWLEDGE_FILE,
        )
        return [int(link.resource_id) for link in tag_links]

    @staticmethod
    async def get_history(chat_id: str, limit: int = 4) -> list[BaseMessage]:
        res = await ChatMessageDao.aget_messages_by_chat_id(chat_id, ["question", "answer"], limit=limit)
        messages = []
        for one in res:
            if one.category == MessageCategory.QUESTION:
                content = json.loads(one.message).get("query")
                messages.append(HumanMessage(content=content))
            else:
                answer = json.loads(one.message).get("content")
                messages.append(AIMessage(content=answer))
        return messages
