import json
import os
import time
import uuid
from typing import Annotated, Any

from langchain_classic.tools.render import format_tool_to_openai_tool
from langchain_core.callbacks import Callbacks
from langchain_core.language_models import BaseLanguageModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import ArgsSchema, BaseTool
from loguru import logger
from pydantic import Field, SkipValidation
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.api.services import assistant_memory
from bisheng.api.services.assistant_base import AssistantUtils
from bisheng.assistant.application.execution_admission import AssistantExecutionAdmission
from bisheng.assistant.domain.services.reference_extractor import assistant_uses_default_model
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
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
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.assistant import (
    AssistantAutoLLMError,
    AssistantModelNotConfigError,
)
from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError, ResourceReferenceInvalidError
from bisheng.database.models.assistant import Assistant, AssistantLink
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.llm.domain.services import LLMService
from bisheng.llm.domain.services.privacy_settings import identify_privacy_question, privacy_turn
from bisheng.llm.domain.utils import to_llm_invoke_error
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng_langchain.gpts.auto_optimization import (
    generate_opening_dialog,
)
from bisheng_langchain.gpts.auto_tool_selected import ToolInfo, ToolSelector
from bisheng_langchain.gpts.prompts import ASSISTANT_PROMPT_OPT, BREIF_DES_PROMPT


class AssistantCitationToolWrapper(BaseTool):
    """Add citation prompt context for assistant tool invocations."""

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = Field(default=None)
    tool: BaseTool
    citation_registry_items: list[CitationRegistryItemSchema] = Field(default_factory=list, exclude=True)
    citation_collector: CitationRegistryCollector | None = Field(default=None, exclude=True)
    kb_name_by_id: dict[str, str] = Field(default_factory=dict, exclude=True)
    fetched_pages: FetchedPageCitationRegistry = Field(default_factory=FetchedPageCitationRegistry, exclude=True)

    @classmethod
    def wrap(cls, tool: BaseTool, citation_collector: CitationRegistryCollector) -> BaseTool:
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            tool=tool,
            metadata={**(tool.metadata or {}), "knowledge_result": hasattr(tool, "knowledge_retriever_tool")},
            citation_collector=citation_collector,
        )

    def _is_web_search_tool(self) -> bool:
        return is_web_citation_tool(self.tool) and not is_web_fetch_tool(self.tool)

    def _known_citation_items(self) -> list[CitationRegistryItemSchema]:
        return self.citation_collector.list_items() if self.citation_collector else self.citation_registry_items

    def _append_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        self._extend_citation_registry_items(exclude_known_registry_items(self._known_citation_items(), items))
        return output

    async def _aappend_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        await self._aextend_citation_registry_items(exclude_known_registry_items(self._known_citation_items(), items))
        return output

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
        """Serialise retrieved chunks into the <chunk_id> tool-output format (no inner
        LLM summarisation — the assistant's main model does the synthesis and cites
        from the per-chunk citation_key carried in <chunk_id>)."""
        results = []
        for doc in source_documents:
            meta = getattr(doc, "metadata", {}) or {}
            kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
            kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
            kb_name = self.kb_name_by_id.get(kb_id, "")
            results.append(KnowledgeUtils.format_retrieved_chunk(doc, kb_name))
        from bisheng.linsight.domain.services.context_budget import json_array_lines

        return json_array_lines(results)

    def _extend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        cache_citation_registry_items_sync(items)
        self.citation_registry_items.extend(items)
        if self.citation_collector:
            self.citation_collector.extend(items)

    async def _aextend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        await cache_citation_registry_items(items)
        self.citation_registry_items.extend(items)
        if self.citation_collector:
            self.citation_collector.extend(items)

    def _run(self, query: str = "", **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            return self._append_fetch_citation(
                self.tool.invoke({"url": kwargs.get("url", "")}, config=kwargs.get("config"))
            )
        if self._is_web_search_tool():
            return self._append_web_citation(self.tool.invoke({"query": query}, config=kwargs.get("config")))
        if not self._has_knowledge_rag_tool():
            return self.tool.invoke({"query": query}, config=kwargs.get("config"))

        # Called directly rather than through `invoke`: the retriever is this
        # wrapper's internal step, and opening a run for it put a second card in
        # the chat per search — named after the retriever instead of the
        # knowledge base, so it read "知识库已被删除", carrying the raw Document
        # dump as its output.
        retrieval_result = self.tool.knowledge_retriever_tool._run(query)
        return self._format_knowledge_results(retrieval_result)

    async def _arun(self, query: str = "", **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            return await self._aappend_fetch_citation(
                await self.tool.ainvoke({"url": kwargs.get("url", "")}, config=kwargs.get("config"))
            )
        if self._is_web_search_tool():
            return await self._aappend_web_citation(
                await self.tool.ainvoke({"query": query}, config=kwargs.get("config"))
            )
        if not self._has_knowledge_rag_tool():
            return await self.tool.ainvoke({"query": query}, config=kwargs.get("config"))

        retrieval_result = await self.tool.knowledge_retriever_tool._arun(query)
        return await self._aformat_knowledge_results(retrieval_result)


class AssistantAgent(AssistantUtils):
    def __init__(
        self,
        assistant_info: Assistant,
        chat_id: str,
        invoke_user_id: int,
        *,
        login_user: UserPayload | None = None,
        reference_session: AsyncSession | None = None,
        runtime_temperature: float | None = None,
    ):
        self.assistant = assistant_info
        self.login_user = login_user
        self.reference_session = reference_session
        self.runtime_temperature = runtime_temperature
        self._source_digest: str | None = None
        self._source_links: tuple[AssistantLink, ...] | None = None

        # To record the data tracking points
        self.invoke_user_id = invoke_user_id
        # F132: set True by ChatClient only on logged-in connections; guest-link
        # and open-API connections never get memory, whatever chat_id they send.
        self.memory_allowed = False
        # debug run of a logged-in connection (no chat_id): read-only memory, AC-109
        self.memory_debug = False

        self.chat_id = chat_id
        self.tools: list[BaseTool] = []
        self.offline_flows = []
        self.current_agent_executor = None
        self.llm: BaseLanguageModel | None = None
        self.llm_agent_executor = None
        # Knowledge Base Retrieval Related Parameters
        self.knowledge_retriever = {"max_content": None, "sort_by_source_and_index": False}
        self.citation_registry_collector = CitationRegistryCollector()
        # F132: author-configured tools (memory tools are added per turn) and the
        # memory state of the current turn.
        self.author_tools: list[BaseTool] | None = None
        self.memory_tools_on = False
        self.memory_turn = None
        self.runtime_context = None
        self.runtime_input_files = []
        self.runtime_files = []
        self.runtime_warnings = []
        self._runtime_debug_id = uuid.uuid4().hex

    @staticmethod
    async def authorize_chat_target(user, assistant_id, chat_id, subject, *, original_assistant_id):
        from bisheng.assistant.domain.services.assistant_boundary_service import AssistantBoundaryService

        await AssistantBoundaryService.authorize_chat_target(
            user, assistant_id, chat_id, subject, original_assistant_id=original_assistant_id
        )

    async def refresh_knowledge_authorization(self, callbacks: Callbacks = None):
        """Rebuild tools before each cached-agent round so revocations take effect."""
        if assistant_uses_default_model(self.assistant.model_name):
            await self._require_current_source()
            await self.init_llm()
        await self.init_tools(callbacks)
        await self.init_agent()

    async def init_assistant(self, callbacks: Callbacks = None):
        await self._require_current_source()
        await self.init_llm()
        await self.init_tools(callbacks)
        await self.init_agent()

    async def _require_current_source(self):
        if not isinstance(self.login_user, UserPayload):
            raise ResourceReferenceInvalidError(reason="assistant_original_identity_required")
        result = await AssistantExecutionAdmission.prepare(
            self.login_user, self.assistant.id, session=self.reference_session
        )
        snapshot = result.snapshot
        if self._source_digest is not None and self._source_digest != snapshot.configuration_digest:
            # The caller clears a cached Agent on this error. A subsequent
            # request can initialize from the new configuration normally.
            raise KnowledgeOperationPlanConflictError(reason="assistant_cached_configuration_changed")
        payload = json.loads(snapshot.payload_json)
        self.assistant = Assistant.model_validate(payload["assistant"])
        self._source_links = tuple(AssistantLink.model_validate(link) for link in payload["links"])
        if self.runtime_temperature is not None:
            self.assistant.temperature = self.runtime_temperature
        self._source_digest = snapshot.configuration_digest

    async def init_llm(self):
        model_name = self.assistant.model_name
        if assistant_uses_default_model(model_name):
            config = await LLMService.get_workbench_llm(
                tenant_id=self.assistant.tenant_id,
                login_user=self.login_user,
                session=self.reference_session,
                slots=("chat_default_model_id",),
            )
            model_name = config.chat_default_model_id
        if not model_name or not str(model_name).isdigit():
            raise AssistantModelNotConfigError()
        # Source admission owns the retained reference; the editor's picker does not.
        self.llm_agent_executor = "function call"
        self.knowledge_retriever = {"max_content": None, "sort_by_source_and_index": False}
        self.llm = await LLMService.get_bisheng_llm(
            model_id=int(model_name),
            temperature=self.assistant.temperature,
            streaming=True,
            app_id=self.assistant.id,
            app_name=self.assistant.name,
            app_type=ApplicationTypeEnum.ASSISTANT,
            user_id=self.invoke_user_id,
            admin_selected=True,
        )

    async def init_auto_update_llm(self):
        """Initialize Automatic Optimization prompt and other information.llmInstances"""
        assistant_llm = await LLMService.get_assistant_llm(
            login_user=self.login_user, session=self.reference_session, slots=("auto_llm.model_id",)
        )
        if not assistant_llm.auto_llm:
            raise AssistantAutoLLMError()

        self.llm = await LLMService.get_bisheng_llm(
            model_id=assistant_llm.auto_llm.model_id,
            temperature=self.assistant.temperature,
            streaming=assistant_llm.auto_llm.streaming,
            app_id=self.assistant.id,
            app_name=self.assistant.name,
            app_type=ApplicationTypeEnum.ASSISTANT,
            user_id=self.invoke_user_id,
            admin_selected=True,
        )

    async def init_tools(self, callbacks: Callbacks = None):
        """Get by nametool Vertical
        tools_name_param:: {name: params}
        """
        if self._source_links is None:
            raise ResourceReferenceInvalidError(reason="assistant_authorized_links_required")
        links = self._source_links
        # tool
        tools: list[BaseTool] = []
        tool_ids = []
        flow_links = []
        for link in links:
            if link.tool_id:
                tool_ids.append(link.tool_id)
            else:
                flow_links.append(link)
        if tool_ids:
            tools = await ToolExecutor.init_by_tool_ids(
                tool_ids,
                app_id=self.assistant.id,
                app_name=self.assistant.name,
                app_type=ApplicationTypeEnum.ASSISTANT,
                user_id=self.invoke_user_id,
                skip_unauthorized=True,
                llm=self.llm,
                callbacks=callbacks,
            )

        # F041: split knowledge spaces (type=3) from document / QA KBs by row.type.
        link_knowledge_ids = [link.knowledge_id for link in flow_links if link.knowledge_id]
        kb_ids: list[int] = []
        space_ids: list[int] = []
        if link_knowledge_ids:
            from bisheng.assistant.domain.services.assistant_boundary_service import AssistantBoundaryService
            from bisheng.core.context.tenant import get_current_tenant_id
            from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
            from bisheng.knowledge.domain.services.workflow_knowledge_authorization import (
                aauthorized_knowledge_ids,
                guard_knowledge_tool,
            )

            tenant_id = get_current_tenant_id()
            type_by_id = {
                row.id: row.type
                for row in KnowledgeDao.get_list_by_ids(link_knowledge_ids)
                if tenant_id is not None and AssistantBoundaryService._visible_resource(row, tenant_id)
            }
            link_knowledge_ids = [item for item in link_knowledge_ids if item in type_by_id]

            # Recheck the runner (ON) or creator (OFF), including cached-agent rounds.
            ordinary_ids = [
                knowledge_id
                for knowledge_id in link_knowledge_ids
                if type_by_id.get(knowledge_id) != KnowledgeTypeEnum.SPACE.value
            ]
            # Publication validates models while holding source locks. Defer data
            # checks to the guarded retriever instead of opening another transaction.
            allowed_kb_ids = ordinary_ids
            if self.reference_session is None:
                allowed_kb_ids = await aauthorized_knowledge_ids(
                    identity_user_id=self.invoke_user_id if self.assistant.knowledge_auth else self.assistant.user_id,
                    tenant_id=self.assistant.tenant_id,
                    knowledge_ids=ordinary_ids,
                    access_scope="per_user" if self.assistant.knowledge_auth else "shared",
                )

            for knowledge_id in link_knowledge_ids:
                if type_by_id.get(knowledge_id) == KnowledgeTypeEnum.SPACE.value:
                    space_ids.append(knowledge_id)
                else:
                    # Dropped silently, as the workflow node drops them: the
                    # knowledge base simply is not among the tools, so the model
                    # answers from what it may actually read.
                    if knowledge_id not in allowed_kb_ids:
                        continue
                    kb_ids.append(knowledge_id)
                    knowledge_tool = await ToolExecutor.init_knowledge_tool(
                        self.invoke_user_id,
                        knowledge_id,
                        login_user=self.login_user,
                        reference_session=self.reference_session,
                        llm=self.llm,
                        callbacks=callbacks,
                        **self.knowledge_retriever,
                    )
                    tools.append(
                        guard_knowledge_tool(
                            knowledge_tool,
                            knowledge_id=knowledge_id,
                            identity_user_id=self.invoke_user_id
                            if self.assistant.knowledge_auth
                            else self.assistant.user_id,
                            tenant_id=self.assistant.tenant_id,
                            invoke_user_id=self.invoke_user_id,
                            access_scope="per_user" if self.assistant.knowledge_auth else "shared",
                        )
                    )
        if space_ids:
            # File authorization is refreshed on every tool retrieval.
            from bisheng.knowledge.domain.services.space_flow_retrieval import build_space_knowledge_tool

            tools.append(
                build_space_knowledge_tool(
                    name="knowledge_space_retriever",
                    description="在知识空间中检索与查询相关的文档内容。",
                    llm=self.llm,
                    space_ids=space_ids,
                    identity_user_id=self.invoke_user_id if self.assistant.knowledge_auth else self.assistant.user_id,
                    invoke_user_id=self.invoke_user_id,
                    tenant_id=self.assistant.tenant_id,
                    max_content=self.knowledge_retriever.get("max_content", 15000),
                    access_scope="per_user" if self.assistant.knowledge_auth else "shared",
                )
            )
        self.tools = [self.wrap_citation_tool(tool) for tool in tools]
        self.author_tools = list(self.tools)
        self.memory_tools_on = False
        kb_name_by_id = self._resolve_kb_name_by_id(kb_ids + space_ids)
        for tool in self.tools:
            if isinstance(tool, AssistantCitationToolWrapper) and tool._has_knowledge_rag_tool():
                tool.kb_name_by_id = kb_name_by_id

    @staticmethod
    def _resolve_kb_name_by_id(kb_ids: list[int]) -> dict[str, str]:
        """Map knowledge_id -> name to fill <knowledge_base_name> in retrieved chunks."""
        ids = []
        for kid in kb_ids or []:
            try:
                ids.append(int(kid))
            except (TypeError, ValueError):
                continue
        if not ids:
            return {}
        return {str(kb.id): (kb.name or "") for kb in KnowledgeDao.get_list_by_ids(ids)}

    def wrap_citation_tool(self, tool: BaseTool) -> BaseTool:
        if is_web_citation_tool(tool) or hasattr(tool, "knowledge_retriever_tool"):
            return AssistantCitationToolWrapper.wrap(tool, self.citation_registry_collector)
        return tool

    def has_citation_tools(self) -> bool:
        return any(isinstance(tool, AssistantCitationToolWrapper) for tool in self.tools)

    def reset_citation_registry_items(self) -> None:
        """Clear citation items before one assistant run."""
        self.citation_registry_collector.clear()
        for tool in self.tools:
            if isinstance(tool, AssistantCitationToolWrapper):
                tool.citation_registry_items = []

    def collect_citation_registry_items(self) -> list[CitationRegistryItemSchema]:
        """Collect citation items emitted by wrapped tools."""
        items: list[CitationRegistryItemSchema] = []
        seen_keys: set[tuple[str, str | None]] = set()
        candidate_items = self.citation_registry_collector.list_items()
        for tool in self.tools:
            if isinstance(tool, AssistantCitationToolWrapper):
                candidate_items.extend(tool.citation_registry_items)
        for item in candidate_items:
            item_key = (item.citationId, item.itemId)
            if item_key in seen_keys:
                continue
            seen_keys.add(item_key)
            items.append(item)
        return items

    async def init_agent(self):
        # A graph owns one fenced run/backend. It is assembled at invocation,
        # after memory, skill validation and input binding for this turn.
        self.current_agent_executor = "shared"

    def configure_runtime(
        self, *, source_channel=None, subject=None, context_id=None, external_subject_key="", input_files=()
    ):
        """Receive identity facts from the authenticated transport, never its body."""
        source_channel = source_channel if isinstance(source_channel, str) else None
        external_subject_key = external_subject_key if isinstance(external_subject_key, str) else ""
        from bisheng.assistant.domain.schemas.runtime import RunContext
        from bisheng.chat_session.domain.session_subject import SessionSubject
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.open_api.application.access_context import get_current_open_api_principal
        from bisheng.public_endpoints.application.access_context import get_current_public_api_principal

        tenant = get_current_tenant_id()
        principal = get_current_open_api_principal()
        public = get_current_public_api_principal()
        if subject is None:
            if principal is not None and principal.authorization_subject_type == "service_account":
                subject = SessionSubject.service_account(
                    tenant_id=tenant,
                    service_account_id=principal.authorization_subject_id,
                    resource_owner_user_id=principal.resource_owner_user_id,
                    external_user_id=principal.end_user_id,
                )
            elif public is not None:
                subject = SessionSubject.public_v3(
                    tenant_id=tenant, operator_user_id=public.operator_user_id, resource_id=self.assistant.id
                )
            else:
                subject = SessionSubject.natural_person(tenant_id=tenant, user_id=self.invoke_user_id)
        if source_channel is None:
            source_channel = (
                "assistant_openapi_ws"
                if principal is not None or subject.subject_type == "service_account"
                else "assistant_public_chat"
                if public is not None or subject.subject_type == "public_v3"
                else "assistant_chat"
                if self.chat_id
                else "assistant_debug"
                if self.memory_debug
                else "assistant_evaluation"
            )
        debug = source_channel == "assistant_debug"
        if subject.subject_type == "public_v3" and not external_subject_key:
            # Legacy text-only clients get a private per-connection partition.
            external_subject_key = self._runtime_debug_id
        self.runtime_context = RunContext(
            source_channel=source_channel,
            execution_tenant_id=tenant,
            source_tenant_id=self.assistant.tenant_id,
            subject=subject,
            app_id=self.assistant.id,
            chat_id=self.chat_id or None,
            context_id=(context_id or self._runtime_debug_id) if debug else context_id,
            require_existing_context=bool(context_id),
            debug_owner_id=self.invoke_user_id if debug else None,
            external_subject_key=external_subject_key,
        )
        self.runtime_input_files = list(input_files)

    async def validate_input_files(self):
        from bisheng.assistant.domain.services.workspace_service import WorkspaceService

        self.runtime_input_files = await WorkspaceService().input_metadata(
            self.runtime_context, self.runtime_input_files
        )
        return self.runtime_input_files

    def _data_source_tools(self) -> list[BaseTool]:
        """Built per run: who is asking is only known from ``runtime_context``."""
        from bisheng.data_source.domain.services.app_binding import parse_binding
        from bisheng.data_source.domain.services.identity import QueryCaller
        from bisheng.data_source.domain.services.tools import build_data_source_tools

        binding = parse_binding(self.assistant.data_source_config)
        if binding is None:
            return []
        caller = QueryCaller.from_subject(
            self.runtime_context.subject,
            app_type="assistant",
            app_id=str(self.assistant.id),
            app_name=self.assistant.name,
        )
        return build_data_source_tools(
            binding.scope(caller, self.assistant.user_id),
            self.runtime_context.source_tenant_id,
            page_shows_result=True,
        )

    async def _invoke_runtime(self, inputs, callback=None, *, on_chunk=None):
        from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
        from bisheng.assistant.domain.services.skill_binding_service import SkillBindingService
        from bisheng.core.context.tenant import tenant_execution_scope
        from bisheng.core.database import get_async_db_session
        from bisheng.dsh.domain.services.vision import read_vision
        from bisheng.tool.application.assistant_executor import assistant_code_executor

        if self.runtime_context is None:
            self.configure_runtime()
        with tenant_execution_scope(self.runtime_context.source_tenant_id):
            async with get_async_db_session() as session:
                bindings = await SkillBindingService().load(session, self.assistant.id)
            supports_vision = (await read_vision(self.llm.model_id)).vision

        async def code_loader():
            return await assistant_code_executor(
                app_id=self.assistant.id, app_name=self.assistant.name, user_id=self.invoke_user_id, llm=self.llm
            )

        self.runtime_files = []
        self.runtime_warnings = []
        from bisheng.tool.domain.services.mcp_turn import interactive_turn

        channel = self.runtime_context.source_channel
        with interactive_turn(
            self.login_user if channel in ("assistant_chat", "assistant_debug") else None,
            self.runtime_context.chat_id or self.runtime_context.context_id,
            debug=channel == "assistant_debug",
        ):
            result = await AssistantRuntimeService().execute(
                context=self.runtime_context,
                model=self.llm,
                tools=[*self.tools, *self._data_source_tools()],
                system_prompt=self.assistant.prompt or "",
                messages=inputs,
                bindings=bindings,
                input_files=self.runtime_input_files,
                supports_vision=supports_vision,
                callbacks=callback,
                code_executor_loader=code_loader,
                on_chunk=on_chunk,
            )
        self.runtime_files = [item.model_dump() for item in result.files]
        self.runtime_warnings = result.warnings
        return result.messages

    async def optimize_assistant_prompt(self):
        """Automatically optimize generationprompt"""
        chain = (
            {
                "assistant_name": lambda x: x["assistant_name"],
                "assistant_description": lambda x: x["assistant_description"],
            }
            | ASSISTANT_PROMPT_OPT
            | self.llm
        )
        try:
            async for one in chain.astream(
                {
                    "assistant_name": self.assistant.name,
                    "assistant_description": self.assistant.prompt,
                }
            ):
                yield one
        except Exception as e:
            logger.exception("assistant prompt optimization failed")
            raise to_llm_invoke_error(self.llm, e) from e

    async def generate_guide(self, prompt: str):
        """Generate opening dialogue and opening questions"""
        try:
            return await generate_opening_dialog(self.llm, prompt)
        except Exception as e:
            logger.exception("assistant guide generation failed")
            raise to_llm_invoke_error(self.llm, e) from e

    async def astream_description(self, prompt: str):
        """Stream a short assistant description generated from its prompt"""
        chain = BREIF_DES_PROMPT | self.llm
        try:
            async for one in chain.astream({"description": prompt}):
                yield one.content
        except Exception as e:
            logger.exception("assistant description generation failed")
            raise to_llm_invoke_error(self.llm, e) from e

    async def choose_tools(self, tool_list: list[dict[str, str]], prompt: str) -> list[str]:
        """
        Choose A Tool
        tool_list: [{name: xxx, description: xxx}]
        """
        tool_list = [ToolInfo(tool_name=one["name"], tool_description=one["description"]) for one in tool_list]
        tool_selector = ToolSelector(llm=self.llm, tools=tool_list)
        try:
            return await tool_selector.select(self.assistant.name, prompt)
        except Exception as e:
            logger.exception("assistant tool selection failed")
            raise to_llm_invoke_error(self.llm, e) from e

    async def fake_callback(self, callback: Callbacks):
        if not callback:
            return
        # False callback to call back skills that are offline to the front-end
        for one in self.offline_flows:
            run_id = uuid.uuid4()
            await callback[0].on_tool_start(
                {
                    "name": one,
                },
                input_str="flow is offline",
                run_id=run_id,
            )
            await callback[0].on_tool_end(output="flow is offline", name=one, run_id=run_id)

    async def record_chat_history(self, message: list[Any]):
        # Record Assistant Chat History
        if not os.getenv("BISHENG_RECORD_HISTORY"):
            return
        try:
            os.makedirs("/app/data/history", exist_ok=True)
            with open(f"/app/data/history/{self.assistant.id}_{time.time()}.json", "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "system": self.assistant.prompt,
                        "message": message,
                        "tools": [format_tool_to_openai_tool(t) for t in self.tools],
                    },
                    f,
                    ensure_ascii=False,
                )
        except Exception as e:
            logger.error(f"record assistant history error: {e!s}")

    async def trim_messages(self, messages: list[Any]) -> list[Any]:
        # Dapatkanencoding
        enc = self.cl100k_base()

        def get_finally_message(new_messages: list[Any]) -> list[Any]:
            # No more processing until only one record has been trimmed
            if len(new_messages) == 1:
                return new_messages
            total_count = 0
            # The current question has its own context cost, outside the history budget.
            for one in new_messages[:-1]:
                if isinstance(one, HumanMessage):
                    total_count += len(
                        enc.encode(
                            one.content if isinstance(one.content, str) else json.dumps(one.content, ensure_ascii=False)
                        )
                    )
                elif isinstance(one, AIMessage):
                    total_count += len(
                        enc.encode(
                            one.content if isinstance(one.content, str) else json.dumps(one.content, ensure_ascii=False)
                        )
                    )
                    if "tool_calls" in one.additional_kwargs:
                        total_count += len(
                            enc.encode(json.dumps(one.additional_kwargs["tool_calls"], ensure_ascii=False))
                        )
                else:
                    total_count += len(enc.encode(str(one.content)))
            if total_count > self.assistant.max_token:
                # Drop whole rounds: a tool result left without its tool_calls message is rejected by the model API.
                rest = new_messages[1:]
                while len(rest) > 1 and not isinstance(rest[0], HumanMessage):
                    rest = rest[1:]
                return get_finally_message(rest)
            return new_messages

        return get_finally_message(messages)

    @privacy_turn("assistant")
    async def run(self, query, chat_history=None, callback=None):
        self.runtime_warnings = []
        identify_privacy_question(getattr(self, "chat_id", None), None, query)
        await self._require_current_source()
        await self.fake_callback(callback)
        if chat_history:
            chat_history.append(HumanMessage(content=query))
            inputs = await self.trim_messages(list(chat_history))
        else:
            inputs = [HumanMessage(content=query)]
        turn = await self.begin_memory_turn(callback)
        inputs = assistant_memory.prepare_inputs(inputs, turn)
        try:
            result = assistant_memory.finalize_result(await self._invoke_runtime(inputs, callback))
            await self.record_chat_history([one.to_json() for one in result])
            return result
        finally:
            await assistant_memory.finish_turn(turn, callback)

    async def after_answer_persisted(self, message_id: int | None, interrupted: bool = False) -> None:
        """Called by the chat client once the turn's answer row is written (normal or stopped),
        or with ``None`` when the turn failed without an answer (decision 15, R2)."""
        turn, self.memory_turn = self.memory_turn, None
        await assistant_memory.end_turn(self.chat_id, turn, message_id)

    async def begin_memory_turn(self, callback: Callbacks = None):
        """Re-read the memory switch and rebuild the agent when the tool set changes (decision 11)."""
        if self.author_tools is None:
            self.author_tools = list(self.tools)
        debug_tenant_id = None
        if self.memory_debug and not self.chat_id:
            from bisheng.core.context.tenant import get_current_tenant_id

            debug_tenant_id = get_current_tenant_id() or getattr(self.login_user, "tenant_id", None)
        turn = await assistant_memory.begin_turn(
            self.assistant,
            self.chat_id if self.memory_allowed else None,
            callback,
            actor_user_id=self.invoke_user_id,
            debug_tenant_id=debug_tenant_id,
        )
        self.memory_turn = turn
        if turn.enabled or self.memory_tools_on:
            # Memory tools carry this turn's context, so an enabled turn always rebuilds.
            self.tools = assistant_memory.compose_tools(self.author_tools, turn)
            self.memory_tools_on = turn.enabled
            await self.init_agent()
        return turn

    @privacy_turn("assistant")
    async def astream(self, query, chat_history=None, callback=None):
        self.runtime_warnings = []
        import asyncio

        identify_privacy_question(getattr(self, "chat_id", None), None, query)
        await self._require_current_source()
        await self.fake_callback(callback)
        if chat_history:
            chat_history.append(HumanMessage(content=query))
            inputs = await self.trim_messages(list(chat_history))
        else:
            inputs = [HumanMessage(content=query)]
        turn = await self.begin_memory_turn(callback)
        inputs = assistant_memory.prepare_inputs(inputs, turn)
        queue = asyncio.Queue()

        async def emit(message):
            await queue.put(message)

        async def execute():
            try:
                return await self._invoke_runtime(inputs, callback, on_chunk=emit)
            finally:
                await queue.put(None)

        task = asyncio.create_task(execute())
        try:
            while (message := await queue.get()) is not None:
                yield [message]
            result = assistant_memory.finalize_result(await task)
            await self.record_chat_history([one.to_json() for one in result])
        finally:
            if not task.done():
                task.cancel()
            settled = await asyncio.gather(task, return_exceptions=True)
            if isinstance(settled[0], BaseException) and not isinstance(settled[0], asyncio.CancelledError):
                logger.opt(exception=settled[0]).warning("assistant stream task failed during finalization")
            await assistant_memory.finish_turn(turn, callback)
