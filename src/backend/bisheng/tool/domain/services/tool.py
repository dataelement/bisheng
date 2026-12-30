import asyncio
import json
from dataclasses import replace
from hashlib import sha256
from time import perf_counter
from urllib.parse import urlsplit

from fastapi import Request
from loguru import logger
from pydantic import BaseModel, ConfigDict

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.errcode.permission import PermissionEnumerationIncompleteError
from bisheng.common.errcode.tool import (
    McpOAuthError,
    ToolDestinationDeniedError,
    ToolImageConfigError,
    ToolMcpSchemaError,
    ToolMcpStdioError,
    ToolSchemaDownloadError,
    ToolSchemaEmptyError,
    ToolSchemaParseError,
    ToolSchemaServerError,
    ToolTypeIsPresetError,
    ToolTypeNameError,
    ToolTypeNotExistsError,
    ToolTypeRepeatError,
)
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
from bisheng.mcp_manage.constant import McpClientType
from bisheng.mcp_manage.manager import ClientManager
from bisheng.permission.application.access import get_f048_resource_adapter, get_f048_runtime
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    require_business_action,
)
from bisheng.permission.application.identity import resolve_permission_actor
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType, GptsToolsTypeRead
from bisheng.tool.domain.services.openapi import OpenApiSchema
from bisheng.tool.domain.services.read_projection import (
    merge_masked_configuration,
    preserved_api_key,
    restore_masked_configuration,
    tool_read_view,
)
from bisheng.utils import get_request_ip, md5_hash
from bisheng.utils.mask_data import JsonFieldMasker

from .f048_tool_permission import ToolPermissionRecord
from .mcp_errors import mcp_error_code
from .mcp_oauth import oauth_version

_TOOL_VISIBLE_MAX_RESULTS = 5_000
# Knowledge retrieval: chosen by picking a knowledge space, never by a usage mode (F006 decision 7).
DEDICATED_ENTRY_TOOL_KEY = "bisheng_knowledge_search"
# Schema discovery is interactive; bound connection, initialization and listing together.
_MCP_SCHEMA_TIMEOUT_SECONDS = 30


def _flatten_mcp_error(exc: BaseException) -> str:
    """MCP SDK wraps transport failures in ExceptionGroup (BaseException, not Exception)."""
    nested = getattr(exc, "exceptions", None)
    if nested:
        parts = [_flatten_mcp_error(sub) for sub in nested]
        return "; ".join(part for part in parts if part) or str(exc)
    return str(exc).strip() or type(exc).__name__


def _image_service_origin(address: str):
    parsed = urlsplit(address)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


class ToolResourceAuthorizationPort:
    """Bind the F048 tool adapter to the resource registry."""

    def __init__(self, adapter) -> None:
        self._adapter = adapter

    async def resolve_permission_target(
        self,
        *,
        resource_id: str,
        actor,
        action: str,
    ):
        return await self._adapter.resolve_permission_target(
            resource_id=resource_id,
            actor=actor,
            action=action,
        )


class ToolServices(BaseModel):
    """Tool service class"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    request: Request | None = None
    login_user: UserPayload | None = None

    async def get_tool_list(
        self,
        is_preset: int | None = None,
        action: str = "visible",
        *,
        include_management: bool = False,
    ) -> list[GptsToolsTypeRead]:
        """Get a list of tools visible to users"""
        total_start = perf_counter()
        current_tid = get_current_tenant_id() or DEFAULT_TENANT_ID
        preset_filter = ToolPresetType(is_preset) if is_preset is not None else None
        permission_elapsed_ms = 0.0
        type_db_elapsed_ms = 0.0
        if action == "visible":
            if preset_filter == ToolPresetType.PRESET:
                candidate_count = 0
                type_db_start = perf_counter()
                all_tool_type = await GptsToolsDao.aget_tenant_tool_type(
                    current_tid,
                    include_preset=True,
                    is_preset=preset_filter,
                )
                type_db_elapsed_ms = (perf_counter() - type_db_start) * 1000
                permission_strategy = "preset_visible_all"
            else:
                permission_start = perf_counter()
                actor = await resolve_permission_actor(self.login_user)
                if actor.current_tenant_id != current_tid:
                    actor = replace(actor, tenant_id=current_tid)
                visible = await (await get_f048_runtime()).list_visible_objects(
                    actor,
                    resource_type="tool",
                    max_results=_TOOL_VISIBLE_MAX_RESULTS,
                )
                try:
                    candidate_ids = [int(resource_id) for resource_id in visible.object_ids]
                except (TypeError, ValueError) as exc:
                    raise PermissionEnumerationIncompleteError(
                        msg="Tool visibility enumeration returned a non-numeric resource ID",
                    ) from exc
                permission_elapsed_ms = (perf_counter() - permission_start) * 1000
                candidate_count = len(candidate_ids)
                type_db_start = perf_counter()
                all_tool_type = await GptsToolsDao.aget_tenant_tool_type(
                    current_tid,
                    include_preset=is_preset is None,
                    is_preset=preset_filter,
                    tool_type_ids=candidate_ids,
                    include_preset_without_id_filter=is_preset is None,
                )
                type_db_elapsed_ms = (perf_counter() - type_db_start) * 1000
                permission_strategy = "visible_ids_first"
        else:
            type_db_start = perf_counter()
            all_tool_type = await GptsToolsDao.aget_tenant_tool_type(
                current_tid,
                include_preset=is_preset is None,
                is_preset=preset_filter,
            )
            type_db_elapsed_ms = (perf_counter() - type_db_start) * 1000
            candidate_count = len(all_tool_type)
            permission_start = perf_counter()
            action_map = await batch_check_business_actions(
                self.login_user,
                resource_type="tool",
                resource_ids=(one.id for one in all_tool_type),
                actions=(action,),
            )
            all_tool_type = [one for one in all_tool_type if action in action_map.get(str(one.id), frozenset())]
            permission_elapsed_ms = (perf_counter() - permission_start) * 1000
            permission_strategy = "candidate_action_check"
        if action == "visible":
            action_map = await batch_check_business_actions(
                self.login_user,
                resource_type="tool",
                resource_ids=(one.id for one in all_tool_type),
                actions=("visible",),
            )
            all_tool_type = [one for one in all_tool_type if "visible" in action_map.get(str(one.id), ())]
        logger.debug(
            "[perf][tool.list.permission] user_id={} tenant_id={} is_preset={} action={} strategy={} "
            "candidates={} kept={} took_ms={:.2f}",
            self.login_user.user_id,
            current_tid,
            is_preset,
            action,
            permission_strategy,
            candidate_count,
            len(all_tool_type),
            permission_elapsed_ms,
        )
        logger.debug(
            "[perf][tool.list.dao] user_id={} tenant_id={} is_preset={} action={} phase=tool_types "
            "candidates={} rows={} took_ms={:.2f}",
            self.login_user.user_id,
            current_tid,
            is_preset,
            action,
            candidate_count,
            len(all_tool_type),
            type_db_elapsed_ms,
        )
        tool_type_id = [one.id for one in all_tool_type]
        res: list[GptsToolsTypeRead] = []
        tool_type_children = {}
        for one in all_tool_type:
            tool_type_children[one.id] = []
            res.append(GptsToolsTypeRead.model_validate(one))

        # Get the list of tools under the corresponding category
        children_db_start = perf_counter()
        tool_list = await GptsToolsDao.aget_list_by_type(tool_type_id)
        children_db_elapsed_ms = (perf_counter() - children_db_start) * 1000
        for one in tool_list:
            tool_type_children[one.type].append(one)

        # Include deleted children for identity: the visible-child query filters them out.
        preset_ids = [one.id for one in res if one.is_preset == ToolPresetType.PRESET.value]
        preset_child_keys = await GptsToolsDao.aget_preset_child_keys(preset_ids, current_tid)
        enrich_start = perf_counter()
        action_map = {}
        if include_management and action == "visible":
            action_map = await batch_check_business_actions(
                self.login_user,
                resource_type="tool",
                resource_ids=(one.id for one in res),
                actions=("edit", "delete", "manage_permission"),
            )
        for index, one in enumerate(res):
            one.children = tool_type_children.get(one.id, [])

            # Data desensitization
            keys = preset_child_keys.get(one.id, set())
            one.mask_sensitive_data(
                search_category=one.is_preset == ToolPresetType.PRESET.value and "web_search" in keys,
                ambiguous=one.is_preset == ToolPresetType.PRESET.value and not keys,
            )
            row_actions = action_map.get(str(one.id), ())
            if include_management and action == "visible":
                one.actions = sorted(a for a in row_actions if a in {"edit", "delete", "manage_permission"})
                one.write = "edit" in row_actions
                one.delete = "delete" in row_actions
            include_configuration = (
                include_management
                and action == "visible"
                and (self.login_user.is_global_super or "edit" in row_actions)
            )
            res[index] = tool_read_view(one, include_configuration=include_configuration)
        enrich_elapsed_ms = (perf_counter() - enrich_start) * 1000

        logger.debug(
            "[perf][tool.list.dao] user_id={} tenant_id={} is_preset={} action={} phase=children "
            "parent_ids={} rows={} took_ms={:.2f}",
            self.login_user.user_id,
            current_tid,
            is_preset,
            action,
            len(tool_type_id),
            len(tool_list),
            children_db_elapsed_ms,
        )

        logger.debug(
            "[perf][tool.list.total] user_id={} tenant_id={} is_preset={} action={} tool_types={} "
            "children={} permission_ms={:.2f} type_db_ms={:.2f} children_db_ms={:.2f} "
            "enrich_ms={:.2f} took_ms={:.2f}",
            self.login_user.user_id,
            current_tid,
            is_preset,
            action,
            len(res),
            len(tool_list),
            permission_elapsed_ms,
            type_db_elapsed_ms,
            children_db_elapsed_ms,
            enrich_elapsed_ms,
            (perf_counter() - total_start) * 1000,
        )
        return res

    async def get_edit_detail(self, tool_type_id: int) -> GptsToolsTypeRead:
        permissions = await batch_check_business_actions(
            self.login_user,
            resource_type="tool",
            resource_ids=(tool_type_id,),
            actions=("visible", "edit"),
        )
        if not {"visible", "edit"} <= permissions.get(str(tool_type_id), frozenset()):
            raise UnAuthorizedError()
        row = await GptsToolsDao.aget_one_tool_type(tool_type_id)
        if row is None or row.is_delete:
            raise NotFoundError()
        if row.tenant_id != (get_current_tenant_id() or DEFAULT_TENANT_ID):
            raise UnAuthorizedError()
        detail = GptsToolsTypeRead.model_validate(row)
        detail.children = list(await GptsToolsDao.aget_list_by_type([tool_type_id]))
        preset = row.is_preset == ToolPresetType.PRESET.value
        preset_keys = await GptsToolsDao.aget_preset_child_keys([tool_type_id], row.tenant_id) if preset else {}
        keys = preset_keys.get(tool_type_id, set())
        detail.mask_sensitive_data(search_category=preset and "web_search" in keys, ambiguous=preset and not keys)
        return tool_read_view(detail, include_configuration=True)

    async def add_tools(
        self,
        req: GptsToolsTypeRead,
        *,
        _publish=None,
    ) -> GptsToolsTypeRead:
        """Add custom tool."""
        if req.is_preset == ToolPresetType.PRESET.value:
            raise ToolTypeIsPresetError()
        if oauth_version(req.openapi_schema) and not _publish:
            raise McpOAuthError("denied")
        # Try to parse theopenapi schemaSee if it can be parsed normally, Save if not possible Do not allow to save
        if req.is_preset == ToolPresetType.API.value:
            await self.parse_openapi_schema("", req.openapi_schema)
        elif req.is_preset == ToolPresetType.MCP.value and not _publish:
            await self.parse_mcp_schema(req.openapi_schema)

        req.id = None
        # F006: the request body is copied into the row; only a tenant admin sets the usage mode.
        req.default_checked = 0
        req.auto_enabled = 0
        if req.name.__len__() > 1000 or req.name.__len__() == 0:
            raise ToolTypeNameError()
        # Determine if the category already exists
        tool_type = await GptsToolsDao.get_one_tool_type_by_name(self.login_user.user_id, req.name)
        if tool_type:
            raise ToolTypeRepeatError()
        req.user_id = self.login_user.user_id
        from bisheng.core.context.tenant import get_current_tenant_id

        req.tenant_id = get_current_tenant_id()
        if not req.tenant_id:
            raise UnAuthorizedError()

        for one in req.children:
            one.id = None
            one.tenant_id = req.tenant_id
            one.user_id = self.login_user.user_id
            one.is_delete = 0
            one.is_preset = req.is_preset

        tool_extra = {"api_location": req.api_location, "parameter_name": req.parameter_name}
        req.extra = json.dumps(tool_extra, ensure_ascii=False)
        # Add Tool Category and Corresponding Tools List
        if _publish:
            res = await GptsToolsDao.insert_tool_type(req, before_save=_publish)
        else:
            res = await GptsToolsDao.insert_tool_type(req)

        from bisheng.common.errcode.tool import ToolCreationPendingError
        from bisheng.tool.domain.repositories.creation_repository import CreationRepository

        try:
            await self.add_gpts_tools_hook(self.request, self.login_user, res)
        except Exception as exc:
            current = await CreationRepository.load(req.tenant_id, res.id)
            if current is not None and current.creation_state == "READY":
                raise
            logger.exception("Tool creation pending: tenant={} id={}", req.tenant_id, res.id)
            raise ToolCreationPendingError(resource_id=res.id) from exc
        await CreationRepository.ready(req.tenant_id, res.id)

        return res

    async def _is_tenant_admin(self) -> bool:
        """Same rule as ``UserPayload.get_tenant_admin_user``: the root tenant admits only global supers."""
        # Login already resolved the global-super flag; reuse it instead of another FGA/Redis read.
        if getattr(self.login_user, "is_global_super", False):
            return True
        tid = get_current_tenant_id()
        if tid is None or tid == DEFAULT_TENANT_ID:
            return False
        from bisheng.common.permission_identity import check_tenant_admin

        return bool(await check_tenant_admin(self.login_user.user_id, tid))

    async def with_usage_modes(self, rows: list[GptsToolsTypeRead]) -> list[dict]:
        """F006: list rows plus ``usage_mode`` and whether this user may change it."""
        from bisheng.tool.domain.services.user_availability import usage_mode_of

        admin = await self._is_tenant_admin()
        tid = get_current_tenant_id() or DEFAULT_TENANT_ID
        return [
            {
                **row.model_dump(),
                "usage_mode": usage_mode_of(row),
                "usage_mode_editable": admin
                and row.tenant_id == tid
                and not any(child.tool_key == DEDICATED_ENTRY_TOOL_KEY for child in row.children or []),
            }
            for row in rows
        ]

    async def set_usage_mode(self, tool_type_id: int, usage_mode: str) -> dict:
        """F006 AC-01/03/04/14. The caller has already passed ``get_tenant_admin_user``."""
        from bisheng.common.errcode.tool import ToolUsageModeMigratingError, ToolUsageModeReadOnlyError
        from bisheng.tool.domain.repositories.tool_usage_mode import ToolUsageModeRepository
        from bisheng.tool.domain.services.user_availability import ausage_modes_writable, usage_mode_of

        tid = get_current_tenant_id() or DEFAULT_TENANT_ID
        row = await GptsToolsDao.aget_one_tool_type(tool_type_id)
        if row is None or row.is_delete:
            raise ToolTypeNotExistsError()
        if row.tenant_id != tid:
            # A shared row's usage mode belongs to its owning tenant (decision 8).
            raise ToolUsageModeReadOnlyError()
        keys = (await GptsToolsDao.aget_preset_child_keys([row.id], tid)).get(row.id, set())
        if row.is_preset == ToolPresetType.PRESET.value and DEDICATED_ENTRY_TOOL_KEY in keys:
            raise ToolUsageModeReadOnlyError()
        if not await ausage_modes_writable(tid):
            raise ToolUsageModeMigratingError()
        updated = await ToolUsageModeRepository.aset(row.id, usage_mode)
        if updated is None:
            raise ToolUsageModeReadOnlyError()
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.database.models.audit_log import EventType, ObjectType, SystemId

        AuditLogService.record(
            operator_id=self.login_user.user_id,
            operator_name=self.login_user.user_name,
            system_id=SystemId.BUILD.value,
            event_type=EventType.UPDATE_TOOL.value,
            object_type=ObjectType.TOOL.value,
            object_id=str(updated.id),
            object_name=updated.name or "",
            ip_address=get_request_ip(self.request) if self.request else "",
            note=f"使用方式={usage_mode}",
        )
        return {
            "tool_type_id": updated.id,
            "usage_mode": usage_mode_of(updated),
            "default_checked": int(updated.default_checked),
            "auto_enabled": int(updated.auto_enabled),
        }

    @classmethod
    async def add_gpts_tools_hook(cls, request: Request, user: UserPayload, gpts_tool_type: GptsToolsTypeRead) -> bool:
        """After adding custom toolshookFunction"""
        adapter = await get_f048_resource_adapter("tool")
        await adapter.authorize_created(
            record=cls._new_permission_record(gpts_tool_type),
            actor=await resolve_permission_actor(user),
        )

        from bisheng.tool.domain.repositories.creation_repository import CreationRepository

        await CreationRepository.ready(gpts_tool_type.tenant_id, gpts_tool_type.id)
        from bisheng.api.services.audit_log import AuditLogService

        await asyncio.to_thread(AuditLogService.create_tool, user, get_request_ip(request), [], gpts_tool_type)
        return True

    async def require_preset_tool_edit(self, tool_type_id: int) -> GptsToolsType:
        """Validate the preset category before authorizing its concrete edit action."""
        tenant_id = get_current_tenant_id()
        tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id)
        if not tool_type or tool_type.is_preset != ToolPresetType.PRESET.value:
            raise NotFoundError()
        if tool_type.is_delete or tool_type.tenant_id != tenant_id:
            raise UnAuthorizedError()

        await require_business_action(
            self.login_user,
            resource_type="tool",
            resource_id=tool_type_id,
            action="edit",
        )
        return tool_type

    async def update_tool_config(self, tool_type_id: int, extra: dict) -> str:
        """Persist the merged configuration and return it unmasked for masking by the caller."""
        tool_type = await self.require_preset_tool_edit(tool_type_id)
        if tool_type.extra is None:
            tool_type.extra = "{}"

        json_masker = JsonFieldMasker()

        old_config = json.loads(tool_type.extra)
        if not isinstance(old_config, dict) or not isinstance(extra, dict):
            raise ValueError("Tool configuration must be an object")
        child_keys = await GptsToolsDao.aget_preset_child_keys([tool_type_id], tool_type.tenant_id)
        tool_keys = child_keys.get(tool_type_id, set())
        if "bisheng_code_interpreter" in tool_keys and "max_runtime_s" in extra:
            from bisheng.common.errcode.sandbox import SandboxRuntimeLimitError
            from bisheng_langchain.gpts.tools.code_interpreter.runtime_limit import valid_runtime_limit

            if not valid_runtime_limit(extra["max_runtime_s"]):
                raise SandboxRuntimeLimitError()
        if tool_keys & {"image_generation", "dalle_image_generator"}:
            from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationError, normalize_image_config

            if tool_type.is_delete or tool_type.tenant_id != get_current_tenant_id():
                raise UnAuthorizedError()
            try:
                if extra.get("provider") not in (None, "", "openai") or extra.get("azure_endpoint"):
                    raise ImageGenerationError("Unsupported image protocol")
                old_azure = old_config.get("azure_endpoint") or old_config.get("provider") == "azure"
                if old_azure and extra.get("provider") != "openai":
                    raise ImageGenerationError("Reconfigure the image service")
                merged = merge_masked_configuration(old_config, extra)
                candidate = {
                    key: merged[key]
                    for key in ("openai_api_base", "openai_api_key", "openai_proxy", "model")
                    if key in merged
                }
                normalized = normalize_image_config(candidate, legacy=bool(old_config) and not old_azure)
                old_origin = _image_service_origin(old_config.get("openai_api_base") or "https://api.openai.com/v1")
                new_origin = _image_service_origin(normalized["openai_api_base"])
                supplied_key = extra.get("openai_api_key")
                if (old_azure or old_origin != new_origin) and (
                    not supplied_key or json_masker.is_masked_value(supplied_key, "openai_api_key")
                ):
                    raise ImageGenerationError("Enter a key for the new image service")
                merge_extra = json.dumps(normalized, ensure_ascii=False)
            except (ImageGenerationError, ValueError, TypeError):
                raise ToolImageConfigError() from None
        else:
            merge_extra = json.dumps(merge_masked_configuration(old_config, extra), ensure_ascii=False)
        await GptsToolsDao.update_tools_extra(tool_type_id, merge_extra)
        return merge_extra

    @staticmethod
    async def load_openapi_schema(download_url: str | None, file_content: str | None, *, download=None):
        """Share content input and parsing while letting each caller select its download policy."""
        if download_url:
            if download is None:
                from bisheng.api.utils import get_url_content

                download = get_url_content
            try:
                file_content = await download(download_url)
            except Exception as exc:
                # URLs and transport exceptions can contain query credentials.
                logger.warning("Tool schema download failed ({})", type(exc).__name__)
                raise ToolSchemaDownloadError() from None
        if not file_content:
            raise ToolSchemaEmptyError()
        try:
            return OpenApiSchema.from_content(file_content), file_content
        except Exception:
            raise ToolSchemaParseError(exception=ValueError("Invalid OpenAPI document")) from None

    @staticmethod
    async def parse_openapi_schema(download_url: str, file_content: str) -> GptsToolsTypeRead:
        schema, file_content = await ToolServices.load_openapi_schema(download_url, file_content)
        #  analyzingopenapi schemaConvert to Helper Tool Format
        try:
            schema.parse_server()
            if not schema.default_server.startswith(("http", "https")):
                raise ToolSchemaServerError(data={"url": schema.default_server})
            tool_type = GptsToolsTypeRead(
                name=schema.title,
                description=schema.description,
                is_preset=ToolPresetType.API.value,
                server_host=schema.default_server,
                openapi_schema=file_content,
                api_location=schema.api_location,
                parameter_name=schema.parameter_name,
                auth_type=schema.auth_type,
                auth_method=schema.auth_method,
                children=[],
            )
            # Parsing to get all theapi
            schema.parse_paths()
            for one in schema.apis:
                tool_type.children.append(
                    GptsTools(
                        name=one["operationId"],
                        desc=one["description"],
                        tool_key=md5_hash(one["operationId"]),
                        is_preset=0,
                        is_delete=0,
                        api_params=one["parameters"],
                        extra=json.dumps(one, ensure_ascii=False),
                    )
                )
            return tool_type
        except BaseErrorCode as e:
            raise e
        except Exception as e:
            logger.exception(f"openapi schema parse error {e}")
            raise ToolSchemaParseError(exception=e)

    @staticmethod
    async def parse_mcp_schema(file_content: str) -> GptsToolsTypeRead:
        try:
            result = json.loads(file_content)
            mcp_servers = result["mcpServers"]
        except Exception as e:
            logger.exception(f"mcp tool schema parse error {e}")
            raise ToolMcpSchemaError(exception=e)
        tool_type = None
        for _key, value in mcp_servers.items():
            # analyzingmcpService Config
            tool_type = GptsToolsTypeRead(
                name=value.get("name", ""),
                server_host=value.get("url", ""),
                description=value.get("description", ""),
                is_preset=ToolPresetType.MCP.value,
                openapi_schema=file_content,
                children=[],
            )
            client_type, _ = ClientManager.parse_mcp_client_type(tool_type.openapi_schema)
            if client_type == McpClientType.STDIO.value:
                raise ToolMcpStdioError()
            try:
                async with asyncio.timeout(_MCP_SCHEMA_TIMEOUT_SECONDS):
                    client = await ClientManager.connect_mcp_from_json(result)
                    tools = await client.list_tools()
            except BaseErrorCode:
                raise
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt | SystemExit | asyncio.CancelledError):
                    raise
                logger.exception("mcp tool connect/list error")
                raise mcp_error_code(e)() from e

            for one in tools:
                tool_type.children.append(
                    GptsTools(
                        name=one.name,
                        desc=one.description,
                        tool_key=md5_hash(one.name),
                        is_preset=ToolPresetType.MCP.value,
                        api_params=ToolServices.convert_input_schema(one.inputSchema),
                        extra=one.model_dump_json(),
                    )
                )
            break
        if tool_type is None:
            raise ToolMcpSchemaError()

        return tool_type

    @classmethod
    async def _update_gpts_tools(
        cls, exist_tool_type: GptsToolsType, req: GptsToolsTypeRead, login_user=None, *, publish=None
    ) -> GptsToolsTypeRead:
        previous_schema = exist_tool_type.openapi_schema
        previous_version = oauth_version(previous_schema)
        personal = bool(previous_version or publish)
        same_target = (req.server_host or "") == (exist_tool_type.server_host or "")
        api_key = "" if personal else preserved_api_key(req.api_key, exist_tool_type.api_key, same_target=same_target)
        if api_key and exist_tool_type.is_preset == ToolPresetType.API.value:
            # The executor appends each operation path directly to server_host.
            for child in req.children:
                try:
                    operation = json.loads(child.extra) if isinstance(child.extra, str) else child.extra
                except ValueError:
                    raise ToolDestinationDeniedError() from None
                path = operation.get("path") if isinstance(operation, dict) else None
                if not isinstance(path, str) or not path.startswith("/"):
                    raise ToolDestinationDeniedError()

        exist_tool_type.name = req.name
        exist_tool_type.logo = req.logo
        exist_tool_type.description = req.description
        exist_tool_type.server_host = req.server_host
        exist_tool_type.auth_method = req.auth_method
        exist_tool_type.api_key = api_key
        exist_tool_type.auth_type = req.auth_type
        exist_tool_type.openapi_schema = req.openapi_schema
        tool_extra = {"api_location": req.api_location, "parameter_name": req.parameter_name}
        exist_tool_type.extra = json.dumps(tool_extra, ensure_ascii=False)

        children_map = {}
        for one in req.children:
            children_map[one.name] = one

        # Get old under this categoryAPIVertical
        from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope

        with tenant_execution_scope(int(exist_tool_type.tenant_id)), strict_tenant_filter():
            old_tool_list = await GptsToolsDao.aget_list_by_type([exist_tool_type.id])
        # List of tools that need to be removed
        delete_tool_id_list = []
        # List of tools that need to be updated
        update_tool_list = []
        for one in old_tool_list:
            # Explain this tool Removal required
            if children_map.get(one.name) is None:
                delete_tool_id_list.append(one.id)
            else:
                # Explain that this tool needs to be updated
                new_tool_info = children_map.pop(one.name)
                one.name = new_tool_info.name
                one.desc = new_tool_info.desc
                one.extra = (
                    new_tool_info.extra
                    if personal
                    else restore_masked_configuration(new_tool_info.extra, one.extra, same_target=same_target)
                )
                one.api_params = new_tool_info.api_params
                update_tool_list.append(one)

        add_children = []
        for one in children_map.values():
            one.id = None
            one.user_id = exist_tool_type.user_id
            one.tenant_id = exist_tool_type.tenant_id
            one.is_preset = exist_tool_type.is_preset
            one.is_delete = 0
            add_children.append(one)

        deleted = [row for row in old_tool_list if row.id in delete_tool_id_list]
        owner_delta = len(add_children) - sum(row.user_id == exist_tool_type.user_id for row in deleted)
        tenant_delta = len(add_children) - len(deleted)
        await cls._assert_tool_delta_quota(exist_tool_type, max(owner_delta, 0), max(tenant_delta, 0), login_user)

        async def update_catalog(db, group_id):
            from bisheng.tool.domain.repositories.mcp_oauth import McpOAuthRepository

            await McpOAuthRepository.lock_catalog(
                db, exist_tool_type.tenant_id, group_id, previous_schema, previous_version
            )
            if publish:
                await publish(db, group_id)

        hooks = {"before_save": update_catalog} if exist_tool_type.is_preset == ToolPresetType.MCP.value else {}
        await GptsToolsDao.update_tool_type(
            exist_tool_type, delete_tool_id_list, add_children, update_tool_list, **hooks
        )

        with tenant_execution_scope(int(exist_tool_type.tenant_id)), strict_tenant_filter():
            children = await GptsToolsDao.aget_list_by_type([exist_tool_type.id])
        return GptsToolsTypeRead(**exist_tool_type.model_dump(), children=children)

    @staticmethod
    async def _assert_tool_delta_quota(parent, owner_delta, tenant_delta, login_user=None):
        if owner_delta == 0 or parent.is_preset == ToolPresetType.PRESET.value:
            return
        from bisheng.common.errcode.tenant_quota import QuotaResponsibilityChangedError, QuotaUsageUnavailableError
        from bisheng.role.application.effective_roles import load_effective_roles
        from bisheng.role.domain.services.quota_service import QuotaService

        if not parent.user_id or not parent.tenant_id:
            raise QuotaUsageUnavailableError()
        policy = await load_effective_roles(parent.user_id)
        if policy.is_identity_admin:
            return
        if policy.home_tenant_id != parent.tenant_id:
            raise QuotaResponsibilityChangedError()
        await QuotaService.check_quota(
            parent.user_id, "tool", parent.tenant_id, login_user, delta=owner_delta, tenant_delta=tenant_delta
        )

    async def update_tools(
        self,
        req: GptsToolsTypeRead,
        *,
        confirm_auth_change: bool = False,
        expected_oauth_version: str | None = None,
        _publish=None,
    ) -> GptsToolsTypeRead:
        """
        Updating tool categories, including updating tool category names and deletions, adding tool categoryAPI
        """
        exist_tool_type = await GptsToolsDao.aget_one_tool_type(req.id)
        if not exist_tool_type:
            raise ToolTypeNotExistsError()
        if exist_tool_type.is_preset == ToolPresetType.PRESET.value:
            child_keys = await GptsToolsDao.aget_preset_child_keys([exist_tool_type.id], exist_tool_type.tenant_id)
            keys = child_keys.get(exist_tool_type.id, set())
            if not keys or "web_search" in keys:
                raise ToolTypeIsPresetError()
        if req.name.__len__() > 1000 or req.name.__len__() == 0:
            raise ToolTypeNameError()

        #  Determine if the tool category name is a duplicate
        tool_type = await GptsToolsDao.get_one_tool_type_by_name(self.login_user.user_id, req.name)
        if tool_type and tool_type.id != exist_tool_type.id:
            raise ToolTypeRepeatError()
        await require_business_action(
            self.login_user,
            resource_type="tool",
            resource_id=exist_tool_type.id,
            action="edit",
        )

        current_version = oauth_version(exist_tool_type.openapi_schema)
        if not _publish:
            if oauth_version(req.openapi_schema):
                raise McpOAuthError("denied")
            if current_version and (not confirm_auth_change or req.is_preset != ToolPresetType.MCP.value):
                raise McpOAuthError("confirm")
            if current_version != expected_oauth_version:
                raise McpOAuthError("stale")

        # Restore response masks only after authorizing the saved resource, and
        # before discovery so a masked MCP header is never sent as a credential.
        req = req.model_copy(deep=True)
        if not _publish and not current_version:
            req.openapi_schema = restore_masked_configuration(
                req.openapi_schema,
                exist_tool_type.openapi_schema,
                same_target=(req.server_host or "") == (exist_tool_type.server_host or ""),
            )
        if req.is_preset == ToolPresetType.API.value:
            await self.parse_openapi_schema("", req.openapi_schema)
        elif req.is_preset == ToolPresetType.MCP.value and not _publish:
            await self.parse_mcp_schema(req.openapi_schema)
        res = await self._update_gpts_tools(exist_tool_type, req, self.login_user, publish=_publish)
        await self.update_tool_hook(self.request, self.login_user, exist_tool_type)
        return tool_read_view(res, include_configuration=True)

    @classmethod
    async def update_tool_hook(cls, request: Request, user: UserPayload, exist_tool_type):
        # F008: removed GroupResourceDao for audit (AC-08)
        from bisheng.api.services.audit_log import AuditLogService

        await asyncio.to_thread(AuditLogService.update_tool, user, get_request_ip(request), [], exist_tool_type)

    async def delete_tools(self, tool_type_id: int) -> bool:
        """Delete Tool Category"""
        exist_tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id)
        if not exist_tool_type:
            return True
        if exist_tool_type.is_preset == ToolPresetType.PRESET.value:
            raise ToolTypeIsPresetError()
        await require_business_action(
            self.login_user,
            resource_type="tool",
            resource_id=exist_tool_type.id,
            action="delete",
        )
        adapter = await get_f048_resource_adapter("tool")
        record = await adapter.load_permission_record(resource_id=str(exist_tool_type.id))
        if record is None:
            raise ToolTypeNotExistsError()
        await adapter.project_delete(
            record=record,
            actor=await resolve_permission_actor(self.login_user),
        )

        await GptsToolsDao.delete_tool_type(tool_type_id, tenant_id=exist_tool_type.tenant_id)
        await adapter.cleanup_deleted(record=record, actor=await resolve_permission_actor(self.login_user))
        await self.delete_tool_hook(self.request, self.login_user, exist_tool_type)
        return True

    @classmethod
    async def delete_tool_hook(cls, request, user: UserPayload, gpts_tool_type) -> bool:
        """After deleting the customizerhookFunction"""
        logger.info(f"delete_gpts_tool_hook id: {gpts_tool_type.id}, user: {user.user_id}")

        from bisheng.api.services.audit_log import AuditLogService

        await asyncio.to_thread(AuditLogService.delete_tool, user, get_request_ip(request), [], gpts_tool_type)
        return True

    @classmethod
    async def resume_creation(cls, resource_id, login_user):
        from bisheng.common.errcode.permission import PermissionInvalidResourceError
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.permission.application.creation_recovery import resume_created_permission
        from bisheng.permission.domain.schemas import VerifiedPermissionTarget
        from bisheng.role.application.effective_roles import load_effective_roles
        from bisheng.tool.domain.repositories.creation_repository import CreationRepository
        from bisheng.user.domain.services.auth import LoginUser

        tenant_id = get_current_tenant_id()
        row = await CreationRepository.load(tenant_id, resource_id)
        policy = await load_effective_roles(login_user.user_id)
        if (
            row is None
            or row.user_id != login_user.user_id
            or (policy.home_tenant_id != tenant_id and not policy.is_identity_admin)
        ):
            raise PermissionInvalidResourceError()
        if row.creation_state == "READY":
            return row
        if not policy.is_identity_admin:
            await LoginUser.assert_effective_web_menu_contains(login_user.user_id, "tool")
        fresh_user = await LoginUser.init_login_user(login_user.user_id, login_user.user_name)
        actor = await resolve_permission_actor(fresh_user)
        await resume_created_permission(
            actor=actor,
            target=VerifiedPermissionTarget(
                tenant_id=tenant_id,
                resource_type="tool",
                resource_id=str(row.id),
                resource_version=0,
                context_version=cls._new_permission_record(row).context_version,
            ),
            owner_user_id=row.user_id,
        )
        await CreationRepository.ready(tenant_id, row.id)
        return await CreationRepository.load(tenant_id, row.id)

    @staticmethod
    def _new_permission_record(
        tool_type: GptsToolsType | GptsToolsTypeRead,
    ) -> ToolPermissionRecord:
        preset = tool_type.is_preset == ToolPresetType.PRESET.value
        context_version = sha256(
            (f"tool|{tool_type.id}|{tool_type.tenant_id}|{tool_type.user_id}|{tool_type.is_preset}").encode()
        ).hexdigest()
        return ToolPermissionRecord(
            tenant_id=int(tool_type.tenant_id or 0),
            resource_id=str(tool_type.id),
            status="ACTIVE",
            owner_user_id=tool_type.user_id,
            permission_version=0,
            context_version=context_version,
            preset=preset,
        )

    async def refresh_all_mcp(self) -> list[dict[str, str | int]]:
        """return mcp server error msg"""
        # get user all mcp tool
        tool_types = await GptsToolsDao.aget_user_tool_type(self.login_user.user_id, is_preset=ToolPresetType.MCP)
        if not tool_types:
            return []

        tools = await GptsToolsDao.aget_list_by_type(tool_type_ids=[one.id for one in tool_types])
        tools_map = {}
        for one in tools:
            if one.type not in tools_map:
                tools_map[one.type] = []
            tools_map[one.type].append(one)
        error_name = []
        for one in tool_types:
            try:
                await require_business_action(
                    self.login_user,
                    resource_type="tool",
                    resource_id=one.id,
                    action="edit",
                )
                await self.refresh_mcp_tools(one, tools_map.get(one.id, []))
            except Exception as error:
                logger.exception(f"{one.name} tool refresh failed")
                error_name.append({"name": one.name, "code": mcp_error_code(error).Code})
        return error_name

    async def refresh_mcp_tools(self, tool_type: GptsToolsType, old_tools: list[GptsTools]):
        """refresh mcp tools"""
        if oauth_version(tool_type.openapi_schema):
            return
        # 1. get all new tools
        # Instantiatemcpservice object, getting a list of tools
        client = await ClientManager.connect_mcp_from_json(tool_type.openapi_schema)
        tools = await client.list_tools()
        children = []
        for one in tools:
            children.append(
                GptsTools(
                    name=one.name,
                    desc=one.description,
                    is_preset=ToolPresetType.MCP.value,
                    api_params=self.convert_input_schema(one.inputSchema),
                    extra=one.model_dump_json(),
                    type=tool_type.id,
                )
            )

        req = GptsToolsTypeRead(**tool_type.model_dump(), children=children)
        await self._update_gpts_tools(tool_type, req)

    @classmethod
    def convert_input_schema(cls, input_schema: dict):
        """TukarmcpInput parameters for the tool Formatting for custom tools"""
        required = input_schema.get("required", [])
        properties = input_schema.get("properties", {})
        res = []
        for filed, field_info in properties.items():
            res.append(
                {
                    "in": "query",
                    "name": filed,
                    "description": field_info.get("description"),
                    "required": filed in required,
                    "schema": {
                        "type": field_info.get("type"),
                    },
                }
            )
        return res

    @classmethod
    async def get_linsight_tools(cls) -> list[GptsToolsTypeRead]:
        return [
            GptsToolsTypeRead(
                id=100000,
                name="知识库和知识空间检索",
                description="检索知识空间的内容",
                children=[
                    GptsTools(
                        id=100001,
                        name="知识库和知识空间检索",
                        desc="检索知识空间的内容。",
                        tool_key="search_knowledge_bases",
                    )
                ],
            ),
            # Legacy "文件操作" group (list_files / read_text_file / add_text_to_file
            # / ...) removed: task mode runs on deepagents, whose FilesystemMiddleware
            # provides ls/read_file/write_file/edit_file transparently. They are not
            # user-configurable, so they no longer belong in the advertised tree.
        ]
