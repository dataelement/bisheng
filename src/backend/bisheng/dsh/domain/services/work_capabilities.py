"""Publish and execute existing tools and distribute immutable enterprise skills."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from loguru import logger

from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_DESCRIPTION, IMAGE_TOOL_KEYS, ImageGenerationError

MAX_BUNDLE_BYTES = 16 * 1024 * 1024
MAX_BUNDLE_FILES = 512
# Built-in skills whose scripts need the platform's executor image. The Desktop has
# its own route for the same job (PPT mode), so it does not receive them.
SERVER_ONLY_BUILTIN_SKILLS = frozenset({"bisheng-pptx"})


# Declared tool ids by (tenant, skill id, content hash); bounded, oldest dropped first.
_SKILL_TOOL_IDS: dict[tuple, list[int]] = {}
_SKILL_TOOL_IDS_MAX = 1024


def served_to_desktop(skill) -> bool:
    return not (skill.source == "builtin" and skill.name in SERVER_ONLY_BUILTIN_SKILLS)


class WorkCapabilitiesService:
    def __init__(self, user, publications=None):
        self.user = user
        if publications is None:
            from bisheng.dsh.domain.repositories.work_publication import WorkPublicationRepository

            publications = WorkPublicationRepository()
        self.publications = publications

    async def _visible_tools(self):
        """``(groups, tools by id)`` for every non-deleted tool the user has use permission for."""
        from bisheng.tool.domain.services.tool import ToolServices

        # Execution must use the same resource boundary as the Desktop catalog.
        # A revoked tool must not remain callable through a cached invocation name.
        groups = await ToolServices(login_user=self.user).get_tool_list(action="visible", include_management=False)
        return groups, {tool.id: tool for group in groups for tool in group.children or [] if not tool.is_delete}

    async def _tool_access(self):
        """``(tools by id, ids exempt from the personal switch)`` that Work may list and call.

        Opened tools, plus knowledge retrieval and the dependencies of served skills,
        which need only use permission (F006 AC-45, AC-49).
        """
        from bisheng.core.context.tenant import get_current_tenant_id
        from bisheng.tool.domain.services.tool import DEDICATED_ENTRY_TOOL_KEY
        from bisheng.tool.domain.services.user_availability import (
            UserToolAvailabilityService,
            ausage_modes_migrated,
            is_opened,
            switch_of,
            usage_mode_of,
        )

        groups, permitted = await self._visible_tools()
        explicit = await UserToolAvailabilityService(self.user.user_id).explicit_states()
        migrated = await ausage_modes_migrated(get_current_tenant_id())
        opened = {
            tool.id
            for group in groups
            for tool in group.children or []
            if tool.id in permitted
            and is_opened(usage_mode_of(group), switch_of(explicit, tool.id, group.id), migrated)
        }
        extra = {tool_id for tool_id, tool in permitted.items() if tool.tool_key == DEDICATED_ENTRY_TOOL_KEY}
        skills = list((await self._skills()).values())
        for dependencies in await asyncio.gather(*(self._skill_tool_ids(skill) for skill in skills)):
            extra.update(tool_id for tool_id in dependencies if tool_id in permitted)
        allowed = opened | extra
        return {tool_id: permitted[tool_id] for tool_id in allowed}, allowed - opened

    async def _tools(self):
        return (await self._tool_access())[0]

    async def _skill_tool_ids(self, skill) -> list[int]:
        """Declared tool ids of a skill; cached per content hash because a bundle never changes (C8-safe)."""
        key = (self.user.tenant_id, skill.id, skill.content_hash)
        if key not in _SKILL_TOOL_IDS:
            try:
                ids = await asyncio.to_thread(self._read_tool_ids, skill)
            except Exception:
                # One unreadable bundle must not hide the rest of the user's tools.
                logger.exception("Work skill dependencies unavailable id={}", skill.id)
                return []
            if len(_SKILL_TOOL_IDS) >= _SKILL_TOOL_IDS_MAX:
                _SKILL_TOOL_IDS.pop(next(iter(_SKILL_TOOL_IDS)))
            _SKILL_TOOL_IDS[key] = ids
        return _SKILL_TOOL_IDS[key]

    def _read_tool_ids(self, skill) -> list[int]:
        from bisheng.linsight.domain.services.skill_store import SkillStore, parse_skill_md

        text = SkillStore().read_bytes(
            self.user.tenant_id, skill.name, skill.content_hash, "SKILL.md", owner_user_id=skill.owner_user_id
        )
        metadata, _ = parse_skill_md(text.decode("utf-8"))
        return self._dependencies(metadata)

    async def ensure_tool_key_permitted(self, tool_key: str):
        """A dedicated entry (knowledge retrieval) needs only use permission, never the user's switch."""
        _, permitted = await self._visible_tools()
        if any(tool.tool_key == tool_key for tool in permitted.values()):
            return
        raise HTTPException(403, "This tool is not available to your account")

    async def _skills(self):
        from bisheng.linsight.domain.services.user_skills import UserSkillsService

        # Opened and auto-enabled skills, minus server-only built-ins.
        return {
            skill.id: skill
            for skill, _ in await UserSkillsService(self.user.user_id).records()
            if served_to_desktop(skill)
        }

    async def publish(self, kind: str, resource_id: int, enabled: bool):
        raise HTTPException(410, "Capabilities follow resource permissions; manage the resource directly")

    async def _executor(self, tool_id: int, require_personal_switch: bool = True):
        from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
        from bisheng.tool.domain.services.executor import ToolExecutor

        return await ToolExecutor.init_by_tool_id(
            tool_id=tool_id,
            user_id=self.user.user_id,
            app_id="desktop-work",
            app_name="Desktop Work",
            app_type=ApplicationTypeEnum.DSH_DESKTOP,
            require_personal_switch=require_personal_switch,
        )

    @staticmethod
    def _tool_name(tool) -> str | None:
        """Use persisted machine identities, never editable titles or database IDs.

        API/MCP tool_key is an MD5 executor key. Their original operationId/name
        is retained in extra by ToolServices.parse_openapi_schema/parse_mcp_schema.
        Normalize only this persisted identity; the directory detects all aliases.
        Reserve 14 characters for the Desktop mcp__bisheng__ namespace.
        """
        kind = getattr(tool, "is_preset", None)
        if kind == 1:
            name = getattr(tool, "tool_key", None)
            if name in IMAGE_TOOL_KEYS:
                return "image_generation"
        elif kind in (0, 2):
            extra = getattr(tool, "extra", None)
            try:
                extra = json.loads(extra) if isinstance(extra, str) else extra
            except (ValueError, TypeError):
                return None
            name = extra.get("operationId" if kind == 0 else "name") if isinstance(extra, dict) else None
        else:
            return None
        if not isinstance(name, str) or re.fullmatch(r"[a-fA-F0-9]{32}", name):
            return None
        # Avoid partial transliteration of non-ASCII identities. Operators must
        # configure an explicit machine identity rather than a display-name slug.
        if not name.isascii():
            return None
        name = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        if (
            len(name) > 50
            or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", name)
            or name.startswith("bisheng_tool_")
        ):
            return None
        return name

    @staticmethod
    def _named_tools(tools):
        names = {}
        for tool_id, tool in tools.items():
            name = WorkCapabilitiesService._tool_name(tool)
            if name is None:
                logger.warning("Work tool has no safe stable name id={}", tool_id)
                continue
            names.setdefault("image_generation" if name in IMAGE_TOOL_KEYS else name, []).append(tool_id)
        image_ids = names.get("image_generation", [])
        if image_ids and not any(tools[tool_id].is_preset == 1 for tool_id in image_ids):
            del names["image_generation"]
        return names

    async def list_tools(self):
        result = []
        tools, exempt = await self._tool_access()
        for name, ids in self._named_tools(tools).items():
            if len(ids) != 1:
                logger.warning("Ambiguous Work tool name={} ids={}", name, ids)
                continue
            tool_id = ids[0]
            tool = tools[tool_id]
            try:
                executor = await self._executor(tool_id, tool_id not in exempt)
                schema = self._schema(executor)
            except (ValueError, KeyError, RuntimeError, PermissionError, OSError, HTTPException) as exc:
                # A tool awaiting connection setup is optional to the rest of the directory.
                logger.warning("Work tool setup pending id={} error={}", tool_id, type(exc).__name__)
                continue
            version = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
            title = "图像生成" if getattr(tool, "is_preset", None) == 1 and name in IMAGE_TOOL_KEYS else tool.name
            result.append(
                {
                    "name": name,
                    # Only the Work projection changes. The original id still owns auth and billing.
                    "title": title,
                    "description": IMAGE_DESCRIPTION if name == "image_generation" else tool.desc or title,
                    "inputSchema": schema,
                    "_meta": {"bisheng.tool_id": tool_id, "bisheng.schema_hash": version},
                }
            )
        return sorted(result, key=lambda tool: tool["name"])

    @staticmethod
    def _schema(executor):
        schema = executor.args_schema
        if isinstance(schema, dict):
            return schema
        return executor.get_input_schema().model_json_schema()

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        if name.removeprefix("mcp__bisheng__") in IMAGE_TOOL_KEYS:
            name = "image_generation"
        if (
            len(name) > 50
            or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", name)
            or name.startswith("bisheng_tool_")
        ):
            raise HTTPException(404, "Tool is unavailable")
        allowed_tools, exempt = await self._tool_access()
        ids = self._named_tools(allowed_tools).get(name, [])
        if not ids:
            raise HTTPException(403, "Tool is unavailable for this user")
        if len(ids) != 1:
            raise HTTPException(409, "Tool name is ambiguous; resolve duplicate capability names")
        tool_id = ids[0]
        if name == "image_generation" and getattr(allowed_tools[tool_id], "is_preset", None) != 1:
            raise HTTPException(409, "Reserved image tool name; resolve conflicting capabilities")
        executor = await self._executor(tool_id, tool_id not in exempt)
        # Validate against the current executable schema; the model controls only arguments.
        import jsonschema
        from referencing import Registry

        from bisheng.dsh.work_mcp import current_work_connection
        from bisheng.tool.domain.services.mcp_turn import interactive_turn

        jsonschema.validate(arguments, self._schema(executor), registry=Registry())
        operation_id = str(uuid4())
        work_images = None
        connection = current_work_connection.get()
        ticket = connection.headers.get("X-Bisheng-Operation-Id") if connection else None
        chat = None
        if getattr(allowed_tools[tool_id], "is_preset", None) == 2 and ticket and connection:
            conversation = connection.headers.get("X-Bisheng-Conversation-Id", "")
            if re.fullmatch(r"[a-f0-9]{32}", conversation) and re.fullmatch(r"[a-f0-9]{32}", ticket):
                # Local conversation keys route cards only. Actor and tenant come solely from admission.
                chat, operation_id = "work:" + conversation, ticket
        if name == "image_generation":
            from bisheng.dsh.domain.services.work_images import WorkImages
            from bisheng.tool.domain.services.image_runtime import needs_image, unclear_selection

            if ticket or "image_refs" in arguments:
                work_images = WorkImages(self)
                images, operation_id = await work_images.bind(tool_id, arguments.get("image_refs"), ticket)
                executor = images.bind(executor)
            elif needs_image(arguments.get("query", "")) or unclear_selection(arguments.get("query", ""), 0):
                raise ImageGenerationError("请先选择原图，当前客户端不支持时请升级后重新选择。")
        await self.publications.audit(
            self.user, "call", "tool", tool_id, {"operation_id": operation_id, "status": "STARTED"}
        )
        try:
            async with asyncio.timeout(60):
                with interactive_turn(self.user, chat, operation_id):
                    result = await executor.ainvoke(arguments)
                if work_images:
                    result = await work_images.status(operation_id)
                if getattr(allowed_tools[tool_id], "is_preset", None) == 2:
                    payload = result
                    if isinstance(payload, str):
                        try:
                            payload = json.loads(payload)
                        except json.JSONDecodeError:
                            # Legacy MCP clients may return plain text on success.
                            payload = None
                    if isinstance(payload, dict) and payload.get("isError") is True:
                        raise HTTPException(502, "Enterprise MCP execution failed")
        except BaseException:
            await self.publications.audit(
                self.user, "call", "tool", tool_id, {"operation_id": operation_id, "status": "INCOMPLETE"}
            )
            raise
        await self.publications.audit(
            self.user, "call", "tool", tool_id, {"operation_id": operation_id, "status": "SUCCEEDED"}
        )
        return result

    async def list_skills(self):
        return [self._skill_info(skill) for skill in (await self._skills()).values()]

    def _skill_info(self, skill):
        return {
            "id": skill.id,
            "name": f"bisheng-{self.user.tenant_id}-{skill.id}-{skill.name}"[:64].rstrip("-"),
            "title": skill.display_name or skill.name,
            "description": skill.description,
            "version": skill.content_hash,
            "uri": f"bisheng-skill://{self.user.tenant_id}/{skill.id}/{skill.content_hash}",
        }

    async def read_skill(self, uri: str):
        match = re.fullmatch(r"bisheng-skill://([1-9][0-9]*)/([1-9][0-9]*)/([a-f0-9]{64})", uri)
        if not match or int(match[1]) != self.user.tenant_id:
            raise HTTPException(404, "Skill is unavailable")
        skill_id = int(match[2])
        skill = (await self._skills()).get(skill_id)
        if skill is None or skill.content_hash != match[3]:
            raise HTTPException(409, "Skill changed or is unavailable; refresh the catalog")
        bundle = await asyncio.to_thread(self._read_bundle, skill)
        if not set(bundle["tool_ids"]).issubset((await self._visible_tools())[1]):
            raise HTTPException(403, "Skill tools are unavailable for this user")
        # A resource change during object-storage IO invalidates this download.
        current = (await self._skills()).get(skill_id)
        if current is None or current.content_hash != skill.content_hash:
            raise HTTPException(409, "Skill changed while loading")
        await self.publications.audit(
            self.user, "load", "skill", skill_id, {"version": skill.content_hash, "status": "SUCCEEDED"}
        )
        return {**self._skill_info(skill), **bundle}

    async def skill_dependencies(self, skill_id: int, version: str):
        from bisheng.linsight.domain.services.skill_service import SkillService
        from bisheng.linsight.domain.services.skill_store import parse_skill_md

        skill = (await self._skills()).get(skill_id)
        if skill is None or skill.content_hash != version:
            raise HTTPException(409, "Skill changed or is unavailable; refresh the catalog")
        # Reuse the current runtime's complete, binary-safe bundle verification.
        files = await asyncio.to_thread(
            SkillService()._load_existing_bundle,
            self.user.tenant_id,
            skill.name,
            version,
            owner_user_id=skill.owner_user_id,
        )
        metadata, _ = parse_skill_md(files["SKILL.md"].decode("utf-8"))
        dependencies = self._dependencies(metadata)
        if not set(dependencies).issubset((await self._visible_tools())[1]):
            raise HTTPException(403, "Skill tools are unavailable for this user")
        current = (await self._skills()).get(skill_id)
        if current is None or current.content_hash != version:
            raise HTTPException(409, "Skill changed while loading")
        return dependencies

    @staticmethod
    def _dependencies(metadata):
        extra = metadata.get("metadata")
        if extra is None:
            extra = {}
        if not isinstance(extra, dict):
            raise HTTPException(422, "Invalid Skill metadata")
        work = extra.get("bisheng-work", {})
        if not isinstance(work, dict):
            raise HTTPException(422, "Invalid Skill Work metadata")
        dependencies = work.get("tool_ids", [])
        if not isinstance(dependencies, list) or any(type(key) is not int or key < 1 for key in dependencies):
            raise HTTPException(422, "Invalid Skill tool dependencies")
        return dependencies

    def _read_bundle(self, skill):
        from bisheng.linsight.domain.services.skill_store import (
            SkillStore,
            bundle_content_hash,
            is_secret_file,
            parse_skill_md,
        )

        store = SkillStore()
        entries = store.list_files(
            self.user.tenant_id, skill.name, skill.content_hash, owner_user_id=skill.owner_user_id
        )
        if len(entries) > MAX_BUNDLE_FILES or sum(entry["size"] for entry in entries) > MAX_BUNDLE_BYTES:
            raise HTTPException(413, "Skill exceeds Desktop bundle limits")
        files = {
            entry["path"]: store.read_bytes(
                self.user.tenant_id, skill.name, skill.content_hash, entry["path"], owner_user_id=skill.owner_user_id
            )
            for entry in entries
        }
        if sum(len(data) for data in files.values()) > MAX_BUNDLE_BYTES:
            raise HTTPException(413, "Skill exceeds Desktop bundle limits")
        if "SKILL.md" not in files or bundle_content_hash(files) != skill.content_hash:
            raise HTTPException(409, "Skill bundle integrity check failed")
        # Credentials are for the platform's own executor; the Desktop never receives them.
        files = {path: data for path, data in files.items() if not is_secret_file(path)}
        metadata, content = parse_skill_md(files["SKILL.md"].decode("utf-8"))
        dependencies = self._dependencies(metadata)
        return {
            "content": content,
            "tool_ids": dependencies,
            "files": [
                {"path": path, "data": base64.b64encode(data).decode(), "sha256": hashlib.sha256(data).hexdigest()}
                for path, data in sorted(files.items())
            ],
        }
