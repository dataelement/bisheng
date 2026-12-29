import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from json_repair import json_repair
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import ArgsSchema, BaseTool, StructuredTool
from loguru import logger
from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field as PydanticField
from pydantic import SkipValidation
from pydantic import field_validator as PydanticFieldValidator

from bisheng.api.services import knowledge_imp
from bisheng.bootstrap.assistant_knowledge import build_assistant_space_tools
from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_prompt_helper import (
    CitationRegistryCollector,
    annotate_rag_documents_with_citations,
    annotate_web_results_with_citations,
    cache_citation_registry_items,
    cache_citation_registry_items_sync,
    collect_rag_citation_registry_items,
    collect_web_citation_registry_items,
    save_message_citations,
    save_message_citations_sync,
    select_registry_items_for_persistence,
    strip_unregistered_citation_markers,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import ServerError
from bisheng.common.errcode.knowledge import (
    KnowledgeFileNotSupportedError,
    KnowledgeMediaNoRecognizableAudioError,
    KnowledgeMediaTranscriptionError,
)
from bisheng.common.errcode.server import NoAsrModelConfigError
from bisheng.common.errcode.workstation import (
    ChatFileParseError,
    ConversationNotFoundError,
    DepartmentDailyChatConcurrentLimitError,
    LLMRateLimitError,
)
from bisheng.common.schemas.telemetry.event_data_schema import (
    ApplicationAliveEventData,
    ApplicationProcessEventData,
    NewMessageSessionEventData,
)
from bisheng.common.services import telemetry_service
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.common.services.llm_error_classifier import ErrorType, label_error, unwrap
from bisheng.core.cache.utils import async_file_download
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.chat_attachment import promote_chat_attachments
from bisheng.database.models.flow import FlowType
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao
from bisheng.department.domain.services.department_flow_service import DepartmentFlowService
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.llm.domain import LLMService
from bisheng.llm.domain.services.model_rate_limit import (
    ClaimedAttempt,
    ModelCallContext,
    ModelCallEntry,
    ModelCallResumeMode,
    ModelRateLimitService,
    RateLimitObservation,
    RecoveryCommand,
)
from bisheng.llm.domain.services.model_recovery_service import (
    ModelRecoveryService,
    RecoveryNotAllowedError,
)
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng.workstation.domain.schemas.chat import APIChatCompletion

from .chat_helpers import (
    # insert a placeholder entry in the sidebar conversation list
    # the moment a new chat is created (title updated later via
    # gen_title). Must be emitted *before* any category event.
    _sse_resp,  # v2.5 Agent-mode SSE builder
    gen_title,
    read_image_as_data_url,
    user_message,  # legacy `{created: true}` envelope — tells the client to
)
from .constants import VISUAL_MODEL_FILE_TYPES
from .workstation_service import WorkStationService

# Handed to the model in place of a transcript when an audio/video attachment
# carries no recognizable speech. English on purpose, like the [file name] /
# [file content] markers around it — the model answers in the user's language.
NO_SPEECH_PLACEHOLDER = "(No recognizable speech was detected in this audio/video file.)"
_BACKGROUND_TASKS: set[asyncio.Task] = set()


def build_daily_model_call_context(
    *,
    tenant_id: int,
    user_id: int,
    model_id: int,
    execution_id: str,
    attempt_id: str,
    question_message_id: int,
    action=None,
) -> ModelCallContext:
    """Bind a daily model call to its persisted question without storing content."""
    return ModelCallContext(
        tenant_id=tenant_id,
        user_id=user_id,
        model_id=model_id,
        entry=ModelCallEntry.DAILY,
        execution_id=execution_id,
        attempt_id=attempt_id,
        subject_type="chat_message",
        subject_id=str(question_message_id),
        resume_mode=ModelCallResumeMode.REINVOKE,
        action=action,
    )


def build_daily_rate_limit_metadata(observation: RateLimitObservation, failure_info: dict | None = None) -> dict:
    """Share the public recovery identity between the live stream and history."""
    return {
        "execution_id": observation.execution_id,
        "attempt_id": observation.attempt_id,
        "error_type": observation.error_type,
        "rate_limit_state": observation.rate_limit_state.value if observation.rate_limit_state is not None else None,
        "busy_until": observation.busy_until.isoformat() if observation.busy_until is not None else None,
        "status_version": observation.status_version,
        "recovery_subject_id": observation.subject_id,
        "model_id": observation.model_id,
        **({"failure_info": failure_info} if failure_info else {}),
    }


def build_daily_rate_limit_sse(observation: RateLimitObservation, failure_info: dict | None = None) -> str:
    """Expose only the stable recovery contract, never provider diagnostics."""
    return LLMRateLimitError(**build_daily_rate_limit_metadata(observation, failure_info)).to_sse_event_instance_str()


@dataclass(frozen=True, slots=True)
class DailyChatRecoveryResult:
    should_execute: bool
    payload: Any | None
    attempt: ClaimedAttempt


DailyPortFactory = Callable[[UserPayload], Any]


class DailyChatRecoveryService:
    """Claim an idempotent recovery attempt before invoking the daily adapter."""

    def __init__(
        self,
        *,
        recovery_service: Any | None = None,
        port_factory: DailyPortFactory | None = None,
    ) -> None:
        self._recovery_service = recovery_service or ModelRecoveryService()
        self._port_factory = port_factory or self._build_default_port

    @staticmethod
    def _build_default_port(login_user: UserPayload):
        return DailyChatRecoveryPort(login_user)

    async def recover(
        self,
        command: RecoveryCommand,
        *,
        login_user: UserPayload,
    ) -> DailyChatRecoveryResult:
        from bisheng.core.context.tenant import get_current_tenant_id

        port = self._port_factory(login_user)
        tenant_id = get_current_tenant_id() or login_user.tenant_id
        attempt = await self._recovery_service.claim_recovery(
            command,
            tenant_id=tenant_id,
            user_id=login_user.user_id,
            entry=ModelCallEntry.DAILY,
            subject_type="chat_message",
            resume_mode=ModelCallResumeMode.REINVOKE,
            port=port,
        )
        try:
            payload = await port.resume_attempt(attempt) if attempt.should_execute else None
        except Exception:
            await self._recovery_service.release_recovery_lock(
                attempt,
                tenant_id=tenant_id,
                user_id=login_user.user_id,
            )
            raise
        return DailyChatRecoveryResult(
            should_execute=attempt.should_execute,
            payload=payload,
            attempt=attempt,
        )


class DailyChatRecoveryPort:
    """Daily-chat authorization boundary for re-invoking the original request."""

    def __init__(self, login_user: UserPayload, request: Request | None = None) -> None:
        self._login_user = login_user
        self._request = request
        self._message: ChatMessage | None = None

    async def ensure_subject_access(self, execution) -> None:
        try:
            message_id = int(execution.subject_id)
        except (TypeError, ValueError) as exc:
            raise RecoveryNotAllowedError("daily execution subject is invalid") from exc
        message = await ChatMessageDao.aget_message_by_id(message_id)
        if message is None or message.user_id != self._login_user.user_id:
            raise RecoveryNotAllowedError("daily execution subject is unavailable")
        try:
            extra = json.loads(message.extra or "{}")
            recovery_request = extra["recovery_request"]
            if str(message.id) != execution.execution_id:
                raise RecoveryNotAllowedError("daily recovery identity does not match")
            execution.active_model_id = int(recovery_request["model"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RecoveryNotAllowedError("daily recovery metadata is unavailable") from exc
        self._message = message

    async def ensure_target_model(self, execution, model_id: int, *, allow_busy: bool = False) -> None:
        if not allow_busy:
            states = await ModelRateLimitService().list_model_states(
                self._login_user.tenant_id,
                [model_id],
            )
            if states[model_id].rate_limit_state.value != "normal":
                raise RecoveryNotAllowedError("target model is rate limited")

    async def resume_attempt(self, attempt: ClaimedAttempt):
        if self._message is None:
            raise RecoveryNotAllowedError("daily execution subject was not authorized")
        try:
            content = json.loads(self._message.message or "{}")
            extra = json.loads(self._message.extra or "{}")
            recovery_request = extra["recovery_request"]
            query = content.get("query", "")
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise RecoveryNotAllowedError("daily recovery metadata is unavailable") from exc

        data = APIChatCompletion(
            clientTimestamp=str(int(time.time() * 1000)),
            conversationId=self._message.chat_id,
            model=str(attempt.model_id),
            text=query,
            tools=recovery_request.get("tools"),
            use_knowledge_base=recovery_request.get("use_knowledge_base"),
            files=recovery_request.get("files"),
        )
        request = self._request or Request({"type": "http", "method": "POST", "path": "/"})
        return await _agent_stream_chat_completion(
            request,
            data,
            self._login_user,
            recovery_attempt=attempt,
            recovery_message=self._message,
        )


async def get_file_content(filepath_local: str, file_name: str, invoke_user_id: int):
    """Extract uploaded file content for prompt building."""
    from bisheng.api.v1.schemas import FileProcessBase
    from bisheng.knowledge.rag.temp_file_pipeline import TempFilePipeline

    file_rule = FileProcessBase(
        knowledge_id=0,
        separator=["\n\n", "\n"],
        separator_rule=["after", "after"],
        chunk_size=1000,
        chunk_overlap=0,
    )
    pipeline = TempFilePipeline(
        invoke_user_id=invoke_user_id,
        local_file_path=filepath_local,
        file_name=file_name,
        file_rule=file_rule,
    )
    try:
        result = await pipeline.arun()
        raw_texts = [doc.page_content for doc in result.documents]
    except KnowledgeFileNotSupportedError:
        raw_texts = []
    except KnowledgeMediaNoRecognizableAudioError:
        # A clip with no speech in it is not a failure — the user attached a
        # file, not a transcription request. Failing the turn would throw away
        # the question they wrote alongside it; dropping it silently would have
        # the model answer as if nothing were attached. Say so instead, and let
        # the turn continue. The genuine faults below (no ASR model configured,
        # transcription service down) still raise: those need fixing, not
        # narrating.
        logger.info("[get_file_content] no recognizable speech in {}; telling the model it is empty", file_name)
        raw_texts = [NO_SPEECH_PLACEHOLDER]
    except (
        NoAsrModelConfigError,
        KnowledgeMediaTranscriptionError,
    ):
        raise
    return knowledge_imp.KnowledgeUtils.chunk2promt("".join(raw_texts), {"source": file_name})


async def initialize_chat(data: APIChatCompletion, login_user: UserPayload):
    """Initialize chat session, message, and llm."""
    ws_config = await WorkStationService.aget_config()
    model_info = next((model for model in ws_config.models if model.id == data.model), None)
    if not model_info:
        raise ValueError(f"Model with id '{data.model}' not found.")

    conversation_id = data.conversationId
    is_new_conversation = False
    if not conversation_id:
        is_new_conversation = True
        conversation_id = uuid4().hex
        await MessageSessionDao.async_insert_one(
            MessageSession(
                chat_id=conversation_id,
                name="",  # placeholder title is rendered client-side via i18n, never stored
                flow_type=FlowType.WORKSTATION.value,
                user_id=login_user.user_id,
            )
        )
        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION,
            trace_id=trace_id_var.get(),
            event_data=NewMessageSessionEventData(
                session_id=conversation_id,
                app_id=ApplicationTypeEnum.DAILY_CHAT.value,
                source="platform",
                app_name=ApplicationTypeEnum.DAILY_CHAT.value,
                app_type=ApplicationTypeEnum.DAILY_CHAT,
            ),
        )

    conversation = await MessageSessionDao.async_get_one(conversation_id)
    if conversation is None or conversation.is_delete:
        raise ConversationNotFoundError()

    if not is_new_conversation:
        await MessageSessionDao.touch_session(conversation_id)
        conversation = await MessageSessionDao.async_get_one(conversation_id)

    # Uploads land in the temp bucket, which clears itself every 3 days. Sending
    # is the point where the file becomes part of the conversation, so that's
    # where it gets copied somewhere permanent.
    await promote_chat_attachments(data.files, login_user.user_id)

    if data.overrideParentMessageId:
        message = await ChatMessageDao.aget_message_by_id(int(data.overrideParentMessageId))
    else:
        message = await ChatMessageDao.ainsert_one(
            ChatMessage(
                user_id=login_user.user_id,
                chat_id=conversation_id,
                flow_id="",
                type="human",
                is_bot=False,
                sender="User",
                files=json.dumps(data.files) if data.files else None,
                extra=json.dumps({"parentMessageId": data.parentMessageId}),
                message=data.text,
                category="question",
                source=0,
            )
        )

    bisheng_llm = await LLMService.get_bisheng_llm(
        model_id=data.model,
        app_id=ApplicationTypeEnum.DAILY_CHAT.value,
        app_name=ApplicationTypeEnum.DAILY_CHAT.value,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        user_id=login_user.user_id,
    )
    return ws_config, conversation, message, bisheng_llm, model_info, is_new_conversation


# --------------------------------------------------------------------------- #
# v2.5 Agent Mode Helper Functions
#
# These are the low-level building blocks for the LangGraph ReAct agent rewrite (P2-5):
#   - _get_agent_max_iterations: Reads the configurable recursion_limit from the database.
#   - _build_user_content: Concatenates the user prompt based on three scenarios: {Plain Text / +Files / +Knowledge Base}.
#   - _parse_tool_results: Normalizes BaseTool output to facilitate SSE (Server-Sent Events) and database storage.
#   - _build_tool_meta: Extracts tool display_name and tool_type for frontend display.
#   - _build_web_search_tool: Directly reuses the BaseTool from ToolExecutor.init_by_tool_id.
#   - _build_knowledge_search_tool: Wraps queryChunksFromDB using StructuredTool.
#   - _resolve_user_kb_selection: Resolves UseKnowledgeBaseParam into a list of KB metadata.
#   - _prepare_tools: Entry point function; integrates tool_payloads + knowledge_bases_info -> List[BaseTool].
# --------------------------------------------------------------------------- #

DEFAULT_AGENT_MAX_ITERATIONS = 50


class DailyChatCitationToolWrapper(BaseTool):
    """Add citation prompt context for daily chat tool invocations."""

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = PydanticField(default=None)
    tool: BaseTool
    citation_collector: CitationRegistryCollector = PydanticField(exclude=True)
    kb_name_by_id: dict[str, str] = PydanticField(default_factory=dict, exclude=True)

    @classmethod
    def wrap(cls, tool: BaseTool, citation_collector: CitationRegistryCollector) -> BaseTool:
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            tool=tool,
            citation_collector=citation_collector,
        )

    def _is_web_search_tool(self) -> bool:
        return self.tool.name == "web_search" or getattr(self.tool, "tool_name", None) == "web_search"

    def _has_knowledge_rag_tool(self) -> bool:
        return hasattr(self.tool, "knowledge_retriever_tool")

    def _append_web_citation(self, output: Any) -> Any:
        if not isinstance(output, str):
            return output
        try:
            results = json.loads(output)
        except json.JSONDecodeError:
            return output
        if not isinstance(results, list):
            return output
        results = annotate_web_results_with_citations(results)
        self._extend_citation_registry_items(collect_web_citation_registry_items(results))
        return json.dumps(results, ensure_ascii=False)

    async def _aappend_web_citation(self, output: Any) -> Any:
        if not isinstance(output, str):
            return output
        try:
            results = json.loads(output)
        except json.JSONDecodeError:
            return output
        if not isinstance(results, list):
            return output
        results = annotate_web_results_with_citations(results)
        await self._aextend_citation_registry_items(collect_web_citation_registry_items(results))
        return json.dumps(results, ensure_ascii=False)

    def _format_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        source_documents = annotate_rag_documents_with_citations(source_documents)
        self._extend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        return self._dump_knowledge_chunks(source_documents)

    async def _aformat_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        source_documents = annotate_rag_documents_with_citations(source_documents)
        await self._aextend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        return self._dump_knowledge_chunks(source_documents)

    def _dump_knowledge_chunks(self, source_documents: list) -> str:
        results = []
        for doc in source_documents:
            meta = getattr(doc, "metadata", {}) or {}
            kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
            kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
            kb_name = self.kb_name_by_id.get(kb_id, "")
            results.append(knowledge_imp.KnowledgeUtils.format_retrieved_chunk(doc, kb_name))
        return json.dumps(results, ensure_ascii=False)

    def _extend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        cache_citation_registry_items_sync(items)
        self.citation_collector.extend(items)

    async def _aextend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        await cache_citation_registry_items(items)
        self.citation_collector.extend(items)

    def _run(self, query: str, config=None, **kwargs: Any) -> Any:
        if self._is_web_search_tool():
            return self._append_web_citation(self.tool.invoke({"query": query}, config=config))
        if not self._has_knowledge_rag_tool():
            return self.tool.invoke({"query": query}, config=config)

        # Called directly rather than through `invoke`: the retriever is this
        # wrapper's internal step, and opening a run for it adds a stray tool
        # entry named after the retriever instead of the knowledge base.
        retrieval_result = self.tool.knowledge_retriever_tool._run(query)
        return self._format_knowledge_results(retrieval_result)

    async def _arun(self, query: str, config=None, **kwargs: Any) -> Any:
        if self._is_web_search_tool():
            return await self._aappend_web_citation(await self.tool.ainvoke({"query": query}, config=config))
        if not self._has_knowledge_rag_tool():
            return await self.tool.ainvoke({"query": query}, config=config)

        retrieval_result = await self.tool.knowledge_retriever_tool._arun(query)
        return await self._aformat_knowledge_results(retrieval_result)


def _wrap_daily_chat_citation_tool(
    tool: BaseTool,
    citation_collector: CitationRegistryCollector,
) -> BaseTool:
    if tool.name == "web_search" or hasattr(tool, "knowledge_retriever_tool"):
        return DailyChatCitationToolWrapper.wrap(tool, citation_collector)
    return tool


async def _get_agent_max_iterations() -> int:
    """Return the DB-configured max recursion depth for the ReAct agent loop.

    Reads `daily_chat.agent_max_iterations` from the DB config (via
    ConfigService.aget_daily_chat_conf). Any failure path returns 50.
    The DailyChatConf field validator already normalises missing/invalid/
    <=0 values to 50, so this just a defensive wrapper over the async fetch.
    """
    try:
        from bisheng.common.services.config_service import settings as bisheng_settings

        conf = await bisheng_settings.aget_daily_chat_conf()
        n = int(conf.agent_max_iterations)
        return n if n > 0 else DEFAULT_AGENT_MAX_ITERATIONS
    except Exception as exc:
        logger.warning(f"Failed to read agent_max_iterations, falling back to 50: {exc}")
        return DEFAULT_AGENT_MAX_ITERATIONS


DEFAULT_HISTORY_MAX_TOKENS = 8000


async def _get_history_max_tokens() -> int:
    """Return the DB-configured token budget for chat history injected into
    the LLM prompt.

    Reads `daily_chat.history_max_tokens` from the DB config (via
    ConfigService.aget_daily_chat_conf). Any failure path returns
    DEFAULT_HISTORY_MAX_TOKENS. Schema validator normalises
    missing/invalid/<=0 values upstream, so this is a defensive wrapper.
    """
    try:
        from bisheng.common.services.config_service import settings as bisheng_settings

        conf = await bisheng_settings.aget_daily_chat_conf()
        n = int(conf.history_max_tokens)
        return n if n > 0 else DEFAULT_HISTORY_MAX_TOKENS
    except Exception as exc:
        logger.warning(f"Failed to read history_max_tokens, falling back to {DEFAULT_HISTORY_MAX_TOKENS}: {exc}")
        return DEFAULT_HISTORY_MAX_TOKENS


# Lazily-cached tiktoken encoder — `cl100k_base` is the tokenizer for
# gpt-4 / gpt-5 family and is a reasonable universal estimator. It may
# slightly over-count for Chinese (which leans conservative — preferable
# when enforcing a budget) and slightly under-count for Claude (safe
# direction too: we'd drop a tiny bit more than strictly necessary).
_HISTORY_TOKENIZER = None


def _count_tokens(text: str) -> int:
    """Count tokens in `text` using tiktoken's cl100k_base encoding; fall
    back to a simple char heuristic if tiktoken cannot be loaded (e.g.
    offline install without the bundled BPE files). Used only for the
    history budget guardrail — accuracy within ~15% is sufficient.
    """
    if not text:
        return 0
    global _HISTORY_TOKENIZER
    if _HISTORY_TOKENIZER is None:
        try:
            import tiktoken  # already a transitive dep via assistant_base

            _HISTORY_TOKENIZER = tiktoken.get_encoding("cl100k_base")
        except Exception as exc:
            logger.warning(f"tiktoken unavailable, falling back to char/2 estimator: {exc}")
            _HISTORY_TOKENIZER = False  # sentinel: never retry
    if _HISTORY_TOKENIZER is False:
        # Rough estimator: ~2 chars per token for Chinese-heavy text.
        return max(1, len(text) // 2)
    try:
        return len(_HISTORY_TOKENIZER.encode(text))
    except Exception:
        return max(1, len(text) // 2)


def _build_user_content(
    question: str,
    file_context: str = "",
    knowledge_bases_info: list[dict] | None = None,
) -> str:
    """Compose the user message content for the LLM.

    3 scenarios:
      (1) plain text question
      (2) question + uploaded file content
      (3) question + file content + selected knowledge bases (told to the model
          via <selected_knowledge_bases>, which hints it to call search_knowledge_bases).
    """
    has_kb = bool(knowledge_bases_info)
    has_file = bool(file_context)

    if not has_kb and not has_file:
        logger.info(f"[build_user_content] scenario=plain question_len={len(question)} preview={question[:120]!r}")
        return question

    parts: list[str] = []
    if has_kb:
        kb_brief = [
            {
                "id": kb.get("id"),
                "name": kb.get("name", ""),
                "description": kb.get("description", "") or "",
                "tags": kb.get("tags") or [],
            }
            for kb in knowledge_bases_info
        ]
        parts.append(
            f"<selected_knowledge_bases>\n{json.dumps(kb_brief, ensure_ascii=False)}\n</selected_knowledge_bases>"
        )
    if has_file:
        parts.append(f"<uploaded_file_content>\n{file_context}\n</uploaded_file_content>")
    parts.append(f"<user_question>\n{question}\n</user_question>")
    final_content = "\n\n".join(parts)

    # Debug trace for QA: mirrors the exact prompt fed to the LLM.
    scenario = "kb+file" if (has_kb and has_file) else ("kb" if has_kb else "file")
    logger.info(
        f"[build_user_content] scenario={scenario}"
        f" kb_count={len(knowledge_bases_info or [])}"
        f" file_context_len={len(file_context or '')}"
        f" question_len={len(question)}"
        f" final_len={len(final_content)}"
    )
    logger.info(f"[build_user_content] final_content=\n{final_content}")
    return final_content


def _json_safe(obj):
    """Recursively coerce a value into a JSON-serialisable structure.

    Tool outputs occasionally carry non-serialisable leaves — most commonly raw
    LangChain ``Document`` objects from a retriever tool whose ``on_tool_end``
    output is the bare return value. Left untouched they make the persist-time
    ``json.dumps({"msg", "events"})`` raise ``TypeError`` and abort the SSE
    stream *after* the answer was already streamed, so the assistant turn is
    lost and the client sees an ``IncompleteRead``.

    Native JSON types pass through; pydantic models (Document → page_content +
    metadata, ToolMessage, schemas) are expanded via ``model_dump`` / ``dict``;
    containers recurse; anything else degrades to ``str``.
    """
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_json_safe(v) for v in obj]
    for attr in ("model_dump", "dict"):
        method = getattr(obj, attr, None)
        if callable(method):
            try:
                return _json_safe(method())
            except Exception:
                break
    return str(obj)


def _parse_tool_results(raw_output, tool_name: str):
    """Best-effort parse a tool's raw output into a JSON-serialisable list/dict.

    Covers strings (try json.loads), lists/dicts (deep-sanitised so embedded
    ``Document``/model objects can't break persistence), LangChain
    ToolMessage-like objects with `.content`, and fallback to str().
    """
    if raw_output is None:
        return []
    if isinstance(raw_output, (list, dict)):
        return _json_safe(raw_output)
    if isinstance(raw_output, str):
        s = raw_output.strip()
        if not s:
            return []
        try:
            return json.loads(s)
        except (json.JSONDecodeError, ValueError):
            return [{"text": raw_output}]
    content = getattr(raw_output, "content", None)
    if content is not None and content is not raw_output:
        return _parse_tool_results(content, tool_name)
    return [{"text": str(raw_output)}]


_WEB_SEARCH_TOOL_NAMES = {"web_search", "search_web", "bing_search", "tavily_search"}


def _extract_tool_error(raw_output) -> str | None:
    """Return the error message when a tool produced an error observation.

    When ``_handle_agent_tool_error`` swallows a failure, LangGraph emits a
    ToolMessage with ``status='error'``. Surface that to the frontend so the
    tool-call block can be rendered as failed, while the model still receives
    the message as a normal observation.
    """
    content = getattr(raw_output, "content", raw_output)
    try:
        payload = json.loads(content) if isinstance(content, str) else content
    except (ValueError, TypeError):
        payload = None
    items = payload if isinstance(payload, list) else [payload]
    for item in items:
        if isinstance(item, dict) and (item.get("error") or item.get("isError") is True or item.get("状态") == "失败"):
            return "Tool execution failed."
    if getattr(raw_output, "status", None) == "error":
        return "Tool execution failed."
    return None


def _handle_agent_tool_error(e: Exception) -> str:
    """Turn a tool execution error into ToolMessage content so the ReAct loop
    keeps running instead of crashing the whole agent stream.

    LangGraph's default ``handle_tool_errors`` (``_default_handle_tool_errors``)
    only swallows ``ToolInvocationError`` (bad-args validation) and re-raises
    everything else, so a genuine runtime failure (e.g. an upstream API
    returning 403) propagates out of ``astream_events`` and aborts the chat.
    Feeding the error back to the model as the tool's output lets the agent
    react to it (retry, pick another tool, or tell the user) like a normal
    observation.
    """
    logger.warning(f"[agent_chat] tool execution error fed back to model: {e!r}")
    payload = {"error": "Tool execution failed."}
    if info := FailureContextAdapter.from_error(e):
        payload["failure_info"] = info
    return json.dumps(payload, ensure_ascii=False)


def _build_tool_meta(tool: BaseTool) -> dict:
    """Extract display_name + tool_type from a BaseTool for SSE frontend display.

    Localisation lives on the frontend (`BUILTIN_TOOL_I18N` in
    `ToolCallDisplay.tsx`), so we just forward the raw tool.name here —
    the client maps known keys (search_knowledge_bases, web_search) to
    translated labels and falls back to tool.name for everything else.
    """
    name = tool.name or ""
    lname = name.lower()
    if name == "search_knowledge_bases":
        tool_type = "knowledge"
    elif lname in _WEB_SEARCH_TOOL_NAMES or "web_search" in lname:
        tool_type = "web"
    else:
        tool_type = "tool"
    return {
        "display_name": name,
        "tool_type": tool_type,
    }


def _is_nested_tool_event(ev: dict, visible_tool_run_ids: set[str]) -> bool:
    """Return True when a tool callback belongs to a visible parent tool.

    DailyChatCitationToolWrapper is itself a BaseTool and invokes the wrapped
    tool internally. LangChain emits callbacks for both layers with the same
    name/input and different run_ids; only the outer tool call is part of the
    user-facing ReAct step.
    """
    parent_ids = ev.get("parent_ids") or []
    return any(str(parent_id) in visible_tool_run_ids for parent_id in parent_ids)


async def _build_web_search_tool(user_id: int, tool_id: int | None = None) -> tuple[BaseTool | None, str | None]:
    """Return (tool, error_msg). A non-None error_msg means the agent should
    surface the failure to the user (e.g. missing provider config) rather
    than silently dropping the tool.
    """
    try:
        if tool_id is None:
            web_search_info = GptsToolsDao.get_tool_by_tool_key("web_search")
            if not web_search_info:
                msg = "联网搜索工具未注册到 GptsTools"
                logger.warning(f"{msg}, skipping.")
                return None, msg
            tool_id = web_search_info.id
        t = await ToolExecutor.init_by_tool_id(
            tool_id=tool_id,
            app_id=ApplicationTypeEnum.DAILY_CHAT.value,
            app_name=ApplicationTypeEnum.DAILY_CHAT.value,
            app_type=ApplicationTypeEnum.DAILY_CHAT,
            user_id=user_id,
        )
        return t, None
    except Exception as exc:
        err = str(exc)
        # Typical symptom for fresh installs: admin hasn't picked a provider.
        if "requires some parameters" in err and "config" in err:
            err = '联网搜索未配置: 请在平台管理的"内置工具 → 联网搜索"设置服务商 (Bing/Tavily/…) 及 API Key'
        else:
            err = _handle_agent_tool_error(exc)
        logger.warning(f"Failed to initialise web_search tool: {err}")
        return None, err


def _parse_model_tool_argument(value: Any) -> Any:
    """Best-effort decode nested structures stringified by tool-calling models."""
    current = value
    for _ in range(2):
        if not isinstance(current, str):
            break
        text = current.strip()
        if not text:
            break
        is_container = text.startswith(("{", "["))
        is_json_string = len(text) >= 2 and text.startswith('"') and text.endswith('"')
        if not (is_container or is_json_string):
            break
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            if not is_container:
                break
            try:
                parsed = json_repair.loads(text)
            except Exception:
                # Recovery is optional; field-specific coercion safely handles the original value.
                break
        if parsed == current:
            break
        current = parsed
    return current


async def _build_knowledge_search_tool(
    knowledge_bases_info: list[dict],
    login_user: UserPayload,
    max_token: int,
    citation_collector: CitationRegistryCollector,
) -> StructuredTool | None:
    """StructuredTool wrapper around WorkStationService.queryChunksFromDB.

    Tool signature (matches v2.5 Agent spec):
      - `knowledge_base_ids`: list[str]  (required)
      - `query`: str                     (required)
      - `filters.knowledge_base_filters`: optional per-KB tag filters with
        tag_match_mode ∈ {ANY, ALL}.

    Output is a JSON-serialised list of strings, each wrapping one chunk:
      "{<chunk_id>...</chunk_id>
        <file_title>...</file_title>
        <file_abstract>...</file_abstract>
        <paragraph_content>...</paragraph_content>}"
    """
    if not knowledge_bases_info:
        return None

    kb_id_whitelist = [str(kb["id"]) for kb in knowledge_bases_info]
    # Space-type KBs skip auth check in queryChunksFromDB; org-type go
    # through KnowledgeDao.ajudge_knowledge_permission. Preserve the
    # distinction the caller captured in `source` so a single LLM-chosen
    # subset still routes each id through the correct path.
    space_id_set: set[int] = {int(kb["id"]) for kb in knowledge_bases_info if kb.get("source") == "space"}
    # kb_id (str) → display name. Used by _format_chunk to embed the source KB
    # name on every chunk, so the frontend can group/dedupe by KB instead of
    # surfacing one chip per file.
    kb_name_by_id: dict[str, str] = {str(kb["id"]): (kb.get("name") or "") for kb in knowledge_bases_info}
    desc_lines = []
    for kb in knowledge_bases_info:
        tags = kb.get("tags") or []
        tag_hint = f" tags={tags}" if tags else ""
        desc_lines.append(
            f"  - id={kb.get('id')} name={kb.get('name', '')} desc={kb.get('description', '') or ''}{tag_hint}"
        )
    description = (
        "Search content in the user-selected knowledge bases. Supports querying "
        "one or more of the available knowledge bases, with optional per-KB tag "
        "filtering (tag_match_mode=ANY|ALL). Call this tool when the user "
        "question can be answered by information in these knowledge bases.\n"
        "Available knowledge bases (with file-level tags you may filter by):\n" + "\n".join(desc_lines)
    )

    class _KbFilter(PydanticBaseModel):
        knowledge_base_id: str = PydanticField(
            description="Which KB this filter applies to. Must appear in knowledge_base_ids.",
        )
        tags: list[str] = PydanticField(
            description="Tag names to filter files inside this KB.",
        )
        tag_match_mode: str = PydanticField(
            default="ANY",
            description="ANY: match any tag; ALL: must carry every tag.",
        )

        @PydanticFieldValidator("knowledge_base_id", mode="before")
        @classmethod
        def _coerce_knowledge_base_id(cls, value):
            return value if value is None else str(value)

        @PydanticFieldValidator("tags", mode="before")
        @classmethod
        def _coerce_tags(cls, value):
            parsed = _parse_model_tool_argument(value)
            if parsed in (None, ""):
                return []
            items = parsed if isinstance(parsed, (list, tuple, set)) else [parsed]
            return [str(item) for item in items if isinstance(item, (str, int, float)) and str(item)]

        @PydanticFieldValidator("tag_match_mode", mode="before")
        @classmethod
        def _coerce_tag_match_mode(cls, value):
            return str(value or "ANY").upper()

    class _Filters(PydanticBaseModel):
        knowledge_base_filters: list[_KbFilter] | None = PydanticField(
            default=None,
            description="Per-KB tag filters.",
        )

        @PydanticFieldValidator("knowledge_base_filters", mode="before")
        @classmethod
        def _coerce_knowledge_base_filters(cls, value):
            parsed = _parse_model_tool_argument(value)
            if parsed in (None, ""):
                return None
            items = parsed if isinstance(parsed, list) else [parsed]
            normalized = []
            for item in items:
                item = _parse_model_tool_argument(item)
                if isinstance(item, (_KbFilter, dict)):
                    normalized.append(item)
            return normalized or None

    class _SearchKbArgs(PydanticBaseModel):
        knowledge_base_ids: list[str] = PydanticField(
            default_factory=lambda: list(kb_id_whitelist),
            description=(
                "Subset of knowledge base IDs (as strings) to search; defaults "
                "to all available. Must be a subset of the advertised IDs."
            ),
        )
        query: str = PydanticField(
            description="Search query in natural language — typically derived from the user question.",
        )
        filters: _Filters | None = PydanticField(
            default=None,
            description="Optional search filters (per-KB tag filters).",
        )

        @PydanticFieldValidator("knowledge_base_ids", mode="before")
        @classmethod
        def _coerce_knowledge_base_ids(cls, value):
            parsed = _parse_model_tool_argument(value)
            if parsed in (None, ""):
                return list(kb_id_whitelist)
            items = parsed if isinstance(parsed, (list, tuple, set)) else [parsed]
            normalized = [str(item) for item in items if isinstance(item, (str, int, float)) and str(item)]
            return normalized or list(kb_id_whitelist)

        @PydanticFieldValidator("query", mode="before")
        @classmethod
        def _coerce_query(cls, value):
            return value if value is None or isinstance(value, str) else str(value)

        @PydanticFieldValidator("filters", mode="before")
        @classmethod
        def _coerce_filters(cls, value):
            parsed = _parse_model_tool_argument(value)
            if parsed in (None, ""):
                return None
            if isinstance(parsed, (_Filters, dict)):
                return parsed
            if isinstance(parsed, list):
                return {"knowledge_base_filters": parsed}
            return None

    def _format_chunk(doc) -> str:
        # Shared formatter (unwrap stored wrapper + preserve citation_key + aligned
        # tag format) lives in KnowledgeUtils so the workstation and the workflow
        # agent knowledge tool can't drift. kb_name resolution stays caller-side.
        meta = getattr(doc, "metadata", {}) or {}
        kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
        kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
        kb_name = kb_name_by_id.get(kb_id, "")
        return knowledge_imp.KnowledgeUtils.format_retrieved_chunk(doc, kb_name)

    async def _resolve_tag_filter_file_ids(
        kb_filters: list[_KbFilter],
    ) -> dict[int, set[int]] | None:
        """Resolve {kb_id: allowed_file_ids_set} from tag-name filters.

        Empty dict ⇒ no filter active. None ⇒ filters resolved but yielded
        zero allowed files (caller should short-circuit to empty results).
        """
        if not kb_filters:
            return {}
        try:
            from bisheng.database.models.group_resource import ResourceTypeEnum
            from bisheng.database.models.tag import TagDao
            from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao
        except Exception as exc:
            logger.warning(f"[search_kb] tag-filter unavailable: {exc}")
            return {}

        allowed: dict[int, set[int]] = {}
        for f in kb_filters:
            try:
                kb_id = int(f.knowledge_base_id)
            except (TypeError, ValueError):
                continue
            tag_names = [t for t in (f.tags or []) if t]
            if not tag_names:
                continue

            # File-level tag filters are resolved against the KB's file set.
            try:
                files = await KnowledgeFileDao.aget_file_by_filters(
                    knowledge_id=kb_id,
                    page=1,
                    page_size=10000,
                )
            except Exception:
                files = []
            kb_file_ids = [str(fl.id) for fl in files]
            if not kb_file_ids:
                allowed[kb_id] = set()
                continue
            # Space KBs store file tags under SPACE_FILE; org KBs under
            # KNOWLEDGE_FILE. get_tags_by_resource is strict on resource_type,
            # so route per source — otherwise the LLM's tag filter silently
            # returns zero files for org KBs.
            resource_type = ResourceTypeEnum.SPACE_FILE if kb_id in space_id_set else ResourceTypeEnum.KNOWLEDGE_FILE
            tag_map = TagDao.get_tags_by_resource(
                resource_type,
                kb_file_ids,
            )
            wanted = set(tag_names)
            mode = (f.tag_match_mode or "ANY").upper()
            matching: set[int] = set()
            for fid, tags in tag_map.items():
                names = {t.name for t in tags if t.name}
                if mode == "ALL":
                    if wanted.issubset(names):
                        try:
                            matching.add(int(fid))
                        except (TypeError, ValueError):
                            continue
                else:  # ANY
                    if names & wanted:
                        try:
                            matching.add(int(fid))
                        except (TypeError, ValueError):
                            continue
            allowed[kb_id] = matching
        return allowed

    async def _search(
        knowledge_base_ids: list[str],
        query: str,
        filters: _Filters | None = None,
    ) -> str:
        from bisheng.workstation.domain.schemas.chat import UseKnowledgeBaseParam

        logger.info(
            f"[search_kb] invoke user={login_user.user_id}"
            f" kb_ids={knowledge_base_ids} query={query!r}"
            f" filters={filters.model_dump() if filters else None}"
        )

        allowed = set(kb_id_whitelist)
        kb_ids_int: list[int] = []
        for kid in knowledge_base_ids or []:
            if str(kid) in allowed:
                try:
                    kb_ids_int.append(int(kid))
                except (TypeError, ValueError):
                    continue
        if not kb_ids_int:
            kb_ids_int = [int(k) for k in kb_id_whitelist]
            logger.info(f"[search_kb] hallucinated kb_ids; falling back to whitelist={kb_ids_int}")

        # Resolve tag filters into {kb_id: allowed_file_ids}. Applied as a
        # post-retrieval filter on the docs returned by queryChunksFromDB so
        # we don't have to plumb file-id filters into the milvus/es layer.
        try:
            file_filter = await _resolve_tag_filter_file_ids(
                (filters.knowledge_base_filters if filters else None) or [],
            )
        except Exception as exc:
            logger.warning(f"[search_kb] tag resolution failed: {exc}")
            file_filter = {}

        # Split back into the two buckets so queryChunksFromDB picks the
        # right auth-check behaviour per KB source.
        space_bucket = [i for i in kb_ids_int if i in space_id_set]
        org_bucket = [i for i in kb_ids_int if i not in space_id_set]
        failures: list[dict] = []
        try:
            _formatted, finally_docs, failures = await WorkStationService.queryChunksFromDB(
                question=query,
                use_knowledge_param=UseKnowledgeBaseParam(
                    knowledge_space_ids=space_bucket,
                    organization_knowledge_ids=org_bucket,
                ),
                max_token=max_token,
                login_user=login_user,
            )
        except Exception as exc:
            logger.exception(f"[search_kb] queryChunksFromDB failed: {exc}")
            return _handle_agent_tool_error(exc)

        docs = list(finally_docs or [])
        if file_filter:

            def _doc_allowed(doc) -> bool:
                meta = getattr(doc, "metadata", {}) or {}
                try:
                    kb_id = int(meta.get("knowledge_id") or meta.get("kb_id") or 0)
                    file_id = int(meta.get("document_id") or meta.get("file_id") or 0)
                except (TypeError, ValueError):
                    return True
                if kb_id not in file_filter:
                    return True  # no filter set for this KB
                return file_id in file_filter[kb_id]

            pre = len(docs)
            docs = [d for d in docs if _doc_allowed(d)]
            logger.info(
                f"[search_kb] tag-filter applied docs={pre}->{len(docs)}"
                f" allow_map={{kb: [n_files]}}="
                f"{ {k: len(v) for k, v in file_filter.items()} }"
            )

        docs = annotate_rag_documents_with_citations(docs)
        citation_items = collect_rag_citation_registry_items(docs)
        await cache_citation_registry_items(citation_items)
        citation_collector.extend(citation_items)
        results = [_format_chunk(doc) for doc in docs]

        # Surface per-KB failures as synthetic chunks carrying
        # <retrieval_error>. The frontend detects these and renders the KB
        # chip in an error state with the error message, so users see which
        # KB failed and why instead of the tool silently dropping them.
        for f in failures or []:
            kb_name = f.get("name") or ""
            if not kb_name:
                # fall back to the name we resolved earlier
                kb_name = kb_name_by_id.get(str(f.get("id", "")), "")
            err_text = str(f.get("error") or "").replace("</retrieval_error>", "")
            results.append(
                "{"
                f"<knowledge_base_id>{f.get('id', '')}</knowledge_base_id>\n"
                f"<knowledge_base_name>{kb_name}</knowledge_base_name>\n"
                f"<retrieval_error>{err_text}</retrieval_error>"
                "}"
            )
            if info := FailureContextAdapter.validate(f.get("failure_info")):
                results.append({"error": "Knowledge retrieval failed.", "failure_info": info})

        logger.info(
            f"[search_kb] returning {len(results)} chunks"
            f" (ok={len(results) - len(failures or [])} failed={len(failures or [])})"
            f" total_chars={sum(len(r) for r in results)}"
        )
        return json.dumps(results, ensure_ascii=False)

    return StructuredTool.from_function(
        func=None,
        coroutine=_search,
        name="search_knowledge_bases",
        description=description,
        args_schema=_SearchKbArgs,
    )


async def _resolve_user_kb_selection(data: APIChatCompletion) -> list[dict]:
    """Translate APIChatCompletion.use_knowledge_base into KB metadata dicts.

    Returns [] if the user hasn't picked any KB. Used both for building the
    `search_knowledge_bases` tool and for composing the user prompt's
    <selected_knowledge_bases> section. Each KB dict carries the set of tag
    names attached to files inside it (aggregated), so the model can pick
    meaningful tag filters when calling search_knowledge_bases.
    """
    ukb = data.use_knowledge_base
    if not ukb:
        return []
    org_ids = list(ukb.organization_knowledge_ids or [])
    space_ids = list(ukb.knowledge_space_ids or [])
    ids = org_ids + space_ids
    if not ids:
        return []
    # Preserve the bucket each ID came from so `queryChunksFromDB` can route
    # space-type KBs past the auth check (they're personal) while org-type
    # still enforce permissions.
    space_id_set = set(space_ids)
    try:
        kbs = await KnowledgeDao.aget_list_by_ids(ids)
    except Exception as exc:
        logger.warning(f"Failed to load Knowledge rows for {ids}: {exc}")
        return []

    # Best-effort aggregation of file-level tags per KB. A KB with many files
    # can have a large tag set; we cap the total tags advertised per KB at 50
    # to avoid prompt bloat.
    tags_by_kb: dict[int, list[str]] = {}
    try:
        from bisheng.database.models.group_resource import ResourceTypeEnum
        from bisheng.database.models.tag import TagDao
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

        for kb in kbs:
            try:
                files = await KnowledgeFileDao.aget_file_by_filters(
                    knowledge_id=kb.id,
                    page=1,
                    page_size=500,
                )
            except Exception:
                files = []
            file_ids = [str(f.id) for f in files] if files else []
            if not file_ids:
                tags_by_kb[kb.id] = []
                continue
            try:
                # Route by KB source: knowledge space files use SPACE_FILE,
                # organization knowledge base files use KNOWLEDGE_FILE. Without
                # this, tags on org-KB files never reach the prompt.
                resource_type = (
                    ResourceTypeEnum.SPACE_FILE if kb.id in space_id_set else ResourceTypeEnum.KNOWLEDGE_FILE
                )
                tag_map = TagDao.get_tags_by_resource(resource_type, file_ids)
                seen: set[str] = set()
                names: list[str] = []
                for tags in tag_map.values():
                    for tag in tags:
                        if tag.name and tag.name not in seen:
                            seen.add(tag.name)
                            names.append(tag.name)
                            if len(names) >= 50:
                                break
                    if len(names) >= 50:
                        break
                tags_by_kb[kb.id] = names
            except Exception as exc:
                logger.warning(f"Failed to aggregate tags for kb={kb.id}: {exc}")
                tags_by_kb[kb.id] = []
    except Exception as exc:
        logger.warning(f"Tag aggregation unavailable: {exc}")

    resolved = [
        {
            "id": kb.id,
            "name": kb.name,
            "description": kb.description or "",
            "tags": tags_by_kb.get(kb.id, []),
            "source": "space" if kb.id in space_id_set else "organization",
        }
        for kb in kbs
    ]
    logger.info(
        f"[resolve_user_kb] resolved {len(resolved)} kbs"
        f" ids={[kb['id'] for kb in resolved]}"
        f" tag_counts={[len(kb['tags']) for kb in resolved]}"
    )
    return resolved


async def _prepare_tools(
    tool_payloads: list[dict] | None,
    login_user: UserPayload,
    ws_config,  # WorkstationConfig; kept untyped to avoid circular import cost
    citation_collector: CitationRegistryCollector,
    knowledge_bases_info: list[dict] | None = None,
) -> tuple[list[BaseTool], list[dict]]:
    """Assemble the BaseTool list passed to LangGraph create_react_agent.

    `tool_payloads` items come from the frontend request; each payload has
    at least {id: int, tool_key: str, type: 'tool'|'knowledge'}.  Only
    entries with type=='tool' are materialised here; knowledge base is
    handled exclusively through the `search_knowledge_bases` tool built
    from `knowledge_bases_info`.
    """
    tools: list[BaseTool] = []
    # Failures surfaced to caller so the agent can emit synthetic tool_call
    # events and let the user see why a tool they selected didn't run.
    failures: list[dict] = []

    for tp in tool_payloads or []:
        tool_type = (tp.get("type") if isinstance(tp, dict) else getattr(tp, "type", None)) or "tool"
        if tool_type != "tool":
            continue
        tool_key = tp.get("tool_key") if isinstance(tp, dict) else getattr(tp, "tool_key", None)
        tool_id = tp.get("id") if isinstance(tp, dict) else getattr(tp, "id", None)

        t = None
        err: str | None = None
        if tool_key == "web_search":
            t, err = await _build_web_search_tool(login_user.user_id, int(tool_id) if tool_id else None)
        elif tool_id:
            try:
                t = await ToolExecutor.init_by_tool_id(
                    tool_id=int(tool_id),
                    app_id=ApplicationTypeEnum.DAILY_CHAT.value,
                    app_name=ApplicationTypeEnum.DAILY_CHAT.value,
                    app_type=ApplicationTypeEnum.DAILY_CHAT,
                    user_id=login_user.user_id,
                )
            except Exception as exc:
                err = _handle_agent_tool_error(exc)
                logger.warning(f"Failed to initialise tool id={tool_id} key={tool_key}: {err}")

        if t is not None:
            tools.append(_wrap_daily_chat_citation_tool(t, citation_collector))
        elif err:
            failures.append(
                {
                    "tool_key": tool_key or str(tool_id or ""),
                    "tool_type": "web" if tool_key == "web_search" else "tool",
                    # display_name is resolved on the frontend via i18n — just
                    # advertise the raw tool_key so the client can map it.
                    "display_name": tool_key or "",
                    "error": "Tool initialization failed." if FailureContextAdapter.from_payload(err) else err,
                    **({"failure_info": info} if (info := FailureContextAdapter.from_payload(err)) else {}),
                }
            )

    if knowledge_bases_info:
        kb_tool = await _build_knowledge_search_tool(
            knowledge_bases_info=knowledge_bases_info,
            login_user=login_user,
            max_token=getattr(ws_config, "maxTokens", 15000) or 15000,
            citation_collector=citation_collector,
        )
        if kb_tool is not None:
            tools.append(kb_tool)

        selected_space_ids = [int(item["id"]) for item in knowledge_bases_info if item.get("source") == "space"]
        if selected_space_ids:
            tools.extend(await build_assistant_space_tools(
                user_id=login_user.user_id, tenant_id=login_user.tenant_id, space_ids=selected_space_ids,
            ))

    return tools, failures


async def log_telemetry_events(user_id: str, conversation_id: str, start_time: float):
    """Log application alive and duration telemetry."""
    end_time = time.time()
    duration_ms = int((end_time - start_time) * 1000)
    common_data = {
        "app_id": ApplicationTypeEnum.DAILY_CHAT.value,
        "app_name": ApplicationTypeEnum.DAILY_CHAT.value,
        "app_type": ApplicationTypeEnum.DAILY_CHAT,
        "chat_id": conversation_id,
        "start_time": int(start_time),
        "end_time": int(end_time),
    }
    await telemetry_service.log_event(
        user_id=user_id,
        event_type=BaseTelemetryTypeEnum.APPLICATION_ALIVE,
        trace_id=trace_id_var.get(),
        event_data=ApplicationAliveEventData(**common_data),
    )
    await telemetry_service.log_event(
        user_id=user_id,
        event_type=BaseTelemetryTypeEnum.APPLICATION_PROCESS,
        trace_id=trace_id_var.get(),
        event_data=ApplicationProcessEventData(**common_data, process_time=duration_ms),
    )


# =========================================================================== #
# v2.5 — LangGraph Agent-mode chat completion                                  #
# =========================================================================== #


async def _agent_initialize_chat(
    data: APIChatCompletion,
    login_user: UserPayload,
    session_subject: SessionSubject | None = None,
):
    """Agent-mode init: creates/fetches the conversation and inserts the user's
    question row in the NEW JSON format (`{"query": str, "files": [...]}`)
    under category='question', type='over'.

    Differences vs legacy initialize_chat:
      - `message` column is JSON (not plain text)
      - `type` is 'over' (aligned with ChatResponse semantics in workflow)
      - `extra` is '{}' (no parentMessageId — new data is linear, no tree)
      - `overrideParentMessageId` is ignored (regenerate UI removed)
    """
    ws_config = await WorkStationService.aget_config()
    model_info = next((m for m in ws_config.models if m.id == data.model), None)
    if not model_info:
        raise ValueError(f"Model with id '{data.model}' not found.")

    conversation_id = data.conversationId
    is_new_conversation = False
    if not conversation_id:
        is_new_conversation = True
        conversation_id = uuid4().hex
        new_session = MessageSession(
            chat_id=conversation_id,
            name="",  # placeholder title is rendered client-side via i18n, never stored
            flow_type=FlowType.WORKSTATION.value,
            user_id=login_user.user_id,
        )
        if session_subject is not None:
            new_session = session_subject.stamp(new_session)
        await MessageSessionDao.async_insert_one(new_session)
        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION,
            trace_id=trace_id_var.get(),
            event_data=NewMessageSessionEventData(
                session_id=conversation_id,
                app_id=ApplicationTypeEnum.DAILY_CHAT.value,
                source="platform",
                app_name=ApplicationTypeEnum.DAILY_CHAT.value,
                app_type=ApplicationTypeEnum.DAILY_CHAT,
            ),
        )

    conversation = (
        await ChatSessionService.get_subject_session(conversation_id, session_subject)
        if session_subject is not None
        else await MessageSessionDao.async_get_one(conversation_id)
    )
    if conversation is None or conversation.is_delete:
        raise ConversationNotFoundError()
    if not is_new_conversation:
        await MessageSessionDao.touch_session(conversation_id)
        conversation = await MessageSessionDao.async_get_one(conversation_id)

    # Same as the legacy flow: the attachment becomes permanent at send time,
    # not at upload time (see promote_chat_attachments).
    await promote_chat_attachments(
        data.files,
        login_user.user_id,
        storage_partition=session_subject.storage_partition if session_subject is not None else None,
    )

    attempt_id = str(uuid4())

    # Always insert a brand-new question row — Agent flow has no regenerate.
    message = await ChatMessageDao.ainsert_one(
        ChatMessage(
            user_id=login_user.user_id,
            chat_id=conversation_id,
            flow_id="",
            type="over",
            is_bot=False,
            sender="User",
            files=json.dumps(data.files) if data.files else None,
            extra=json.dumps(
                {
                    "recovery_request": {
                        "model": data.model,
                        "tools": [tool.model_dump() for tool in (data.tools or [])],
                        "use_knowledge_base": (
                            data.use_knowledge_base.model_dump() if data.use_knowledge_base else None
                        ),
                        "files": data.files or [],
                    },
                }
            ),
            message=json.dumps(
                {"query": data.text or "", "files": data.files or []},
                ensure_ascii=False,
            ),
            category="question",
            source=0,
        )
    )
    execution_id = str(message.id)

    bisheng_llm = await LLMService.get_bisheng_llm(
        model_id=data.model,
        app_id=ApplicationTypeEnum.DAILY_CHAT.value,
        app_name=ApplicationTypeEnum.DAILY_CHAT.value,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        user_id=login_user.user_id,
    )
    return (
        ws_config,
        conversation,
        message,
        bisheng_llm,
        model_info,
        is_new_conversation,
        execution_id,
        attempt_id,
    )


# Parser failures that recover on their own (the OCR service is throttled or
# briefly unreachable) read as "busy, try again"; everything else is a hard
# parse failure. Mirrors the task-mode failure card's transient/terminal split.
_TRANSIENT_PARSE_ERRORS = frozenset({ErrorType.RATE_LIMIT, ErrorType.NETWORK_TIMEOUT, ErrorType.SERVICE_UNAVAILABLE})

# Extracted document text is hard-cut at ``maxTokens`` CHARACTERS. Silently
# handing the model a prefix makes it read the fragment as the whole document:
# a 1072-page tender truncated to 15k chars still "answers" questions about
# tables that live on page 400, complete with fabricated page citations. Naming
# the cut is what lets the model say "I only have the first N characters".
_TRUNCATION_NOTICE = (
    "\n\n[TRUNCATED] Only the first {shown} of {total} characters of the uploaded file(s) appear above; "
    "the remainder was NOT provided to you. Do not state or infer anything about the omitted part, and do "
    "not cite page, section or table numbers that are not visible in the text above. If answering needs "
    "the full document, say so plainly instead of guessing."
)


async def _extract_doc_text(filepath: str, filename: str, invoke_user_id: int) -> str:
    """Extract one attachment's text, turning a parser failure into a domain error.

    Without this the raw ``EtlException`` reached the generic handler and the user
    got an opaque 500. Re-raising as ``ChatFileParseError`` carries the offending
    filename plus the parser's own message to the chat bubble, and lets a throttled
    OCR service be told apart from a genuinely unparseable file.
    """
    try:
        return await get_file_content(
            filepath_local=filepath,
            file_name=filename,
            invoke_user_id=invoke_user_id,
        )
    except Exception as exc:
        logger.exception(f"[process_agent_files] parse failed for {filename}")
        transient = label_error(unwrap(exc)) in _TRANSIENT_PARSE_ERRORS
        raise ChatFileParseError(
            error_type="file_parse_busy" if transient else "file_parse_failed",
            detail=f"{filename}: {exc}",
            filename=filename,
        ) from exc


async def _process_agent_files(data: APIChatCompletion, model_info, login_user, ws_config):
    """Split uploaded files into visual (image base64 data URLs) and doc
    (extracted text chunks concatenated up to maxTokens).

    Video covers are extracted during parse so history rows can render a poster
    thumbnail once ASR/content extraction finishes.
    """
    if not data.files:
        return "", [], data.files or []
    # Skip entries without a filepath (upload in flight / failed uploads still
    # sometimes reach us). Prevents `NoneType.split` inside async_file_download.
    valid_files = [f for f in data.files if f and f.get("filepath")]
    if not valid_files:
        logger.info(f"[process_agent_files] no files with filepath (received={len(data.files)})")
        return "", [], data.files
    download_tasks = [async_file_download(f.get("filepath")) for f in valid_files]
    downloaded_files = await asyncio.gather(*download_tasks)

    visual_tasks, doc_tasks = [], []
    for filepath, filename in downloaded_files:
        ext = filename.split(".")[-1].lower()
        if model_info.visual and ext in VISUAL_MODEL_FILE_TYPES:
            visual_tasks.append(read_image_as_data_url(filepath=filepath, filename=filename))
        else:
            doc_tasks.append(_extract_doc_text(filepath, filename, login_user.user_id))
    visual_results, doc_results = await asyncio.gather(
        asyncio.gather(*visual_tasks),
        asyncio.gather(*doc_tasks),
    )
    annotated_valid = await _annotate_agent_files_with_video_covers(valid_files, downloaded_files)
    merged_files = _merge_agent_file_covers(data.files, valid_files, annotated_valid)
    max_token = getattr(ws_config, "maxTokens", 15000) or 15000
    joined_docs = "\n".join(doc_results)
    file_context = joined_docs[:max_token]
    if len(joined_docs) > max_token:
        file_context += _TRUNCATION_NOTICE.format(shown=len(file_context), total=len(joined_docs))
    logger.info(
        f"[process_agent_files] docs={len(doc_results)} visuals={len(visual_results)}"
        f" file_context_len={len(file_context)} max_token={max_token}"
        f" video_covers={sum(1 for f in merged_files if f.get('cover_filepath'))}"
    )
    return file_context, list(visual_results), merged_files


async def _annotate_agent_files_with_video_covers(
    valid_files: list[dict],
    downloaded_files: list[tuple[str, str]],
) -> list[dict]:
    """Extract a poster frame for each downloaded video attachment."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage
    from bisheng.workstation.domain.services.media_cover_service import WorkstationMediaCoverService

    minio_client = await get_minio_storage()
    annotated: list[dict] = []
    for file_item, (local_path, filename) in zip(valid_files, downloaded_files, strict=False):
        item = dict(file_item)
        if WorkstationMediaCoverService.is_video_filename(filename):
            try:
                cover_filepath = await WorkstationMediaCoverService.upload_video_cover(local_path, minio_client)
                if cover_filepath:
                    item["cover_filepath"] = cover_filepath
            except Exception as exc:
                logger.warning(
                    "video cover extraction during daily chat parse failed: file={} error={}",
                    filename,
                    exc,
                )
        annotated.append(item)
    return annotated


def _merge_agent_file_covers(
    original_files: list[dict] | None,
    valid_files: list[dict],
    annotated_valid: list[dict],
) -> list[dict]:
    """Stamp cover_filepath from the parsed subset back onto the full files list."""
    if not original_files:
        return []
    cover_by_key: dict[str, str] = {}
    for source, annotated in zip(valid_files, annotated_valid, strict=False):
        cover = annotated.get("cover_filepath")
        if not cover:
            continue
        key = str(source.get("file_id") or source.get("filepath") or "")
        if key:
            cover_by_key[key] = cover
    merged: list[dict] = []
    for file_item in original_files:
        item = dict(file_item)
        key = str(file_item.get("file_id") or file_item.get("filepath") or "")
        cover = cover_by_key.get(key)
        if cover:
            item["cover_filepath"] = cover
        merged.append(item)
    return merged


async def _persist_question_file_attachments(message: ChatMessage, query: str, files: list[dict]) -> None:
    """Update the persisted user question row with post-parse attachment metadata."""
    payload = {"query": query or "", "files": files or []}
    message.message = json.dumps(payload, ensure_ascii=False)
    message.files = json.dumps(files) if files else None
    await ChatMessageDao.aupdate_message_model(message)


async def _agent_stream_chat_completion(
    request: Request,
    data: APIChatCompletion,
    login_user: UserPayload,
    session_subject: SessionSubject | None = None,
    *,
    recovery_attempt: ClaimedAttempt | None = None,
    recovery_message: ChatMessage | None = None,
    raise_setup_errors: bool = False,
):
    """v2.5 LangGraph ReAct Agent chat completion.

    Flow:
      1. init conversation + insert question row (JSON format)
      2. resolve selected knowledge bases → KB metadata list
      3. prepare LangChain tools (user-selected + search_knowledge_bases)
      4. process uploaded files (images → data URLs; docs → text context)
      5. compose user prompt (3 scenarios via _build_user_content)
      6. If tools non-empty → create_react_agent + astream_events v2
         Else → direct bisheng_llm.astream (still in new SSE format)
      7. Stream events mapped to SSE ChatResponse categories:
           on_chat_model_stream → agent_thinking/stream + agent_answer/stream
           on_tool_start        → agent_tool_call/start
           on_tool_end          → agent_tool_call/end
      8. Persist agent_answer row as {msg, events[]} where events is a single
         ordered log of {type: thinking|tool_call, ...} entries in arrival
         order. Frontend renders this array directly.
    """
    start_time = time.time()
    try:
        if recovery_attempt is None:
            (
                ws_config,
                conversation,
                message,
                bisheng_llm,
                model_info,
                is_new_conv,
                execution_id,
                attempt_id,
            ) = await _agent_initialize_chat(data, login_user, session_subject)
        else:
            if recovery_message is None:
                raise ValueError("recovery message is required")
            ws_config = await WorkStationService.aget_config()
            model_info = next(
                (model for model in ws_config.models if str(model.id) == str(recovery_attempt.model_id)),
                None,
            )
            if model_info is None:
                raise ValueError("recovery model is unavailable")
            conversation = await MessageSessionDao.async_get_one(recovery_message.chat_id)
            if conversation is None:
                raise ConversationNotFoundError()
            message = recovery_message
            bisheng_llm = await LLMService.get_bisheng_llm(
                model_id=recovery_attempt.model_id,
                app_id=ApplicationTypeEnum.DAILY_CHAT.value,
                app_name=ApplicationTypeEnum.DAILY_CHAT.value,
                app_type=ApplicationTypeEnum.DAILY_CHAT,
                user_id=login_user.user_id,
            )
            is_new_conv = False
            execution_id = recovery_attempt.execution_id
            attempt_id = recovery_attempt.attempt_id
        conversation_id = conversation.chat_id
    except (BaseErrorCode, ValueError) as exc:
        logger.warning("Agent chat setup rejected: {}", exc)
        if raise_setup_errors:
            raise
        error_response = exc if isinstance(exc, BaseErrorCode) else ServerError()
        return StreamingResponse(
            iter(
                [
                    error_response.to_sse_event_instance_str(
                        data=FailureContextAdapter.public_payload(error_response.kwargs, exc=exc)
                    )
                ]
            ),
            media_type="text/event-stream",
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error in agent chat completions setup: {exc}")
        return StreamingResponse(
            iter([ServerError().to_sse_event_instance_str(data=FailureContextAdapter.public_payload({}, exc=exc))]),
            media_type="text/event-stream",
        )

    async def _agent_event_stream_impl():
        # Single ordered event log — one entry per thinking segment or tool
        # call, in arrival order. The frontend renders this array directly;
        # parallel arrays + `segment_idx`/`after_segment` cross-references
        # are gone.
        #
        # Event shapes:
        #   {'type': 'thinking', 'content': str, 'duration_ms'?: int}
        #   {'type': 'tool_call', 'tool_call_id': str, 'tool_name': str,
        #    'display_name': str, 'tool_type': str, 'args': dict,
        #    'results'?: Any, 'error'?: str | None}
        events: list[dict] = []
        final_msg = ""
        # Pointer to the currently-open thinking event (None when the model is
        # emitting answer text or running a tool). Used to stream deltas and
        # finalise `duration_ms` without scanning `events`.
        current_thinking_idx: int | None = None
        current_thinking_start: float | None = None
        # Maps tool_call_id → its index in `events`, so on_tool_end can update
        # in O(1).
        inflight_tool_idx: dict[str, int] = {}
        error_flag = False
        error_msg = ""
        failure_info = None
        error_metadata = {}
        rate_limit_observation: RateLimitObservation | None = None
        citation_collector = CitationRegistryCollector()
        rate_limit_service = ModelRateLimitService()
        call_context = build_daily_model_call_context(
            tenant_id=login_user.tenant_id,
            user_id=login_user.user_id,
            model_id=int(data.model),
            execution_id=execution_id,
            attempt_id=attempt_id,
            question_message_id=message.id,
            action=recovery_attempt.action if recovery_attempt is not None else None,
        )
        model_id = int(data.model)
        observed_status_version = None

        def close_thinking() -> int | None:
            """Finalise the open thinking event (if any). Returns its duration
            in ms, or None when no segment was open. Caller yields the SSE.

            Uses a single time snapshot so that
            `events[idx]['started_at'] + duration_ms == events[idx]['ended_at']`
            holds (modulo the rare case where started_at was missing)."""
            nonlocal current_thinking_idx, current_thinking_start
            if current_thinking_idx is None:
                return None
            now = time.time()
            ended_ms = int(now * 1000)
            ev = events[current_thinking_idx]
            started_ms = ev.get("started_at")
            if started_ms is not None:
                duration_ms = max(0, ended_ms - started_ms)
            else:
                duration_ms = max(0, int((now - (current_thinking_start or now)) * 1000))
            ev["duration_ms"] = duration_ms
            ev["ended_at"] = ended_ms
            current_thinking_idx = None
            current_thinking_start = None
            return duration_ms

        # True once the answer row has been written, so the interrupt path can't
        # double-insert a turn the normal path already saved.
        persisted = False

        def finalise_dangling_events() -> None:
            """Close the open thinking segment and force-close tool calls that
            never received on_tool_end (e.g. the langgraph stream raised or was
            cancelled mid-tool). Without this the persisted row would carry
            tool_call entries with only `started_at` — they'd render as
            perpetually in-flight on history reload."""
            close_thinking()
            if not inflight_tool_idx:
                return
            now_ms = int(time.time() * 1000)
            for _tc_id, idx in inflight_tool_idx.items():
                if 0 <= idx < len(events):
                    ev = events[idx]
                    if ev.get("ended_at") is None:
                        ev["ended_at"] = now_ms
                        if ev.get("error") is None:
                            ev["error"] = error_msg or "tool did not complete"
                        if "results" not in ev:
                            ev["results"] = []
                        if ev.get("started_at") is not None:
                            ev["duration_ms"] = max(0, now_ms - ev["started_at"])
            inflight_tool_idx.clear()

        def build_answer_row(db_content: dict) -> ChatMessage:
            extra = {}
            if error_flag:
                extra["error"] = True
                extra["error_msg"] = error_msg
                extra.update(error_metadata)
                if failure_info:
                    extra["failure_info"] = failure_info
            return ChatMessage(
                user_id=conversation.user_id,
                chat_id=conversation_id,
                flow_id="",
                type="end",
                is_bot=True,
                # `default` is a last-resort net: tool results are already
                # sanitised by _parse_tool_results, but a serialisation crash
                # here would abort the stream and lose the whole turn, so never
                # let an unexpected object type get that far.
                message=json.dumps(db_content, ensure_ascii=False, default=str),
                category="agent_answer",
                sender=model_info.displayName,
                extra=json.dumps(extra),
                source=0,
            )

        def persist_interrupted_turn(reason: str) -> None:
            """Save whatever the model produced when the stream is torn down.

            Runs on the CancelledError / GeneratorExit path, where the task is
            already being cancelled — hence the *synchronous* DAO calls: an
            `await` here would be cancelled before reaching the DB and the whole
            turn (question + every token already streamed to the user) would be
            lost, leaving a reload showing only the question.
            """
            nonlocal persisted, error_flag, error_msg
            if persisted:
                return
            persisted = True
            error_flag = True
            error_msg = error_msg or reason
            finalise_dangling_events()
            try:
                citation_items = select_registry_items_for_persistence(
                    citation_collector.list_items(),
                    final_msg,
                )
                resp = ChatMessageDao.insert_one(
                    build_answer_row(
                        {
                            "msg": strip_unregistered_citation_markers(final_msg, citation_items),
                            "events": events,
                        }
                    )
                )
                save_message_citations_sync(
                    message_id=resp.id,
                    items=citation_items,
                    chat_id=conversation_id,
                    flow_id="",
                )
            except Exception:
                # The stream is already being torn down and there is no channel
                # left to report on; log with the traceback and let the original
                # cancellation propagate.
                logger.exception("Agent chat: failed to persist interrupted turn")

        # Emit first so the client can add the sidebar placeholder before any
        # streaming content arrives. onCreated hook in useAiChat keys on this.
        if recovery_attempt is None:
            yield user_message(message, "User", data.text or "")
        yield _sse_resp("processing", "begin", "", conversation_id)
        if recovery_attempt is None:
            yield _sse_resp(
                "question",
                "over",
                {"query": data.text or "", "files": data.files or []},
                conversation_id,
                message_id=message.id,
                is_bot=False,
            )

        try:
            # ---- Step 1: resolve user-selected KBs ----
            model_states = await rate_limit_service.list_model_states(login_user.tenant_id, [model_id])
            observed_status_version = model_states[model_id].status_version
            knowledge_bases_info = await _resolve_user_kb_selection(data)

            # ---- Step 2: assemble LangChain tools ----
            tool_payloads = [t.model_dump() for t in (data.tools or [])]
            langchain_tools, tool_failures = await _prepare_tools(
                tool_payloads=tool_payloads,
                login_user=login_user,
                ws_config=ws_config,
                citation_collector=citation_collector,
                knowledge_bases_info=knowledge_bases_info,
            )

            # Surface init failures as synthetic tool_call events so the user
            # sees *something* (e.g. "联网搜索 失败: 未配置服务商") rather than
            # the model silently hallucinating a citation.
            for f in tool_failures:
                tc_id = f"init_fail_{uuid4().hex[:10]}"
                start_payload = {
                    "tool_call_id": tc_id,
                    "tool_name": f["tool_key"],
                    "display_name": f["display_name"],
                    "tool_type": f["tool_type"],
                    "args": {},
                }
                yield _sse_resp("agent_tool_call", "start", start_payload, conversation_id)
                now_ms = int(time.time() * 1000)
                end_payload = {
                    **start_payload,
                    "results": [],
                    "error": f["error"],
                    **({"failure_info": f["failure_info"]} if f.get("failure_info") else {}),
                    "started_at": now_ms,
                    "ended_at": now_ms,
                    "duration_ms": 0,
                }
                events.append({"type": "tool_call", **end_payload})
                yield _sse_resp("agent_tool_call", "end", end_payload, conversation_id)

            # ---- Step 3: process uploaded files ----
            file_context, image_bases64, merged_files = await _process_agent_files(
                data,
                model_info,
                login_user,
                ws_config,
            )
            if merged_files and any(
                merged.get("cover_filepath") and not (orig or {}).get("cover_filepath")
                for orig, merged in zip(data.files or [], merged_files, strict=False)
            ):
                data.files = merged_files
                await _persist_question_file_attachments(message, data.text or "", merged_files)
                yield _sse_resp(
                    "question",
                    "update",
                    {"query": data.text or "", "files": merged_files},
                    conversation_id,
                    message_id=message.id,
                    is_bot=False,
                )

            # ---- Step 4: compose user content + history ----
            user_text = _build_user_content(
                question=data.text or "",
                file_context=file_context,
                knowledge_bases_info=knowledge_bases_info,
            )

            # Row-count ceiling just limits DB work; the real trimming
            # happens inside get_chat_history via the token cap
            # (daily_chat.history_max_tokens in config.yaml).
            history_max_tokens = await _get_history_max_tokens()
            history = (
                await WorkStationService.get_chat_history(
                    conversation_id,
                    size=10,
                    max_tokens=history_max_tokens,
                )
            )[:-1]

            if image_bases64:
                content_payload = [{"type": "text", "text": user_text}]
                for img in image_bases64:
                    content_payload.append({"type": "image_url", "image_url": {"url": img}})
            else:
                content_payload = user_text

            sys_prompt = None
            if ws_config.systemPrompt:
                # Use plain `replace` instead of `str.format` — admin prompts can
                # legitimately contain `{...}` JSON snippets (e.g. a tool-call
                # schema example) that would otherwise trip KeyError.
                sys_prompt = ws_config.systemPrompt.replace(
                    "{cur_date}",
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
            # No citation-rule backstop here on purpose: the default daily-chat
            # system prompt (platform locales, `chatConfig.systemPrompt2`) already
            # carries the full marker spec — source-id format, the private-use
            # delimiters and the "never invent an id" rule — making it a superset
            # of CITATION_PROMPT_RULES. A backstop was declared here once but the
            # flag was never read, so it never ran; injecting it now would only
            # duplicate rules the prompt already states.
            llm_messages = [*history, HumanMessage(content=content_payload)]

            logger.info(
                f"[agent_chat] prepared messages user={login_user.user_id}"
                f" history_len={len(history)} has_sys_prompt={bool(sys_prompt)}"
                f" tool_count={len(langchain_tools)}"
                f" tool_names={[t.name for t in langchain_tools]}"
                f" visual_count={len(image_bases64)}"
                f" kb_count={len(knowledge_bases_info or [])}"
            )

            # [debug] Dump the exact, UNTRUNCATED payload sent to the LLM to
            # /tmp/bisheng_agent_dumps/<trace>.json so the full system prompt
            # and message history can be inspected verbatim.
            #
            # Gated behind BISHENG_AGENT_DUMP env var — OFF by default so
            # there's no I/O overhead in production. To enable for debugging:
            #   export BISHENG_AGENT_DUMP=1   # then restart the backend
            # Accepted truthy values: 1, true, yes, on (case-insensitive).
            import os as _os

            if _os.environ.get("BISHENG_AGENT_DUMP", "").lower() in ("1", "true", "yes", "on"):
                try:
                    from bisheng.core.logger import trace_id_var

                    trace_id = trace_id_var.get() or "notrace"
                except Exception:
                    trace_id = "notrace"

                def _serialize_message(m):
                    content = getattr(m, "content", "")
                    if isinstance(content, list):
                        parts = []
                        for p in content:
                            if isinstance(p, dict) and p.get("type") == "image_url":
                                parts.append({"type": "image_url", "image_url": "<base64 omitted>"})
                            else:
                                parts.append(p)
                        content_out = parts
                    else:
                        content_out = content
                    return {"role": type(m).__name__, "content": content_out}

                dump_payload = {
                    "trace_id": trace_id,
                    "user_id": login_user.user_id,
                    "conversation_id": conversation_id,
                    "tool_count": len(langchain_tools),
                    "tool_names": [t.name for t in langchain_tools],
                    "kb_count": len(knowledge_bases_info or []),
                    "system_prompt": sys_prompt,
                    "messages": [_serialize_message(m) for m in llm_messages],
                }
                try:
                    _os.makedirs("/tmp/bisheng_agent_dumps", exist_ok=True)
                    dump_path = f"/tmp/bisheng_agent_dumps/{trace_id}.json"
                    with open(dump_path, "w", encoding="utf-8") as fp:
                        json.dump(dump_payload, fp, ensure_ascii=False, indent=2, default=str)
                    logger.info(f"[agent_chat][dump] wrote full payload -> {dump_path}")
                except Exception as dump_exc:
                    logger.warning(f"[agent_chat][dump] failed: {dump_exc}")

            # ---- Step 5: execute ----
            if langchain_tools:
                from langchain_core.runnables import RunnableConfig
                from langgraph.prebuilt import ToolNode, create_react_agent

                # Wrap tools in a ToolNode whose error handler feeds tool
                # failures back to the model as observations, so a single tool
                # error never aborts the whole agent stream
                # (see _handle_agent_tool_error).
                tool_node = ToolNode(
                    langchain_tools,
                    handle_tool_errors=_handle_agent_tool_error,
                )

                agent = create_react_agent(
                    bisheng_llm,
                    tool_node,
                    prompt=sys_prompt,  # may be None
                )

                tool_meta_map = {t.name: _build_tool_meta(t) for t in langchain_tools}
                visible_tool_run_ids: set[str] = set()
                ignored_tool_run_ids: set[str] = set()
                max_iter = await _get_agent_max_iterations()
                graph_config = RunnableConfig(
                    recursion_limit=max_iter,
                )
                graph_input = {"messages": llm_messages}

                async for ev in agent.astream_events(
                    graph_input,
                    version="v2",
                    config=graph_config,
                ):
                    et = ev.get("event", "")
                    name = ev.get("name", "") or ""

                    if et == "on_chat_model_stream":
                        chunk = (ev.get("data") or {}).get("chunk")
                        if chunk is None:
                            continue
                        text = getattr(chunk, "content", "") or ""
                        reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content", "")
                        if reasoning:
                            if current_thinking_idx is None:
                                start_ms = int(time.time() * 1000)
                                events.append(
                                    {
                                        "type": "thinking",
                                        "content": "",
                                        "started_at": start_ms,
                                    }
                                )
                                current_thinking_idx = len(events) - 1
                                current_thinking_start = time.time()
                            events[current_thinking_idx]["content"] += reasoning
                            yield _sse_resp(
                                "agent_thinking",
                                "stream",
                                {"content": reasoning},
                                conversation_id,
                            )
                        if text:
                            d = close_thinking()
                            if d is not None:
                                yield _sse_resp(
                                    "agent_thinking",
                                    "end",
                                    {"duration_ms": d},
                                    conversation_id,
                                )
                            final_msg += text
                            if events and events[-1].get("type") == "text":
                                events[-1]["content"] = events[-1].get("content", "") + text
                            else:
                                events.append({"type": "text", "content": text})
                            yield _sse_resp(
                                "agent_answer",
                                "stream",
                                {"msg": text},
                                conversation_id,
                            )

                    elif et == "on_tool_start":
                        tc_id = str(ev.get("run_id") or f"call_{uuid4().hex[:12]}")
                        if _is_nested_tool_event(ev, visible_tool_run_ids):
                            ignored_tool_run_ids.add(tc_id)
                            continue

                        # Close any in-flight thinking before the tool call
                        # so each ReAct round gets its own collapsible block.
                        d = close_thinking()
                        if d is not None:
                            yield _sse_resp(
                                "agent_thinking",
                                "end",
                                {"duration_ms": d},
                                conversation_id,
                            )

                        tool_name = name
                        meta = tool_meta_map.get(
                            tool_name,
                            {
                                "display_name": tool_name,
                                "tool_type": "tool",
                            },
                        )
                        tool_event = {
                            "type": "tool_call",
                            "tool_call_id": tc_id,
                            "tool_name": tool_name,
                            "display_name": meta["display_name"],
                            "tool_type": meta["tool_type"],
                            "args": (ev.get("data") or {}).get("input", {}),
                            "started_at": int(time.time() * 1000),
                        }
                        events.append(tool_event)
                        inflight_tool_idx[tc_id] = len(events) - 1
                        visible_tool_run_ids.add(tc_id)
                        # SSE payload uses the bare tool_call shape (no type:).
                        yield _sse_resp(
                            "agent_tool_call",
                            "start",
                            {k: v for k, v in tool_event.items() if k != "type"},
                            conversation_id,
                        )

                    elif et == "on_tool_end":
                        tc_id = str(ev.get("run_id") or "")
                        if tc_id in ignored_tool_run_ids:
                            ignored_tool_run_ids.discard(tc_id)
                            continue
                        if _is_nested_tool_event(ev, visible_tool_run_ids) and tc_id not in inflight_tool_idx:
                            continue
                        idx = inflight_tool_idx.pop(tc_id, None)
                        visible_tool_run_ids.discard(tc_id)
                        raw_output = (ev.get("data") or {}).get("output")
                        ended_ms = int(time.time() * 1000)
                        if idx is not None:
                            tool_event = events[idx]
                            results = _parse_tool_results(raw_output, tool_event.get("tool_name"))
                            tool_event["results"] = results
                            tool_event["error"] = _extract_tool_error(raw_output)
                            if info := FailureContextAdapter.from_payload(results):
                                tool_event["failure_info"] = info
                            tool_event["ended_at"] = ended_ms
                            if tool_event.get("started_at") is not None:
                                tool_event["duration_ms"] = max(0, ended_ms - tool_event["started_at"])
                            payload = {k: v for k, v in tool_event.items() if k != "type"}
                        else:
                            # Edge case: tool_end without a matching start. Synthesise one.
                            results = _parse_tool_results(raw_output, name)
                            tool_event = {
                                "type": "tool_call",
                                "tool_call_id": tc_id,
                                "tool_name": name,
                                "display_name": name,
                                "tool_type": "tool",
                                "args": {},
                                "results": results,
                                "error": _extract_tool_error(raw_output),
                                "started_at": ended_ms,
                                "ended_at": ended_ms,
                                "duration_ms": 0,
                            }
                            events.append(tool_event)
                            payload = {k: v for k, v in tool_event.items() if k != "type"}
                        if info := FailureContextAdapter.from_payload(results):
                            tool_event["failure_info"] = info
                            payload["failure_info"] = info
                        yield _sse_resp("agent_tool_call", "end", payload, conversation_id)
                    elif et == "on_tool_error":
                        tc_id = str(ev.get("run_id") or "")
                        if tc_id in ignored_tool_run_ids:
                            ignored_tool_run_ids.discard(tc_id)
                            continue
                        if _is_nested_tool_event(ev, visible_tool_run_ids) and tc_id not in inflight_tool_idx:
                            continue
                        idx = inflight_tool_idx.pop(tc_id, None)
                        visible_tool_run_ids.discard(tc_id)
                        ended_ms = int(time.time() * 1000)
                        err = (ev.get("data") or {}).get("error")
                        err_msg = "Tool execution failed."
                        tool_failure = FailureContextAdapter.from_error(err)
                        if idx is not None:
                            tool_event = events[idx]
                            tool_event["results"] = []
                            tool_event["error"] = err_msg
                            tool_event["ended_at"] = ended_ms
                            if tool_event.get("started_at") is not None:
                                tool_event["duration_ms"] = max(0, ended_ms - tool_event["started_at"])
                            payload = {k: v for k, v in tool_event.items() if k != "type"}
                        else:
                            tool_event = {
                                "type": "tool_call",
                                "tool_call_id": tc_id,
                                "tool_name": name,
                                "display_name": name,
                                "tool_type": "tool",
                                "args": (ev.get("data") or {}).get("input", {}),
                                "results": [],
                                "error": err_msg,
                                "started_at": ended_ms,
                                "ended_at": ended_ms,
                                "duration_ms": 0,
                            }
                            events.append(tool_event)
                            payload = {k: v for k, v in tool_event.items() if k != "type"}
                        if tool_failure:
                            tool_event["failure_info"] = tool_failure
                            payload["failure_info"] = tool_failure
                        yield _sse_resp("agent_tool_call", "end", payload, conversation_id)
                    # other events (on_chain_start/on_chain_end/etc.) ignored
            else:
                # No tools → direct streaming still in new SSE format
                if sys_prompt:
                    llm_messages.insert(0, SystemMessage(content=sys_prompt))
                async for chunk in bisheng_llm.astream(llm_messages):
                    text = getattr(chunk, "content", "") or ""
                    reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content", "")
                    if reasoning:
                        if current_thinking_idx is None:
                            start_ms = int(time.time() * 1000)
                            events.append(
                                {
                                    "type": "thinking",
                                    "content": "",
                                    "started_at": start_ms,
                                }
                            )
                            current_thinking_idx = len(events) - 1
                            current_thinking_start = time.time()
                        events[current_thinking_idx]["content"] += reasoning
                        yield _sse_resp(
                            "agent_thinking",
                            "stream",
                            {"content": reasoning},
                            conversation_id,
                        )
                    if text:
                        d = close_thinking()
                        if d is not None:
                            yield _sse_resp(
                                "agent_thinking",
                                "end",
                                {"duration_ms": d},
                                conversation_id,
                            )
                        final_msg += text
                        if events and events[-1].get("type") == "text":
                            events[-1]["content"] = events[-1].get("content", "") + text
                        else:
                            events.append({"type": "text", "content": text})
                        yield _sse_resp(
                            "agent_answer",
                            "stream",
                            {"msg": text},
                            conversation_id,
                        )
        except BaseErrorCode as exc:
            error_flag = True
            failure_info = FailureContextAdapter.from_error(exc)
            error_msg = FailureContextAdapter.safe_detail(exc)
            logger.exception("Agent chat BaseErrorCode")
            error_metadata = FailureContextAdapter.public_payload({**exc.kwargs, "error_code": exc.code}, exc=exc)
            yield exc.to_sse_event_instance_str(data=error_metadata)
        except Exception as exc:
            error_flag = True
            failure_info = FailureContextAdapter.from_error(exc)
            logger.exception("Agent chat execution error")
            try:
                rate_limit_observation = await rate_limit_service.observe_call_failure(call_context, exc)
            except Exception:
                logger.exception("Failed to observe daily call failure; retaining the original failure")
                rate_limit_observation = None
            if rate_limit_observation is not None:
                error_msg = ""
                error_metadata = {
                    **build_daily_rate_limit_metadata(rate_limit_observation, failure_info),
                    "error_code": LLMRateLimitError.Code,
                }
            else:
                error_msg = FailureContextAdapter.safe_detail(exc)
                error_type = label_error(unwrap(exc))
                # `unknown` is renamed because the shared card's generic copy
                # talks about a task rather than a daily chat turn.
                classified = {
                    "error_type": "chat_unknown" if error_type == ErrorType.UNKNOWN else error_type.value,
                    **({"failure_info": failure_info} if failure_info else {}),
                }
                error_metadata = classified
                if error_type == ErrorType.RATE_LIMIT:
                    yield LLMRateLimitError().to_sse_event_instance_str(data=classified)
                else:
                    yield ServerError().to_sse_event_instance_str(data=classified)
        except (asyncio.CancelledError, GeneratorExit):
            # The stream was torn down mid-flight — client navigated away, gateway
            # read timeout, worker restart. Neither is an `Exception`, so without
            # this branch the code below never runs and the whole turn is lost:
            # the conversation reloads showing only the question, even though the
            # user watched a full answer stream in.
            logger.warning("Agent chat stream interrupted; persisting partial answer")
            persist_interrupted_turn("stream interrupted")
            raise

        # Finalise any dangling thinking / tool events (e.g. stream interrupted
        # mid-reasoning or mid-tool).
        finalise_dangling_events()

        if not error_flag:
            try:
                await rate_limit_service.observe_call_success(call_context, observed_status_version)
            except Exception:
                logger.exception("Failed to observe successful daily call")

        # Persist agent_answer — new unified shape is `{msg, events}`.
        # Citations are resolved BEFORE the insert so a marker the registry
        # cannot back never reaches storage: an invented id would still render
        # as a footnote, and its detail lookup would 404 as "溯源详情加载失败".
        citation_items = select_registry_items_for_persistence(
            citation_collector.list_items(),
            final_msg,
        )
        db_content: dict = {
            "msg": strip_unregistered_citation_markers(final_msg, citation_items),
            "events": events,
        }

        persisted = True
        try:
            resp_msg = await ChatMessageDao.ainsert_one(build_answer_row(db_content))
            await save_message_citations(
                message_id=resp_msg.id,
                items=citation_items,
                chat_id=conversation_id,
                flow_id="",
            )
        except Exception as exc:
            logger.exception("Failed to persist daily answer")
            yield ServerError().to_sse_event_instance_str(data=FailureContextAdapter.public_payload({}, exc=exc))
            yield _sse_resp("processing", "close", "", conversation_id)
            yield f"data: {json.dumps({'final': True, 'conversation': {'conversationId': conversation_id}})}\n\n"
            return

        # Save first so navigating away as soon as the error appears cannot
        # discard the card before the conversation history has a durable row.
        if rate_limit_observation is not None:
            yield build_daily_rate_limit_sse(rate_limit_observation, failure_info)

        yield _sse_resp(
            "agent_answer",
            "end",
            db_content,
            conversation_id,
            message_id=resp_msg.id,
            citations=citation_items,
            create_time=resp_msg.create_time,
        )
        yield _sse_resp("processing", "close", "", conversation_id)

        # Terminal `final` sentinel so the frontend SSE hook's onEnd() fires
        # reliably (it listens for `data.final != null`). Without this the send
        # button stays stuck in "stop" state until the TCP stream closes.
        final_payload = {
            "final": True,
            "conversation": {"conversationId": conversation_id},
            "responseMessage": {
                "messageId": resp_msg.id,
                "conversationId": conversation_id,
            },
        }
        yield f"data: {json.dumps(final_payload, ensure_ascii=False)}\n\n"

        # A persisted throttle card must not trigger another model call for a title.
        if rate_limit_observation is not None:
            return

        # Title generation runs in the background (fire-and-forget) so it survives
        # the frontend closing this stream on `final`. The client then reads the
        # title via the gen_title poll endpoint, which waits until the background
        # task has persisted a real name (slow models take >5s).
        if is_new_conv or (conversation.name in (None, "", "New Chat")):
            title_task = asyncio.create_task(
                gen_title(data.text or "", bisheng_llm, conversation_id, login_user, request)
            )
            _BACKGROUND_TASKS.add(title_task)
            title_task.add_done_callback(_BACKGROUND_TASKS.discard)
        await log_telemetry_events(str(login_user.user_id), conversation_id, start_time)

    async def event_stream():
        dept_flow_slot: int | None = None
        try:
            flow_lim, flow_dept = await DepartmentFlowService.resolve_limit_and_dept(login_user)
        except Exception as exc:
            logger.exception("Failed to read daily concurrency policy")
            yield ServerError().to_sse_event_instance_str(data=FailureContextAdapter.public_payload({}, exc=exc))
            return
        if flow_lim > 0 and flow_dept is not None:
            acquired = await DepartmentFlowService.try_acquire_daily_chat_slot(
                flow_dept,
                login_user.user_id,
                flow_lim,
            )
            if not acquired:
                yield DepartmentDailyChatConcurrentLimitError().to_sse_event_instance_str()
                return
            dept_flow_slot = flow_dept
        # Held explicitly so the inner generator can be closed deterministically:
        # when this outer one is torn down, `impl` would otherwise be finalised
        # whenever the GC and the loop's asyncgen hooks get to it — too late (or
        # never, on a worker restart) for its interrupt branch to save the turn.
        impl = _agent_event_stream_impl()
        try:
            async for chunk in impl:
                yield chunk
        finally:
            await impl.aclose()
            if dept_flow_slot is not None:
                await DepartmentFlowService.release_daily_chat_slot(
                    dept_flow_slot,
                    login_user.user_id,
                )

    return StreamingResponse(event_stream(), media_type="text/event-stream")


async def stream_chat_completion(
    request: Request,
    data: APIChatCompletion,
    login_user: UserPayload,
    *,
    session_subject: SessionSubject | None = None,
):
    """v2.5 unified entry — every workstation chat request goes through the
    LangGraph ReAct Agent flow. When `data.tools` is empty/None the agent
    falls back to a plain `bisheng_llm.astream` branch (same new SSE format),
    so callers don't need to opt in explicitly.

    F035 Track J: a single entry now serves both modes. ``data.task_mode`` routes
    this turn to the linsight task kernel (the turn still belongs to the same
    conversation/chat_id); otherwise the daily agent flow runs unchanged.
    """
    if data.task_mode:
        return await _task_mode_stream_completion(request, data, login_user)
    return await _agent_stream_chat_completion(request, data, login_user, session_subject)


# Upper bound for in-stream title generation (task mode). Matches the gen_title
# poll endpoint deadline so a hung LLM can't hold the handoff stream open forever.
_TITLE_GEN_TIMEOUT_S = 30.0


async def _task_mode_stream_completion(request: Request, data: APIChatCompletion, login_user: UserPayload):
    """F035 Track J: task-mode entry — create the linsight session inside the
    current conversation and hand off to the existing task stream.

    Per-path streaming is reused: this endpoint only creates the session_version
    (under the conversation's chat_id) and returns a handoff event carrying its
    id over SSE; the frontend then drives start-execute + connects to the
    existing ``task-message-stream`` WS. Keeps the linsight execution/streaming
    infra untouched — only the submit ENTRY is unified.
    """
    # Local import avoids a module-level workstation->linsight coupling/cycle.
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl

    submit_obj = _to_linsight_submit(data)
    # Pass the original daily-shape files (filepath/type/file_id) so the user
    # question turn persists its attachments and they render after a refresh
    # (the submit schema's SubmitFileSchema drops the display fields).
    _session, session_version, question = await LinsightWorkbenchImpl.submit_user_question(
        submit_obj, login_user, display_files=data.files
    )

    # Enqueue HERE, not from the browser after it receives the handoff below.
    # Attachment parsing no longer happens in this request (submit parks the raw
    # refs in pending_files and the worker ingests them), so the request itself is
    # fast — but the run must not depend on the browser coming back at all: a user
    # who refreshes, closes the tab or hits a proxy timeout never sends the
    # follow-up start-execute, and the session is stranded at NOT_STARTED with no
    # one to pick it up. Enqueueing server-side decouples "the task runs" from
    # "the client is still listening". The client's start-execute remains as a
    # late retry and is safe to arrive after this: the executor rejects re-entry
    # on an already-running session.
    from bisheng.linsight.domain import utils as linsight_execute_utils

    # Persist the bot task turn BEFORE enqueueing. The worker's start-time call
    # (`_execute_workflow`) is the same find-then-insert upsert with no unique
    # key, and an idle worker dequeues within milliseconds — persisting after
    # the enqueue raced it, both sides found no row, and every task turn landed
    # as two category="task" rows (the whole task panel rendered twice in the
    # conversation). Writing the row first makes the worker's call a plain
    # update. Best-effort on its own: a persist failure must not stop the run.
    try:
        await linsight_execute_utils.persist_task_turn_message(session_version)
    except Exception:
        logger.exception(
            f"[TASK_SUBMIT] task turn persist failed chat_id={session_version.session_id} "
            f"svid={session_version.id}; the worker writes the row at execution start"
        )

    try:
        await linsight_execute_utils.enqueue_session_for_execution(session_version)
    except Exception:
        # Keep streaming the handoff: the client's start-execute is the fallback
        # path, and failing the whole submit here would lose the question too.
        logger.exception(
            f"[TASK_SUBMIT] server-side enqueue failed chat_id={session_version.session_id} "
            f"svid={session_version.id}; relying on client start-execute"
        )

    # Generate the conversation title straight from the user's question (task
    # mode has no "round complete" moment to hang it on). Reuse the daily-mode
    # title helper with the daily chat model (data.model) rather than the
    # linsight default model — task-mode title generation must not depend on the
    # linsight model being configured.
    logger.info(
        f"[TASK_TITLE] entry chat_id={session_version.session_id} model={data.model!r} "
        f"question={(submit_obj.question or '')[:40]!r}"
    )
    title_llm = await LLMService.get_bisheng_llm(
        model_id=data.model,
        app_id=ApplicationTypeEnum.DAILY_CHAT.value,
        app_name=ApplicationTypeEnum.DAILY_CHAT.value,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        user_id=login_user.user_id,
    )

    async def _handoff_event():
        yield user_message(question, "User", data.text or "")
        payload = {
            "event": "linsight_task_handoff",
            "data": {
                "session_version_id": session_version.id,
                "chat_id": session_version.session_id,
            },
        }
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

        # Persist the title AFTER the handoff is emitted (so the task panel isn't
        # blocked on the LLM) but WITHIN this generator — a fire-and-forget
        # asyncio task would be garbage-collected once this short-lived request
        # returns, before the LLM call completes, leaving the name as "New Chat".
        # Task mode has no `final` event, so the stream stays open until this
        # completes. The client reads the title via the gen_title poll endpoint,
        # which waits until a real name is persisted (slow models take >5s).
        #
        # Bounded by a timeout: a hung LLM would otherwise hold this stream open
        # forever, leaving the frontend's send button stuck in the streaming
        # state (onEnd only fires when the server closes the stream). On timeout
        # we just close — the name keeps its "New Chat" default.
        try:
            await asyncio.wait_for(
                gen_title(
                    submit_obj.question or "",
                    title_llm,
                    session_version.session_id,
                    login_user,
                    request,
                ),
                timeout=_TITLE_GEN_TIMEOUT_S,
            )
            persisted = await MessageSessionDao.async_get_one(session_version.session_id)
            logger.info(
                f"[TASK_TITLE] done chat_id={session_version.session_id} "
                f"persisted_name={(persisted.name if persisted else None)!r}"
            )
        except TimeoutError:
            logger.warning(
                f"[TASK_TITLE] timed out after {_TITLE_GEN_TIMEOUT_S}s "
                f"chat_id={session_version.session_id}; keeping default name"
            )
        except Exception as exc:
            logger.exception(f"[TASK_TITLE] failed chat_id={session_version.session_id}: {exc}")

    return StreamingResponse(_handoff_event(), media_type="text/event-stream")


def _to_linsight_submit(data: APIChatCompletion):
    """Map the unified chat request to a linsight submit schema (F035 Track J).

    Sound mappings only — question, conversation (session_id), the per-turn
    execution model, and the knowledge booleans.

    Model IS threaded: the daily ``model`` is an id from the same LLM registry
    linsight resolves against (agent_factory._resolve_model), so the user's
    picked model takes effect on the task turn (falling back to the tenant
    linsight default only when absent).

    Unified-resource direction (2026-06-16, user decision): task mode reuses the
    DAILY resources; linsight's own resource subsystems are deprecated. Tools and
    files are now threaded from the daily fields:

    - **Tools**: daily ``ToolPayload`` ids live in the SAME ``GptsTools`` table as
      linsight (both resolve via ``ToolExecutor``); the linsight per-app config
      whitelist is dropped (see ``init_linsight_config_tools``), so the user's
      daily tool selection binds directly. We wrap the flat ids into the grouped
      linsight tool shape (``_extract_tool_ids`` reads ``children[].id``).
    - **Files**: threaded as linsight-resolvable refs (see below).
    """
    from bisheng.linsight.domain.schemas.linsight_schema import (
        LinsightQuestionSubmitSchema,
        LinsightToolSchema,
        SubmitFileSchema,
        ToolChildrenSchema,
    )

    ukb = data.use_knowledge_base

    # Tools: wrap the daily flat selection into one grouped linsight tool whose
    # children carry the real GptsTools ids. The whitelist is dropped downstream,
    # so every selected tool the user has access to binds in the task agent.
    submit_tools = None
    if data.tools:
        children = [
            ToolChildrenSchema(id=int(tp.id), tool_key=tp.tool_key)
            for tp in data.tools
            if (tp.type or "tool") == "tool" and tp.id
        ]
        if children:
            submit_tools = [LinsightToolSchema(id=0, name="daily", is_preset=0, children=children)]

    # Files (unified-resource): task mode reuses the DAILY upload bucket. Each
    # daily file dict carries `filepath` (raw MinIO path) — pass it as `file_url`
    # so linsight parses it on-the-fly via TempFilePipeline at ingestion. Files
    # uploaded via the linsight pipeline (no filepath) keep the legacy path.
    submit_files = None
    if data.files:
        submit_files = []
        for item in data.files:
            file_id = item.get("file_id") or item.get("id")
            if not file_id:
                continue
            submit_files.append(
                SubmitFileSchema(
                    file_id=str(file_id),
                    file_name=item.get("file_name") or item.get("filename") or item.get("name") or "",
                    parsing_status=item.get("parsing_status") or "completed",
                    file_url=item.get("filepath") or item.get("file_url"),
                    # Folder upload: the tree the user dropped is rebuilt inside the
                    # task workspace from this. Absent on a plain single-file pick.
                    relative_path=item.get("relative_path") or None,
                    size=int(item.get("size") or 0),
                )
            )
        submit_files = submit_files or None

    # Knowledge (unified-resource): thread the daily picker's EXACT selection so
    # the task agent searches precisely the chosen KBs — organization (NORMAL) KB
    # ids + knowledge-space (SPACE) ids — instead of every KB of a coarse type.
    # The booleans are still set for storage/back-compat but no longer drive
    # injection (task_exec resolves from the id lists).
    org_ids = list(ukb.organization_knowledge_ids or []) if ukb else []
    space_ids = list(ukb.knowledge_space_ids or []) if ukb else []
    personal_enabled = bool(ukb and ukb.personal_knowledge_enabled)

    return LinsightQuestionSubmitSchema(
        question=data.text or "",
        session_id=data.conversationId,
        personal_knowledge_enabled=personal_enabled,
        org_knowledge_enabled=bool(org_ids),
        organization_knowledge_ids=org_ids or None,
        knowledge_space_ids=space_ids or None,
        model=data.model or None,
        files=submit_files,
        tools=submit_tools,
        # F035 Track H: thread the daily task-mode skill picker onto the submit so
        # only the user's explicit selection is materialized (None/[] = no skills).
        skills=data.skills,
    )
