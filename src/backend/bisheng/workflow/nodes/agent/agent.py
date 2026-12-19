import json
from typing import Annotated, Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ArgsSchema, BaseTool
from langgraph.prebuilt import create_react_agent
from loguru import logger
from pydantic import BaseModel, Field, SkipValidation, field_validator
from sqlalchemy.engine.url import URL

from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.citation.domain.services.citation_prompt_helper import (
    FetchedPageCitationRegistry,
    annotate_fetched_page_with_citation,
    annotate_rag_documents_with_citations,
    annotate_temp_documents_with_citations,
    annotate_web_results_with_citations,
    cache_citation_registry_items,
    cache_citation_registry_items_sync,
    collect_rag_citation_registry_items,
    collect_temp_citation_registry_items,
    collect_web_citation_registry_items,
    exclude_known_registry_items,
    is_web_citation_tool,
    is_web_fetch_tool,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.services.config_service import settings as bisheng_settings
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.llm.domain.services import LLMService
from bisheng.tool.domain.services.executor import ToolExecutor
from bisheng.workflow.callback.event import StreamMsgOverData
from bisheng.workflow.callback.llm_callback import LLMNodeCallbackHandler
from bisheng.workflow.nodes.base import BaseNode
from bisheng.workflow.nodes.prompt_template import PromptTemplateParser
from bisheng_langchain.agents.llm_functions_agent.base import _format_intermediate_steps
from bisheng_langchain.gpts.assistant import ConfigurableAssistant
from bisheng_langchain.gpts.load_tools import load_tools

agent_executor_dict = {
    "ReAct": "get_react_agent_executor",
    "function call": "get_openai_functions_agent_executor",
}

# Single source of truth for the node's database whitelist: the validator and the
# URL builder both read it, so a new engine is added here only.
_SQL_AGENT_DRIVERS = {
    "mysql": "mysql+pymysql",
    "db2": "db2+ibm_db",
    "postgres": "postgresql+psycopg2",
    "postgresql": "postgresql+psycopg2",
    "gaussdb": "opengauss+psycopg2",
    "oracle": "oracle+oracledb",
    "mssql": "mssql+pymssql",
    "sqlserver": "mssql+pymssql",
}

# The engine values the SQL Server code path keys on. Keys are the lower-cased value
# the frontend stores; "sqlserver" comes from the "SQLServer" option.
_MSSQL_ENGINES = ("mssql", "sqlserver")

# Names shown to the user, kept in sync with the frontend dropdown.
_SQL_AGENT_LABELS = {
    "mysql": "MySQL",
    "db2": "DB2",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "gaussdb": "GaussDB",
    "oracle": "Oracle",
    "mssql": "SQL Server",
    "sqlserver": "SQL Server",
}

# Connect params for SQL Server that every supported server accepts. Encryption stays
# at the driver default (on); TDS 7.3 is what SQL Server 2008 R2 and 2012 both speak,
# and appname keeps FreeTDS from being rejected by some server configurations. Anything
# else — including the legacy-server escape hatch — comes from
# workflow.sql_agent_mssql_query, see build_sql_agent_url.
_MSSQL_DEFAULT_QUERY = {"tds_version": "7.3", "appname": "bisheng"}


def _split_db_address(address: str) -> tuple[str, int | None]:
    """Split ``host:port`` or ``[ipv6]:port``. The host field must not keep brackets or the port."""
    if address.startswith("[") and "]" in address:
        host, _, rest = address[1:].partition("]")
        if rest.startswith(":") and rest[1:].isdigit():
            return host, int(rest[1:])
        return host, None
    host, sep, port_text = address.rpartition(":")
    if sep and host and ":" not in host and port_text.isdigit():
        return host, int(port_text)
    return address, None


def build_sql_agent_url(
    engine: str,
    username: str,
    password: str,
    address: str,
    database: str,
    mssql_query: dict[str, str] | None = None,
) -> URL:
    """Build a SQLAlchemy URL from the agent form fields. Password is stored raw, not pre-encoded."""
    driver = _SQL_AGENT_DRIVERS.get(engine or "")
    if driver is None:
        raise ValueError(f"Unsupported database engine: {engine}")
    host, port = _split_db_address(address)
    query = None
    database_name = database
    if engine == "mysql":
        query = {"charset": "utf8mb4"}
    elif engine == "oracle":
        query = {"service_name": database}
        database_name = None
    elif engine in _MSSQL_ENGINES:
        query = {**_MSSQL_DEFAULT_QUERY, **(mssql_query or {})}
    return URL.create(
        drivername=driver,
        username=username,
        password=password,
        host=host,
        port=port,
        database=database_name,
        query=query,
    )


class WorkflowCitationToolWrapper(BaseTool):
    """Add citation prompt context for workflow agent tool invocations."""

    name: str
    description: str
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = Field(default=None)
    tool: BaseTool
    citation_registry_items: list[CitationRegistryItemSchema] = Field(default_factory=list, exclude=True)
    kb_name_by_id: dict[str, str] = Field(default_factory=dict, exclude=True)
    temp_source_by_document_id: dict[str, str] = Field(default_factory=dict, exclude=True)
    fetched_pages: FetchedPageCitationRegistry = Field(default_factory=FetchedPageCitationRegistry, exclude=True)

    @classmethod
    def wrap(cls, tool: BaseTool) -> BaseTool:
        return cls(
            name=tool.name,
            description=tool.description,
            args_schema=tool.args_schema,
            tool=tool,
            temp_source_by_document_id=getattr(tool, "temp_source_by_document_id", None) or {},
        )

    def _is_web_search_tool(self) -> bool:
        return is_web_citation_tool(self.tool) and not is_web_fetch_tool(self.tool)

    def _has_knowledge_rag_tool(self) -> bool:
        return hasattr(self.tool, "knowledge_retriever_tool")

    def _append_web_citation(self, output: Any) -> Any:
        if not isinstance(output, str):
            return output
        try:
            results = json.loads(output)
        except json.JSONDecodeError:
            return output
        envelope = results if isinstance(results, dict) and set(results) == {"response", "web_results"} else None
        results = envelope["web_results"] if envelope else results
        if not isinstance(results, list) or any(not isinstance(item, dict) for item in results):
            return output
        results = annotate_web_results_with_citations(results)
        self._extend_citation_registry_items(collect_web_citation_registry_items(results))
        return json.dumps({**envelope, "web_results": results} if envelope else results, ensure_ascii=False)

    async def _aappend_web_citation(self, output: Any) -> Any:
        if not isinstance(output, str):
            return output
        try:
            results = json.loads(output)
        except json.JSONDecodeError:
            return output
        envelope = results if isinstance(results, dict) and set(results) == {"response", "web_results"} else None
        results = envelope["web_results"] if envelope else results
        if not isinstance(results, list) or any(not isinstance(item, dict) for item in results):
            return output
        results = annotate_web_results_with_citations(results)
        await self._aextend_citation_registry_items(collect_web_citation_registry_items(results))
        return json.dumps({**envelope, "web_results": results} if envelope else results, ensure_ascii=False)

    def _append_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        self._extend_citation_registry_items(exclude_known_registry_items(self.citation_registry_items, items))
        return output

    async def _aappend_fetch_citation(self, output: Any) -> Any:
        output, items = annotate_fetched_page_with_citation(output, self.fetched_pages)
        await self._aextend_citation_registry_items(exclude_known_registry_items(self.citation_registry_items, items))
        return output

    def _format_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        if getattr(self.tool, "ephemeral_source", False):
            source_map = self.temp_source_by_document_id or getattr(self.tool, "temp_source_by_document_id", {}) or {}
            from bisheng.workflow.common.knowledge import RagUtils

            RagUtils.backfill_temp_source_paths(source_documents, source_map)
            source_documents = annotate_temp_documents_with_citations(source_documents)
            self._extend_citation_registry_items(collect_temp_citation_registry_items(source_documents))
        else:
            source_documents = annotate_rag_documents_with_citations(source_documents)
            self._extend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        return self._dump_knowledge_chunks(source_documents)

    async def _aformat_knowledge_results(self, retrieval_result: Any) -> str:
        source_documents = list(retrieval_result or [])
        if getattr(self.tool, "ephemeral_source", False):
            source_map = self.temp_source_by_document_id or getattr(self.tool, "temp_source_by_document_id", {}) or {}
            from bisheng.workflow.common.knowledge import RagUtils

            RagUtils.backfill_temp_source_paths(source_documents, source_map)
            source_documents = annotate_temp_documents_with_citations(source_documents)
            await self._aextend_citation_registry_items(collect_temp_citation_registry_items(source_documents))
        else:
            source_documents = annotate_rag_documents_with_citations(source_documents)
            await self._aextend_citation_registry_items(collect_rag_citation_registry_items(source_documents))
        return self._dump_knowledge_chunks(source_documents)

    def _dump_knowledge_chunks(self, source_documents: list) -> str:
        """Serialise retrieved chunks into the tool-output format aligned with the
        workstation/RAG retrieved_result (no inner LLM call — the agent's main model
        does the synthesis and emits citations from the per-chunk citation_key)."""
        results = []
        for doc in source_documents:
            meta = getattr(doc, "metadata", {}) or {}
            kb_id_raw = meta.get("knowledge_id") or meta.get("kb_id") or ""
            kb_id = str(kb_id_raw) if kb_id_raw not in (None, "") else ""
            kb_name = self.kb_name_by_id.get(kb_id, "")
            results.append(KnowledgeUtils.format_retrieved_chunk(doc, kb_name))
        return json.dumps(results, ensure_ascii=False)

    def _extend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        cache_citation_registry_items_sync(items)
        self.citation_registry_items.extend(items)

    async def _aextend_citation_registry_items(self, items: list[CitationRegistryItemSchema]) -> None:
        await cache_citation_registry_items(items)
        self.citation_registry_items.extend(items)

    def _run(self, query: str = "", config: RunnableConfig = None, **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            return self._append_fetch_citation(self.tool.invoke({"url": kwargs.get("url", "")}, config=config))
        if self._is_web_search_tool():
            return self._append_web_citation(self.tool.invoke({"query": query}, config=config))
        if not self._has_knowledge_rag_tool():
            return self.tool.invoke({"query": query}, config=config)

        # Called directly rather than through `invoke`: the retriever is this
        # wrapper's internal step, and opening a run for it adds a stray tool
        # entry named after the retriever instead of the knowledge base.
        retrieval_result = self.tool.knowledge_retriever_tool._run(query)
        return self._format_knowledge_results(retrieval_result)

    async def _arun(self, query: str = "", config: RunnableConfig = None, **kwargs: Any) -> Any:
        if is_web_fetch_tool(self.tool):
            return await self._aappend_fetch_citation(
                await self.tool.ainvoke({"url": kwargs.get("url", "")}, config=config)
            )
        if self._is_web_search_tool():
            return await self._aappend_web_citation(await self.tool.ainvoke({"query": query}, config=config))
        if not self._has_knowledge_rag_tool():
            return await self.tool.ainvoke({"query": query}, config=config)

        retrieval_result = await self.tool.knowledge_retriever_tool._arun(query)
        return await self._aformat_knowledge_results(retrieval_result)


class SqlAgentParams(BaseModel):
    """SQL Agent Param Model"""

    database_engine: str | None = Field(
        "mysql",
        description="Database type, support " + ", ".join(dict.fromkeys(_SQL_AGENT_LABELS.values())),
    )
    db_username: str
    db_password: str
    db_address: str
    db_name: str
    # SQL Server tables live under a schema and the driver defaults to dbo only, so a
    # table in any other schema is invisible to the agent without this. Ignored by other engines.
    db_schema: str | None = None
    open: bool = False

    @field_validator("database_engine")
    @classmethod
    def validate_database_engine(cls, v):
        # Convert to lowercase
        if v:
            v = v.lower()
            if v not in _SQL_AGENT_DRIVERS:
                supported = ", ".join(dict.fromkeys(_SQL_AGENT_LABELS.values()))
                raise ValueError(f"Unsupported database engine. Supported engines are: {supported}.")
        return v


class AgentNode(BaseNode):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Determine if it is a single or batch
        self._tab = self.node_data.tab["value"]

        # analyzingprompt
        self._system_prompt = PromptTemplateParser(template=self.node_params["system_prompt"])
        self._system_variables = self._system_prompt.extract()
        self._user_prompt = PromptTemplateParser(template=self.node_params["user_prompt"])
        self._user_variables = self._user_prompt.extract()

        self._image_prompt = self.node_params.get("image_prompt", [])

        self._batch_variable_list = []
        self._system_prompt_list = []
        self._user_prompt_list = []
        self._tool_invoke_list = []
        self._log_reasoning_content = []
        self._chat_history_messages: list[BaseMessage] = []

        # Chat Message
        self._chat_history_flag = self.node_params["chat_history_flag"]["value"] > 0
        self._chat_history_num = self.node_params["chat_history_flag"]["value"]

        self._llm = LLMService.get_bisheng_llm_sync(
            model_id=self.node_params["model_id"],
            temperature=self.node_params.get("temperature", 1),
            app_id=self.workflow_id,
            app_name=self.workflow_name,
            app_type=ApplicationTypeEnum.WORKFLOW,
            user_id=self.user_id,
            admin_selected=True,
        )

        # Whether to output the results to the user
        self._output_user = self.node_params.get("output_user", False)

        # tools
        self._tools = self.node_params["tool_list"]

        # knowledge
        # self._knowledge_ids = self.node_params['knowledge_id']
        # Determine whether it is a knowledge base or a temporary file list
        self._knowledge_type = self.node_params["knowledge_id"]["type"]
        self._knowledge_ids = [one["key"] for one in self.node_params["knowledge_id"]["value"]]
        # F041: 用户知识库权限校验 toggle (default OFF).
        # ON  → filter by the runtime user's permissions;
        # OFF → creator current permissions on bound knowledge / spaces.
        self._knowledge_auth = self.node_params.get("user_auth", False)

        # Supported or notnl2sql
        self._sql_agent_params = self.node_params.get("sql_agent", None)
        self._sql_agent = (
            SqlAgentParams.model_validate(self.node_params["sql_agent"])
            if (self._sql_agent_params and self._sql_agent_params.get("open", False))
            else None
        )
        self._sql_address = ""
        if self._sql_agent and self._sql_agent.open:
            self._sql_address = self._init_sql_address()

        # agent
        self._agent_executor_type = "function call"
        self._agent = None
        self._citation_tools: list[WorkflowCitationToolWrapper] = []

    def _get_chat_history_messages(self) -> list[BaseMessage]:
        if not self._chat_history_flag:
            return []
        if not self._chat_history_num:
            return list(self._chat_history_messages)
        return self._chat_history_messages[-self._chat_history_num :]

    def _append_chat_history_messages(self, messages: list[BaseMessage]) -> None:
        if not messages:
            return
        self._chat_history_messages.extend(messages)

    def _init_agent(self, system_prompt: str):
        # Get a list of configured helper models
        assistant_llm = LLMService.sync_get_assistant_llm(
            tenant_id=self.tenant_id, slots=(f"llm_list.{self.node_params['model_id']}.model_id",)
        )
        if not assistant_llm.llm_list:
            raise Exception("Assistant reasoning model list is empty")
        default_llm = [one for one in assistant_llm.llm_list if one.model_id == self.node_params["model_id"]]
        if not default_llm:
            raise Exception("The selected inference model is not in the list of assistant inference models")
        default_llm = default_llm[0]
        self._agent_executor_type = default_llm.agent_executor_type
        knowledge_retriever = {
            "max_content": default_llm.knowledge_max_content,
            "sort_by_source_and_index": default_llm.knowledge_sort_index,
        }

        func_tools = self._init_tools()
        knowledge_tools = self._init_knowledge_tools(knowledge_retriever)
        sql_agent_tools = self.init_sql_agent_tool()
        func_tools.extend(knowledge_tools)
        func_tools.extend(sql_agent_tools)
        func_tools = self._wrap_citation_tools(func_tools)
        kb_name_by_id = self._resolve_kb_name_by_id()
        for tool in func_tools:
            if isinstance(tool, WorkflowCitationToolWrapper) and tool._has_knowledge_rag_tool():
                tool.kb_name_by_id = kb_name_by_id
        self._citation_tools = [tool for tool in func_tools if isinstance(tool, WorkflowCitationToolWrapper)]
        # Citation-rule backstop: only inject when the node has citation tools and its own
        # system prompt doesn't already carry the rules (the default template does), so
        # existing nodes keep citations and updated prompts aren't duplicated.
        if self._agent_executor_type == "ReAct":
            self._agent = ConfigurableAssistant(
                agent_executor_type=agent_executor_dict.get(self._agent_executor_type),
                tools=func_tools,
                llm=self._llm,
                assistant_message=system_prompt,
            )
        else:
            self._agent = create_react_agent(self._llm, func_tools, prompt=system_prompt, checkpointer=False)

    def _resolve_kb_name_by_id(self) -> dict[str, str]:
        """Map knowledge_id -> name for the agent's knowledge bases, used to fill
        <knowledge_base_name> in retrieved-chunk output. Empty for temp-file type."""
        if self._knowledge_type != "knowledge" or not self._knowledge_ids:
            return {}
        kb_ids = []
        for one in self._knowledge_ids:
            try:
                kb_ids.append(int(one))
            except (TypeError, ValueError):
                continue
        if not kb_ids:
            return {}
        return {str(kb.id): (kb.name or "") for kb in KnowledgeDao.get_list_by_ids(kb_ids)}

    @classmethod
    def _wrap_citation_tools(cls, tools: list[BaseTool]) -> list[BaseTool]:
        return [cls._wrap_citation_tool(tool) for tool in tools]

    @staticmethod
    def _wrap_citation_tool(tool: BaseTool) -> BaseTool:
        # F062: ephemeral_source still marks a temp-kb tool, but the wrapper
        # now registers those chunks as citation_type=temp instead of skipping.
        if is_web_citation_tool(tool) or hasattr(tool, "knowledge_retriever_tool"):
            return WorkflowCitationToolWrapper.wrap(tool)
        return tool

    @staticmethod
    def _has_citation_tools(tools: list[BaseTool]) -> bool:
        return any(isinstance(tool, WorkflowCitationToolWrapper) for tool in tools)

    def _init_tools(self):
        if self._tools:
            tool_ids = [int(one["key"]) for one in self._tools]
            return ToolExecutor.init_by_tool_ids_sync(
                tool_ids,
                app_id=self.workflow_id,
                app_name=self.workflow_name,
                app_type=ApplicationTypeEnum.WORKFLOW,
                user_id=self.user_id,
            )
        else:
            return []

    def init_sql_agent_tool(self):
        if not self._sql_address:
            return []
        # Only SQL Server takes a schema; a value left over from an earlier engine choice
        # must not narrow the other engines to one schema.
        engine = self._sql_agent.database_engine if self._sql_agent else None
        schema = self._sql_agent.db_schema if self._sql_agent and engine in _MSSQL_ENGINES else None
        tool_params = {"sql_agent": {"llm": self._llm, "sql_address": self._sql_address, "db_schema": schema}}
        return load_tools(tool_params=tool_params, llm=self._llm)

    def _init_knowledge_tools(self, knowledge_retriever: dict):
        if not self._knowledge_ids:
            return []
        if self._knowledge_type == "space":
            # The toggle selects the runner or creator; both use current file rights.
            from bisheng.knowledge.domain.services.space_flow_retrieval import build_space_knowledge_tool

            space_tool = build_space_knowledge_tool(
                name="knowledge_space_retriever",
                description="在知识空间中检索与查询相关的文档内容。",
                llm=self._llm,
                space_ids=self._knowledge_ids,
                identity_user_id=self.user_id if self._knowledge_auth else self.flow_user_id,
                invoke_user_id=self.user_id,
                tenant_id=self.tenant_id,
                max_content=knowledge_retriever.get("max_content", 15000),
                access_scope="per_user" if self._knowledge_auth else "shared",
            )
            return [space_tool]
        knowledge_ids = self._knowledge_ids
        if self._knowledge_type == "knowledge":
            from bisheng.knowledge.domain.services.workflow_knowledge_authorization import authorized_knowledge_ids

            knowledge_ids = authorized_knowledge_ids(
                identity_user_id=self.user_id if self._knowledge_auth else self.flow_user_id,
                tenant_id=self.tenant_id,
                knowledge_ids=self._knowledge_ids,
                access_scope="per_user" if self._knowledge_auth else "shared",
            )
        tools = []
        for index, knowledge_id in enumerate(knowledge_ids):
            if self._knowledge_type == "knowledge":
                from bisheng.knowledge.domain.services.workflow_knowledge_authorization import guard_knowledge_tool

                knowledge_tool = ToolExecutor.init_knowledge_tool_sync(
                    self.user_id, knowledge_id, llm=self._llm, **knowledge_retriever
                )
                tools.append(
                    guard_knowledge_tool(
                        knowledge_tool,
                        knowledge_id=knowledge_id,
                        identity_user_id=self.user_id if self._knowledge_auth else self.flow_user_id,
                        tenant_id=self.tenant_id,
                        invoke_user_id=self.user_id,
                        access_scope="per_user" if self._knowledge_auth else "shared",
                    )
                )
            else:
                file_metadata_list = self.get_other_node_variable(knowledge_id)
                if not file_metadata_list:
                    # Do not retrieve if no file has been uploaded
                    continue
                description = ""
                for one in file_metadata_list:
                    description += f"<{one.get('document_name')}>:<{one.get('abstract')}>; "
                tool_init_params = {
                    "name": f"{knowledge_id.split('.')[-1].replace('#', '')}_knowledge_{index}",
                    "description": description,
                    "vector_retriever": self.init_file_milvus(file_metadata_list),
                    "elastic_retriever": self.init_file_es(file_metadata_list),
                    "llm": self._llm,
                    **knowledge_retriever,
                }
                tmp_file_tool = ToolExecutor.init_tmp_knowledge_tool_sync(**tool_init_params)
                object.__setattr__(
                    tmp_file_tool,
                    "temp_source_by_document_id",
                    {
                        str(row.get("document_id")): row.get("source_url") or row.get("file_path")
                        for row in file_metadata_list
                        if isinstance(row, dict) and row.get("document_id")
                    },
                )
                tools.append(tmp_file_tool)
        return tools

    def init_file_milvus(self, file_metadata_list: list | dict) -> BaseRetriever:
        """Initialize the temporary file selected by the usermilvus"""
        embeddings = LLMService.get_knowledge_default_embedding(self.user_id, tenant_id=self.tenant_id)
        if not embeddings:
            raise Exception("No default configuredembeddingModels")
        rows = file_metadata_list if isinstance(file_metadata_list, list) else [file_metadata_list]
        file_ids = [row["document_id"] for row in rows if isinstance(row, dict) and row.get("document_id")]
        collection_name = self.get_milvus_collection_name(embeddings.model_id)
        vector_client = KnowledgeRag.init_milvus_vectorstore(collection_name=collection_name, embeddings=embeddings)
        return vector_client.as_retriever(search_kwargs={"expr": f"document_id in {file_ids}"})

    def init_file_es(self, file_metadata_list: list | dict):
        rows = file_metadata_list if isinstance(file_metadata_list, list) else [file_metadata_list]
        file_ids = [row["document_id"] for row in rows if isinstance(row, dict) and row.get("document_id")]
        es_client = KnowledgeRag.init_es_vectorstore_sync(index_name=self.tmp_collection_name)
        return es_client.as_retriever(search_kwargs={"filter": [{"terms": {"metadata.document_id": file_ids}}]})

    def _init_sql_address(self) -> URL | str:
        """Build the SQLAlchemy URL for the configured database. Empty when SQL agent is off."""
        if not self._sql_agent:
            return ""
        mssql_query = None
        if self._sql_agent.database_engine in _MSSQL_ENGINES:
            # Escape hatch for legacy servers (e.g. 2008 R2 TLS 1.0); see WorkflowConf.
            mssql_query = bisheng_settings.get_workflow_conf().sql_agent_mssql_query
        return build_sql_agent_url(
            self._sql_agent.database_engine or "",
            self._sql_agent.db_username,
            self._sql_agent.db_password,
            self._sql_agent.db_address,
            self._sql_agent.db_name,
            mssql_query=mssql_query,
        )

    def _run(self, unique_id: str):
        ret = {}
        variable_map = {}

        self._batch_variable_list = []
        self._system_prompt_list = []
        self._user_prompt_list = []
        self._tool_invoke_list = []
        self._log_reasoning_content = []

        for one in self._system_variables:
            variable_map[one] = self.get_other_node_variable(one)
        system_prompt = self._system_prompt.format(variable_map)
        self._system_prompt_list.append(system_prompt)
        self._init_agent(system_prompt)

        if self._tab == "single":
            self._tool_invoke_list.append([])
            ret["output"], reasoning_content, citation_items = self._run_once(
                None,
                unique_id,
                "output",
                self._tool_invoke_list[0],
            )
            self._log_reasoning_content.append(reasoning_content)
            if self._output_user:
                self.callback_manager.on_stream_over(
                    StreamMsgOverData(
                        node_id=self.id,
                        name=self.name,
                        msg=ret["output"],
                        reasoning_content=reasoning_content,
                        unique_id=unique_id,
                        output_key="output",
                        citation_registry_items=citation_items,
                    )
                )
        else:
            for index, one in enumerate(self.node_params["batch_variable"]):
                self._batch_variable_list.append(self.get_other_node_variable(one))
                output_key = self.node_params["output"][index]["key"]
                self._tool_invoke_list.append([])
                ret[output_key], reasoning_content, citation_items = self._run_once(
                    one,
                    unique_id,
                    output_key,
                    self._tool_invoke_list[index],
                )
                self._log_reasoning_content.append(reasoning_content)
                if self._output_user:
                    self.callback_manager.on_stream_over(
                        StreamMsgOverData(
                            node_id=self.id,
                            name=self.name,
                            msg=ret[output_key],
                            reasoning_content=reasoning_content,
                            unique_id=unique_id,
                            output_key=output_key,
                            citation_registry_items=citation_items,
                        )
                    )

        logger.debug("agent_over result={}", ret)
        if self._output_user:
            # Nonstream Mode, processing results
            for _k, v in ret.items():
                answer = v
                self.graph_state.save_context(content=answer, msg_sender="AI")

        return ret

    def parse_log(self, unique_id: str, result: dict) -> Any:
        ret = []
        index = 0
        for k, v in result.items():
            one_ret = [
                {"key": "system_prompt", "value": self._system_prompt_list[0], "type": "params"},
                {"key": "user_prompt", "value": self._user_prompt_list[index], "type": "params"},
            ]
            if self._batch_variable_list:
                one_ret.insert(
                    0, {"key": "batch_variable", "value": self._batch_variable_list[index], "type": "variable"}
                )

            # Handler Call Log
            one_ret.extend(self.parse_tool_log(self._tool_invoke_list[index]))
            one_ret.append({"key": f"{self.id}.{k}", "value": v, "type": "variable"})
            ret.append(one_ret)
            index += 1
        return ret

    def parse_tool_log(self, tool_invoke_list: list) -> list:
        ret = []
        tool_invoke_info = {}
        for one in tool_invoke_list:
            if one["run_id"] not in tool_invoke_info:
                tool_invoke_info[one["run_id"]] = {}
            if one["type"] == "start":
                tool_invoke_info[one["run_id"]].update({"name": one["name"], "input": one["input"]})
            elif one["type"] == "end":
                tool_invoke_info[one["run_id"]].update({"output": one["output"]})
            elif one["type"] == "error":
                tool_invoke_info[one["run_id"]].update({"output": f"Error: {one['error']}"})
        if tool_invoke_info:
            tool_logs = list(tool_invoke_info.values())
            tool_logs = self._dedupe_web_search_tool_logs(tool_logs)
            for one in tool_logs:
                # knowledge_retriever_tool belong into rag logic, not show in tool log
                if one["name"] == "knowledge_retriever_tool":
                    continue
                ret.append(
                    {
                        "key": one["name"],
                        "value": f"Tool Input:\n {one['input']}, Tool Output:\n {one['output']}",
                        "type": "tool",
                    }
                )
        return ret

    @staticmethod
    def _is_web_search_log(tool_log: dict) -> bool:
        name = tool_log.get("name")
        return name == "web_search" or name == "联网搜索"

    @staticmethod
    def _has_citation_key(output: Any) -> bool:
        return isinstance(output, str) and '"citation_key"' in output

    @classmethod
    def _dedupe_web_search_tool_logs(cls, tool_logs: list[dict]) -> list[dict]:
        web_search_indexes = [index for index, item in enumerate(tool_logs) if cls._is_web_search_log(item)]
        if len(web_search_indexes) <= 1:
            return tool_logs

        cited_indexes = [index for index in web_search_indexes if cls._has_citation_key(tool_logs[index].get("output"))]
        if not cited_indexes:
            return tool_logs

        keep_index = cited_indexes[-1]
        return [item for index, item in enumerate(tool_logs) if index == keep_index or index not in web_search_indexes]

    def _run_once(
        self,
        input_variable: str | None = None,
        unique_id: str | None = None,
        output_key: str | None = None,
        tool_invoke_list: list | None = None,
    ) -> (str, str, list[CitationRegistryItemSchema]):
        """
        params:
            input_variable: Input variables, if yesbatchthen you need to pass in a variablekey, otherwiseNone
            unique_id: Node Execute Uniqueid
            output_key: Output Variableskey
            tool_invoke_list: Tool Call Log
        return:
            0: Output results to user
            1: Process of model thinking
        """
        # Description is a variable that references a batch, The value of the variable needs to be replaced with the variable selected by the user
        special_variable = f"{self.id}.batch_variable"
        variable_map = {}
        for one in self._user_variables:
            if input_variable and one == special_variable:
                variable_map[one] = self.get_other_node_variable(input_variable)
                continue
            variable_map[one] = self.get_other_node_variable(one)
        user = self._user_prompt.format(variable_map)
        self._user_prompt_list.append(user)

        chat_history: list[BaseMessage] = []
        if self._chat_history_flag:
            chat_history = self._get_chat_history_messages()

        llm_callback = LLMNodeCallbackHandler(
            callback=self.callback_manager,
            unique_id=unique_id,
            node_id=self.id,
            node_name=self.name,
            output=self._output_user,
            output_key=output_key,
            tool_list=tool_invoke_list,
            cancel_llm_end=True,
        )
        config = RunnableConfig(callbacks=[llm_callback])
        human_message = HumanMessage(content=[{"type": "text", "text": user}])
        human_message = self.contact_file_into_prompt(human_message, self._image_prompt)
        chat_history.append(human_message)
        logger.debug(f"agent invoke chat_history: {chat_history}")
        self._reset_citation_registry_items()

        if self._agent_executor_type == "ReAct":
            result = self._agent.invoke(
                {
                    "input": chat_history[-1].content,
                    "chat_history": chat_history[:-1],
                },
                config=config,
            )
            output = result["agent_outcome"].return_values["output"]
            if isinstance(output, dict):
                output = next(iter(output.values()))
            round_messages = [human_message]
            round_messages.extend(_format_intermediate_steps(result.get("intermediate_steps", [])))
            round_messages.append(AIMessage(content=output))
            self._append_chat_history_messages(round_messages)
            return output, llm_callback.reasoning_content, self._collect_citation_registry_items()
        else:
            result = self._agent.invoke({"messages": chat_history}, config=config)
            result_messages = result["messages"]
            new_messages = [human_message]
            if len(result_messages) > len(chat_history):
                new_messages.extend(result_messages[len(chat_history) :])
            self._append_chat_history_messages(new_messages)
            return result_messages[-1].content, llm_callback.reasoning_content, self._collect_citation_registry_items()

    def _reset_citation_registry_items(self) -> None:
        for tool in self._citation_tools:
            tool.citation_registry_items = []

    def _collect_citation_registry_items(self) -> list[CitationRegistryItemSchema]:
        items: list[CitationRegistryItemSchema] = []
        for tool in self._citation_tools:
            items.extend(tool.citation_registry_items)
        return items
