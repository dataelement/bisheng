from __future__ import annotations

import json
import mimetypes
import time
from typing import Annotated, Any
from uuid import uuid4

from fastapi import Request
from fastapi.responses import StreamingResponse
from json_repair import json_repair
from langchain_core.tools import ArgsSchema, BaseTool, StructuredTool
from loguru import logger
from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field as PydanticField
from pydantic import SkipValidation
from pydantic import field_validator as PydanticFieldValidator

from bisheng.api.services import knowledge_imp
from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.chat_session.domain.schemas.user_message import serialize_user_question
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_handle_service import drop_web_citation_keys
from bisheng.citation.domain.services.citation_prompt_helper import (
    CitationRegistryCollector,
    FetchedPageCitationRegistry,
    annotate_fetched_page_with_citation,
    annotate_rag_documents_with_citations,
    annotate_web_results_with_citations,
    cache_citation_registry_items,
    cache_citation_registry_items_sync,
    collect_rag_citation_registry_items,
    collect_web_citation_registry_items,
    exclude_known_registry_items,
    is_web_citation_tool,
    is_web_fetch_tool,
    save_message_citations,  # noqa: F401  (re-exported for run_projector_direct)
)
from bisheng.citation.domain.services.daily_citation_scope import DailyCitationScope
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import NotFoundError
from bisheng.common.errcode.workstation import (
    ConversationNotFoundError,
    DepartmentDailyChatConcurrentLimitError,
)
from bisheng.common.image_view import (
    ImageRegistry,
    annotate,
)
from bisheng.common.schemas.telemetry.event_data_schema import (
    ApplicationAliveEventData,
    ApplicationProcessEventData,
    NewMessageSessionEventData,
)
from bisheng.common.services import telemetry_service
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.chat_attachment import promote_chat_attachments
from bisheng.database.models.flow import FlowType
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao, SensitiveStatus
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
from bisheng.llm.domain import LLMService
from bisheng.memory.domain.services.activity import MemoryActivity
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng.workstation.domain.schemas.chat import APIChatCompletion
from bisheng.workstation.domain.services.kb_image_stage import KbImageStage

from .content_safety import (  # noqa: F401  (blocked_answer_* re-exported for run_projector_direct)
    blocked_answer_extra,
    blocked_answer_payload,
    build_blocked_answer_row,
    iter_blocked_sse,
    mark_session_content_violation,
    workbench_tenant_id,
)
from .daily_citation import (
    handles_for_chunks,
    handles_for_web_results,
    select_cited_items,  # noqa: F401  (re-exported for run_projector_direct)
    strip_ids_for_sync_path,
)
from .daily_memory import (
    MemoryRegister,
    register_session,
)
from .workstation_service import NO_SCOPED_FILES_ERROR, WorkStationService

# --------------------------------------------------------------------------- #
# v2.5 Agent Mode Helper Functions
#
# Building blocks of daily-chat tools; the direct run of the unified runtime
# assembles its tools from them (F004):
#   - _parse_tool_results: Normalizes BaseTool output to facilitate SSE (Server-Sent Events) and database storage.
#   - _build_tool_meta: Extracts tool display_name and tool_type for frontend display.
#   - _build_web_search_tool: Directly reuses the BaseTool from ToolExecutor.init_by_tool_id.
#   - _build_knowledge_search_tool: Wraps queryChunksFromDB using StructuredTool.
#   - _resolve_user_kb_selection: Resolves UseKnowledgeBaseParam into a list of KB metadata.
#   - _prepare_tools: Entry point function; integrates tool_payloads + knowledge_bases_info -> List[BaseTool].
# --------------------------------------------------------------------------- #


class DailyChatCitationToolWrapper(BaseTool):
    """Add citation prompt context for daily chat tool invocations."""

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = PydanticField(default=None)
    tool: BaseTool
    citation_collector: CitationRegistryCollector = PydanticField(exclude=True)
    kb_name_by_id: dict[str, str] = PydanticField(default_factory=dict, exclude=True)
    image_registry: Any = PydanticField(default=None, exclude=True)
    # Request-scoped stage that exposes retrieved knowledge images to the code interpreter
    kb_image_stage: Any = PydanticField(default=None, exclude=True)
    # F075: session handle table mirror; results show [Sn] handles, not registry keys
    citation_scope: Any = PydanticField(default=None, exclude=True)
    fetched_pages: FetchedPageCitationRegistry = PydanticField(
        default_factory=FetchedPageCitationRegistry, exclude=True
    )

    @classmethod
    def wrap(
        cls,
        tool: BaseTool,
        citation_collector: CitationRegistryCollector,
        image_registry: ImageRegistry | None = None,
        citation_scope: DailyCitationScope | None = None,
        kb_image_stage: KbImageStage | None = None,
    ) -> BaseTool:
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            response_format="content_and_artifact" if is_web_citation_tool(tool) else "content",
            tool=tool,
            citation_collector=citation_collector,
            image_registry=image_registry,
            citation_scope=citation_scope,
            kb_image_stage=kb_image_stage,
        )

    def _is_web_search_tool(self) -> bool:
        return is_web_citation_tool(self.tool) and not is_web_fetch_tool(self.tool)

    def _has_knowledge_rag_tool(self) -> bool:
        return hasattr(self.tool, "knowledge_retriever_tool")

    def _append_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        self._extend_citation_registry_items(exclude_known_registry_items(self.citation_collector.list_items(), items))
        # Sync calls cannot await the handle allocator: show no source id.
        return drop_web_citation_keys(output) if self.citation_scope is not None else output

    async def _aappend_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        await self._aextend_citation_registry_items(
            exclude_known_registry_items(self.citation_collector.list_items(), items)
        )
        return await handles_for_web_results(self.citation_scope, items, output)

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
        dumped = json.dumps(results, ensure_ascii=False)
        # Sync calls cannot await the handle allocator: show no source id.
        return drop_web_citation_keys(dumped) if self.citation_scope is not None else dumped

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
        items = collect_web_citation_registry_items(results)
        await self._aextend_citation_registry_items(items)
        return await handles_for_web_results(self.citation_scope, items, json.dumps(results, ensure_ascii=False))

    def _format_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        source_documents = annotate_rag_documents_with_citations(source_documents)
        self._extend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        chunks = strip_ids_for_sync_path(self.citation_scope, self._format_knowledge_chunks(source_documents))
        return self._dump_knowledge_chunks(chunks)

    async def _aformat_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        source_documents = annotate_rag_documents_with_citations(source_documents)
        items = collect_rag_citation_registry_items(source_documents)
        await self._aextend_citation_registry_items(items)
        chunks = await handles_for_chunks(self.citation_scope, items, self._format_knowledge_chunks(source_documents))
        return self._dump_knowledge_chunks(chunks)

    def _format_knowledge_chunks(self, source_documents: list) -> list[str]:
        chunks = []
        for doc in source_documents:
            meta = getattr(doc, "metadata", {}) or {}
            kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
            kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
            kb_name = self.kb_name_by_id.get(kb_id, "")
            chunks.append(knowledge_imp.KnowledgeUtils.format_retrieved_chunk(doc, kb_name))
        return chunks

    def _dump_knowledge_chunks(self, chunks: list[str]) -> str:
        results = [_annotate_retrieved_chunk(chunk, self.image_registry, self.kb_image_stage) for chunk in chunks]
        return json.dumps(results, ensure_ascii=False)

    def _extend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        cache_citation_registry_items_sync(items)
        self.citation_collector.extend(items)

    async def _aextend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        await cache_citation_registry_items(items)
        self.citation_collector.extend(items)

    def _run(self, query: str = "", config=None, **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            output = self._append_fetch_citation(self.tool.invoke({"url": kwargs.get("url", "")}, config=config))
            return self._web_output(output)
        if self._is_web_search_tool():
            return self._web_output(self._append_web_citation(self.tool.invoke({"query": query}, config=config)))
        if not self._has_knowledge_rag_tool():
            return self.tool.invoke({"query": query}, config=config)

        # Called directly rather than through `invoke`: the retriever is this
        # wrapper's internal step, and opening a run for it adds a stray tool
        # entry named after the retriever instead of the knowledge base.
        retrieval_result = self.tool.knowledge_retriever_tool._run(query)
        return self._format_knowledge_results(retrieval_result)

    async def _arun(self, query: str = "", config=None, **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            output = await self._aappend_fetch_citation(
                await self.tool.ainvoke({"url": kwargs.get("url", "")}, config=config)
            )
            return self._web_output(output)
        if self._is_web_search_tool():
            output = await self._aappend_web_citation(await self.tool.ainvoke({"query": query}, config=config))
            return self._web_output(output)
        if not self._has_knowledge_rag_tool():
            return await self.tool.ainvoke({"query": query}, config=config)

        retrieval_result = await self.tool.knowledge_retriever_tool._arun(query)
        return await self._aformat_knowledge_results(retrieval_result)

    def _web_output(self, output: Any) -> Any:
        # Budget middleware can offload content; the UI still needs the complete sources.
        return (output, output) if self.response_format == "content_and_artifact" else output


CODE_INTERPRETER_TOOL_KEY = "bisheng_code_interpreter"


def _annotate_retrieved_chunk(
    chunk: str,
    image_registry: ImageRegistry | None,
    kb_image_stage: KbImageStage | None = None,
) -> str:
    # The stage serves the code interpreter and image_registry serves view_image.
    # They are independent, so the stage must run before the image_registry early return.
    if kb_image_stage is not None:
        chunk = kb_image_stage.annotate(chunk)
    if image_registry is None:
        return chunk
    return annotate(chunk, image_registry)


def _attach_kb_image_stage(tool: BaseTool, stage: KbImageStage) -> None:
    """Give a code-interpreter tool access to this request's retrieved knowledge images."""
    inner = getattr(tool, "tool_instance", tool)
    executor = getattr(inner, "executor", None)
    if executor is None or not hasattr(executor, "attach_stage"):
        return
    executor.attach_stage(stage)
    if not getattr(executor, "supports_kb_stage", False):
        return
    # The description the model sees is a copy taken at construction; refresh it so it
    # carries the knowledge-image usage hint.
    description = executor.description
    inner.description = description
    if inner is not tool:
        tool.description = description


GENERATED_FILES_LIMIT = 50
GENERATED_FILE_SOURCE = "code_interpreter"
_DELIVERABLE_HINT = (
    "Files you save under output/ are attached to your reply automatically and shown to the user as "
    "download cards. Do not write download links, URLs or output/ paths in your reply; mention a file "
    "by its file name only."
)


def _code_executor_of(tool: BaseTool):
    return getattr(getattr(tool, "tool_instance", tool), "executor", None)


def _enable_deliverable_collection(tool: BaseTool) -> None:
    """Have a code-interpreter tool record its output/ files so the answer can carry them."""
    inner = getattr(tool, "tool_instance", tool)
    executor = getattr(inner, "executor", None)
    if executor is None or not hasattr(executor, "collect_deliverables"):
        return
    executor.collect_deliverables = True
    if hasattr(executor, "keep_sandbox"):
        # One E2B sandbox per turn, so a later call can read what an earlier one wrote;
        # _release_code_sandboxes closes it when the turn ends.
        executor.keep_sandbox = True
    description = f"{inner.description}\n\n{_DELIVERABLE_HINT}"
    inner.description = description
    if inner is not tool:
        tool.description = description


def _collect_generated_files(tools: list[BaseTool]) -> list[dict]:
    """Attachment items for the files this turn's code runs left under output/.

    A path written twice keeps its last version; only the last
    GENERATED_FILES_LIMIT files are kept.
    """
    latest: dict[str, dict] = {}
    for tool in tools or []:
        entries = getattr(_code_executor_of(tool), "published_deliverables", None)
        if not isinstance(entries, list):
            continue
        for entry in list(entries):
            latest.pop(entry["path"], None)
            latest[entry["path"]] = entry
    return [
        {
            "file_id": uuid4().hex,
            "file_name": entry["name"],
            "path": entry["path"],
            "type": mimetypes.guess_type(entry["name"])[0] or "",
            "size": entry["size"],
            "source": GENERATED_FILE_SOURCE,
            "filepath": entry["url"],
        }
        for entry in list(latest.values())[-GENERATED_FILES_LIMIT:]
    ]


async def _promote_generated_files(
    tools: list[BaseTool], chat_id: str, user_id: int, storage_partition: str | None
) -> list[dict]:
    files = _collect_generated_files(tools)
    if files:
        await promote_chat_attachments(files, user_id, storage_partition=storage_partition)
        _log_generated_files(chat_id, files)
    return files


def _log_generated_files(chat_id: str, files: list[dict]) -> None:
    logger.info(
        "daily chat generated files chat_id={} count={} promoted={}",
        chat_id,
        len(files),
        sum(1 for f in files if f.get("object_name")),
    )


def build_daily_answer_row(
    *,
    user_id: int,
    chat_id: str,
    sender: str,
    db_content: dict,
    files: list[dict] | None = None,
    error: dict | None = None,
) -> ChatMessage:
    """The answer row of one daily-chat turn.

    One builder for the SSE path and the F004 run projector, so both write the
    same row. ``error`` holds ``error_msg`` plus the public failure metadata of a
    turn that failed or was interrupted; None for a clean turn.
    """
    return ChatMessage(
        files=json.dumps(files, ensure_ascii=False) if files else None,
        user_id=user_id,
        chat_id=chat_id,
        flow_id="",
        type="end",
        is_bot=True,
        # `default` is a last-resort net: tool results are already
        # sanitised by _parse_tool_results, but a serialisation crash
        # here would abort the stream and lose the whole turn, so never
        # let an unexpected object type get that far.
        message=json.dumps(db_content, ensure_ascii=False, default=str),
        category="agent_answer",
        sender=sender,
        extra=json.dumps({"error": True, **error}) if error is not None else "{}",
        source=0,
    )


def _wrap_daily_chat_citation_tool(
    tool: BaseTool,
    citation_collector: CitationRegistryCollector,
    image_registry: ImageRegistry | None = None,
    citation_scope: DailyCitationScope | None = None,
    kb_image_stage: KbImageStage | None = None,
) -> BaseTool:
    if is_web_citation_tool(tool) or hasattr(tool, "knowledge_retriever_tool"):
        return DailyChatCitationToolWrapper.wrap(
            tool,
            citation_collector,
            image_registry=image_registry,
            citation_scope=citation_scope,
            kb_image_stage=kb_image_stage,
        )
    return tool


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
        if (
            tool_name in _WEB_SEARCH_TOOL_NAMES
            and isinstance(raw_output, dict)
            and isinstance(raw_output.get("web_results"), list)
            and raw_output["web_results"]
        ):
            raw_output = raw_output["web_results"]
        return _json_safe(raw_output)
    if isinstance(raw_output, str):
        s = raw_output.strip()
        if not s:
            return []
        try:
            parsed = json.loads(s)
        except (json.JSONDecodeError, ValueError):
            return [{"text": raw_output}]
        return _parse_tool_results(parsed, tool_name) if isinstance(parsed, (list, dict)) else parsed
    content = getattr(raw_output, "content", None)
    if content is not None and content is not raw_output:
        return _parse_tool_results(content, tool_name)
    return [{"text": str(raw_output)}]


_WEB_SEARCH_TOOL_NAMES = {"web_search", "search_web", "bing_search", "tavily_search", "web_fetch"}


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
        if isinstance(item, dict) and (item.get("error") or item.get("状态") == "失败"):
            return FailureContextAdapter.public_tool_error(item.get("error"))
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
    the client maps known keys (search_knowledge_bases, web_search, web_fetch) to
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


async def _agent_search_conf():
    """``knowledges.agent_search`` of the system config (F002), read per tool build."""
    from bisheng.common.services.config_service import settings as bisheng_settings

    return (await bisheng_settings.async_get_knowledge()).agent_search


async def _knowledge_tags(knowledge_bases_info: list[dict], limit: int) -> dict[str, tuple[list[str], int]]:
    """Tags each knowledge base can be filtered by (all files, most used first), best effort."""
    from bisheng.knowledge.domain.services.knowledge_space_tag_filter_service import KnowledgeSpaceTagFilterService

    tag_service = KnowledgeSpaceTagFilterService()
    result: dict[str, tuple[list[str], int]] = {}
    for kb in knowledge_bases_info:
        try:
            result[str(kb["id"])] = await tag_service.list_available_tags(int(kb["id"]), limit)
        except Exception:
            # The tool still works without the tag hint; the model just cannot filter by tag.
            logger.opt(exception=True).warning("[search_kb] tag listing failed kb={}", kb.get("id"))
    return result


async def _rerank_documents(
    docs: list,
    query: str,
    *,
    user_id: int,
    app_type: ApplicationTypeEnum,
    candidate_size: int,
) -> tuple[list, bool, str | None]:
    """Reorder merged chunks with the tenant's knowledge rerank model (F002 decision 6).

    Returns (docs, reranked, note). No configured model means no rerank and no note;
    any failure keeps the fused order and says so (AC-21).
    """
    if not docs:
        return docs, False, None
    try:
        config = await LLMService.aget_knowledge_llm(slots=("rerank_model_id",))
        if not config.rerank_model_id:
            return docs, False, None
        rerank = await LLMService.get_bisheng_rerank(
            model_id=config.rerank_model_id,
            app_id=app_type.value,
            app_name=app_type.value,
            app_type=app_type,
            user_id=user_id,
        )
        head = list(await rerank.acompress_documents(docs[:candidate_size], query))
        return head + docs[candidate_size:], True, None
    except Exception:
        logger.opt(exception=True).warning("[search_kb] rerank failed; keeping fused order")
        return docs, False, RERANK_SKIPPED_NOTE


RERANK_SKIPPED_NOTE = "Results were not reordered by the rerank model this time; they keep the fused retrieval order."


async def _build_knowledge_search_tool(
    knowledge_bases_info: list[dict],
    login_user: UserPayload,
    citation_collector: CitationRegistryCollector,
    image_registry: ImageRegistry | None = None,
    citation_scope: DailyCitationScope | None = None,
    kb_image_stage: KbImageStage | None = None,
    app_type: ApplicationTypeEnum = ApplicationTypeEnum.DAILY_CHAT,
    allow_discovery: bool = False,
) -> StructuredTool | None:
    """The one knowledge search tool of the workstation agent, daily and deep research (F002).

    ``allow_discovery`` (F021, the workbench): any knowledge base the user can view
    may be searched, each id is checked per call, and ``knowledge_bases_info`` must be
    empty. The tool text is then the same for every run; what the user picked reaches
    the model with the message (``knowledge_selection``).

    Otherwise (Open API) ``knowledge_bases_info`` is the caller's selection
    (``_knowledge_bases_info``): ``{id, name, description, source, selected_tag_id?}``.
    The selection is the whitelist; per-file permission is checked in
    ``WorkStationService.queryChunksFromDB``.

    Output: a JSON array, one item per line. The first item is
    ``{"retrieval_summary": {...}}``, then per-KB ``<retrieval_error>`` items, then
    the chunks ("{<ref>..</ref><knowledge_base_id>..<file_title>..<paragraph_content>..}").
    """
    if not knowledge_bases_info and not allow_discovery:
        return None
    from bisheng.knowledge.domain.services.knowledge_space_tag_filter_service import KnowledgeSpaceTagFilterService
    from bisheng.linsight.domain.services.tool_assembly import KNOWLEDGE_SEARCH_TOOL_NAME

    search_conf = await _agent_search_conf()
    selected_tag_filters = {
        int(kb["id"]): int(kb["selected_tag_id"])
        for kb in knowledge_bases_info
        if kb.get("selected_tag_id") is not None
    }
    kb_id_whitelist = [str(kb["id"]) for kb in knowledge_bases_info]
    space_id_set: set[int] = {int(kb["id"]) for kb in knowledge_bases_info if kb.get("source") == "space"}
    # kb_id (str) → display name, embedded on every chunk so the frontend groups by KB.
    kb_name_by_id: dict[str, str] = {str(kb["id"]): (kb.get("name") or "") for kb in knowledge_bases_info}
    tags_by_kb = await _knowledge_tags(knowledge_bases_info, search_conf.tag_list_limit)
    desc_lines = []
    for kb in knowledge_bases_info:
        tags, omitted = tags_by_kb.get(str(kb["id"]), ([], 0))
        tag_hint = f" tags={tags}" if tags else ""
        if omitted:
            tag_hint += f" (+{omitted} more tags not listed)"
        desc_lines.append(
            f"  - id={kb.get('id')} name={kb.get('name', '')} desc={kb.get('description', '') or ''}{tag_hint}"
        )
    description = (
        "Search content in the user-selected knowledge bases (keyword + semantic hybrid search). "
        "Supports querying one or more of the available knowledge bases, with optional per-KB tag "
        "filtering (tag_match_mode=ANY|ALL) that limits the search to the tagged files. "
        f"Returns the best top_k chunks (default {search_conf.default_top_k}, at most "
        f"{search_conf.max_top_k}); the first result item reports how many chunks matched.\n"
        "Available knowledge bases (with file-level tags you may filter by):\n" + "\n".join(desc_lines)
    )
    ids_description = (
        "Subset of knowledge base IDs (as strings) to search; defaults "
        "to all available. Must be a subset of the advertised IDs."
    )
    if allow_discovery:
        description = (
            "Search content in knowledge bases the user can view (keyword + semantic hybrid search). "
            "Pass the ids given in <user_selection> or returned by list_knowledge_bases. "
            "Optional per-KB tag filtering (tag_match_mode=ANY|ALL) limits the search to the tagged files; "
            "use tag names given in <user_selection> or by the user. "
            f"Returns the best top_k chunks (default {search_conf.default_top_k}, at most "
            f"{search_conf.max_top_k}); the first result item reports how many chunks matched."
        )
        ids_description = "IDs (as strings) of the knowledge bases to search. Required."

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
            return "ALL" if str(value or "ANY").upper() == "ALL" else "ANY"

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
            description=ids_description,
        )
        query: str = PydanticField(
            description="Search query in natural language — typically derived from the user question.",
        )
        filters: _Filters | None = PydanticField(
            default=None,
            description="Optional search filters (per-KB tag filters).",
        )
        top_k: int | None = PydanticField(
            default=None,
            description=(
                f"How many chunks to return (default {search_conf.default_top_k}, at most "
                f"{search_conf.max_top_k}). Raise it when more evidence is needed."
            ),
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

        @PydanticFieldValidator("top_k", mode="before")
        @classmethod
        def _coerce_top_k(cls, value):
            # A malformed count degrades to the default instead of failing the call.
            try:
                number = int(_parse_model_tool_argument(value))
            except (TypeError, ValueError):
                return None
            return number if number > 0 else None

    def _format_chunk(doc) -> str:
        # Shared formatter lives in KnowledgeUtils; kb_name resolution stays caller-side.
        meta = getattr(doc, "metadata", {}) or {}
        kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
        kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
        kb_name = kb_name_by_id.get(kb_id, "")
        return knowledge_imp.KnowledgeUtils.format_retrieved_chunk(doc, kb_name)

    def _summary(matched: int, returned: int, reranked: bool, notes: list[str]) -> dict:
        return {"retrieval_summary": {"matched": matched, "returned": returned, "reranked": reranked, "notes": notes}}

    async def _search(
        knowledge_base_ids: list[str],
        query: str,
        # Nested `_Filters` is not in this module's globals. LangGraph ToolNode
        # runs get_type_hints(func) and would raise NameError if we annotate it.
        # Runtime type still comes from args_schema=_SearchKbArgs.
        filters: Any = None,
        top_k: int | None = None,
    ) -> tuple[str, str]:
        from bisheng.linsight.domain.services.context_budget import json_array_lines
        from bisheng.workstation.domain.schemas.chat import UseKnowledgeBaseParam

        logger.info(
            "[search_kb] invoke user={} kb_ids={} query={!r} filters={} top_k={}",
            login_user.user_id,
            knowledge_base_ids,
            query,
            filters.model_dump() if filters else None,
            top_k,
        )
        limit = min(top_k or search_conf.default_top_k, search_conf.max_top_k)
        notes: list[str] = []
        requested = list(dict.fromkeys(str(kid) for kid in knowledge_base_ids or []))
        space_ids = space_id_set
        if allow_discovery:
            try:
                found = await _viewable_knowledge_bases(login_user, requested)
            except Exception as exc:
                logger.exception(f"[search_kb] knowledge base permission check failed: {exc}")
                error = _handle_agent_tool_error(exc)
                return error, error
            kb_ids_int = [kb["id"] for kb in found]
            space_ids = {kb["id"] for kb in found if kb["source"] == "space"}
            kb_name_by_id.update({str(kb["id"]): kb["name"] or "" for kb in found})
            rejected = [kid for kid in requested if kid not in {str(i) for i in kb_ids_int}]
            if not requested:
                notes.append(
                    "knowledge_base_ids is required: pass ids from <user_selection> or call list_knowledge_bases first."
                )
        else:
            rejected = [kid for kid in requested if kid not in kb_id_whitelist]
            kb_ids_int = [int(kid) for kid in requested if kid in kb_id_whitelist]
        if rejected and allow_discovery:
            # One sentence for "no permission", "other tenant" and "does not exist" (F021 AC-08).
            notes.append(f"Knowledge base ids {rejected} do not exist or the user cannot view them; not searched.")
        elif rejected:
            # AC-03: refuse ids outside this turn's selection, never swap in other bases.
            notes.append(
                f"Knowledge base ids {rejected} are not available in this conversation; "
                f"available ids: {kb_id_whitelist}."
            )
        if not kb_ids_int:
            text = json_array_lines([_summary(0, 0, False, notes)])
            return text, text

        # Tags (the pinned tag first, the model's tags narrowing it) become each base's file scope.
        model_filters = {
            int(item.knowledge_base_id): item
            for item in ((filters.knowledge_base_filters if filters else None) or [])
            if str(item.knowledge_base_id).isdigit()
        }
        tag_service = KnowledgeSpaceTagFilterService()
        candidate_file_ids: dict[int, list[int]] = {}
        scope_failures: list[dict] = []
        for kb_id in kb_ids_int:
            kb_filter = model_filters.get(kb_id)
            if kb_filter is None and kb_id not in selected_tag_filters:
                continue
            try:
                scope = await tag_service.resolve_candidate_file_ids(
                    kb_id,
                    kb_filter.tags if kb_filter else None,
                    kb_filter.tag_match_mode if kb_filter else "ANY",
                    selected_tag_filters.get(kb_id),
                )
            except Exception as exc:
                # Fail this base only: searching it unscoped would widen the tag range.
                logger.opt(exception=True).warning(f"[search_kb] tag scope failed kb={kb_id}: {exc}")
                scope_failures.append({"id": kb_id, "name": "", "error": "Tag filter could not be resolved"})
                continue
            if scope is not None:
                candidate_file_ids[kb_id] = scope
        scope_failed_ids = {f["id"] for f in scope_failures}
        search_ids = [i for i in kb_ids_int if i not in scope_failed_ids]

        try:
            if search_ids:
                _formatted, finally_docs, failures = await WorkStationService.queryChunksFromDB(
                    question=query,
                    use_knowledge_param=UseKnowledgeBaseParam(
                        knowledge_space_ids=[i for i in search_ids if i in space_ids],
                        organization_knowledge_ids=[i for i in search_ids if i not in space_ids],
                    ),
                    # No character cap: an oversized result is offloaded to the
                    # workspace by ToolResultBudgetMiddleware instead (F028).
                    max_token=None,
                    login_user=login_user,
                    # Fused rank order, so the chunks shown inline are the best ones.
                    sort_by_source_and_index=False,
                    candidate_file_ids=candidate_file_ids or None,
                )
            else:
                finally_docs, failures = [], []
        except Exception as exc:
            logger.exception(f"[search_kb] queryChunksFromDB failed: {exc}")
            error = _handle_agent_tool_error(exc)
            return error, error

        docs = list(finally_docs or [])
        matched = len(docs)
        started = time.monotonic()
        docs, reranked, rerank_note = await _rerank_documents(
            docs,
            query,
            user_id=login_user.user_id,
            app_type=app_type,
            candidate_size=search_conf.rerank_candidate_size,
        )
        rerank_ms = int((time.monotonic() - started) * 1000)
        if rerank_note:
            notes.append(rerank_note)
        docs = docs[:limit]

        docs = annotate_rag_documents_with_citations(docs)
        citation_items = collect_rag_citation_registry_items(docs)
        await cache_citation_registry_items(citation_items)
        citation_collector.extend(citation_items)
        # F075: the model sees <ref>S3</ref>, never the registry key.
        chunks = await handles_for_chunks(citation_scope, citation_items, [_format_chunk(doc) for doc in docs])
        results = [_annotate_retrieved_chunk(chunk, image_registry, kb_image_stage) for chunk in chunks]

        # Per-KB failures as synthetic chunks carrying <retrieval_error>; the
        # frontend renders those KB chips in an error state. They go right after the
        # summary: an oversized result shows the model only its head.
        failed: list = []
        for f in scope_failures + list(failures or []):
            kb_name = f.get("name") or kb_name_by_id.get(str(f.get("id", "")), "")
            if f.get("error") == NO_SCOPED_FILES_ERROR:
                # AC-16: an empty tag scope is a normal "no result", not a retrieval failure.
                notes.append(
                    f"No searchable files carry the requested tags in knowledge base {kb_name or f.get('id')}."
                )
                continue
            err_text = str(f.get("error") or "").replace("</retrieval_error>", "")
            failed.append(
                "{"
                f"<knowledge_base_id>{f.get('id', '')}</knowledge_base_id>\n"
                f"<knowledge_base_name>{kb_name}</knowledge_base_name>\n"
                f"<retrieval_error>{err_text}</retrieval_error>"
                "}"
            )
            if info := FailureContextAdapter.validate(f.get("failure_info")):
                failed.append({"error": "Knowledge retrieval failed.", "failure_info": info})
        results = [_summary(matched, len(results), reranked, notes), *failed, *results]

        logger.info(
            "[search_kb] kb_ids={} scoped={} matched={} returned={} reranked={} rerank_ms={} failed={} total_chars={}",
            kb_ids_int,
            {k: len(v) for k, v in candidate_file_ids.items()},
            matched,
            len(docs),
            reranked,
            rerank_ms,
            [f.get("id") for f in failures or []],
            sum(len(r) for r in results if isinstance(r, str)),
        )
        # A JSON array with one item per line, so an offloaded copy pages by line.
        # The artifact keeps the full text for the UI and history after the
        # model-facing content has been offloaded (ToolResultBudgetMiddleware).
        text = json_array_lines(results)
        return text, text

    return StructuredTool.from_function(
        func=None,
        coroutine=_search,
        name=KNOWLEDGE_SEARCH_TOOL_NAME,
        description=description,
        args_schema=_SearchKbArgs,
        response_format="content_and_artifact",
    )


async def _viewable_knowledge_bases(login_user: UserPayload, requested: list[str]) -> list[dict]:
    """The requested knowledge bases this user can view, in request order (F021)."""
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

    # Longer digit strings cannot be a database id; they are rejected like any unknown id.
    ids = [int(kid) for kid in requested if kid.isascii() and kid.isdigit() and len(kid) <= 18]
    if not ids:
        return []
    rows = _knowledge_bases_info(await KnowledgeDao.aget_list_by_ids(ids) or [], None)
    allowed = await KnowledgeRag.afilter_usable_knowledge_ids(login_user, [kb["id"] for kb in rows])
    by_id = {kb["id"]: kb for kb in rows if kb["id"] in allowed}
    return [by_id[i] for i in dict.fromkeys(ids) if i in by_id]


_KNOWLEDGE_LIST_PAGE_SIZE = 20
_KNOWLEDGE_LIST_DESCRIPTION_CHARS = 200


def _build_knowledge_list_tool(login_user: UserPayload) -> StructuredTool:
    """``list_knowledge_bases``: the knowledge spaces the user can view, by page (F021).

    The same query as the workbench picker, so the model finds what the user could pick.
    """
    from bisheng.linsight.domain.services.tool_assembly import KNOWLEDGE_LIST_TOOL_NAME

    class _ListKbArgs(PydanticBaseModel):
        keyword: str | None = PydanticField(
            default=None,
            description="Only list knowledge bases whose name contains this text. Omit it to list all.",
        )
        cursor: str | None = PydanticField(
            default=None, description="next_cursor of the previous page (same keyword). Omit it for the first page."
        )

        @PydanticFieldValidator("keyword", "cursor", mode="before")
        @classmethod
        def _coerce_text(cls, value):
            return str(value).strip() or None if value is not None else None

    async def _list(keyword: str | None = None, cursor: str | None = None) -> str:
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
        from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

        try:
            page = await KnowledgeSpaceService(request=None, login_user=login_user).list_visible_spaces(
                keyword=keyword, cursor=cursor, page_size=_KNOWLEDGE_LIST_PAGE_SIZE, name_only=True
            )
        except KnowledgeSpaceInvalidCursorError:
            return json.dumps({"error": "The cursor does not match this keyword. Call again without cursor."})
        except Exception as exc:
            # An empty list would tell the model that nothing exists.
            logger.exception(f"[list_kb] listing failed user={login_user.user_id}: {exc}")
            return _handle_agent_tool_error(exc)
        rows = [
            {
                "id": str(space.id),
                "name": space.name,
                "description": (space.description or "")[:_KNOWLEDGE_LIST_DESCRIPTION_CHARS],
            }
            for space in page.data
        ]
        logger.info(
            "[list_kb] user={} keyword={!r} returned={} has_more={}",
            login_user.user_id,
            keyword,
            len(rows),
            page.has_more,
        )
        result: dict[str, Any] = {
            "knowledge_bases": rows,
            "has_more": page.has_more,
            "next_cursor": page.next_cursor,
        }
        if page.has_more and not rows:
            result["note"] = "No match in the part checked so far. Continue with next_cursor or use another keyword."
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        func=None,
        coroutine=_list,
        name=KNOWLEDGE_LIST_TOOL_NAME,
        description=(
            "List the knowledge bases the user can view (id, name, description), 20 per page. It returns no document "
            "content; search the ids with search_knowledge_bases. keyword matches the name only, not the topic: list "
            "without it first, and use it when has_more is true or the name is known."
        ),
        args_schema=_ListKbArgs,
    )


def _knowledge_bases_info(kbs: list, tag_filters: dict | None) -> list[dict]:
    """The knowledge search tool's view of the user's selection (both modes).

    The retired personal knowledge base (type=2) is never searchable. ``source``
    follows the row's actual type, never the request list an id arrived in.
    """
    pinned = {int(k): int(v) for k, v in (tag_filters or {}).items()}
    return [
        {
            "id": kb.id,
            "name": kb.name,
            "description": kb.description or "",
            "source": "space" if kb.type == KnowledgeTypeEnum.SPACE.value else "organization",
            **({"selected_tag_id": pinned[kb.id]} if kb.id in pinned else {}),
        }
        for kb in kbs
        if kb.type != KnowledgeTypeEnum.PRIVATE.value
    ]


async def _resolve_user_kb_selection(data: APIChatCompletion) -> list[dict]:
    """Translate APIChatCompletion.use_knowledge_base into KB metadata dicts.

    Returns [] if the user hasn't picked any KB. Used both for building the
    `search_knowledge_bases` tool and for composing the user prompt's
    <selected_knowledge_bases> section.
    """
    ukb = data.use_knowledge_base
    if not ukb:
        return []
    from bisheng.knowledge.domain.services.knowledge_space_tag_filter_service import KnowledgeSpaceTagFilterService

    await KnowledgeSpaceTagFilterService().validate_selection(ukb.knowledge_space_tag_filters)
    ids = list(ukb.organization_knowledge_ids or []) + list(ukb.knowledge_space_ids or [])
    if not ids:
        return []
    # The request's two id lists are only a legacy selector shape: since F118
    # every document knowledge base is a space (type=3), so routing follows the
    # row's actual type, never the list an id arrived in.
    try:
        kbs = await KnowledgeDao.aget_list_by_ids(ids)
    except Exception as exc:
        logger.warning(f"Failed to load Knowledge rows for {ids}: {exc}")
        return []
    resolved = _knowledge_bases_info(kbs or [], ukb.knowledge_space_tag_filters)
    logger.info(f"[resolve_user_kb] resolved {len(resolved)} kbs ids={[kb['id'] for kb in resolved]}")
    return resolved


async def _prepare_tools(
    tool_payloads: list[dict] | None,
    login_user: UserPayload,
    citation_collector: CitationRegistryCollector,
    knowledge_bases_info: list[dict] | None = None,
    image_registry: ImageRegistry | None = None,
    citation_scope: DailyCitationScope | None = None,
    kb_image_stage: KbImageStage | None = None,
) -> tuple[list[BaseTool], list[dict]]:
    """Assemble the BaseTool list passed to LangGraph create_react_agent.

    `tool_payloads` items come from the frontend request; each payload has
    at least {id: int, tool_key: str, type: 'tool'|'knowledge'}.  Only
    entries with type=='tool' are materialised here; knowledge base is
    handled exclusively through the `search_knowledge_bases` tool built
    from `knowledge_bases_info`.
    """
    # Shared with the unified runtime (F004 T022). Imported here because the
    # linsight package imports this module.
    from bisheng.linsight.domain.services.tool_assembly import assemble_daily_tools

    return await assemble_daily_tools(
        tool_payloads,
        login_user,
        citation_collector,
        knowledge_bases_info=knowledge_bases_info,
        image_registry=image_registry,
        citation_scope=citation_scope,
        kb_image_stage=kb_image_stage,
    )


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
    *,
    skip_llm: bool = False,
    memory_register: MemoryRegister | None = None,
):
    """Agent-mode init: creates/fetches the conversation and inserts the user's
    question row with its query, attachments and optional composer references
    under category='question', type='over'.

    Differences vs legacy initialize_chat:
      - `message` column is JSON (not plain text)
      - `type` is 'over' (aligned with ChatResponse semantics in workflow)
      - `extra` is '{}' (no parentMessageId — new data is linear, no tree)
      - `overrideParentMessageId` is ignored (regenerate UI removed)
    """
    ws_config = await WorkStationService.aget_config()
    from bisheng.dsh.domain.services.model_catalog import user_workbench_models

    ws_config.models = await user_workbench_models(login_user.user_id)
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
            name="",  # empty = title pending
            flow_type=FlowType.WORKSTATION.value,
            user_id=login_user.user_id,
        )
        if session_subject is not None:
            new_session = session_subject.stamp(new_session)
        if data.project_id is not None:
            if session_subject is not None:
                from bisheng.common.errcode.chat import ProjectInputError

                raise ProjectInputError()
            await ChatSessionService.create_owned_project_session(new_session, login_user, data.project_id)
        else:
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
    if conversation is None:
        raise ConversationNotFoundError()
    if not is_new_conversation:
        await MessageSessionDao.touch_session(conversation_id)
        conversation = await MessageSessionDao.async_get_one(conversation_id)

    # F132: login-state endpoints register the conversation for long-term memory
    # (decision 6). It runs before this turn's question row so the watermark set
    # at first registration excludes only earlier history (AC-40).
    await register_session(memory_register, conversation_id)

    # Same as the legacy flow: the attachment becomes permanent at send time,
    # not at upload time (see promote_chat_attachments).
    await promote_chat_attachments(
        data.files,
        login_user.user_id,
        storage_partition=session_subject.storage_partition if session_subject is not None else None,
    )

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
            extra="{}",
            message=serialize_user_question(data.text, data.files, data.composer_references),
            category="question",
            source=0,
            sensitive_status=SensitiveStatus.VIOLATIONS.value if skip_llm else SensitiveStatus.PASS.value,
        )
    )
    if skip_llm:
        mark_session_content_violation(conversation_id)
        return ws_config, conversation, message, None, model_info, is_new_conversation
    bisheng_llm = await LLMService.get_bisheng_llm(
        workbench_selection=True,
        model_id=data.model,
        app_id=ApplicationTypeEnum.DAILY_CHAT.value,
        app_name=ApplicationTypeEnum.DAILY_CHAT.value,
        app_type=ApplicationTypeEnum.DAILY_CHAT,
        user_id=login_user.user_id,
    )
    return ws_config, conversation, message, bisheng_llm, model_info, is_new_conversation


async def persist_blocked_workbench_answer(conversation, model_info, auto_reply: str) -> ChatMessage:
    """Record the auto-reply of a blocked input and mark the conversation.

    Shared by the SSE answer below and the F004 run-protocol answer
    (``run_send._blocked_response``), so both store the same rows.
    """
    row = build_blocked_answer_row(
        user_id=conversation.user_id,
        conversation_id=conversation.chat_id,
        sender=getattr(model_info, "displayName", "") or "",
        auto_reply=auto_reply,
    )
    resp = await ChatMessageDao.ainsert_one(row)
    mark_session_content_violation(conversation.chat_id)
    # F132: a blocked turn is never consolidated into long-term memory; move the
    # watermark past it (no-op for chats not registered for memory).
    try:
        await MemoryActivity.end_turn(conversation.chat_id, resp.id, False)
    except Exception:
        logger.exception("memory: ending a blocked turn failed chat_id={}", conversation.chat_id)
    return resp


def _respond_blocked_workbench(conversation, message, model_info, data: APIChatCompletion, auto_reply: str):
    """Short SSE: user row already persisted; write auto-reply and close the turn."""

    async def event_stream():
        resp = await persist_blocked_workbench_answer(conversation, model_info, auto_reply)
        for chunk in iter_blocked_sse(
            conversation_id=conversation.chat_id,
            user_message_id=message.id,
            user_text=data.text or "",
            files=data.files or [],
            auto_reply=auto_reply,
            answer_message_id=resp.id,
        ):
            yield chunk

    return StreamingResponse(event_stream(), media_type="text/event-stream")


def _department_limit_stream_response() -> StreamingResponse:
    """SSE error for a rejected execution lease at a submit entry."""
    return StreamingResponse(
        iter([DepartmentDailyChatConcurrentLimitError().to_sse_event_instance_str()]),
        media_type="text/event-stream",
    )


async def stream_chat_completion(
    request: Request,
    data: APIChatCompletion,
    login_user: UserPayload,
    *,
    session_subject: SessionSubject | None = None,
    memory_register: MemoryRegister | None = None,
):
    """The one entry of every workstation chat request; both callers use the unified runtime (F004).

    The login-state endpoint (no ``session_subject``) gets daily chat and deep
    research (``data.task_mode``) alike, under either response protocol.

    The Open API entry passes ``session_subject``. Its contract is unchanged
    (AC-39): ``run_send`` answers it with today's SSE stream and the answer of
    this message (see the ``run_send`` module docstring). It always sends
    ``task_mode=False`` (``OpenDailyChatCompletionReq.to_internal``; an Open API
    task is submitted through ``OpenTaskModeService.submit``), mounts no skills
    and passes no ``memory_register``, so its turns never use long-term memory
    (F132 AC-10).
    """
    from . import run_send

    if session_subject is None:
        for item in data.files or []:
            key = item.get("object_name")
            if key is not None and key != "" and not ChatSessionService.owns_attachment_key(key, login_user):
                raise NotFoundError.http_exception()
        return await run_send.unified_send(request, data, login_user, memory_register=memory_register)
    daily_data = data.model_copy(update={"skills": [], "task_mode": False})
    return await run_send.unified_send(request, daily_data, login_user, session_subject=session_subject)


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
      whitelist is dropped (see ``tool_assembly.plan_run_tools``), so the user's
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
        knowledge_space_tag_filters=(dict(ukb.knowledge_space_tag_filters) if ukb else None) or None,
        data_source_id=data.data_source_id,
        model=data.model or None,
        files=submit_files,
        tools=submit_tools,
        # F035 Track H: thread the daily task-mode skill picker onto the submit so
        # only the user's explicit selection is materialized (None/[] = no skills).
        skills=data.skills,
        skill_ids=data.skill_ids,
    )
