import itertools
import json
from hashlib import sha256
from types import SimpleNamespace
from typing import Any

from fastapi import BackgroundTasks, Request
from langchain_core.messages import AIMessage, HumanMessage
from loguru import logger
from sqlmodel import col, select

from bisheng.api.v1.schemas import (
    KnowledgeSpaceConfig,
    LinsightConfig,
    SubscriptionConfig,
    ToolConfig,
    WorkstationConfig,
    WSPrompt,
)
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge import KnowledgeTypeNotSupportedError
from bisheng.common.models.config import Config, ConfigDao, ConfigKeyEnum
from bisheng.common.services.base import BaseService
from bisheng.common.services.config_service import settings
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.core.context.tenant import (
    DEFAULT_TENANT_ID,
    bypass_tenant_filter,
    get_current_tenant_id,
    strict_tenant_filter,
)
from bisheng.core.database import get_async_db_session
from bisheng.core.vectorstore.multi_retriever import MultiRetriever
from bisheng.database.constants import MessageCategory
from bisheng.database.models.flow import Flow
from bisheng.database.models.message import ChatMessageDao
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.knowledge_permission_service import KnowledgePermissionService
from bisheng.llm.domain.schemas import WorkbenchModelConfig
from bisheng.llm.domain.services import LLMService
from bisheng.permission.application.access import get_f048_runtime
from bisheng.permission.application.system_resource_reconcile import (
    SYSTEM_RESOURCE_BOOTSTRAP_OPERATOR_ID,
    SystemOwnedResourceSpec,
    reconcile_system_owned_resources,
)
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType
from bisheng.tool.domain.services.f048_tool_permission import SYSTEM_TOOL_ACTIONS
from bisheng.workstation.domain.schemas.chat import UseKnowledgeBaseParam

from ..models import TenantWorkstationConfigDao

# F002 AC-16: the tags asked for (or the pinned tag) cover no file this user may search.
NO_SCOPED_FILES_ERROR = "No searchable files carry the requested tags in this knowledge base"


class WorkStationService(BaseService):
    _TENANT_KEYS = {
        ConfigKeyEnum.WORKSTATION.value,
        ConfigKeyEnum.WORKSTATION_LINSIGHT.value,
        ConfigKeyEnum.WORKSTATION_SUBSCRIPTION.value,
        ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE.value,
    }

    @classmethod
    def _multi_tenant_enabled(cls) -> bool:
        return bool(getattr(getattr(settings, "multi_tenant", None), "enabled", False))

    @classmethod
    def _current_tenant_id(cls) -> int:
        return get_current_tenant_id() or DEFAULT_TENANT_ID

    @classmethod
    def _serialize_json(cls, value: Any) -> str:
        return json.dumps(value, ensure_ascii=True)

    @classmethod
    def _make_envelope(
        cls,
        data: Any,
        inherited_from_root: bool,
        source_tenant_id: int,
        has_override: bool,
    ) -> dict:
        if hasattr(data, "model_dump"):
            payload = data.model_dump(exclude_unset=True)
        else:
            payload = data
        return {
            "data": payload,
            "inherited_from_root": inherited_from_root,
            "source_tenant_id": source_tenant_id,
            "has_override": has_override,
        }

    @classmethod
    def _apply_workbench_models(
        cls,
        config: WorkstationConfig | None,
        workbench_config: WorkbenchModelConfig | None,
    ) -> WorkstationConfig | None:
        models = getattr(workbench_config, "models", None)
        if config is None:
            if models is None:
                return None
            return WorkstationConfig(models=models)
        if models is not None:
            config.models = models
        return config

    # Builtin tools pre-selected (and pre-checked) on a fresh install: the two the
    # daily chat + linsight task mode are expected to work with out of the box.
    # (tool_key, display-name fallback, description fallback) — the fallbacks are
    # only used when the parent tool type row cannot be read.
    _DEFAULT_DAILY_TOOL_KEYS: tuple[tuple[str, str, str], ...] = (
        ("web_search", "联网搜索", "Search the internet for real-time information"),
        ("bisheng_code_interpreter", "代码执行器", "通过执行代码完成图表绘制、文件处理等编程类操作"),
    )

    @classmethod
    def _lookup_builtin_tool(cls, tool_key: str) -> GptsTools | None:
        """Read one builtin tool row within the current tenant, or None."""
        try:
            with strict_tenant_filter():
                return GptsToolsDao.get_tool_by_tool_key(tool_key)
        except Exception:
            # Best-effort: a missing/unreadable builtin row only means this tool is
            # absent from the default config; the config itself must still build.
            logger.warning("default daily config: builtin tool lookup failed for tool_key={}", tool_key)
            return None

    @classmethod
    async def _abuild_default_daily_config(cls) -> WorkstationConfig:
        """Return the historical daily-chat defaults when no workstation config exists."""
        current_tenant_id = cls._current_tenant_id()

        tool_rows = {tool_key: cls._lookup_builtin_tool(tool_key) for tool_key, _, _ in cls._DEFAULT_DAILY_TOOL_KEYS}

        # A child tenant may not have had the root builtin tools copied over yet.
        # Copy once (idempotent) and re-read only the misses.
        if (
            any(row is None for row in tool_rows.values())
            and cls._multi_tenant_enabled()
            and current_tenant_id != DEFAULT_TENANT_ID
        ):
            try:
                await cls.acopy_root_builtin_tools_to_tenant(current_tenant_id)
            except Exception:
                # Best-effort: without the copy the affected tools simply stay out
                # of the default config (same degradation as a lookup miss).
                logger.warning(
                    "default daily config: copying root builtin tools to tenant={} failed", current_tenant_id
                )
            else:
                for tool_key in [key for key, row in tool_rows.items() if row is None]:
                    tool_rows[tool_key] = cls._lookup_builtin_tool(tool_key)

        tools = []
        for tool_key, fallback_name, fallback_desc in cls._DEFAULT_DAILY_TOOL_KEYS:
            tool_db = tool_rows.get(tool_key)
            if tool_db is None:
                continue
            parent = None
            try:
                parent_types = GptsToolsDao.get_all_tool_type([tool_db.type])
                parent = parent_types[0] if parent_types else None
            except Exception:
                # Best-effort: fall back to the hardcoded display name/description.
                logger.warning("default daily config: tool type lookup failed for tool_key={}", tool_key)
            tools.append(
                ToolConfig(
                    id=tool_db.type,
                    name=parent.name if parent else fallback_name,
                    is_preset=parent.is_preset if parent else 1,
                    description=parent.description if parent else fallback_desc,
                    default_checked=True,
                    children=[
                        {
                            "id": tool_db.id,
                            "name": tool_db.name,
                            "tool_key": tool_db.tool_key,
                            "desc": tool_db.desc,
                        }
                    ],
                )
            )

        return WorkstationConfig(
            knowledgeBase=WSPrompt(enabled=True, prompt=""),
            fileUpload=WSPrompt(enabled=True, prompt=""),
            webSearch=WSPrompt(enabled=True, prompt=""),
            # F035 (v2.6): the client Add-Skill entry ships on for a fresh install
            # (admins can still turn it off); legacy configs without the field keep
            # their historical default-off state, see the frontend merge.
            skillEntry=WSPrompt(enabled=True, prompt=""),
            tools=tools or None,
            orgKbs=[],
        )

    @classmethod
    def update_config(
        cls,
        request: Request,
        login_user: UserPayload,
        data: WorkstationConfig,
    ) -> WorkstationConfig:
        """Update workstation default configuration."""
        config = ConfigDao.get_config(ConfigKeyEnum.WORKSTATION)
        stored = cls._stored_payload(config.value) if config else None
        data = data.model_copy(update={"appCenterMenuDisplayName": (stored or {}).get("appCenterMenuDisplayName", "")})
        if config:
            config.value = data.model_dump_json()
        else:
            config = Config(key=ConfigKeyEnum.WORKSTATION.value, value=json.dumps(data.dict()))
        ConfigDao.insert_config(config)
        return data

    @classmethod
    async def _aresolve_tenant_config(
        cls,
        key: ConfigKeyEnum,
    ) -> tuple[str | None, bool, int, bool]:
        if not cls._multi_tenant_enabled():
            legacy = await ConfigDao.aget_config(key)
            return (
                legacy.value if legacy and legacy.value else None,
                False,
                DEFAULT_TENANT_ID,
                bool(legacy and legacy.value),
            )
        return await TenantWorkstationConfigDao.aresolve(cls._current_tenant_id(), key.value)

    @classmethod
    def _resolve_tenant_config(
        cls,
        key: ConfigKeyEnum,
    ) -> tuple[str | None, bool, int, bool]:
        if not cls._multi_tenant_enabled():
            legacy = ConfigDao.get_config(key)
            return (
                legacy.value if legacy and legacy.value else None,
                False,
                DEFAULT_TENANT_ID,
                bool(legacy and legacy.value),
            )
        return TenantWorkstationConfigDao.resolve(cls._current_tenant_id(), key.value)

    @classmethod
    async def _aupsert_tenant_config(cls, key: ConfigKeyEnum, payload: str) -> None:
        if not cls._multi_tenant_enabled():
            await ConfigDao.insert_or_update_config(key.value, value=payload)
            return
        await TenantWorkstationConfigDao.aupsert(cls._current_tenant_id(), key.value, payload)

    @classmethod
    def _read_tool_rows(cls, tool_type_ids: list) -> tuple[dict, dict]:
        """Read the parent types + their children for ``tool_type_ids``."""
        tool_type_info = GptsToolsDao.get_all_tool_type(tool_type_ids)
        exists_tool_type = {tool.id: tool for tool in tool_type_info}
        tool_info = GptsToolsDao.get_list_by_type(list(exists_tool_type.keys()))
        return exists_tool_type, {tool.id: tool for tool in tool_info}

    @classmethod
    def sync_tool_info(cls, tools: list[dict]) -> list[dict]:
        """Synchronize tool metadata from persistent storage.

        Tools the lookup cannot find are dropped — that is how an admin's
        deletion propagates into saved configs. But "not found" is also what a
        narrowed visible-tenant IN-list produces for the config owner's own
        rows, and the caller cannot tell the two apart: the config page
        round-trips what it is shown, so a filtered read would persist as a
        cleared tool pool. When anything fails to resolve, re-read pinned to the
        tenant that owns the config (``strict_tenant_filter`` narrows to
        ``tenant_id = current`` — it never widens) before believing the drop.
        """
        if not tools:
            return []
        normalized_tools = [cls._to_plain_dict(tool) for tool in tools]
        tool_type_ids = [tool.get("id") for tool in normalized_tools if tool]
        exists_tool_type, exists_tool_info = cls._read_tool_rows(tool_type_ids)

        missing = [tid for tid in tool_type_ids if tid not in exists_tool_type]
        if missing:
            with strict_tenant_filter():
                strict_type, strict_info = cls._read_tool_rows(tool_type_ids)
            # Keep whichever read resolved more; a genuine deletion resolves
            # neither way and still drops out below.
            if len(strict_type) > len(exists_tool_type):
                logger.warning(
                    "workstation config tool sync: {} of {} tool group(s) unresolved under the request's "
                    "tenant filter, recovered {} with a strict re-read (tenant={})",
                    len(missing),
                    len(tool_type_ids),
                    len(strict_type) - len(exists_tool_type),
                    cls._current_tenant_id(),
                )
                exists_tool_type, exists_tool_info = strict_type, strict_info

        new_tools = []
        for tool in normalized_tools:
            if not tool:
                continue
            new_tool = exists_tool_type.get(tool.get("id"))
            if not new_tool:
                continue
            tool["name"] = new_tool.name
            tool["description"] = new_tool.description
            new_children = []
            for item in tool.get("children", []):
                item = cls._to_plain_dict(item)
                if not item:
                    continue
                child = exists_tool_info.get(item.get("id"))
                if not child:
                    continue
                item["name"] = child.name
                item["description"] = child.desc
                item["tool_key"] = child.tool_key
                new_children.append(item)
            tool["children"] = new_children
            new_tools.append(tool)
        return new_tools

    @classmethod
    def _group_tool_rows(cls, tool_rows: list[GptsTools], type_rows: list[GptsToolsType]) -> list[dict]:
        type_map = {row.id: row for row in type_rows}
        grouped: dict[int, dict] = {}
        order: list[int] = []
        for row in tool_rows:
            parent = type_map.get(row.type)
            if parent is None:
                continue
            if parent.id not in grouped:
                grouped[parent.id] = {
                    "id": parent.id,
                    "name": parent.name,
                    "is_preset": parent.is_preset,
                    "description": parent.description,
                    "default_checked": False,
                    "auto_enabled": False,
                    "children": [],
                }
                order.append(parent.id)
            grouped[parent.id]["children"].append(
                {
                    "id": row.id,
                    "name": row.name,
                    "tool_key": row.tool_key,
                    "desc": row.desc,
                }
            )
        return [grouped[type_id] for type_id in order]

    @classmethod
    def _to_plain_dict(cls, value: Any) -> dict:
        if isinstance(value, dict):
            return value
        if hasattr(value, "model_dump"):
            return value.model_dump(exclude_unset=True)
        return {}

    @classmethod
    async def _ahydrate_tools_from_source_tenant(
        cls,
        tools: list | None,
        source_tenant_id: int,
    ) -> list[dict]:
        if not tools:
            return []
        source_child_ids: list[int] = []
        for group in tools:
            group = cls._to_plain_dict(group)
            if not group:
                continue
            for child in group.get("children", []) or []:
                child = cls._to_plain_dict(child)
                if not child:
                    continue
                child_id = child.get("id")
                if child_id:
                    source_child_ids.append(int(child_id))
        if not source_child_ids:
            return tools

        with bypass_tenant_filter():
            async with get_async_db_session() as session:
                source_tool_rows = (
                    await session.exec(
                        select(GptsTools).where(
                            GptsTools.tenant_id == source_tenant_id,
                            col(GptsTools.id).in_(source_child_ids),
                            GptsTools.is_delete == 0,
                        )
                    )
                ).all()
                type_ids = list({row.type for row in source_tool_rows if row.type is not None})
                source_type_rows: list[GptsToolsType] = []
                if type_ids:
                    source_type_rows = (
                        await session.exec(
                            select(GptsToolsType).where(
                                GptsToolsType.tenant_id == source_tenant_id,
                                col(GptsToolsType.id).in_(type_ids),
                                GptsToolsType.is_delete == 0,
                            )
                        )
                    ).all()

        tool_by_id = {row.id: row for row in source_tool_rows}
        type_by_id = {row.id: row for row in source_type_rows}
        hydrated: list[dict] = []
        for group in tools:
            group = cls._to_plain_dict(group)
            if not group:
                continue
            group_children: list[dict] = []
            parent_row = type_by_id.get(group.get("id"))
            for child in group.get("children", []) or []:
                child = cls._to_plain_dict(child)
                if not child:
                    continue
                child_row = tool_by_id.get(child.get("id"))
                if child_row is not None:
                    group_children.append(
                        {
                            "id": child_row.id,
                            "name": child_row.name,
                            "tool_key": child_row.tool_key,
                            "desc": child_row.desc,
                        }
                    )
                    if parent_row is None:
                        parent_row = type_by_id.get(child_row.type)
                    continue
                if child.get("tool_key"):
                    group_children.append(child)
            if not group_children:
                continue
            hydrated.append(
                {
                    "id": parent_row.id if parent_row else group.get("id"),
                    "name": parent_row.name if parent_row else group.get("name", ""),
                    "is_preset": parent_row.is_preset if parent_row else group.get("is_preset"),
                    "description": parent_row.description if parent_row else group.get("description"),
                    "default_checked": bool(group.get("default_checked")),
                    "auto_enabled": bool(group.get("auto_enabled")),
                    "children": group_children,
                }
            )
        return hydrated

    @classmethod
    async def _aproject_tools_for_current_tenant(
        cls,
        tools: list | None,
        source_tenant_id: int = DEFAULT_TENANT_ID,
    ) -> list[dict]:
        if not tools:
            return []
        current_tenant_id = cls._current_tenant_id()
        tools = await cls._ahydrate_tools_from_source_tenant(tools, source_tenant_id)
        raw_children: list[dict] = []
        for group in tools:
            group = cls._to_plain_dict(group)
            if not group:
                continue
            default_checked = bool(group.get("default_checked"))
            auto_enabled = bool(group.get("auto_enabled"))
            for child in group.get("children", []) or []:
                child = cls._to_plain_dict(child)
                if not child:
                    continue
                raw_children.append(
                    {
                        "tool_key": child.get("tool_key"),
                        "default_checked": default_checked,
                        "auto_enabled": auto_enabled,
                    }
                )
        tool_keys = [item["tool_key"] for item in raw_children if item.get("tool_key")]
        if not tool_keys:
            return []

        async def _load_rows() -> tuple[list[GptsTools], list[GptsToolsType]]:
            with strict_tenant_filter():
                async with get_async_db_session() as session:
                    rows = await session.exec(
                        select(GptsTools).where(
                            col(GptsTools.tool_key).in_(tool_keys),
                            GptsTools.is_delete == 0,
                        )
                    )
                    loaded_tool_rows = rows.all()
                    type_ids = list({row.type for row in loaded_tool_rows if row.type is not None})
                    loaded_type_rows: list[GptsToolsType] = []
                    if type_ids:
                        loaded_type_rows = (
                            await session.exec(
                                select(GptsToolsType).where(
                                    col(GptsToolsType.id).in_(type_ids),
                                    GptsToolsType.is_delete == 0,
                                )
                            )
                        ).all()
            return loaded_tool_rows, loaded_type_rows

        tool_rows, type_rows = await _load_rows()
        if current_tenant_id != DEFAULT_TENANT_ID:
            existing_keys = {row.tool_key for row in tool_rows}
            if any(key not in existing_keys for key in tool_keys):
                await cls.acopy_root_builtin_tools_to_tenant(current_tenant_id)
                tool_rows, type_rows = await _load_rows()
        tool_by_key = {row.tool_key: row for row in tool_rows}
        projected_rows: list[GptsTools] = []
        default_checked_types: set[int] = set()
        auto_enabled_types: set[int] = set()
        seen_tool_ids: set[int] = set()
        for item in raw_children:
            row = tool_by_key.get(item.get("tool_key"))
            if row is None or row.id in seen_tool_ids:
                continue
            seen_tool_ids.add(row.id)
            projected_rows.append(row)
            if item.get("default_checked"):
                default_checked_types.add(row.type)
            if item.get("auto_enabled"):
                auto_enabled_types.add(row.type)
        grouped = cls._group_tool_rows(projected_rows, type_rows)
        for group in grouped:
            if group["id"] in auto_enabled_types:
                group["auto_enabled"] = True
            elif group["id"] in default_checked_types:
                group["default_checked"] = True
        return grouped

    @classmethod
    async def _afilter_org_kbs_for_current_tenant(cls, org_kbs: list | None) -> list[dict]:
        if not org_kbs:
            return []
        normalized_items = [cls._to_plain_dict(item) for item in org_kbs]
        desired_ids = [int(item.get("id")) for item in normalized_items if item and item.get("id")]
        if not desired_ids:
            return []
        with strict_tenant_filter():
            rows = await KnowledgeDao.aget_list_by_ids(desired_ids)
        keep_ids = {row.id for row in rows}
        return [item for item in normalized_items if item and item.get("id") in keep_ids]

    @classmethod
    async def _afilter_recommended_apps_for_current_tenant(
        cls,
        recommended_apps: list[str] | None,
    ) -> list[str]:
        if not recommended_apps:
            return []
        with strict_tenant_filter():
            async with get_async_db_session() as session:
                rows = await session.exec(
                    select(Flow.id).where(Flow.is_delete == 0).where(col(Flow.id).in_(recommended_apps))
                )
                existing_ids = rows.all()
        normalized: list[str] = []
        for row in existing_ids:
            normalized.append(row[0] if isinstance(row, tuple) else row)
        keep = set(normalized)
        return [app_id for app_id in recommended_apps if app_id in keep]

    @classmethod
    async def afilter_tools_by_use_permission(
        cls,
        tools: list[dict] | None,
        login_user: UserPayload,
    ) -> list[dict]:
        """Drop the tool groups this user is not allowed to use.

        The workbench tool list is curated by an admin, but a tool still carries
        its own resource permission (and often its own credentials), so a user
        should not be offered one they cannot run: ``ToolExecutor`` refuses the
        call at request time, which without this filter shows up as a tool that
        is selectable but silently fails.

        Groups are checked by their tool-type id, the same resource the tool
        management page checks. A group with no id cannot be verified, so it is
        dropped rather than offered — the projection always carries one, and a
        shape that does not is worth seeing in the log.
        """
        from bisheng.permission.application.business_authorization import batch_check_business_actions

        if not tools:
            return []

        identified = [group for group in tools if group.get("id") is not None]
        if len(identified) != len(tools):
            logger.warning(
                "[workstation.tools] dropped {} tool group(s) without an id while filtering by visibility permission",
                len(tools) - len(identified),
            )
        if not identified:
            return []

        action_map = await batch_check_business_actions(
            login_user,
            resource_type="tool",
            resource_ids=[group["id"] for group in identified],
            actions=("visible",),
        )
        return [group for group in identified if "visible" in action_map.get(str(group["id"]), frozenset())]

    @classmethod
    async def afilter_org_kbs_by_visible_permission(
        cls,
        org_kbs: list[dict] | None,
        login_user: UserPayload,
    ) -> list[dict]:
        """Keep configured organization knowledge bases visible to this user.

        The public workstation config exposes knowledge-base metadata and seeds
        the client's default selection. That presentation boundary intentionally
        checks ``visible``; retrieval continues to enforce the stricter runtime
        action independently.
        """
        from bisheng.permission.application.business_authorization import batch_check_business_actions

        if not org_kbs:
            return []

        normalized = [cls._to_plain_dict(item) for item in org_kbs]
        identified = [item for item in normalized if item and item.get("id") is not None]
        if len(identified) != len(normalized):
            logger.warning(
                "[workstation.org_kbs] dropped {} configured knowledge base(s) without an id",
                len(normalized) - len(identified),
            )
        if not identified:
            return []

        from bisheng.knowledge.domain.repositories.knowledge_compatibility_repository import (
            KnowledgeCompatibilityRepository,
        )

        # Since the 3.1 knowledge merge an admin configures knowledge spaces here.
        # A space is checked as ``knowledge_space``; checked as ``knowledge_library``
        # it resolves to nothing and every non-admin lost it. Group the ids by their
        # actual type, as the HTTP permission endpoints do. Unknown ids drop out.
        ids = [int(item["id"]) for item in identified if str(item["id"]).isdecimal()]
        actual_types = await KnowledgeCompatibilityRepository().aresource_types(ids)
        by_type: dict[str, list[int]] = {}
        for resource_id in ids:
            if resource_id in actual_types:
                by_type.setdefault(actual_types[resource_id], []).append(resource_id)
        visible: set[str] = set()
        for resource_type, resource_ids in by_type.items():
            action_map = await batch_check_business_actions(
                login_user,
                resource_type=resource_type,
                resource_ids=resource_ids,
                actions=("visible",),
            )
            visible.update(key for key, actions in action_map.items() if "visible" in actions)
        return [item for item in identified if str(item["id"]) in visible]

    @classmethod
    async def _aproject_daily_config_for_current_tenant(
        cls,
        config: WorkstationConfig | None,
        source_tenant_id: int = DEFAULT_TENANT_ID,
    ) -> WorkstationConfig | None:
        if config is None:
            return None
        updates = {
            "tools": await cls._aproject_tools_for_current_tenant(config.tools, source_tenant_id),
            "orgKbs": await cls._afilter_org_kbs_for_current_tenant(config.orgKbs),
            "recommendedApps": await cls._afilter_recommended_apps_for_current_tenant(config.recommendedApps),
        }
        return config.model_copy(update=updates)

    @classmethod
    async def _aproject_linsight_config_for_current_tenant(
        cls,
        config: LinsightConfig | None,
        source_tenant_id: int = DEFAULT_TENANT_ID,
    ) -> LinsightConfig | None:
        if config is None:
            return None
        tools = await cls._aproject_tools_for_current_tenant(config.tools, source_tenant_id)
        return config.model_copy(update={"tools": tools})

    @classmethod
    async def _aproject_subscription_config_for_current_tenant(
        cls,
        config: SubscriptionConfig | None,
    ) -> SubscriptionConfig | None:
        return config

    @classmethod
    async def _aproject_knowledge_space_config_for_current_tenant(
        cls,
        config: KnowledgeSpaceConfig | None,
    ) -> KnowledgeSpaceConfig | None:
        return config

    @staticmethod
    def _upgrade_legacy_org_kbs(org_kbs: Any) -> Any:
        """Read a pre-F005-revision ``orgKbs`` list in the new shape (design decision 9).

        Before the revision an item carried ``default_checked``; now every configured
        knowledge base is preselected and ``show_in_composer`` decides only its tag.
        Every save since then writes the key on each item, so a list where no item has
        it was saved before the upgrade: keep only the items that were default-checked,
        and show them in the composer.
        """
        if not isinstance(org_kbs, list):
            return org_kbs
        items = [item for item in org_kbs if isinstance(item, dict)]
        if any("show_in_composer" in item for item in items):
            return org_kbs
        return [{**item, "show_in_composer": True} for item in items if item.get("default_checked") is True]

    @classmethod
    def parse_config(cls, config: Any) -> WorkstationConfig | None:
        if not config:
            return None
        raw = json.loads(config.value)

        # Rollout from beta1 flat-leaf shape -> hierarchical LinSight shape:
        # flat entries carry `tool_key`; group them under their parent type_id
        # so Pydantic can load them into the new schema without data loss.
        raw_tools = raw.get("tools")
        if isinstance(raw_tools, list) and any(isinstance(t, dict) and "tool_key" in t for t in raw_tools):
            try:
                type_ids = list({t.get("type_id") for t in raw_tools if isinstance(t, dict) and t.get("type_id")})
                parents = {p.id: p for p in GptsToolsDao.get_all_tool_type(type_ids)} if type_ids else {}
                grouped: dict = {}
                order: list = []
                for t in raw_tools:
                    if not isinstance(t, dict):
                        continue
                    parent_id = t.get("type_id") or t.get("id")
                    if parent_id not in grouped:
                        parent = parents.get(parent_id)
                        grouped[parent_id] = {
                            "id": parent_id,
                            "name": parent.name if parent else t.get("name", ""),
                            "is_preset": parent.is_preset if parent else None,
                            "description": parent.description if parent else t.get("description"),
                            "default_checked": bool(t.get("default_checked")),
                            "children": [],
                        }
                        order.append(parent_id)
                    # Prefer default_checked=True if any legacy leaf had it on.
                    if t.get("default_checked"):
                        grouped[parent_id]["default_checked"] = True
                    grouped[parent_id]["children"].append(
                        {
                            "id": t.get("id"),
                            "name": t.get("name"),
                            "tool_key": t.get("tool_key"),
                            "desc": t.get("description") or t.get("desc"),
                        }
                    )
                raw["tools"] = [grouped[pid] for pid in order]
            except Exception:
                # Best-effort; fall through and let Pydantic drop unknown keys.
                pass

        raw["orgKbs"] = cls._upgrade_legacy_org_kbs(raw.get("orgKbs"))
        ret = WorkstationConfig(**raw)

        # Platform default: the built-in web_search tool must always appear in
        # `tools`. Fresh configs (tools is None) get it auto-seeded with
        # default_checked=True. Legacy rollout migrates from webSearch.enabled:
        # if admin had explicitly turned it off, preserve that by seeding with
        # default_checked=False instead of silently flipping it back on.
        if ret.tools is None:
            try:
                with strict_tenant_filter():
                    web_search_db = GptsToolsDao.get_tool_by_tool_key("web_search")
                    if web_search_db:
                        parent_types = GptsToolsDao.get_all_tool_type([web_search_db.type])
                        parent = parent_types[0] if parent_types else None
                        legacy_disabled = ret.webSearch is not None and not ret.webSearch.enabled
                        ret.tools = [
                            ToolConfig(
                                id=web_search_db.type,
                                name=parent.name if parent else "联网搜索",
                                is_preset=parent.is_preset if parent else 1,
                                description=parent.description
                                if parent
                                else "Search the internet for real-time information",
                                default_checked=not legacy_disabled,
                                children=[
                                    {
                                        "id": web_search_db.id,
                                        "name": web_search_db.name,
                                        "tool_key": web_search_db.tool_key,
                                        "desc": web_search_db.desc,
                                    }
                                ],
                            )
                        ]
            except Exception:
                # Best-effort migration; absence of the tool shouldn't break config load.
                pass
        if ret.orgKbs is None:
            ret.orgKbs = []

        if ret.assistantIcon and ret.assistantIcon.relative_path:
            ret.assistantIcon.image = cls.get_logo_share_link(ret.assistantIcon.relative_path)
        if ret.sidebarIcon and ret.sidebarIcon.relative_path:
            ret.sidebarIcon.image = cls.get_logo_share_link(ret.sidebarIcon.relative_path)
        return ret

    @classmethod
    def get_config(cls) -> WorkstationConfig | None:
        """Get the default workstation configuration."""
        value, _, _, _ = cls._resolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        config = type("TenantConfigValue", (), {"value": value}) if value else None
        ret = cls.parse_config(config)
        return cls._apply_workbench_models(ret, LLMService.get_workbench_llm_candidates_sync())

    @classmethod
    async def aget_config(cls) -> WorkstationConfig | None:
        """Get the default workstation configuration asynchronously."""
        value, inherited, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        config = type("TenantConfigValue", (), {"value": value}) if value else None
        ret = cls.parse_config(config)
        if ret is None:
            ret = await cls._abuild_default_daily_config()
        if ret and not inherited:
            ret.tools = cls.sync_tool_info(ret.tools)
        if inherited:
            ret = await cls._aproject_daily_config_for_current_tenant(ret, DEFAULT_TENANT_ID)
        return cls._apply_workbench_models(ret, await LLMService.get_workbench_llm_candidates())

    @classmethod
    async def get_navigation_names(cls) -> dict[str, str]:
        """Resolve only menu display names in the current management scope."""
        names = {}
        for module, key, field in (
            ("knowledge_space", ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE, "menu_display_name"),
            ("subscription", ConfigKeyEnum.WORKSTATION_SUBSCRIPTION, "menu_display_name"),
            ("apps", ConfigKeyEnum.WORKSTATION, "appCenterMenuDisplayName"),
        ):
            value, _, _, _ = await cls._aresolve_tenant_config(key)
            raw = cls._stored_payload(value) or {}
            name = raw.get(field)
            if isinstance(name, str) and name.strip():
                names[module] = name.strip()
        return names

    @classmethod
    async def get_navigation_config(cls) -> dict:
        """Read branding without resolving tools, knowledge or model policies."""
        value, _, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        raw = json.loads(value) if value else {}
        icon = WorkstationConfig(assistantIcon=raw.get("assistantIcon")).assistantIcon
        if icon and icon.relative_path:
            icon.image = cls.get_logo_share_link(icon.relative_path)
        return {"assistantIcon": icon.model_dump() if icon else None}

    @classmethod
    async def get_daily_chat_config(
        cls, *, for_picker: bool = False, include_models: bool = True
    ) -> WorkstationConfig | None:
        """Get the default workstation configuration for daily chat."""
        value, inherited, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        config = type("TenantConfigValue", (), {"value": value}) if value else None
        ret = cls.parse_config(config)
        if ret is None:
            ret = await cls._abuild_default_daily_config()
        if ret and not inherited:
            ret.tools = cls.sync_tool_info(ret.tools)
        if inherited:
            ret = await cls._aproject_daily_config_for_current_tenant(ret, DEFAULT_TENANT_ID)
        if not include_models:
            return ret
        workbench_config = await (
            LLMService.get_workbench_llm_for_picker() if for_picker else LLMService.get_workbench_llm_candidates()
        )
        return cls._apply_workbench_models(ret, workbench_config)

    @classmethod
    async def get_open_api_daily_config(cls, login_user: UserPayload) -> dict[str, list]:
        """Models and tool whitelist for the Open API (F006 decision 6).

        ``tools`` is every tool group the caller may use, not the workbench configuration and not the
        caller's personal switches; knowledge retrieval is a dedicated entry and is left out. Each group
        carries its ``usage_mode`` and all its non-deleted tools.
        """
        from bisheng.dsh.domain.services.model_catalog import user_workbench_models
        from bisheng.tool.domain.services.tool import DEDICATED_ENTRY_TOOL_KEY, ToolServices
        from bisheng.tool.domain.services.user_availability import usage_mode_of

        tools = []
        for group in await ToolServices(login_user=login_user).get_tool_list(
            action="visible", include_management=False
        ):
            children = [tool for tool in group.children or [] if not tool.is_delete]
            if not children or any(tool.tool_key == DEDICATED_ENTRY_TOOL_KEY for tool in children):
                continue
            tools.append(
                {
                    "id": group.id,
                    "name": group.name,
                    "description": group.description,
                    "is_preset": group.is_preset,
                    "usage_mode": usage_mode_of(group),
                    "children": [
                        {"id": tool.id, "name": tool.name, "tool_key": tool.tool_key, "desc": tool.desc}
                        for tool in children
                    ],
                }
            )
        # Same list chat completion validates against: online models this user may see.
        models = await user_workbench_models(login_user.user_id)
        return {
            "models": [model.model_dump(mode="json") for model in models],
            "tools": tools,
        }

    @classmethod
    async def update_daily_chat_config(cls, data: WorkstationConfig) -> WorkstationConfig:
        """Update the default workstation configuration for daily chat.

        F006 decision 16: the admin page no longer edits ``tools``. The stored list is kept as it is,
        because the upgrade backfill (and a rolled-back old build) still reads it. A tenant without its
        own row stores the list it resolved to so far, so one save changes neither the upgrade plan nor
        the old composer: an inherited child its projection of the root's list (the root's ids name the
        root's rows, not the child's copies) and the root's raw ``webSearch``; a never-saved tenant the
        built-in default list.
        """
        payload = data.model_copy(update={"models": None}).model_dump(mode="json")
        value, inherited, source_tenant_id, has_override = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        stored = cls._stored_payload(value)
        # An older workbench form may still send this field. Only published
        # navigation can override the legacy name; never accept it from the form.
        payload["appCenterMenuDisplayName"] = (stored or {}).get("appCenterMenuDisplayName", "")
        if stored is not None and has_override:
            payload["tools"] = stored.get("tools")
        elif stored is not None and inherited:
            payload["tools"] = stored.get("tools")
            if payload["tools"]:
                # parse_config normalises beta1 flat leaves before the projection, as the old read did.
                parsed = cls.parse_config(SimpleNamespace(value=value))
                projected = await cls._aproject_tools_for_current_tenant(parsed.tools, source_tenant_id)
                payload["tools"] = [cls._to_plain_dict(group) for group in projected]
            payload["webSearch"] = stored.get("webSearch")
        else:
            default = (await cls._abuild_default_daily_config()).model_dump(mode="json")
            payload["tools"] = default.get("tools")
        await cls._aupsert_tenant_config(ConfigKeyEnum.WORKSTATION, payload=json.dumps(payload, ensure_ascii=True))
        config, *_ = await cls.get_daily_chat_config_with_meta()
        return config

    @staticmethod
    def _stored_payload(value: str | None) -> dict | None:
        if not value:
            return None
        try:
            raw = json.loads(value)
        except (TypeError, ValueError):
            logger.warning("workstation config: stored payload is not valid JSON")
            return None
        return raw if isinstance(raw, dict) else None

    @classmethod
    async def get_daily_chat_config_with_meta(cls) -> tuple[WorkstationConfig | None, bool, int, bool, bool]:
        """Resolve the daily config plus its provenance.

        The fifth element is ``is_fallback``: True when nothing was stored for
        this tenant (or Root) and the returned config is the built-in default
        rather than anything an admin saved. Callers that write the config back
        must not treat a fallback as "the admin's current settings" — the admin
        UI round-trips what it is given, so persisting a fallback silently
        replaces a real config with defaults.
        """
        value, inherited, source_tenant_id, has_override = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        config = type("TenantConfigValue", (), {"value": value}) if value else None
        ret = cls.parse_config(config)
        is_fallback = ret is None
        if ret is None:
            logger.warning(
                "daily workstation config falling back to built-in defaults: tenant={} source_tenant={} "
                "inherited={} has_override={} (no stored value resolved)",
                cls._current_tenant_id(),
                source_tenant_id,
                inherited,
                has_override,
            )
            ret = await cls._abuild_default_daily_config()
        if ret and not inherited:
            ret.tools = cls.sync_tool_info(ret.tools)
        if inherited:
            ret = await cls._aproject_daily_config_for_current_tenant(ret, source_tenant_id)
        # This management read does not consume execution-time model defaults.
        # Legacy stored model choices are owned by system model settings now.
        ret.models = None
        return ret, inherited, source_tenant_id, has_override, is_fallback

    @classmethod
    async def get_linsight_config(cls) -> LinsightConfig | None:
        """Get Linsight configuration."""
        value, inherited, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION_LINSIGHT)
        if not value:
            return None
        ret = LinsightConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_linsight_config_for_current_tenant(ret, DEFAULT_TENANT_ID)
        else:
            ret.tools = cls.sync_tool_info(ret.tools)
        return ret

    @classmethod
    async def update_linsight_config(cls, data: LinsightConfig) -> LinsightConfig:
        """Update Linsight configuration."""
        await cls._aupsert_tenant_config(
            ConfigKeyEnum.WORKSTATION_LINSIGHT,
            payload=json.dumps(data.model_dump(mode="json"), ensure_ascii=True),
        )
        return data

    @classmethod
    async def get_linsight_config_with_meta(cls) -> tuple[LinsightConfig | None, bool, int, bool]:
        value, inherited, source_tenant_id, has_override = await cls._aresolve_tenant_config(
            ConfigKeyEnum.WORKSTATION_LINSIGHT
        )
        if not value:
            return None, inherited, source_tenant_id, has_override
        ret = LinsightConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_linsight_config_for_current_tenant(ret, source_tenant_id)
        else:
            ret.tools = cls.sync_tool_info(ret.tools)
        return ret, inherited, source_tenant_id, has_override

    @classmethod
    async def get_subscription_config(cls) -> SubscriptionConfig | None:
        """Get subscription configuration."""
        value, inherited, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION_SUBSCRIPTION)
        if not value:
            return None
        ret = SubscriptionConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_subscription_config_for_current_tenant(ret)
        return ret

    @classmethod
    async def _legacy_menu_name(cls, key: ConfigKeyEnum) -> str:
        value, *_ = await cls._aresolve_tenant_config(key)
        return (cls._stored_payload(value) or {}).get("menu_display_name") or ""

    @classmethod
    async def update_subscription_config(cls, data: SubscriptionConfig) -> SubscriptionConfig:
        """Update subscription configuration."""
        data = data.model_copy(
            update={"menu_display_name": await cls._legacy_menu_name(ConfigKeyEnum.WORKSTATION_SUBSCRIPTION)}
        )
        await cls._aupsert_tenant_config(
            ConfigKeyEnum.WORKSTATION_SUBSCRIPTION,
            payload=json.dumps(data.model_dump(mode="json"), ensure_ascii=True),
        )
        return data

    @classmethod
    async def get_subscription_config_with_meta(cls) -> tuple[SubscriptionConfig | None, bool, int, bool]:
        value, inherited, source_tenant_id, has_override = await cls._aresolve_tenant_config(
            ConfigKeyEnum.WORKSTATION_SUBSCRIPTION
        )
        if not value:
            return None, inherited, source_tenant_id, has_override
        ret = SubscriptionConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_subscription_config_for_current_tenant(ret)
        return ret, inherited, source_tenant_id, has_override

    @classmethod
    async def get_knowledge_space_config(cls) -> KnowledgeSpaceConfig | None:
        """Get knowledge space configuration."""
        value, inherited, _, _ = await cls._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE)
        if not value:
            return None
        ret = KnowledgeSpaceConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_knowledge_space_config_for_current_tenant(ret)
        return ret

    @classmethod
    async def update_knowledge_space_config(cls, data: KnowledgeSpaceConfig) -> KnowledgeSpaceConfig:
        """Update knowledge space configuration."""
        data = data.model_copy(
            update={"menu_display_name": await cls._legacy_menu_name(ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE)}
        )
        await cls._aupsert_tenant_config(
            ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE,
            payload=json.dumps(data.model_dump(mode="json"), ensure_ascii=True),
        )
        return data

    @classmethod
    async def get_knowledge_space_config_with_meta(
        cls,
    ) -> tuple[KnowledgeSpaceConfig | None, bool, int, bool]:
        value, inherited, source_tenant_id, has_override = await cls._aresolve_tenant_config(
            ConfigKeyEnum.WORKSTATION_KNOWLEDGE_SPACE
        )
        if not value:
            return None, inherited, source_tenant_id, has_override
        ret = KnowledgeSpaceConfig(**json.loads(value))
        if inherited:
            ret = await cls._aproject_knowledge_space_config_for_current_tenant(ret)
        return ret, inherited, source_tenant_id, has_override

    @classmethod
    async def acopy_root_builtin_tools_to_tenant(cls, tenant_id: int) -> dict:
        result = {
            "tenant_id": tenant_id,
            "created_types": 0,
            "created_tools": 0,
            "skipped_tools": 0,
            "projected_types": 0,
        }
        if tenant_id == DEFAULT_TENANT_ID:
            return result
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                root_types = (
                    await session.exec(
                        select(GptsToolsType)
                        .where(
                            GptsToolsType.tenant_id == DEFAULT_TENANT_ID,
                            GptsToolsType.is_preset == ToolPresetType.PRESET.value,
                            GptsToolsType.is_delete == 0,
                        )
                        .order_by(GptsToolsType.id.asc())
                    )
                ).all()
                if not root_types:
                    return result
                root_tools = (
                    await session.exec(
                        select(GptsTools)
                        .where(
                            col(GptsTools.type).in_([row.id for row in root_types]),
                            GptsTools.is_delete == 0,
                        )
                        .order_by(GptsTools.id.asc())
                    )
                ).all()
                child_types = (
                    await session.exec(
                        select(GptsToolsType).where(
                            GptsToolsType.tenant_id == tenant_id,
                            GptsToolsType.is_preset == ToolPresetType.PRESET.value,
                            GptsToolsType.is_delete == 0,
                        )
                    )
                ).all()
                child_tools = (
                    await session.exec(
                        select(GptsTools).where(
                            GptsTools.tenant_id == tenant_id,
                            GptsTools.is_delete == 0,
                        )
                    )
                ).all()
            child_type_by_name = {row.name: row for row in child_types}
            child_tool_by_key = {row.tool_key: row for row in child_tools}
            # F006 decision 15: a new category gets the fresh-install usage mode, never the root's current one.
            from bisheng.tool.domain.repositories.tool_usage_mode import MODE_FLAGS
            from bisheng.workstation.domain.services.capability_usage_mode_backfill import FRESH_TOOL_GROUP_MODES

            keys_by_root_type: dict[int, set[str]] = {}
            for root_tool in root_tools:
                keys_by_root_type.setdefault(root_tool.type, set()).add(root_tool.tool_key)
            type_map: dict[int, GptsToolsType] = {}
            for root_type in root_types:
                child_type = child_type_by_name.get(root_type.name)
                if child_type is None:
                    fresh_modes = {FRESH_TOOL_GROUP_MODES.get(key) for key in keys_by_root_type.get(root_type.id, ())}
                    fresh_mode = "auto" if "auto" in fresh_modes else "default" if "default" in fresh_modes else None
                    default_checked, auto_enabled = MODE_FLAGS[fresh_mode or "optional"]
                    child_type = GptsToolsType(
                        name=root_type.name,
                        logo=root_type.logo,
                        extra=root_type.extra,
                        description=root_type.description,
                        server_host=root_type.server_host,
                        auth_method=root_type.auth_method,
                        api_key=root_type.api_key,
                        auth_type=root_type.auth_type,
                        is_preset=root_type.is_preset,
                        user_id=root_type.user_id,
                        tenant_id=tenant_id,
                        openapi_schema=root_type.openapi_schema,
                        is_shared=root_type.is_shared,
                        default_checked=default_checked,
                        auto_enabled=auto_enabled,
                    )
                    session.add(child_type)
                    await session.flush()
                    result["created_types"] += 1
                    child_type_by_name[child_type.name] = child_type
                type_map[root_type.id] = child_type
            created_pairs: list[tuple[int, int]] = []
            for root_tool in root_tools:
                if root_tool.tool_key in child_tool_by_key:
                    result["skipped_tools"] += 1
                    continue
                child_type = type_map.get(root_tool.type)
                if child_type is None:
                    result["skipped_tools"] += 1
                    continue
                new_tool = GptsTools(
                    name=root_tool.name,
                    logo=root_tool.logo,
                    desc=root_tool.desc,
                    tool_key=root_tool.tool_key,
                    type=child_type.id,
                    is_preset=root_tool.is_preset,
                    is_delete=root_tool.is_delete,
                    api_params=root_tool.api_params,
                    user_id=root_tool.user_id,
                    tenant_id=tenant_id,
                    extra=root_tool.extra,
                )
                session.add(new_tool)
                await session.flush()
                created_pairs.append((int(root_tool.id), int(new_tool.id)))
                result["created_tools"] += 1
            if created_pairs:
                from bisheng.dsh.domain.repositories.tool_pricing import ToolPricingRepository

                await ToolPricingRepository.acopy_for_child_tools(
                    session,
                    source_tenant_id=DEFAULT_TENANT_ID,
                    target_tenant_id=tenant_id,
                    tool_id_pairs=created_pairs,
                    actor_user_id=SYSTEM_RESOURCE_BOOTSTRAP_OPERATOR_ID,
                )
            await session.commit()
            system_types = tuple(child_type_by_name.values())
        if not settings.openfga.enabled:
            return result
        invalid_types = tuple(
            row for row in system_types if row.id is None or row.is_preset != ToolPresetType.PRESET.value
        )
        if invalid_types:
            raise RuntimeError("copied preset tool category does not satisfy the system-owned predicate")
        specs = tuple(
            SystemOwnedResourceSpec(
                tenant_id=tenant_id,
                resource_type="tool",
                resource_id=str(row.id),
                action_codes=tuple(sorted(SYSTEM_TOOL_ACTIONS)),
                context_version=sha256(f"tool|{row.id}|{tenant_id}|{row.user_id}|{row.is_preset}".encode()).hexdigest(),
            )
            for row in system_types
        )
        report = await reconcile_system_owned_resources(
            await get_f048_runtime(),
            specs,
            apply=True,
            operator_id=SYSTEM_RESOURCE_BOOTSTRAP_OPERATOR_ID,
        )
        result["projected_types"] = report.current_count
        return result

    @classmethod
    async def uploadPersonalKnowledge(
        cls,
        request: Request,
        login_user: UserPayload,
        file_path,
        background_tasks: BackgroundTasks,
        *,
        upload_limit_bytes: int | None = None,
    ):
        """Do not recreate retired type=2 through a legacy service caller."""
        raise KnowledgeTypeNotSupportedError()

    @classmethod
    async def queryKnowledgeList(
        cls,
        request: Request,
        login_user: UserPayload,
        page: int,
        size: int,
    ):
        """Preserve the old list envelope without exposing retired resources."""
        return [], 0

    # ------------------------------------------------------------------
    # F029 helpers — view_file filter for the workstation chat retrieval.
    # Spec: features/v2.6.0/029-knowledge-qa-permission-filter/spec.md §7.2b
    # ------------------------------------------------------------------

    @classmethod
    async def _filter_visible_space_kb_ids(
        cls,
        *,
        login_user: UserPayload,
        space_bucket,
        org_bucket,
    ) -> dict:
        """Stage 1: drop space_bucket kb_ids the user lacks view_space on.

        org_bucket kb_ids are passed through untouched (AC-14). Returns a
        dict ``{space_kb_ids, org_kb_ids, skipped_kb_ids}`` so the caller
        can both proceed and emit a structured skip log.
        """
        from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
            KnowledgeFileVisibilityService,
        )

        space_ids = [int(x) for x in (space_bucket or [])]
        org_ids = [int(x) for x in (org_bucket or [])]
        if not space_ids:
            return {
                "space_kb_ids": [],
                "org_kb_ids": org_ids,
                "skipped_kb_ids": [],
            }

        visibility = KnowledgeFileVisibilityService(request=None, login_user=login_user)

        kept: list[int] = []
        skipped: list[int] = []
        for kb_id in space_ids:
            try:
                visible = await visibility.is_space_visible(kb_id)
            except Exception as exc:
                # Treat unexpected probe failure as not-visible — fail closed.
                logger.warning(
                    "[queryChunksFromDB] is_space_visible probe failed for kb_id={} reason={}",
                    kb_id,
                    type(exc).__name__,
                )
                visible = False
            if visible:
                kept.append(kb_id)
            else:
                skipped.append(kb_id)
                logger.debug(
                    "[queryChunksFromDB] skipped_kb_id={} reason=no_view_space",
                    kb_id,
                )

        return {
            "space_kb_ids": kept,
            "org_kb_ids": org_ids,
            "skipped_kb_ids": skipped,
        }

    @classmethod
    async def _post_filter_kb_docs_by_view_file(
        cls,
        *,
        login_user: UserPayload,
        kb_id,
        docs,
        is_space_bucket: bool = True,
    ) -> list:
        """Stage 3: drop docs whose document_id fails the view_file check.

        Returns the docs unchanged when:
        - the input is empty,
        - the kb belongs to the org bucket (AC-14, legacy knowledge_library).

        Otherwise resolves the unique document_id set via
        ``KnowledgeFileVisibilityService.post_filter_retrievable_files`` and
        retains only chunks whose file_id is both visible and the current
        primary version.
        """
        if not docs:
            return []
        if not is_space_bucket:
            return docs

        from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
            KnowledgeFileVisibilityService,
        )

        visibility = KnowledgeFileVisibilityService(request=None, login_user=login_user)
        unique_file_ids = set()
        for d in docs:
            meta = getattr(d, "metadata", {}) or {}
            doc_id = meta.get("document_id")
            if doc_id is None:
                continue
            try:
                unique_file_ids.add(int(doc_id))
            except (TypeError, ValueError):
                continue
        if not unique_file_ids:
            return []
        permitted = await visibility.post_filter_retrievable_files(int(kb_id), unique_file_ids)
        return [d for d in docs if int((getattr(d, "metadata", {}) or {}).get("document_id", -1)) in permitted]

    @classmethod
    async def _candidate_scope(cls, kb_id: int, candidate_file_ids: dict[int, list[int]] | None, login_user):
        """Index filter for a base's file scope; None when the base has no scope."""
        if candidate_file_ids is None or kb_id not in candidate_file_ids:
            return None
        from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
            IndexFilter,
            KnowledgeFileVisibilityService,
        )

        files = candidate_file_ids[kb_id]
        if not files:
            return IndexFilter(strategy="empty")
        visibility = KnowledgeFileVisibilityService(request=None, login_user=login_user)
        return await visibility.build_index_prefilter(kb_id, candidate_file_ids=files)

    @classmethod
    async def queryChunksFromDB(
        cls,
        question: str,
        use_knowledge_param: UseKnowledgeBaseParam,
        max_token: int | None,
        login_user: UserPayload,
        sort_by_source_and_index: bool = True,
        candidate_file_ids: dict[int, list[int]] | None = None,
    ) -> tuple[list[str], list[dict] | None, list[dict]]:
        """Query relevant knowledge blocks from the database.

        ``candidate_file_ids`` limits a knowledge base to those files (tag scope,
        F002). It is pushed into the Milvus / ES filter, so a narrow scope is not
        crowded out by the rest of the base; an empty list reports the base as
        having no searchable files instead of searching it.

        ``sort_by_source_and_index`` reorders the chunks of a base by file and
        position when they all come from one file; pass False to keep the
        fused rank order (a caller that takes the first n chunks needs it).

        Returns (formatted_results, finally_docs, failures) where `failures`
        is a list of per-KB error descriptors:
            {'id': int, 'name': str, 'error': str}
        Caller (search_knowledge_bases) surfaces these to the UI as failed
        KB chips with the error message.
        """
        failures: list[dict] = []
        try:
            from bisheng.knowledge.domain.repositories.retrieval_file_repository import KnowledgeRetrievalFileRepository

            selected_ids = list(
                dict.fromkeys(
                    [
                        *(use_knowledge_param.organization_knowledge_ids or []),
                        *(use_knowledge_param.knowledge_space_ids or []),
                    ]
                )
            )
            async with get_async_db_session() as session:
                actual_types = await KnowledgeRetrievalFileRepository().aload_actual_types(
                    session, knowledge_ids=selected_ids
                )
            for ident in selected_ids:
                if actual_types.get(ident) not in {0, 1, 3}:
                    failures.append({"id": ident, "name": "", "error": "Knowledge base is unavailable"})
            # F029 Stage 1: drop space-bucket kb_ids the user lacks view_space on.
            visibility_filter = await cls._filter_visible_space_kb_ids(
                login_user=login_user,
                space_bucket=[ident for ident in selected_ids if actual_types.get(ident) == 3],
                org_bucket=[ident for ident in selected_ids if actual_types.get(ident) in {0, 1}],
            )
            space_kb_id_set = {int(x) for x in visibility_filter["space_kb_ids"]}

            org_kb_ids = [int(x) for x in visibility_filter["org_kb_ids"]]
            if org_kb_ids and not login_user.is_admin():
                permitted_org_ids = await KnowledgePermissionService().filter_knowledge_ids_by_action_async(
                    login_user,
                    org_kb_ids,
                    "visible",
                )
                denied_org_ids = [kb_id for kb_id in org_kb_ids if kb_id not in set(permitted_org_ids)]
                for kb_id in denied_org_ids:
                    failures.append(
                        {
                            "id": kb_id,
                            "name": "",
                            "error": "No permission to use this knowledge base",
                        }
                    )
                org_kb_ids = permitted_org_ids

            admitted = set(org_kb_ids) | space_kb_id_set
            vectorstore_targets = [(ident, ident in space_kb_id_set) for ident in selected_ids if ident in admitted]

            knowledge_vector_list = {}
            for kb_id, is_space_bucket in vectorstore_targets:
                if is_space_bucket:
                    # Actual SPACE rows use the existing F029 retrieval path;
                    # the legacy selector JSON never determines its permission path.
                    knowledge_vector_list[kb_id] = {}
                    continue
                try:
                    vectorstore_info = await KnowledgeRag.get_multi_knowledge_vectorstore(
                        invoke_user_id=login_user.user_id,
                        knowledge_ids=[kb_id],
                        check_auth=False,
                    )
                    if not vectorstore_info:
                        failures.append(
                            {
                                "id": kb_id,
                                "name": "",
                                "error": "Knowledge base is unavailable",
                            }
                        )
                        logger.warning(
                            f"[queryChunksFromDB] kb={kb_id} source="
                            f"{'space' if is_space_bucket else 'organization'} unavailable"
                        )
                        continue
                    knowledge_vector_list.update(vectorstore_info)
                except Exception as exc:
                    err_msg = str(exc) or exc.__class__.__name__
                    failures.append(
                        {
                            "id": kb_id,
                            "name": "",
                            "error": FailureContextAdapter.safe_detail(exc),
                            **({"failure_info": info} if (info := FailureContextAdapter.from_error(exc)) else {}),
                        }
                    )
                    logger.warning(
                        f"[queryChunksFromDB] kb={kb_id} source="
                        f"{'space' if is_space_bucket else 'organization'} init failed: {err_msg}"
                    )

            # Per-KB failure isolation — a single KB whose embedding model is
            # broken (e.g. expired Volcengine key → 403) must not poison the
            # whole batch. Run each KB's retriever independently; record
            # failures so the caller can render them in the UI as failed KB
            # chips instead of silently dropping them.
            # One ranked list per KB, merged rank by rank below so that without a
            # per-KB character cap the first KB cannot take every slot.
            per_kb_docs: list[list] = []
            kb_succeed: list = []
            max_total_docs = 100  # parity with old MultiRetriever finally_k

            for kb_id, vectorstore_info in knowledge_vector_list.items():
                if kb_id in space_kb_id_set:
                    try:
                        from bisheng.knowledge.domain.services.space_flow_retrieval import aretrieve_space_documents

                        metadata_filter = None
                        tag_scope = await cls._candidate_scope(int(kb_id), candidate_file_ids, login_user)
                        if tag_scope is not None:
                            if tag_scope.is_empty:
                                failures.append({"id": int(kb_id), "name": "", "error": NO_SCOPED_FILES_ERROR})
                                continue

                            def metadata_filter(_space, scope=tag_scope):
                                return scope.milvus_expr, scope.es_filter

                        kb_docs = await aretrieve_space_documents(
                            space_ids=[int(kb_id)],
                            query=question,
                            identity_user=login_user,
                            max_content=max_token,
                            metadata_filter_fn=metadata_filter,
                            sort_by_source_and_index=sort_by_source_and_index,
                            access_scope="per_user",
                            retrieval_multipliers=(1,),
                        )
                        per_kb_docs.append(kb_docs)
                        if kb_docs:
                            kb_succeed.append(kb_id)
                    except Exception as exc:
                        err_msg = str(exc) or exc.__class__.__name__
                        failures.append({"id": int(kb_id), "name": "", "error": err_msg})
                        logger.warning("[queryChunksFromDB] kb={} failed: {}", kb_id, err_msg)
                    continue
                milvus_vectorstore = vectorstore_info.get("milvus")
                es_vectorstore = vectorstore_info.get("es")
                kb_row = vectorstore_info.get("knowledge")
                kb_name = getattr(kb_row, "name", "") or ""
                if milvus_vectorstore is None and es_vectorstore is None:
                    logger.info(f"[queryChunksFromDB] kb={kb_id} no vectorstore, skip")
                    failures.append(
                        {
                            "id": int(kb_id) if isinstance(kb_id, (int, str)) and str(kb_id).isdigit() else kb_id,
                            "name": kb_name,
                            "error": "知识库未初始化向量存储",
                        }
                    )
                    continue

                try:
                    milvus_kwargs = {"k": 100, "param": {"ef": 110}}
                    es_kwargs = {"k": 100}
                    scope_filter = await cls._candidate_scope(int(kb_id), candidate_file_ids, login_user)
                    if scope_filter is not None:
                        if scope_filter.is_empty:
                            failures.append({"id": int(kb_id), "name": kb_name, "error": NO_SCOPED_FILES_ERROR})
                            continue
                        if scope_filter.milvus_expr:
                            milvus_kwargs["expr"] = scope_filter.milvus_expr
                        if scope_filter.es_filter:
                            es_kwargs["filter"] = scope_filter.es_filter
                    per_kb_milvus = (
                        MultiRetriever(
                            vectors=[milvus_vectorstore],
                            search_kwargs=[milvus_kwargs],
                            finally_k=100,
                        )
                        if milvus_vectorstore is not None
                        else None
                    )
                    per_kb_es = (
                        MultiRetriever(
                            vectors=[es_vectorstore],
                            search_kwargs=[es_kwargs],
                            finally_k=100,
                        )
                        if es_vectorstore is not None
                        else None
                    )
                    per_kb_tool = KnowledgeRetrieverTool(
                        vector_retriever=per_kb_milvus,
                        elastic_retriever=per_kb_es,
                        max_content=max_token,
                        rrf_remove_zero_score=True,
                        sort_by_source_and_index=sort_by_source_and_index,
                    )
                    kb_docs = await per_kb_tool.ainvoke({"query": question})
                    pre_filter_count = len(kb_docs) if kb_docs else 0

                    # F029 Stage 3: post-filter docs by view_file when the KB
                    # belongs to the space bucket; org-bucket KBs pass through.
                    kb_id_int = int(kb_id) if isinstance(kb_id, (int, str)) and str(kb_id).isdigit() else None
                    is_space_bucket = kb_id_int is not None and kb_id_int in space_kb_id_set
                    kb_docs = await cls._post_filter_kb_docs_by_view_file(
                        login_user=login_user,
                        kb_id=kb_id_int if kb_id_int is not None else 0,
                        docs=kb_docs or [],
                        is_space_bucket=is_space_bucket,
                    )
                    docs_count = len(kb_docs)
                    dropped = pre_filter_count - docs_count
                    if not kb_docs:
                        logger.info(
                            f"[queryChunksFromDB] kb={kb_id} post-filter-empty "
                            f"pre_filter_candidate_size={pre_filter_count} "
                            f"post_filter_dropped_count={dropped}"
                        )
                        continue
                    per_kb_docs.append(kb_docs)
                    kb_succeed.append(kb_id)
                    logger.info(
                        f"[queryChunksFromDB] kb={kb_id} ok docs={docs_count} "
                        f"pre_filter_candidate_size={pre_filter_count} "
                        f"post_filter_dropped_count={dropped}"
                    )
                except Exception as exc:
                    err_msg = str(exc) or exc.__class__.__name__
                    failures.append(
                        {
                            "id": int(kb_id) if isinstance(kb_id, (int, str)) and str(kb_id).isdigit() else kb_id,
                            "name": kb_name,
                            "error": FailureContextAdapter.safe_detail(exc),
                            **({"failure_info": info} if (info := FailureContextAdapter.from_error(exc)) else {}),
                        }
                    )
                    logger.warning(f"[queryChunksFromDB] kb={kb_id} failed: {err_msg}")
                    continue

            if failures:
                logger.warning(
                    f"[queryChunksFromDB] partial failure: succeed={kb_succeed} failed={[f['id'] for f in failures]}"
                )

            finally_docs = [doc for rank in itertools.zip_longest(*per_kb_docs) for doc in rank if doc is not None]
            if not finally_docs:
                return [], [], failures

            # Cap to match old MultiRetriever finally_k=100 ceiling.
            finally_docs = finally_docs[:max_total_docs]

            formatted_results = []
            for doc in finally_docs:
                file_name = doc.metadata.get("source") or doc.metadata.get("document_name")
                content = doc.page_content.strip()
                formatted_results.append(
                    f"[file name]:{file_name}\n[file content begin]\n{content}\n[file content end]\n"
                )
            return formatted_results, finally_docs, failures
        except Exception as exc:
            logger.exception(f"queryChunksFromDB error: {exc}")
            failures.append(
                {
                    "id": "",
                    "name": "",
                    "error": FailureContextAdapter.safe_detail(exc),
                    **({"failure_info": info} if (info := FailureContextAdapter.from_error(exc)) else {}),
                }
            )
            return [], None, failures

    @staticmethod
    def _attachment_display_name(file_item: dict) -> str:
        """Best-effort display name for one attachment row.

        Daily uploads and task-mode ingests disagree on the key, so try each in
        turn rather than assuming one shape.
        """
        for key in ("file_name", "filename", "name", "original_filename"):
            value = file_item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    @classmethod
    async def get_chat_history(
        cls,
        chat_id: str,
        size: int = 4,
        max_tokens: int | None = None,
        citation_key_to_handle: dict[str, str] | None = None,
    ):
        """Build LLM-consumable chat history, backward compatible with both
        legacy plain-text messages and v2.5 JSON-formatted messages.

        Two-stage trimming:
          1. Read bounded DB pages until the MOST RECENT ``size`` usable rows
             are collected, skipping rate-limit display cards.
          2. If the combined token count exceeds ``max_tokens``, drop oldest
             entries one at a time until the remainder fits. Token counting
             uses tiktoken (cl100k_base) with a char-based fallback — see
             chat_service._count_tokens. We always drop from the FRONT
             (oldest) of the list so the latest user/AI turn is preserved.

        ``max_tokens`` is resolved by the caller. If ``None`` the
        token-cap stage is skipped — keep this for callers that only want
        row-count trimming or that manage budgeting themselves.

        ``citation_key_to_handle`` (F075): when given, citation markers in past
        answers are shown to the model as ``[Sn]`` handles, and markers whose
        key has no handle are dropped — the model never sees the verbatim-id
        format it is no longer taught.
        """
        from bisheng.citation.domain.services.daily_citation_handles import markers_to_handles

        def _ai(content: str) -> AIMessage:
            if citation_key_to_handle is not None:
                content = markers_to_handles(content, citation_key_to_handle)
            return AIMessage(content=content)

        import re as _re

        chat_history = []
        categories = [
            MessageCategory.QUESTION.value,
            MessageCategory.ANSWER.value,
            MessageCategory.AGENT_ANSWER.value,
            # F035 Track J: task-turn answers are part of the unified conversation,
            # so the daily chain must see them too (D2 — both directions feed model).
            MessageCategory.TASK.value,
        ]
        messages = []
        offset = 0
        while len(messages) < size:
            page_options = {"offset": offset} if offset else {}
            page = await ChatMessageDao.aget_messages_by_chat_id(chat_id, categories, size, **page_options)
            usable = []
            for one in page:
                if one.category == MessageCategory.AGENT_ANSWER.value:
                    try:
                        extra = json.loads(one.extra) if one.extra else {}
                    except (json.JSONDecodeError, TypeError):
                        extra = {}
                    # Keep UI failure cards without changing the model's context
                    # or making a recovery request repeat the pending question.
                    if isinstance(extra, dict) and extra.get("error_type") == "rate_limit":
                        continue
                usable.append(one)
            messages = usable + messages
            if len(page) < size:
                break
            offset += len(page)
        messages = messages[-size:] if size > 0 else []

        for one in messages:
            raw = one.message or ""
            if one.category == MessageCategory.QUESTION.value:
                # Try new JSON format: {"query": "...", "files": [...]}
                attachments: list[dict] = []
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        content = parsed.get("query", raw)
                        files = parsed.get("files")
                        attachments = [f for f in files if isinstance(f, dict)] if isinstance(files, list) else []
                    else:
                        content = raw
                except (json.JSONDecodeError, TypeError):
                    content = raw
                # Legacy rows may carry a rewritten prompt in `extra.prompt`.
                try:
                    extra = json.loads(one.extra) if one.extra else {}
                    if isinstance(extra, dict) and extra.get("prompt"):
                        content = extra["prompt"]
                except (json.JSONDecodeError, TypeError):
                    pass
                # Name the attachments of past turns. Their extracted text is NOT
                # replayed (it was already truncated into that turn's prompt, and
                # replaying it would blow the history budget), but a model that
                # cannot see the file at all tends to answer from its own summary
                # of an earlier turn — inventing page citations it never read.
                # Knowing a file was attached is what lets it say so instead.
                names = [n for n in (cls._attachment_display_name(f) for f in attachments) if n]
                if names:
                    content = f"{content}\n[attachments] {', '.join(names)}"
                chat_history.append(HumanMessage(content=content))

            elif one.category == MessageCategory.AGENT_ANSWER.value:
                # New JSON format: {"msg":"...", ...}
                try:
                    parsed = json.loads(raw)
                    content = parsed.get("msg", "") if isinstance(parsed, dict) else raw
                except (json.JSONDecodeError, TypeError):
                    content = raw
                chat_history.append(_ai(content))

            elif one.category == MessageCategory.ANSWER.value:
                # Legacy plain-text: strip :::thinking / :::web markup so the
                # model sees only the visible answer.
                content = _re.sub(r":::thinking\n[\s\S]*?\n:::", "", raw)
                content = _re.sub(r":::web\n[\s\S]*?\n:::", "", content).strip()
                chat_history.append(_ai(content))

            elif one.category == MessageCategory.TASK.value:
                # F035 Track J: linsight task-turn answer — plain text (the rich
                # execution detail lives on the linked session_version, not here).
                chat_history.append(_ai(raw))

        # Token-count cap: drop oldest until total tokens ≤ max_tokens.
        # Keep at least one message (the most recent) so the model still
        # sees some context; if that single message alone exceeds the cap,
        # leave it untouched — the LLM layer will raise, which is more
        # actionable than silently chopping the latest turn.
        if max_tokens is not None and max_tokens > 0 and chat_history:
            from .chat_service import _count_tokens  # local import avoids cycle

            def _msg_tokens(m) -> int:
                c = getattr(m, "content", "")
                if isinstance(c, str):
                    return _count_tokens(c)
                try:
                    return _count_tokens(str(c))
                except Exception:
                    return 0

            per_msg = [_msg_tokens(m) for m in chat_history]
            total = sum(per_msg)
            dropped = 0
            while total > max_tokens and len(chat_history) > 1:
                chat_history.pop(0)
                total -= per_msg.pop(0)
                dropped += 1
            if dropped:
                logger.info(
                    f"history token-cap trimmed {dropped} oldest messages (final_tokens={total} cap={max_tokens})"
                )

        logger.info(f"loaded {len(chat_history)} chat history for chat_id {chat_id}")
        return chat_history
