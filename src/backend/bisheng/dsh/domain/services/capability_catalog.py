"""Credential-free capability discovery and audited, read-only demo execution."""

from __future__ import annotations

import asyncio
import json
from time import monotonic

import jsonschema
from fastapi import HTTPException
from loguru import logger

from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService, served_to_desktop
from bisheng.tool.domain.services.user_availability import (
    UserToolAvailabilityService,
    ausage_modes_migrated,
    is_opened,
    manages_availability,
    usage_mode_of,
)

DEMO_TOOLS = {
    (1, "get_current_time"): {"scenario": "time", "arguments": {"timezone": "Asia/Shanghai"}},
    (0, "demo_get_order"): {"scenario": "order", "arguments": {"order_id": "DEMO-20261022-001"}},
    (2, "demo_check_inventory"): {"scenario": "inventory", "arguments": {"product_code": "MAT-001"}},
}


def demo_for(tool):
    identity = WorkCapabilitiesService._tool_name(tool)
    return DEMO_TOOLS.get((tool.is_preset, identity))


class CapabilityCatalogService:
    def __init__(self, user, work=None):
        self.user = user
        self.work = work or WorkCapabilitiesService(user)

    async def _opened_groups(self):
        """Visible groups minus auto-enabled ones, each with ``(tool, opened, explicit)`` per listable tool.

        Knowledge retrieval is a dedicated entry (picked by knowledge space), never a switch (AC-22).
        """
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.tool.domain.services.tool import DEDICATED_ENTRY_TOOL_KEY, ToolServices

        groups = await ToolServices(login_user=self.user).get_tool_list(action="visible", include_management=False)
        explicit = await UserToolAvailabilityService(self.user.user_id).explicit_states()
        migrated = await ausage_modes_migrated(get_current_tenant_id())
        result = []
        for group in groups:
            mode = usage_mode_of(group)
            if mode == "auto":
                # F005 / AC-18: always on, so the user never sees a switch or a picker row for it.
                continue
            tools = [
                (tool, is_opened(mode, explicit.get(tool.id), migrated), tool.id in explicit)
                for tool in group.children or []
                if not tool.is_delete and tool.tool_key != DEDICATED_ENTRY_TOOL_KEY
            ]
            result.append((group, mode, tools))
        return groups, result, migrated

    async def list(self):
        groups, listed, migrated = await self._opened_groups()
        named = WorkCapabilitiesService._named_tools(
            {tool.id: tool for _, _, tools in listed for tool, opened, _ in tools if opened},
        )
        rows = []
        for group, mode, tools in listed:
            for tool, opened, explicit in tools:
                demo = demo_for(tool)
                name = WorkCapabilitiesService._tool_name(tool)
                callable_name = name if name and len(named.get(name, [])) == 1 else None
                # Select fields explicitly. Group schemas and extras may contain credentials.
                rows.append(
                    {
                        "id": f"tool:{tool.id}",
                        "resource_id": tool.id,
                        "kind": {0: "api", 1: "builtin", 2: "mcp"}[tool.is_preset],
                        "name": tool.name,
                        "tool_key": tool.tool_key if tool.is_preset == 1 else None,
                        "description": tool.desc or "",
                        "provider": group.name,
                        "ready": opened and callable_name is not None,
                        "availability_enabled": opened if manages_availability(tool) else None,
                        "availability_explicit": explicit,
                        "usage_mode": mode,
                        "demo": bool(demo and demo["scenario"] != "time"),
                        "trial": demo,
                        "invocation_name": f"mcp__bisheng__{callable_name}" if callable_name else None,
                    }
                )
        # AC-45: a skill's dependencies need only use permission, not the user's switch.
        permitted_tool_ids = {tool.id for group in groups for tool in group.children or [] if not tool.is_delete}
        from bisheng.linsight.domain.services.user_skills import UserSkillsService

        for record, enabled in await UserSkillsService(self.user.user_id).records(False):
            if getattr(record, "auto_enabled", False) or not served_to_desktop(record):
                # F005 skills are always on; server-only built-ins never reach the Desktop.
                continue
            skill = self.work._skill_info(record)
            ready = enabled
            if ready:
                try:
                    bundle = await asyncio.to_thread(self.work._read_bundle, record)
                    ready = set(bundle["tool_ids"]).issubset(permitted_tool_ids)
                except Exception:
                    # One unavailable bundle is non-critical to the rest of the catalog.
                    logger.exception("Capability catalog Skill bundle unavailable id={}", skill["id"])
                    ready = False
            rows.append(
                {
                    "id": f"skill:{skill['id']}",
                    "resource_id": skill["id"],
                    "kind": "skill",
                    "name": skill["title"],
                    "description": skill["description"],
                    "provider": "BISHENG",
                    "ready": ready,
                    "demo": "demo-order-review" in skill["name"],
                    "trial": None,
                    "invocation_name": skill["name"],
                }
            )
        return {
            "items": sorted(rows, key=lambda row: (row["kind"], row["id"])),
            "usage_modes_migrating": not migrated,
        }

    async def picker_tools(self):
        """The chat-box tool menu: opened, non-auto groups with only their opened tools (AC-27)."""
        _, listed, _ = await self._opened_groups()
        return [
            {
                "id": group.id,
                "name": group.name,
                "description": group.description or "",
                "is_preset": group.is_preset,
                "default_checked": mode == "default",
                "usage_mode": mode,
                "children": [
                    {
                        "id": tool.id,
                        "name": tool.name,
                        "tool_key": tool.tool_key,
                        "desc": tool.desc or "",
                        # Every listed child is opened; kept for clients that still read it.
                        "enabled": True,
                    }
                    for tool, opened, _ in tools
                    if opened
                ],
            }
            for group, mode, tools in listed
            if any(opened for _, opened, _ in tools)
        ]

    async def set_availability(self, tool_id: int, enabled: bool):
        from bisheng.common.errcode.permission import (
            InvalidCatalogActionError,
            PermissionInvalidResourceError,
            PermissionPublishNotReadyError,
        )
        from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
        from bisheng.permission.application.business_authorization import check_business_action
        from bisheng.tool.domain.models.gpts_tools import GptsToolsDao

        tenant_id = get_current_tenant_id() or DEFAULT_TENANT_ID
        tool = await GptsToolsDao.aget_one_tool(tool_id)
        # AC-25: a root-tenant row shared to this tenant can be switched too; the record stays under this tenant.
        owners = {tenant_id, DEFAULT_TENANT_ID}
        if tool is None or tool.is_delete or tool.tenant_id not in owners or not manages_availability(tool):
            raise HTTPException(404, "Account availability is unavailable for this tool")
        category = await GptsToolsDao.aget_one_tool_type(tool.type)
        if category is None or category.is_delete or category.tenant_id not in owners:
            raise HTTPException(404, "Account availability is unavailable for this tool")
        try:
            allowed = await check_business_action(
                self.user, resource_type="tool", resource_id=category.id, action="visible"
            )
        except (InvalidCatalogActionError, PermissionInvalidResourceError, PermissionPublishNotReadyError) as exc:
            raise HTTPException(404, "Account availability is unavailable for this tool") from exc
        if not allowed:
            raise HTTPException(404, "Account availability is unavailable for this tool")
        await UserToolAvailabilityService(self.user.user_id).save(tool_id, enabled)
        await self.work.publications.audit(self.user, "availability", "tool", tool_id, {"enabled": enabled})
        return {"tool_id": tool_id, "enabled": enabled}

    async def trial(self, tool_id: int, arguments: dict):
        if len(json.dumps(arguments).encode()) > 4096:
            raise HTTPException(413, "Demo arguments exceed the allowed size")
        tool = (await self.work._tools()).get(tool_id)
        if tool is None or demo_for(tool) is None:
            raise HTTPException(404, "This capability has no read-only demonstration")
        name = WorkCapabilitiesService._tool_name(tool)
        if name is None:
            raise HTTPException(409, "Tool has no stable invocation name")
        started = monotonic()
        try:
            # The ordinary Work path rechecks tenant, visibility permission, schema and audit.
            result = await self.work.call_tool(name, arguments)
        except jsonschema.ValidationError:
            raise HTTPException(422, "Demo arguments do not match the tool schema") from None
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except json.JSONDecodeError:
                # Text results, such as the current time, remain text.
                result = {"value": result}
        if tool.is_preset == 2 and isinstance(result, dict):
            content = result.get("content", [])
            if len(content) == 1 and content[0].get("type") == "text":
                try:
                    result = json.loads(content[0]["text"])
                except json.JSONDecodeError:
                    result = {"value": content[0]["text"]}
        return {
            "tool_id": tool_id,
            "result": result,
            "elapsed_ms": round((monotonic() - started) * 1000),
            "demo_data": demo_for(tool)["scenario"] != "time",
        }
