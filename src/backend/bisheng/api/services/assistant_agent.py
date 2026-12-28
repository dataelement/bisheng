import json
import os
import time
import uuid
from typing import Annotated, Any

from langchain_classic.tools.render import format_tool_to_openai_tool
from langchain_core.callbacks import Callbacks
from langchain_core.language_models import BaseLanguageModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ArgsSchema, BaseTool
from langgraph.prebuilt import create_react_agent
from loguru import logger
from pydantic import Field, SkipValidation

from bisheng.api.services.assistant_base import AssistantUtils
from bisheng.assistant.domain.schemas.execution import (
    AssistantEntryPoint,
    AssistantExecutionContext,
    AssistantMessageContent,
)
from bisheng.bootstrap.assistant_knowledge import build_assistant_space_tools
from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_prompt_helper import (
    CitationRegistryCollector,
    annotate_rag_documents_with_citations,
    annotate_web_results_with_citations,
    cache_citation_registry_items,
    cache_citation_registry_items_sync,
    collect_rag_citation_registry_items,
    collect_web_citation_registry_items,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode.assistant import (
    AssistantAutoLLMError,
    AssistantModelEmptyError,
    AssistantModelNotConfigError,
)
from bisheng.database.models.assistant import Assistant, AssistantLink, AssistantLinkDao
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.llm.domain.services import LLMService
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng_langchain.gpts.assistant import ConfigurableAssistant
from bisheng_langchain.gpts.auto_optimization import (
    generate_breif_description,
    generate_opening_dialog,
    optimize_assistant_prompt,
)
from bisheng_langchain.gpts.auto_tool_selected import ToolInfo, ToolSelector
from bisheng_langchain.gpts.prompts import ASSISTANT_PROMPT_OPT


class AssistantCitationToolWrapper(BaseTool):
    """Add citation prompt context for assistant tool invocations."""

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = Field(default=None)
    tool: BaseTool
    citation_registry_items: list[CitationRegistryItemSchema] = Field(default_factory=list, exclude=True)
    citation_collector: CitationRegistryCollector | None = Field(default=None, exclude=True)
    kb_name_by_id: dict[str, str] = Field(default_factory=dict, exclude=True)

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
        if getattr(self.tool, "robot_scope_enforced", False):
            # E+ replies are text-only; robot-bound sources have no internal
            # citation resolve contract and must not enter that registry.
            return self._dump_robot_knowledge_chunks(source_documents)
        source_documents = annotate_rag_documents_with_citations(source_documents)
        self._extend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        return self._dump_knowledge_chunks(source_documents)

    async def _aformat_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        if getattr(self.tool, "robot_scope_enforced", False):
            return self._dump_robot_knowledge_chunks(source_documents)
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
        return json.dumps(results, ensure_ascii=False)

    def _dump_robot_knowledge_chunks(self, source_documents: list) -> str:
        from bisheng.eplus.domain.services.knowledge_result import format_robot_knowledge_result

        return format_robot_knowledge_result(source_documents, self.kb_name_by_id)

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

    def _run(self, query: str, **kwargs: Any) -> Any:
        if self._is_web_search_tool():
            return self._append_web_citation(self.tool.invoke({"query": query}, config=kwargs.get("config")))
        if not self._has_knowledge_rag_tool():
            return self.tool.invoke({"query": query}, config=kwargs.get("config"))

        # Called directly rather than through `invoke`: the retriever is this
        # wrapper's internal step, and opening a run for it put a second card in
        # the chat per search — named after the retriever instead of the
        # knowledge base, so it read "知识库已被删除", carrying the raw Document
        # dump as its output.
        retrieval_options = (
            {key: kwargs.get(key) for key in ("file_name", "file_name_query")}
            if getattr(self.tool, "robot_scope_enforced", False)
            else {}
        )
        retrieval_result = self.tool.knowledge_retriever_tool._run(query, **retrieval_options)
        return self._format_knowledge_results(retrieval_result)

    async def _arun(self, query: str, **kwargs: Any) -> Any:
        if self._is_web_search_tool():
            return await self._aappend_web_citation(
                await self.tool.ainvoke({"query": query}, config=kwargs.get("config"))
            )
        if not self._has_knowledge_rag_tool():
            return await self.tool.ainvoke({"query": query}, config=kwargs.get("config"))

        retrieval_options = (
            {key: kwargs.get(key) for key in ("file_name", "file_name_query")}
            if getattr(self.tool, "robot_scope_enforced", False)
            else {}
        )
        retrieval_result = await self.tool.knowledge_retriever_tool._arun(query, **retrieval_options)
        return await self._aformat_knowledge_results(retrieval_result)


class AssistantAgent(AssistantUtils):
    # cohereThe special needs of the model prompt
    ASSISTANT_PROMPT_COHERE = """{preamble}|<instruct>|Carefully perform the following instructions, in order, starting each with a new line.
    Firstly, You may need to use complex and advanced reasoning to complete your task and answer the question. Think about how you can use the provided tools to answer the question and come up with a high level plan you will execute.
    Write 'Plan:' followed by an initial high level plan of how you will solve the problem including the tools and steps required.
    Secondly, Carry out your plan by repeatedly using actions, reasoning over the results, and re-evaluating your plan. Perform Action, Observation, Reflection steps with the following format. Write 'Action:' followed by a json formatted action containing the "tool_name" and "parameters"
     Next you will analyze the 'Observation:', this is the result of the action.
    After that you should always think about what to do next. Write 'Reflection:' followed by what you've figured out so far, any changes you need to make to your plan, and what you will do next including if you know the answer to the question.
    ... (this Action/Observation/Reflection can repeat N times)
    Thirdly, Decide which of the retrieved documents are relevant to the user's last input by writing 'Relevant Documents:' followed by comma-separated list of document numbers. If none are relevant, you should instead write 'None'.
    Fourthly, Decide which of the retrieved documents contain facts that should be cited in a good answer to the user's last input by writing 'Cited Documents:' followed a comma-separated list of document numbers. If you dont want to cite any of them, you should instead write 'None'.
    Fifthly, Write 'Answer:' followed by a response to the user's last input. Use the retrieved documents to help you. Do not insert any citations or grounding markup.
    Finally, Write 'Grounded answer:' followed by a response to the user's last input in high quality natural english. Use the symbols <co: doc> and </co: doc> to indicate when a fact comes from a document in the search result, e.g <co: 4>my fact</co: 4> for a fact from document 4.

    Additional instructions to note:
    - If the user's question is in Chinese, please answer it in Chinese.
    - When there is time information involved in a question, such as recently6Months, yesterday, last year, etc., you need to use the time tool to query the time information.
    """

    def __init__(self, assistant_info: Assistant, chat_id: str, invoke_user_id: int, *, allow_knowledge_management: bool = False):
        self.assistant = assistant_info

        # To record the data tracking points
        self.invoke_user_id = invoke_user_id
        # Only the authenticated private chat adapter enables this flag.
        # Public/Open API and robot invocations must not gain new write tools.
        self.allow_knowledge_management = allow_knowledge_management

        self.chat_id = chat_id
        self.tools: list[BaseTool] = []
        self.offline_flows = []
        self.agent: ConfigurableAssistant | None = None
        self.agent_executor_dict = {
            "ReAct": "get_react_agent_executor",
            "function call": "get_openai_functions_agent_executor",
        }
        self.current_agent_executor = None
        self.llm: BaseLanguageModel | None = None
        self.supports_vision = False
        self.llm_agent_executor = None
        # Knowledge Base Retrieval Related Parameters
        self.knowledge_retriever = {"max_content": 15000, "sort_by_source_and_index": False}
        self.citation_registry_collector = CitationRegistryCollector()
        self.execution_context: AssistantExecutionContext | None = None

    async def init_assistant(
        self,
        callbacks: Callbacks = None,
        context: AssistantExecutionContext | None = None,
    ):
        self.execution_context = context
        await self.init_llm()
        await self.init_tools(callbacks, context=context)
        await self.init_agent()

    async def init_llm(self):
        # Get a list of configured helper models
        assistant_llm = await LLMService.get_assistant_llm()
        if not assistant_llm.llm_list:
            raise AssistantModelEmptyError()
        default_llm = None
        for one in assistant_llm.llm_list:
            if str(one.model_id) == self.assistant.model_name:
                default_llm = one
                break
            elif not default_llm and one.default:
                default_llm = one
        if not default_llm:
            raise AssistantModelNotConfigError()

        self.llm_agent_executor = default_llm.agent_executor_type
        self.supports_vision = bool(default_llm.visual)
        self.knowledge_retriever = {
            "max_content": default_llm.knowledge_max_content,
            "sort_by_source_and_index": default_llm.knowledge_sort_index,
        }

        # Inisialisasillm
        self.llm = await LLMService.get_bisheng_llm(
            model_id=default_llm.model_id,
            temperature=self.assistant.temperature,
            streaming=default_llm.streaming,
            app_id=self.assistant.id,
            app_name=self.assistant.name,
            app_type=ApplicationTypeEnum.ASSISTANT,
            user_id=self.invoke_user_id,
        )

    async def init_auto_update_llm(self):
        """Initialize Automatic Optimization prompt and other information.llmInstances"""
        assistant_llm = await LLMService.get_assistant_llm()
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
        )

    async def init_tools(
        self,
        callbacks: Callbacks = None,
        context: AssistantExecutionContext | None = None,
    ):
        """Get by nametool Vertical
        tools_name_param:: {name: params}
        """
        is_eplus = context is not None and context.entry_point == AssistantEntryPoint.EPLUS
        if is_eplus and context.robot_scope is None:
            from bisheng.eplus.domain.services.robot_space_retrieval import RobotToolScopeViolation

            raise RobotToolScopeViolation("E+ assistant execution requires a robot scope")

        links: list[AssistantLink] = await AssistantLinkDao.get_assistant_link(assistant_id=self.assistant.id)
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
                enforce_user_permission=not is_eplus,
                llm=self.llm,
                callbacks=callbacks,
            )

        if is_eplus:
            from bisheng.database.models.flow import FlowDao
            from bisheng.eplus.domain.services.robot_space_retrieval import (
                RobotSpaceRetrievalPolicy,
                RobotToolScopeViolation,
                assert_eplus_tool_scope,
                flow_uses_bisheng_knowledge,
            )

            # Admitted robot users can use the assistant's configured tools
            # without personal tool grants. Tool loading keeps tenant/deletion
            # filters; this guard still rejects knowledge-scope bypasses.
            tools = [assert_eplus_tool_scope(tool) for tool in tools]

            # Assistant flow links are not executable tools in this legacy
            # runtime. Still inspect knowledge-bearing links so they fail closed
            # instead of becoming an accidental bypass when flow loading lands.
            flow_ids = [str(link.flow_id) for link in flow_links if getattr(link, "flow_id", None)]
            if flow_ids:
                for flow in await FlowDao.aget_flow_by_ids(flow_ids):
                    if flow_uses_bisheng_knowledge(flow.data):
                        raise RobotToolScopeViolation(
                            "E+ assistant flow contains a BiSheng knowledge node without robot scope injection"
                        )

            bound_space_ids = tuple(sorted({int(space_id) for space_id in context.robot_scope.space_ids}))
            if bound_space_ids:
                policy = RobotSpaceRetrievalPolicy(
                    tenant_id=int(self.assistant.tenant_id),
                    bot_config_id=context.robot_scope.bot_config_id,
                    invoke_user_id=self.invoke_user_id,
                )
                tools.append(
                    await policy.build_tool(
                        llm=self.llm,
                        expected_scope=context.robot_scope,
                        max_content=self.knowledge_retriever.get("max_content", 15000),
                        sort_by_source_and_index=self.knowledge_retriever.get("sort_by_source_and_index", False),
                    )
                )

            self.tools = [self.wrap_citation_tool(tool) for tool in tools]
            kb_name_by_id = self._resolve_kb_name_by_id(list(bound_space_ids))
            for tool in self.tools:
                if isinstance(tool, AssistantCitationToolWrapper) and tool._has_knowledge_rag_tool():
                    tool.kb_name_by_id = kb_name_by_id
            return

        # F041: split knowledge spaces (type=3) from document / QA KBs by row.type.
        link_knowledge_ids = [link.knowledge_id for link in flow_links if link.knowledge_id]
        kb_ids: list[int] = []
        space_ids: list[int] = []
        if link_knowledge_ids:
            from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum

            type_by_id = {row.id: row.type for row in KnowledgeDao.get_list_by_ids(link_knowledge_ids)}

            # 用户知识库权限校验 only ever reached the knowledge-space branch below.
            # Ordinary knowledge bases went straight to a retriever built off the
            # bound id, so a user granted the assistant and nothing else still
            # searched knowledge bases they had no access to. Apply the same rule
            # the workflow retrieval node applies: the runtime user's `use`
            # action. Toggle off keeps the previous behaviour untouched.
            allowed_kb_ids: set[int] | None = None
            if self.assistant.knowledge_auth:
                from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
                from bisheng.knowledge.domain.services.space_flow_retrieval import (
                    abuild_scoped_login_user,
                )

                identity_user = await abuild_scoped_login_user(
                    self.invoke_user_id,
                    self.assistant.tenant_id,
                )
                allowed_kb_ids = await KnowledgeRag.afilter_usable_knowledge_ids(
                    identity_user,
                    [
                        knowledge_id
                        for knowledge_id in link_knowledge_ids
                        if type_by_id.get(knowledge_id) != KnowledgeTypeEnum.SPACE.value
                    ],
                )

            for knowledge_id in link_knowledge_ids:
                if type_by_id.get(knowledge_id) == KnowledgeTypeEnum.SPACE.value:
                    space_ids.append(knowledge_id)
                else:
                    # Dropped silently, as the workflow node drops them: the
                    # knowledge base simply is not among the tools, so the model
                    # answers from what it may actually read.
                    if allowed_kb_ids is not None and knowledge_id not in allowed_kb_ids:
                        continue
                    kb_ids.append(knowledge_id)
                    knowledge_tool = await ToolExecutor.init_knowledge_tool(
                        self.invoke_user_id, knowledge_id, llm=self.llm, callbacks=callbacks, **self.knowledge_retriever
                    )
                    tools.append(knowledge_tool)
        if space_ids:
            # One tool over all selected spaces; identity by the 用户知识库权限校验 toggle
            # (runtime user ON / assistant creator OFF).
            from bisheng.knowledge.domain.services.space_flow_retrieval import build_space_knowledge_tool

            identity_user_id = self.invoke_user_id if self.assistant.knowledge_auth else self.assistant.user_id
            tools.append(
                build_space_knowledge_tool(
                    name="knowledge_space_retriever",
                    description="在知识空间中检索与查询相关的文档内容。",
                    llm=self.llm,
                    space_ids=space_ids,
                    identity_user_id=identity_user_id,
                    tenant_id=self.assistant.tenant_id,
                    max_content=self.knowledge_retriever.get("max_content", 15000),
                    access_scope="per_user" if self.assistant.knowledge_auth else "shared",
                )
            )
        if space_ids and not is_eplus and getattr(self, "allow_knowledge_management", False):
            tools.extend(await build_assistant_space_tools(
                user_id=self.invoke_user_id, tenant_id=self.assistant.tenant_id, space_ids=space_ids,
            ))
        self.tools = [self.wrap_citation_tool(tool) for tool in tools]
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
        if tool.name == "web_search" or hasattr(tool, "knowledge_retriever_tool"):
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
        """
        Initialize agentagent
        """
        # Introductionagentexecution parameter
        agent_executor_type = self.llm_agent_executor
        self.current_agent_executor = agent_executor_type
        # Do the Conversion
        agent_executor_type = self.agent_executor_dict.get(agent_executor_type, agent_executor_type)

        prompt = self.assistant.prompt
        if getattr(self.llm, "model_name", "").startswith("command-r"):
            prompt = self.ASSISTANT_PROMPT_COHERE.format(preamble=prompt)
        # Conditional backstop: only inject citation rules when the assistant's own prompt
        # doesn't already carry them (e.g. seeded via auto-optimization), avoiding duplication.
        if self.current_agent_executor == "ReAct":
            # Inisialisasiagent
            self.agent = ConfigurableAssistant(
                agent_executor_type=agent_executor_type, tools=self.tools, llm=self.llm, assistant_message=prompt
            )
        else:
            # function-callingpattern, but also add recursive constraints
            logger.info(f"Creating LangGraph agent with {len(self.tools)} tools, llm type: {type(self.llm)}")
            logger.info(f"LLM streaming capability: {getattr(self.llm, 'streaming', 'unknown')}")

            self.agent = create_react_agent(self.llm, self.tools, prompt=prompt, checkpointer=False)
            logger.info(f"LangGraph agent created: {type(self.agent)}")

            # areagentAdd Recursive Limit Configuration
            self.agent = self.agent.with_config({"recursion_limit": 100})
            logger.info("Agent config applied: recursion_limit=100")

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
        async for one in chain.astream(
            {
                "assistant_name": self.assistant.name,
                "assistant_description": self.assistant.prompt,
            }
        ):
            yield one

    def sync_optimize_assistant_prompt(self):
        return optimize_assistant_prompt(self.llm, self.assistant.name, self.assistant.desc)

    def generate_guide(self, prompt: str):
        """Generate opening dialogue and opening questions"""
        return generate_opening_dialog(self.llm, prompt)

    def generate_description(self, prompt: str):
        """Generate description dialog"""
        return generate_breif_description(self.llm, prompt)

    def choose_tools(self, tool_list: list[dict[str, str]], prompt: str) -> list[str]:
        """
        Choose A Tool
        tool_list: [{name: xxx, description: xxx}]
        """
        tool_list = [ToolInfo(tool_name=one["name"], tool_description=one["description"]) for one in tool_list]
        tool_selector = ToolSelector(llm=self.llm, tools=tool_list)
        return tool_selector.select(self.assistant.name, prompt)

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
            for one in new_messages:
                if isinstance(one, HumanMessage):
                    total_count += len(enc.encode(self.message_content_for_tokens(one.content)))
                elif isinstance(one, AIMessage):
                    total_count += len(enc.encode(self.message_content_for_tokens(one.content)))
                    if "tool_calls" in one.additional_kwargs:
                        total_count += len(
                            enc.encode(json.dumps(one.additional_kwargs["tool_calls"], ensure_ascii=False))
                        )
                else:
                    total_count += len(enc.encode(self.message_content_for_tokens(one.content)))
            if total_count > self.assistant.max_token:
                return get_finally_message(new_messages[1:])
            return new_messages

        return get_finally_message(messages)

    @staticmethod
    def message_content_for_tokens(content: Any) -> str:
        if isinstance(content, str):
            return content
        return json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def build_input_messages(
        *,
        query: str,
        chat_history: list[BaseMessage] | None,
        context: AssistantExecutionContext | None,
    ) -> list[BaseMessage]:
        content: AssistantMessageContent = context.content if context is not None else query
        user_message = HumanMessage(content=content)
        if chat_history:
            chat_history.append(user_message)
            return chat_history
        return [user_message]

    @staticmethod
    async def _raise_if_cancelled(context: AssistantExecutionContext | None) -> None:
        if context is not None:
            await context.raise_if_cancelled()

    async def run(
        self,
        query: str,
        chat_history: list | None = None,
        callback: Callbacks = None,
        context: AssistantExecutionContext | None = None,
    ) -> list[BaseMessage]:
        """
        Run Agent Conversation
        """
        await self._raise_if_cancelled(context)
        await self.fake_callback(callback)

        inputs = self.build_input_messages(query=query, chat_history=chat_history, context=context)

        # trim message
        inputs = await self.trim_messages(inputs)

        if self.current_agent_executor == "ReAct":
            result = await self.react_run(inputs, callback, context=context)
        else:
            result = await self.agent.ainvoke({"messages": inputs}, config=RunnableConfig(callbacks=callback))
            result = result["messages"]
        await self._raise_if_cancelled(context)

        # Record Chat History
        await self.record_chat_history([one.to_json() for one in result])

        return result

    async def astream(
        self,
        query: str,
        chat_history: list | None = None,
        callback: Callbacks = None,
        context: AssistantExecutionContext | None = None,
    ):
        """
        Run Agent Conversation - Streaming version
        """
        await self._raise_if_cancelled(context)
        await self.fake_callback(callback)

        inputs = self.build_input_messages(query=query, chat_history=chat_history, context=context)

        # trim message
        inputs = await self.trim_messages(inputs)

        if self.current_agent_executor == "ReAct":
            # ReActMode temporarily does not support streaming, downgrade to non streaming
            result = await self.react_run(inputs, callback, context=context)
            # Record Chat History
            await self.record_chat_history([one.to_json() for one in result])
            yield result
        else:
            # Use Streaming Calls
            config = RunnableConfig(callbacks=callback)
            final_messages = []

            logger.info("Using function-calling mode, starting astream...")

            chunk_count = 0

            try:
                # UsemessagesPatternedLangGraph streamingattaintokenLevel of Streaming Output
                async for chunk in self.agent.astream({"messages": inputs}, config=config, stream_mode="messages"):
                    await self._raise_if_cancelled(context)
                    chunk_count += 1

                    # stream_mode="messages" Return (message, metadata) Meta Group
                    message = None
                    if isinstance(chunk, tuple) and len(chunk) >= 2:
                        message, _metadata = chunk[:2]
                    elif hasattr(chunk, "content"):
                        # Directly to the message object
                        message = chunk

                    if message:
                        # stream_mode="messages"Returns Independencechunk, use its content directly
                        final_messages = [message]  # Save message for history
                        yield [message]

            except Exception:
                # Provider exceptions may embed request content; keep it out of logs.
                logger.exception("assistant astream failed")
                raise

            logger.info(f"Function calling astream completed, total chunks: {chunk_count}")

            if chunk_count == 0:
                logger.warning("No chunks received from agent.astream()! This indicates a streaming issue.")

            # Record Chat History
            if final_messages:
                await self.record_chat_history([one.to_json() for one in final_messages])

    async def react_run(
        self,
        inputs: list,
        callback: Callbacks = None,
        context: AssistantExecutionContext | None = None,
    ):
        """react Mode input and execution"""
        await self._raise_if_cancelled(context)
        result = await self.agent.ainvoke(
            {
                "input": inputs[-1].content,
                "chat_history": inputs[:-1],
            },
            config=RunnableConfig(callbacks=callback),
        )
        result_count = len(result)
        logger.debug("react_run completed with {} messages", result_count)
        output = result["agent_outcome"].return_values["output"]
        if isinstance(output, dict):
            output = next(iter(output.values()))
        for one in result["intermediate_steps"]:
            await self._raise_if_cancelled(context)
            inputs.append(one[0])
        inputs.append(AIMessage(content=output))
        return inputs
