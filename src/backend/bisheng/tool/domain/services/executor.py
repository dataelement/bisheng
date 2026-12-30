import copy
import functools
import hashlib
import json
from inspect import signature
from typing import Annotated, Any

from langchain_core.callbacks import CallbackManagerForToolRun, Callbacks
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ArgsSchema, BaseTool, StructuredTool
from pydantic import Field, SkipValidation

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum, StatusEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.telemetry.event_data_schema import ToolInvocationEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.logger import trace_id_var
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeDao
from bisheng.mcp_manage.langchain.tool import McpTool
from bisheng.mcp_manage.manager import ClientManager
from bisheng.permission.application.business_authorization import (
    check_business_action,
)
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.langchain.knowledge import KnowledgeRagTool
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType
from bisheng.tool.domain.services.openapi import OpenApiSchema
from bisheng.tool.domain.services.user_availability import (
    UserToolAvailabilityService,
    manages_availability,
    uses_account_availability,
)
from bisheng.utils.async_utils import run_async_safe
from bisheng_langchain.gpts.load_tools import load_tools
from bisheng_langchain.gpts.tools.api_tools.openapi import OpenApiTools
from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS, ImageGenerationError


class ToolInitializationError(RuntimeError):
    """Add a safe tool identity to an initialization failure."""

    def __init__(self, tool: GptsTools, cause: Exception):
        tool_id = getattr(tool, "id", None)
        tool_name = getattr(tool, "name", None) or getattr(tool, "tool_key", None) or "unknown"
        super().__init__(f'Tool "{tool_name}" (id={tool_id}) initialization failed: {type(cause).__name__}: {cause}')


def wrapper_tool(func):
    @functools.wraps(func)
    async def inner(*args, **kwargs):
        # Here you can add logic to record tool usage
        self: ToolExecutor = args[0]
        status = StatusEnum.SUCCESS
        try:
            return await func(*args, **kwargs)
        except Exception as e:
            status = StatusEnum.FAILED
            raise e
        finally:
            await telemetry_service.log_event(**self.get_invoke_log_data(status))

    return inner


def wrapper_tool_sync(func):
    @functools.wraps(func)
    def inner(*args, **kwargs):
        # Here you can add logic to record tool usage
        self: ToolExecutor = args[0]
        status = StatusEnum.SUCCESS
        try:
            return func(*args, **kwargs)
        except Exception as e:
            status = StatusEnum.FAILED
            raise e
        finally:
            # RecordTelemetryJournal
            telemetry_service.log_event_sync(**self.get_invoke_log_data(status))

    return inner


class ToolExecutor(BaseTool):
    # must provide fields for telemetry logging
    app_id: str = Field(..., description="Application Identifier")
    app_name: str = Field(..., description="Application Name")
    app_type: ApplicationTypeEnum = Field(..., description="Application Type")
    user_id: int = Field(..., description="Invoke User ID")

    # bisheng tool fields
    tool_id: int = Field(..., description="Tool ID")
    tool_is_preset: int = Field(..., description="kind of the Tool, api、mcp、preset")
    tool_name: str = Field(..., description="Tool Name")
    tool_key: str = Field(default="", description="Stable preset tool identity")
    tool_group_id: int = Field(default=0, description="Tool Group ID")
    tool_group_name: str | None = Field(default=None, description="Tool Group Name")
    tool_engine: str | None = Field(default=None, description="Optional preset tool engine identifier")
    # F006: False for Open API tools, skill dependencies and the deep-research code executor.
    # It skips only the personal switch; use permission is still checked on every call.
    require_personal_switch: bool = Field(default=True, description="Check the user's personal switch")

    # langchain tool fields
    name: str = Field(..., description="Tool Name for llm")
    description: str = Field(..., description="Tool Description for llm")
    args_schema: Annotated[ArgsSchema | None, SkipValidation()] = Field(default=None, description="The tool schema.")
    tool_instance: BaseTool = Field(..., description="Langchain Tool Instance")
    mcp_binding: str | None = Field(default=None, exclude=True, repr=False)
    # Per-run file authority. Never supplied by tool inputs or shared between agents.
    image_session: Any = Field(default=None, exclude=True, repr=False)

    @staticmethod
    async def _build_permission_user(
        user_id: int,
        tenant_id: int,
    ) -> UserPayload:
        from bisheng.utils.http_middleware import _check_is_global_super

        return UserPayload(
            user_id=user_id,
            user_name="",
            user_role=[],
            tenant_id=tenant_id,
            is_global_super=await _check_is_global_super(user_id),
        )

    @classmethod
    async def _ensure_use_permission_async(cls, tool_type: GptsToolsType, user_id: int) -> None:
        from bisheng.tool.domain.models.gpts_tools import assert_tool_ready

        assert_tool_ready(tool_type)
        if not tool_type.id or not tool_type.tenant_id:
            raise PermissionError("Permission denied: visible")
        login_user = await cls._build_permission_user(
            user_id,
            int(tool_type.tenant_id),
        )
        allowed = await check_business_action(
            login_user,
            resource_type="tool",
            resource_id=tool_type.id,
            action="visible",
        )
        if not allowed:
            raise PermissionError("Permission denied: visible")

    @classmethod
    def _ensure_use_permission_sync(cls, tool_type: GptsToolsType, user_id: int) -> None:
        run_async_safe(cls._ensure_use_permission_async(tool_type, user_id))

    @classmethod
    def init_by_tool_instance(
        cls,
        base_tool: BaseTool,
        tool: GptsTools,
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        tool_group_name: str | None = None,
        tool_engine: str | None = None,
        require_personal_switch: bool = True,
    ) -> BaseTool:
        return cls(
            name=base_tool.name,
            description=base_tool.description,
            args_schema=base_tool.args_schema,
            tool_instance=base_tool,
            app_id=app_id,
            app_name=app_name,
            app_type=app_type,
            user_id=user_id,
            tool_id=tool.id,
            tool_is_preset=tool.is_preset,
            tool_name=tool.name,
            tool_key=getattr(tool, "tool_key", ""),
            tool_group_id=getattr(tool, "type", 0) or 0,
            tool_group_name=tool_group_name,
            tool_engine=tool_engine,
            require_personal_switch=require_personal_switch,
        )

    @staticmethod
    def _coerce_preset_extra(raw) -> dict:
        """Turn a stored extra payload into a new dict (never the ORM object).

        deepcopy, not a JSON round trip: callers such as the task-mode code
        interpreter put runtime objects (E2B ``WriteEntry`` file lists) into the
        dict before it reaches here, and ``json.dumps`` rejects them.
        """
        if not raw:
            return {}
        if isinstance(raw, dict):
            return copy.deepcopy(raw)
        if isinstance(raw, str):
            loaded = json.loads(raw)
            return loaded if isinstance(loaded, dict) else {}
        return {}

    @staticmethod
    def parse_preset_extra(tool: GptsTools, tool_type: GptsToolsType | None) -> dict:
        """Preset-tool extra: tool row first, category extra only when the row is empty.

        Matches the built-in-tool config save path, which writes ``t_gpts_tools_type.extra``
        and NULLs ``t_gpts_tools.extra``. Callers must not stuff a placeholder dict onto
        ``tool.extra`` before this runs — a non-empty dict blocks the category fallback.
        """
        if tool.extra:
            return ToolExecutor._coerce_preset_extra(tool.extra)
        if tool_type is not None and tool_type.extra:
            return ToolExecutor._coerce_preset_extra(tool_type.extra)
        return {}

    @staticmethod
    def parse_preset_tool_params(tool: GptsTools, tool_type: GptsToolsType) -> dict:
        params = ToolExecutor.parse_preset_extra(tool, tool_type)
        if tool.tool_key == "bisheng_code_interpreter":
            return {"minio": settings.get_minio_conf().model_dump(), **params}
        return params

    @staticmethod
    def parse_api_tool_params(tool: GptsTools, tool_type: GptsToolsType, **kwargs) -> dict:
        """parse tool init params"""
        extra_json = json.loads(tool.extra) if tool.extra else {}
        extra_json.update(json.loads(tool_type.extra) if tool_type.extra else {})
        params = OpenApiSchema.parse_openapi_tool_params(
            tool.name,
            tool.desc,
            extra_json,
            tool_type.server_host,
            tool_type.auth_method,
            tool_type.auth_type,
            tool_type.api_key,
        )
        if "llm" in kwargs:
            kwargs.pop("llm")
        params.update(kwargs)
        return params

    @classmethod
    def _init_preset_tool(
        cls, tool: GptsTools, tool_type: GptsToolsType, *, image_user_id: int | None = None, **kwargs
    ) -> BaseTool:
        params = cls.parse_preset_tool_params(tool, tool_type)
        if tool.tool_key in IMAGE_TOOL_KEYS:
            params["upload_image"] = cls._image_uploader(image_user_id)
        if tool.tool_key == "web_search" and params.get("type") == "custom":
            from sqlmodel import select

            from bisheng.core.database import get_sync_db_session
            from bisheng.tool.domain.models.gpts_tools import WebSearchSecret
            from bisheng.tool.domain.services.web_search import SecretUnavailable, WebSearchCipher, _custom

            tenant = get_current_tenant_id()
            if (
                not tenant
                or tool_type.tenant_id != tenant
                or tool.tenant_id != tenant
                or tool.type != tool_type.id
                or tool.extra
                or tool.is_delete
                or tool_type.is_delete
                or tool.is_preset != ToolPresetType.PRESET.value
                or tool_type.is_preset != ToolPresetType.PRESET.value
            ):
                raise SecretUnavailable("Custom search configuration unavailable")
            custom = params.get("config", {}).get("custom")
            if not isinstance(custom, dict) or "api_key" in custom:
                raise SecretUnavailable("Custom search configuration unavailable")
            custom = _custom(custom)
            params["config"]["custom"] = custom
            auth = custom.get("operation", {}).get("auth", {})
            if auth.get("location") != "none":
                with get_sync_db_session() as session:
                    record = session.exec(
                        select(WebSearchSecret).where(
                            WebSearchSecret.tenant_id == tenant,
                            WebSearchSecret.category_id == tool_type.id,
                            WebSearchSecret.provider == "custom",
                        )
                    ).first()
                    if record is None:
                        raise SecretUnavailable("Custom search secret unavailable")
                    custom["api_key"] = WebSearchCipher.configured().decrypt(
                        record.key_id, record.ciphertext, tenant_id=tenant, category_id=tool_type.id
                    )
        tool_name_param = {tool.tool_key: params}
        tool_langchain = load_tools(tool_params=tool_name_param, **kwargs)
        if not tool_langchain:
            raise ValueError(f"Failed to load preset tool: {tool.tool_key}")
        return tool_langchain[0]

    @classmethod
    def _init_api_tool(
        cls, tool: GptsTools, tool_type: GptsToolsType, callbacks: Callbacks = None, **kwargs
    ) -> BaseTool:
        api_tool_factory = kwargs.pop("api_tool_factory", OpenApiTools.get_api_tool)
        tool_params = cls.parse_api_tool_params(tool, tool_type, **kwargs)
        tool = api_tool_factory(tool.tool_key, **tool_params)
        tool.callbacks = callbacks
        return tool

    @classmethod
    def _init_mcp_tool(cls, tool: GptsTools, tool_type: GptsToolsType, **kwargs) -> BaseTool:
        from bisheng.tool.domain.services.mcp_oauth import oauth_version

        input_schema = json.loads(tool.extra) if isinstance(tool.extra, str) else tool.extra
        if oauth_version(tool_type.openapi_schema):
            # Schema only. The executor resolves the employee and target again for each call.
            return StructuredTool(
                name=tool.tool_key, description=tool.desc or tool.name, args_schema=input_schema["inputSchema"]
            )
        mcp_client = ClientManager.sync_connect_mcp_from_json(tool_type.openapi_schema)
        return McpTool.get_mcp_tool(
            name=tool.tool_key,
            description=tool.desc,
            mcp_client=mcp_client,
            mcp_tool_name=tool.name,
            arg_schema=input_schema["inputSchema"],
            **kwargs,
        )

    @classmethod
    def _init_by_tool_and_type(
        cls,
        tool: GptsTools,
        tool_type: GptsToolsType,
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        require_personal_switch: bool = True,
        **kwargs,
    ) -> BaseTool:
        if tool.is_preset == ToolPresetType.PRESET.value:
            if tool.tool_key == "bisheng_knowledge_search":
                from bisheng.tool.domain.langchain.work_knowledge import WorkKnowledgeSearch

                tenant_id = get_current_tenant_id()
                if tenant_id is None:
                    raise PermissionError("Knowledge retrieval requires a tenant context.")
                tool_instance = WorkKnowledgeSearch(user_id=user_id, tenant_id=tenant_id)
            else:
                tool_instance = cls._init_preset_tool(tool, tool_type, image_user_id=user_id, **kwargs)
        elif tool.is_preset == ToolPresetType.API.value:
            tool_instance = cls._init_api_tool(tool, tool_type, **kwargs)
        elif tool.is_preset == ToolPresetType.MCP.value:
            tool_instance = cls._init_mcp_tool(tool, tool_type, **kwargs)
        else:
            raise ValueError(f"Unsupported tool preset type: {tool.is_preset}")
        executor = cls.init_by_tool_instance(
            base_tool=tool_instance,
            tool=tool,
            app_id=app_id,
            app_name=app_name,
            app_type=app_type,
            user_id=user_id,
            require_personal_switch=require_personal_switch,
        )
        if tool.is_preset == ToolPresetType.MCP.value:
            executor.mcp_binding = cls._mcp_binding(tool, tool_type)
        return executor

    @staticmethod
    def _mcp_binding(tool, group):
        return hashlib.sha256(
            json.dumps(
                [group.id, group.tenant_id, group.openapi_schema, tool.tool_key, tool.extra], sort_keys=True
            ).encode()
        ).hexdigest()

    async def _current_mcp_call(self, arguments, checked=None):
        from bisheng.tool.domain.services.mcp_oauth import McpOAuthError, oauth_version
        from bisheng.tool.domain.services.mcp_pending import personal_call

        tool, group = checked if checked is not None else await self._require_current_use()
        if (
            tool.is_preset != ToolPresetType.MCP.value
            or group.is_preset != ToolPresetType.MCP.value
            or self.mcp_binding != self._mcp_binding(tool, group)
        ):
            raise McpOAuthError("stale")
        if version := oauth_version(group.openapi_schema):
            return await personal_call(self, tool, version, arguments)
        return None

    @classmethod
    def _init_by_tool_and_type_with_context(
        cls,
        tool: GptsTools,
        tool_type: GptsToolsType,
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        require_personal_switch: bool = True,
        pre_checked: bool = False,
        **kwargs,
    ) -> BaseTool:
        if (
            require_personal_switch
            and not pre_checked
            and uses_account_availability(app_type)
            and manages_availability(tool)
        ):
            UserToolAvailabilityService(user_id).ensure_opened_sync(tool.id, tool_type)
        try:
            return cls._init_by_tool_and_type(
                tool=tool,
                tool_type=tool_type,
                app_id=app_id,
                app_name=app_name,
                app_type=app_type,
                user_id=user_id,
                require_personal_switch=require_personal_switch,
                **kwargs,
            )
        except ToolInitializationError:
            raise
        except Exception as exc:
            raise ToolInitializationError(tool, exc) from exc

    @classmethod
    async def init_by_tool_id(
        cls,
        tool_id: int | None = None,
        tool: GptsTools | None = None,
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        require_personal_switch: bool = True,
        **kwargs,
    ) -> BaseTool:
        if not tool_id and not tool:
            raise ValueError("Either tool_id or tool must be provided.")
        if not tool:
            tool = await GptsToolsDao.aget_one_tool(tool_id=tool_id)
            if not tool:
                raise ValueError(f"Tool with id {tool_id} not found.")
        tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
        if not tool_type:
            raise ValueError(f"Tool type with id {tool.type} not found.")
        await cls._ensure_use_permission_async(tool_type, user_id)
        return cls._init_by_tool_and_type_with_context(
            tool=tool,
            tool_type=tool_type,
            app_id=app_id,
            app_name=app_name,
            app_type=app_type,
            user_id=user_id,
            require_personal_switch=require_personal_switch,
            **kwargs,
        )

    @classmethod
    def _init_tools(
        cls,
        tools: list[GptsTools],
        tool_types_map: dict[int, GptsToolsType],
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        enforce_permission: bool = True,
        require_personal_switch: bool = True,
        **kwargs,
    ) -> list[BaseTool]:
        result = []
        check_switch = require_personal_switch and uses_account_availability(app_type)
        explicit = migrated = None
        if check_switch and any(manages_availability(tool) for tool in tools):
            # One read for the whole batch instead of one per tool.
            from bisheng.tool.domain.services.user_availability import usage_modes_migrated_sync

            availability = UserToolAvailabilityService(user_id)
            explicit = availability.explicit_states_sync()
            migrated = usage_modes_migrated_sync(get_current_tenant_id())
        for tool in tools:
            tool_type = tool_types_map.get(tool.type)
            if (
                explicit is not None
                and manages_availability(tool)
                and tool_type is not None
                and not availability.is_opened_sync(tool.id, tool_type, explicit, migrated)
            ):
                continue
            if not tool_type:
                raise ValueError(f"Tool type with id {tool.type} not found.")
            from bisheng.tool.domain.models.gpts_tools import assert_tool_ready

            assert_tool_ready(tool_type)
            if enforce_permission:
                cls._ensure_use_permission_sync(tool_type, user_id)
            result.append(
                cls._init_by_tool_and_type_with_context(
                    tool=tool,
                    tool_type=tool_type,
                    app_id=app_id,
                    app_name=app_name,
                    app_type=app_type,
                    user_id=user_id,
                    require_personal_switch=require_personal_switch,
                    pre_checked=True,
                    **kwargs,
                )
            )
        return result

    @classmethod
    async def init_by_tool_ids(
        cls,
        tool_ids: list[int],
        *,
        app_id: str,
        app_name: str,
        app_type: ApplicationTypeEnum,
        user_id: int,
        skip_unauthorized: bool = False,
        require_personal_switch: bool = True,
        **kwargs,
    ) -> list[BaseTool]:
        tools = await GptsToolsDao.aget_list_by_ids(tool_ids)
        tool_type_ids = [tool.type for tool in tools]
        tool_types = await GptsToolsDao.aget_all_tool_type(list(set(tool_type_ids)))
        tool_type_map = {tool_type.id: tool_type for tool_type in tool_types}
        allowed_tools = []
        for tool in tools:
            tool_type = tool_type_map.get(tool.type)
            if not tool_type:
                raise ValueError(f"Tool type with id {tool.type} not found.")
            try:
                await cls._ensure_use_permission_async(tool_type, user_id)
            except PermissionError:
                if skip_unauthorized:
                    continue
                raise
            allowed_tools.append(tool)

        return cls._init_tools(
            allowed_tools,
            tool_type_map,
            app_id=app_id,
            app_name=app_name,
            app_type=app_type,
            user_id=user_id,
            enforce_permission=False,
            require_personal_switch=require_personal_switch,
            **kwargs,
        )

    @classmethod
    def init_by_tool_ids_sync(
        cls, tool_ids: list[int], app_id: str, app_name: str, app_type: ApplicationTypeEnum, user_id: int, **kwargs
    ) -> list[BaseTool]:
        tools = GptsToolsDao.get_list_by_ids(tool_ids)
        tool_type_ids = [tool.type for tool in tools]
        tool_types = GptsToolsDao.get_all_tool_type(list(set(tool_type_ids)))
        tool_type_map = {tool_type.id: tool_type for tool_type in tool_types}

        return cls._init_tools(
            tools, tool_type_map, app_id=app_id, app_name=app_name, app_type=app_type, user_id=user_id, **kwargs
        )

    @classmethod
    def init_by_tool_id_sync(
        cls, tool_id: int, *, app_id: str, app_name: str, app_type: ApplicationTypeEnum, user_id: int, **kwargs
    ) -> BaseTool:
        tool = GptsToolsDao.get_one_tool(tool_id=tool_id)
        if not tool:
            raise ValueError(f"Tool with id {tool_id} not found.")
        tool_type = GptsToolsDao.get_one_tool_type(tool_type_id=tool.type)
        if not tool_type:
            raise ValueError(f"Tool type with id {tool.type} not found.")
        cls._ensure_use_permission_sync(tool_type, user_id)

        return cls._init_by_tool_and_type_with_context(
            tool=tool,
            tool_type=tool_type,
            app_id=app_id,
            app_name=app_name,
            app_type=app_type,
            user_id=user_id,
            **kwargs,
        )

    @classmethod
    def _init_knowledge_rag_tool(cls, knowledge: Knowledge, **kwargs) -> BaseTool:
        return KnowledgeRagTool.init_knowledge_rag_tool(
            name=f"knowledge_{knowledge.id}", description=f"{knowledge.name}:{knowledge.description}", **kwargs
        )

    @classmethod
    async def init_knowledge_tool(
        cls,
        invoke_user_id: int,
        knowledge_id: int,
        *,
        login_user: UserPayload | None = None,
        reference_session=None,
        **kwargs,
    ) -> BaseTool:
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id=knowledge_id)
        if not knowledge:
            raise ValueError(f"Knowledge with id {knowledge_id} not found.")
        vector_client = await KnowledgeRag.init_knowledge_milvus_vectorstore(
            invoke_user_id, knowledge, login_user=login_user, reference_session=reference_session
        )
        es_client = await KnowledgeRag.init_knowledge_es_vectorstore(
            knowledge, login_user=login_user, reference_session=reference_session
        )
        return cls._init_knowledge_rag_tool(
            knowledge=knowledge,
            vector_retriever=vector_client.as_retriever(),
            elastic_retriever=es_client.as_retriever(),
            **kwargs,
        )

    @classmethod
    def init_knowledge_tool_sync(cls, invoke_user_id: int, knowledge_id: int, **kwargs) -> BaseTool:
        knowledge = KnowledgeDao.query_by_id(knowledge_id=knowledge_id)
        if not knowledge:
            raise ValueError(f"Knowledge with id {knowledge_id} not found.")
        vector_client = KnowledgeRag.init_knowledge_milvus_vectorstore_sync(invoke_user_id, knowledge)
        es_client = KnowledgeRag.init_knowledge_es_vectorstore_sync(knowledge)
        return cls._init_knowledge_rag_tool(
            knowledge,
            vector_retriever=vector_client.as_retriever(),
            elastic_retriever=es_client.as_retriever(),
            **kwargs,
        )

    @classmethod
    def init_tmp_knowledge_tool_sync(cls, **kwargs) -> BaseTool:
        # F054: mark the tool as an ephemeral source so citation registration
        # skips it. A workflow input-node upload has no stable file identity to
        # trace back to (design §3 decision 6).
        kwargs.setdefault("ephemeral_source", True)
        return KnowledgeRagTool.init_knowledge_rag_tool(**kwargs)

    @staticmethod
    def _image_uploader(user_id: int | None):
        tenant_id = get_current_tenant_id()

        def upload(data: bytes, content_type: str) -> str:
            from bisheng.core.storage.chat_attachment import build_chat_object_name
            from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
            from bisheng.core.storage.tenant_storage import get_minio_prefix
            from bisheng.database.models.tenant import TenantDao

            if not tenant_id or not user_id:
                raise ImageGenerationError("Image storage requires a user and tenant context.")
            tenant = TenantDao.get_by_id(tenant_id)
            if tenant is None:
                raise ImageGenerationError("Image storage tenant is unavailable.")
            extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[content_type]
            object_name = get_minio_prefix(tenant_id, tenant.tenant_code) + build_chat_object_name(
                user_id, f"image.{extension}"
            )
            storage = get_minio_storage_sync()
            storage.put_object_sync(object_name=object_name, file=data, content_type=content_type)
            public_base_url = settings.open_api.public_base_url.rstrip("/")
            if public_base_url:
                # Keep the storage signature intact while exposing the frontend proxy to API clients.
                return public_base_url + storage.get_share_link_sync(object_name)
            return storage.get_share_link_sync(object_name, clear_host=False)

        return upload

    async def _current_image_tool(self):
        tool, group = await self._require_current_use()
        if (
            tool.tool_key not in IMAGE_TOOL_KEYS
            or tool.is_preset != ToolPresetType.PRESET.value
            or group.is_preset != ToolPresetType.PRESET.value
            or tool.tenant_id != group.tenant_id
            or tool.type != self.tool_group_id
        ):
            raise PermissionError("Image tool is unavailable")
        # Use a per-call instance: concurrent calls keep their configuration snapshot.
        return self._init_preset_tool(tool, group, image_user_id=self.user_id), group

    async def _invoke_image(self, instance, *args, **kwargs):
        if self.image_session is None:
            raise ImageGenerationError("当前入口不支持参考图，请升级或在支持文件的会话中重新选择。")
        return await self.image_session.execute(self, instance, *args, **kwargs)

    async def _require_current_use(self):
        tool = await GptsToolsDao.aget_one_tool(tool_id=self.tool_id)
        if tool is None or tool.is_delete:
            raise PermissionError("Tool is unavailable")
        group = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
        if group is None or group.is_delete:
            raise PermissionError("Tool is unavailable")
        await self._ensure_use_permission_async(group, self.user_id)
        return tool, group

    @wrapper_tool_sync
    def _run(
        self, *args: Any, config: RunnableConfig, run_manager: CallbackManagerForToolRun | None = None, **kwargs
    ) -> Any:
        from bisheng.dsh.domain.services import chat_credits
        from bisheng.dsh.domain.services.tool_billing import prepare_tool_billing, settle_tool_billing

        image_tool = self.tool_key in IMAGE_TOOL_KEYS and self.tool_is_preset == ToolPresetType.PRESET.value
        instance, group = run_async_safe(self._current_image_tool()) if image_tool else (self.tool_instance, None)
        resolved_group_id = getattr(self, "tool_group_id", 0)
        resolved_group_name = getattr(self, "tool_group_name", None)
        checked = None
        if uses_account_availability(self.app_type) and self.tool_id and self.tool_is_preset in (0, 1, 2):
            if not image_tool:
                checked = run_async_safe(self._require_current_use())
                if isinstance(checked, tuple) and len(checked) == 2:
                    t_obj, group = checked
                    resolved_group_id = getattr(t_obj, "type", resolved_group_id) or resolved_group_id
                    resolved_group_name = getattr(group, "name", resolved_group_name) or resolved_group_name
            if getattr(self, "require_personal_switch", True):
                UserToolAvailabilityService(self.user_id).ensure_opened_sync(self.tool_id, group)
        if image_tool and (self.image_session is not None or "image_refs" in kwargs):
            return run_async_safe(self._invoke_image(instance, *args, **kwargs), timeout=360)
        if self.tool_is_preset == ToolPresetType.MCP.value:
            result = run_async_safe(self._current_mcp_call(kwargs, checked), timeout=None)
            if result is not None:
                return result
        if signature(instance._run).parameters.get("config"):
            kwargs["config"] = config
        if signature(instance._run).parameters.get("run_manager"):
            kwargs["run_manager"] = run_manager
        mode_flag = chat_credits._call_mode()
        source_ctx = chat_credits.current_billing_source()
        source_override = source_ctx if (source_ctx[0] is not None or source_ctx[1] is not None) else None
        unbilled_flag = chat_credits.is_open_api_unbilled()
        prepared = run_async_safe(
            prepare_tool_billing(
                tool_id=self.tool_id,
                tool_key=self.tool_key,
                tool_group_id=resolved_group_id,
                tool_group_name=resolved_group_name,
                user_id=self.user_id,
                app_type=self.app_type,
                app_id=getattr(self, "app_id", None),
                engine=getattr(self, "tool_engine", None),
                mode_override=mode_flag,
                source_override=source_override,
                open_api_unbilled_override=unbilled_flag,
            )
        )
        call_result = "success"
        try:
            return instance._run(*args, **kwargs)
        except TimeoutError:
            call_result = "timeout"
            raise
        except Exception:
            call_result = "failed"
            raise
        finally:
            if prepared is not None:
                run_async_safe(settle_tool_billing(prepared, result=call_result))

    @wrapper_tool
    async def _arun(
        self, *args: Any, config: RunnableConfig, run_manager: CallbackManagerForToolRun | None = None, **kwargs
    ) -> Any:
        import asyncio

        from bisheng.dsh.domain.services.tool_billing import prepare_tool_billing, settle_tool_billing

        image_tool = self.tool_key in IMAGE_TOOL_KEYS and self.tool_is_preset == ToolPresetType.PRESET.value
        instance, group = await self._current_image_tool() if image_tool else (self.tool_instance, None)
        resolved_group_id = getattr(self, "tool_group_id", 0)
        resolved_group_name = getattr(self, "tool_group_name", None)
        checked = None
        if uses_account_availability(self.app_type) and self.tool_id and self.tool_is_preset in (0, 1, 2):
            if not image_tool:
                checked = await self._require_current_use()
                if isinstance(checked, tuple) and len(checked) == 2:
                    t_obj, group = checked
                    resolved_group_id = getattr(t_obj, "type", resolved_group_id) or resolved_group_id
                    resolved_group_name = getattr(group, "name", resolved_group_name) or resolved_group_name
            if getattr(self, "require_personal_switch", True):
                await UserToolAvailabilityService(self.user_id).ensure_opened(self.tool_id, group)
        if image_tool and (self.image_session is not None or "image_refs" in kwargs):
            return await self._invoke_image(instance, *args, **kwargs)
        if self.tool_is_preset == ToolPresetType.MCP.value:
            result = await self._current_mcp_call(kwargs, checked)
            if result is not None:
                return result
        if signature(instance._run).parameters.get("config"):
            kwargs["config"] = config
        if signature(instance._run).parameters.get("run_manager"):
            kwargs["run_manager"] = run_manager
        prepared = await prepare_tool_billing(
            tool_id=self.tool_id,
            tool_key=self.tool_key,
            tool_group_id=resolved_group_id,
            tool_group_name=resolved_group_name,
            user_id=self.user_id,
            app_type=self.app_type,
            app_id=getattr(self, "app_id", None),
            engine=getattr(self, "tool_engine", None),
        )
        call_result = "success"
        # Linsight resilience (F035): capture true failure before soft JSON conversion.
        try:
            if self.app_type == ApplicationTypeEnum.LINSIGHT:
                try:
                    return await instance._arun(*args, **kwargs)
                except asyncio.CancelledError:
                    call_result = "cancelled"
                    raise
                except TimeoutError:
                    call_result = "timeout"
                    raise
                except Exception as e:
                    call_result = "failed"
                    from loguru import logger as _logger

                    _logger.warning(f"linsight tool '{getattr(self, 'tool_name', self.tool_key)}' failed: {e}")
                    return json.dumps(
                        {
                            "状态": "失败",
                            "错误信息": FailureContextAdapter.safe_detail(e),
                            **({"failure_info": info} if (info := FailureContextAdapter.from_error(e)) else {}),
                        },
                        ensure_ascii=False,
                    )
            try:
                return await instance._arun(*args, **kwargs)
            except asyncio.CancelledError:
                call_result = "cancelled"
                raise
            except TimeoutError:
                call_result = "timeout"
                raise
            except Exception:
                call_result = "failed"
                raise
        finally:
            if prepared is not None:
                await asyncio.shield(settle_tool_billing(prepared, result=call_result))

    def __getattr__(self, item):
        return getattr(self.tool_instance, item)

    def get_invoke_log_data(self, status: StatusEnum):
        # RecordTelemetryJournal
        return {
            "user_id": self.user_id,
            "event_type": BaseTelemetryTypeEnum.TOOL_INVOKE,
            "trace_id": trace_id_var.get(),
            "event_data": ToolInvocationEventData(
                app_id=self.app_id,
                app_name=self.app_name,
                app_type=self.app_type,
                tool_id=self.tool_id,
                tool_name=self.tool_name,
                tool_type=self.tool_is_preset,
                status=status,
            ),
        }
