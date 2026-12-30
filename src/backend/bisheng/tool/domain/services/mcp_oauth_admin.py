"""Management-only draft validation, personal preview and explicit catalog promotion."""

import json
import time

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.tool import McpOAuthError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.mcp_manage import oauth
from bisheng.permission.application.business_authorization import batch_check_business_actions, require_business_action
from bisheng.role.domain.services.quota_service import QuotaResourceType, QuotaService
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsTypeRead
from bisheng.tool.domain.models.mcp_oauth import McpOAuthVersion
from bisheng.tool.domain.services.mcp_oauth import (
    McpOAuthService,
    _client_context,
    _client_secret,
    _digest,
    _profile,
    _schema,
    _seal,
    session_id_of,
)
from bisheng.tool.domain.services.tool import ToolServices
from bisheng.utils import generate_uuid, md5_hash


class DraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str | None = Field(default=None, max_length=36)
    tool_type_id: int | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=125)
    url: str = Field(min_length=1, max_length=255)
    client_id: str = Field(default="", max_length=512)
    client_secret: SecretStr | None = Field(default=None, max_length=4096)
    scopes: list[str] = Field(default_factory=list)
    purpose: str = Field(default="", max_length=255)


async def require_manager(user, group_id):
    if user.tenant_id != get_current_tenant_id():
        raise McpOAuthError("denied")
    if not user.is_admin():
        await user.assert_effective_web_menu_contains(user.user_id, "tool")
    if not group_id:
        return None
    await require_business_action(user, resource_type="tool", resource_id=group_id, action="edit")
    group = await GptsToolsDao.aget_one_tool_type(group_id)
    if not group or group.is_delete or group.tenant_id != user.tenant_id or group.is_preset != ToolPresetType.MCP.value:
        raise McpOAuthError("denied")
    return group


class McpOAuthAdminService(McpOAuthService):
    def __init__(self, user):
        super().__init__(user.user_id)
        self.user = user

    async def _draft(self, key, *, editable=False):
        v = await self.repo.version(key)
        if (
            v.status == "retired"
            or (v.owner_id != self.uid and v.status != "published")
            or (editable and v.status == "published")
        ):
            raise McpOAuthError("stale")
        await require_manager(self.user, v.tool_type_id)
        return v

    async def _view(self, v, *, include_apps=True):
        details = v.details
        expired = v.status == "authorizing" and details.get("expires_at", 0) <= time.time()
        apps = []
        if v.tool_type_id and include_apps and v.status in {"verified", "published"}:
            for kind, names in (await self.repo.affected_apps(v.tool_type_id)).items():
                if not names:
                    continue
                allowed = await batch_check_business_actions(
                    self.user, resource_type=kind, resource_ids=tuple(names), actions=("visible",)
                )
                apps.extend(name for key, name in names.items() if "visible" in allowed.get(str(key), ()))
        return {
            "id": v.id,
            "revision": v.revision,
            "tool_type_id": v.tool_type_id,
            "name": v.name,
            "url": v.url,
            "client_id": details["client_id"],
            "purpose": details["purpose"],
            "redirect_uri": details["redirect_uri"],
            "issuer": details.get("issuer", ""),
            "has_secret": bool(v.client_cipher),
            "scopes": details["scopes"],
            "supported_scopes": details.get("supported_scopes", []),
            "status": "failed" if expired else v.status,
            "stage": details["stage"],
            "enterprise": details["enterprise"],
            "account": details.get("account", "") if self.uid == v.owner_id else "",
            "tools": details.get("tools", []),
            "affected_apps": apps,
        }

    async def list_drafts(self):
        await require_manager(self.user, None)
        rows = []
        for v in await self.repo.drafts():
            try:
                await require_manager(self.user, v.tool_type_id)
            except BaseErrorCode:
                continue
            rows.append(await self._view(v, include_apps=False))
        return rows

    async def detail(self, key):
        return await self._view(await self._draft(key))

    async def save(self, req: DraftInput):
        old = await self._draft(req.id) if req.id else None
        if old and req.tool_type_id and old.tool_type_id != req.tool_type_id:
            raise McpOAuthError("stale")
        group_id = old.tool_type_id if old else req.tool_type_id
        group = await require_manager(self.user, group_id)
        oauth.registered_resource(self.tid, req.url)
        try:
            profile = oauth.trusted_profile(self.tid, req.url)
        except McpOAuthError:
            profile = None
        details = {
            "stage": "draft",
            "profile": profile.fingerprint if profile else "",
            "redirect_uri": oauth.redirect_uri(),
            "client_id": req.client_id,
            "purpose": req.purpose,
            "scopes": oauth.valid_scopes(req.scopes),
            "enterprise": profile.enterprise if profile else "",
            "base": _digest(group.openapi_schema) if group else "",
        }
        secret = req.client_secret.get_secret_value() if req.client_secret else ""
        if old and profile and old.details.get("profile") == profile.fingerprint:
            if old.details["client_id"] == req.client_id and not secret:
                secret = _client_secret(old)
            if old.details.get("issuer"):
                details.update({k: old.details[k] for k in ("issuer", "methods", "supported_scopes")})
                details["stage"] = "discover"
        if not old or old.status == "published":
            v = McpOAuthVersion(
                tenant_id=self.tid, owner_id=self.uid, tool_type_id=group_id, name=req.name, url=req.url
            )
        else:
            v = old
        v.status = "discovered" if details.get("issuer") else "draft"
        v.name, v.url, v.details = req.name, req.url, details
        v.client_cipher = _seal(_client_context(v), secret) if secret else None
        await self.repo.save(v)
        return await self._view(v)

    async def discover(self, key):
        v = await self._draft(key, editable=True)
        v.details = {
            k: value
            for k, value in v.details.items()
            if k not in ("tools", "account", "issuer", "methods", "supported_scopes")
        }
        v.details["stage"] = "discover"
        try:
            if v.details.get("profile"):
                profile = _profile(v)
            else:
                # A partial registration can acquire trust later. A secret entered
                # before binding the issuer must never follow that transition.
                profile = oauth.trusted_profile(self.tid, v.url)
                if v.details["redirect_uri"] != oauth.redirect_uri():
                    raise McpOAuthError("stale")
                v.details.update(profile=profile.fingerprint, enterprise=profile.enterprise)
                v.client_cipher = None
            info = await oauth.discover(profile)
            v.details.update(issuer=profile.issuer, **info)
            v.status = "discovered"
        except McpOAuthError:
            v.status = "failed"
            await self.repo.save(v)
            raise
        await self.repo.save(v)
        return await self._view(v)

    async def preview(self, key):
        v = await self._draft(key, editable=True)
        d = v.details
        sid = session_id_of(self.user)
        v.details = {k: value for k, value in d.items() if k not in ("tools", "account")}
        v.details["stage"] = "authorize"
        try:
            profile = _profile(v)
            choices = ("client_secret_basic", "client_secret_post") if v.client_cipher else ("none",)
            method = next((x for x in choices if x in d.get("methods", [])), None)
            if (
                not d["client_id"]
                or not d["purpose"]
                or not method
                or not set(d["scopes"]) <= set(d.get("supported_scopes", []))
                or not set(profile.initial_scopes or []) <= set(d["scopes"])
            ):
                raise McpOAuthError("unavailable")
            v.details["auth_method"] = method
            v.details["expires_at"] = int(time.time()) + 600
            v.status = "authorizing"
        except McpOAuthError:
            v.status = "failed"
            await self.repo.save(v)
            raise
        await self.repo.save(v)
        return await self._begin(v, profile, sid, generate_uuid(), d["scopes"], 0, v.details["expires_at"])

    async def publish(self, key, tools, confirmed, request, *, revision):
        v = await self._draft(key, editable=True)
        if revision != v.revision:
            raise McpOAuthError("stale")
        if not confirmed or v.status != "verified" or not tools or len(set(tools)) != len(tools):
            raise McpOAuthError("confirm")
        group = await require_manager(self.user, v.tool_type_id)
        if group and v.details["base"] != _digest(group.openapi_schema):
            raise McpOAuthError("stale")
        _profile(v)
        selected = [item for item in v.details["tools"] if item["name"] in tools]
        if len(selected) != len(tools):
            raise McpOAuthError("denied")
        children = [
            GptsTools(
                name=item["name"],
                desc=item.get("description"),
                tool_key=md5_hash(item["name"]),
                is_preset=ToolPresetType.MCP.value,
                api_params=ToolServices.convert_input_schema(item["inputSchema"]),
                extra=json.dumps(item, ensure_ascii=False),
            )
            for item in selected
        ]
        payload = GptsToolsTypeRead(
            id=v.tool_type_id,
            name=v.name,
            description=v.details["purpose"],
            server_host=v.url,
            is_preset=ToolPresetType.MCP.value,
            children=children,
            openapi_schema=json.dumps(_schema(v), ensure_ascii=False),
        )
        service = ToolServices(login_user=self.user, request=request)

        async def publish_catalog(db, group_id):
            await self.repo.promote(db, v, group_id, selected)

        if group:
            await service.update_tools(payload, _publish=publish_catalog)
        else:
            await QuotaService.check_quota(self.uid, QuotaResourceType.TOOL, self.tid, self.user, delta=len(children))
            group = await service.add_tools(payload, _publish=publish_catalog)
        return {"tool_type_id": group.id}
