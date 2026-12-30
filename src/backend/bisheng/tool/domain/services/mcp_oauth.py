"""Personal MCP authorization. Only this service opens grants or sends authorized calls."""

import asyncio
import hashlib
import json
import re
import secrets
import time

from jsonschema import Draft202012Validator, SchemaError
from loguru import logger

from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.tool import McpOAuthError
from bisheng.core.config.secret_crypto import decrypt_token, encrypt_token
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.mcp_manage import oauth
from bisheng.mcp_manage.oauth import trusted_profile
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao, assert_tool_ready
from bisheng.tool.domain.models.mcp_oauth import McpOAuthTransaction
from bisheng.tool.domain.repositories.mcp_oauth import McpOAuthRepository
from bisheng.user.application.runtime_identity import read_current_person_records, resolve_preview_person
from bisheng.user.domain.models.user import UserDao
from bisheng.user.domain.schemas.credential_reference import valid_browser_reference_shape
from bisheng.utils import generate_uuid


def oauth_version(schema):
    try:
        value = json.loads(schema) if isinstance(schema, str) else schema
    except ValueError:
        return None
    if not isinstance(value, dict) or value.get("auth_mode") != "user_oauth":
        return None
    if not isinstance(value.get("version_id"), str) or not value["version_id"]:
        raise McpOAuthError("stale")
    return value["version_id"]


def session_id_of(login_user):
    ref = getattr(login_user, "_runtime_credential_reference", None) or {}
    sid = ref.get("session_id")
    if (
        not valid_browser_reference_shape(ref)
        or ref.get("kind") != "platform_session"
        or ref.get("user_id") != login_user.user_id
        or ref.get("tenant_id") != login_user.tenant_id
        or login_user.tenant_id != get_current_tenant_id()
    ):
        raise McpOAuthError("identity")
    return sid


def _seal(context, data):
    try:
        return encrypt_token(json.dumps([context, data])).decode("ascii")
    except ValueError:
        raise McpOAuthError("unavailable") from None


def _open(context, cipher):
    try:
        actual, data = json.loads(decrypt_token(cipher))
        if actual == context:
            return data
    except ValueError:
        pass
    raise McpOAuthError("unavailable")


def _digest(state):
    return hashlib.sha256(state.encode()).hexdigest()


def _client_context(v):
    return ["client", v.tenant_id, v.id, v.url, v.details["client_id"], v.details["profile"]]


def _client_secret(v):
    return _open(_client_context(v), v.client_cipher) if v.client_cipher else ""


def _schema(v):
    # A pre-upgrade worker only sees the nested transport type. It must reject a
    # personal tool before connecting, even when the server also allows anonymous access.
    return {
        "auth_mode": "user_oauth",
        "version_id": v.id,
        "mcpServers": {v.name: {"url": v.url, "type": "streamable_user_oauth"}},
    }


def _profile(v):
    profile = trusted_profile(v.tenant_id, v.url)
    if v.details.get("profile") != profile.fingerprint:
        raise McpOAuthError("stale")
    return profile


def _check_preview(catalog):
    if not catalog:
        raise McpOAuthError("denied")
    for tool in catalog.values():
        schema = tool["inputSchema"]
        try:
            Draft202012Validator.check_schema(schema)
        except (SchemaError, RecursionError):
            raise McpOAuthError("unavailable") from None
        if schema.get("type") != "object" or any(
            not isinstance(field, dict) for field in schema.get("properties", {}).values()
        ):
            raise McpOAuthError("unavailable")


def _masked(subject):
    return "***" + (subject[-3:] if len(subject) > 4 else "")


class McpOAuthService:
    def __init__(self, user_id: int):
        self.tid = get_current_tenant_id()
        if not self.tid or type(user_id) is not int or user_id <= 0:
            raise McpOAuthError("identity")
        self.uid = user_id
        self.repo = McpOAuthRepository(self.tid, self.uid)

    async def _live(self, group_id, key):
        if get_current_tenant_id() != self.tid:
            raise McpOAuthError("stale")
        v = await self.repo.version(key)
        if v.status != "published" or v.tool_type_id != group_id:
            raise McpOAuthError("stale")
        row = await GptsToolsDao.aget_one_tool_type(group_id)
        if (
            not row
            or row.tenant_id != self.tid
            or row.is_delete
            or row.is_preset != ToolPresetType.MCP.value
            or row.server_host != v.url
            or oauth_version(row.openapi_schema) != key
            or json.loads(row.openapi_schema) != _schema(v)
        ):
            raise McpOAuthError("stale")
        try:
            assert_tool_ready(row)
            person = await resolve_preview_person(self.uid)
            if person.tenant_id != self.tid:
                raise McpOAuthError("identity")
            await require_business_action(person, resource_type="tool", resource_id=group_id, action="visible")
        except BaseErrorCode:
            raise McpOAuthError("denied") from None
        return v, _profile(v)

    async def _employee(self, profile):
        employee, state, tenant = (await read_current_person_records([self.uid])).get(self.uid, (None, None, None))
        if (
            state != "active"
            or tenant != self.tid
            or not employee
            or employee.source != profile.source
            or not employee.external_id
            or not employee.external_id.strip()
        ):
            raise McpOAuthError("identity")
        matches = await UserDao.aget_users_by_external_id(employee.external_id)
        candidates = [u.user_id for u in matches if u.source == profile.source and u.delete == 0]
        if candidates != [self.uid]:
            raise McpOAuthError("identity")
        return employee.external_id

    async def _verify(self, v, profile, grant, previous=None):
        employee_id = await self._employee(profile)
        proof = await oauth.identity(profile, grant, v.details["scopes"])
        subject = proof.get("sub")
        if (
            proof.get("active") is not True
            or proof.get("enterprise") != profile.enterprise
            or proof.get("employee_id") != employee_id
            or not isinstance(subject, str)
            or not subject.strip()
            or len(subject) > 255
            or (previous and (previous["subject"] != subject or previous["employee_id"] != employee_id))
        ):
            raise McpOAuthError("identity")
        grant.update(subject=subject, employee_id=employee_id)

    def _grant_context(self, v, generation):
        return ["grant", self.tid, self.uid, v.tool_type_id, v.id, v.details["profile"], generation]

    def _grant(self, v, row):
        return _open(self._grant_context(v, row.generation), row.grant_cipher) if row and row.grant_cipher else None

    async def _check_employee(self, profile, row, grant):
        try:
            employee = await self._employee(profile)
            if grant and employee != grant["employee_id"]:
                raise McpOAuthError("identity")
        except McpOAuthError:
            if grant:
                await self.repo.invalidate(row.version_id, row.revision)
            raise

    async def status(self, group_id, version_id):
        v, profile = await self._live(group_id, version_id)
        row = await self.repo.connection(v.id)
        grant = self._grant(v, row)
        await self._check_employee(profile, row, grant)
        connected = bool(grant and (grant["expires_at"] > time.time() or grant["refresh_token"]))
        return {
            "name": v.name,
            "purpose": v.details["purpose"],
            "enterprise": profile.enterprise,
            "scopes": grant["scopes"] if connected else profile.initial_scopes or v.details["scopes"],
            "account": _masked(grant["subject"]) if connected else "",
            "connected": connected,
            "generation": row.generation if row else 0,
            "authorization_id": row.authorization_id if connected else None,
        }

    async def authorize(
        self, group_id, version_id, session_id, operation_id, scopes=None, *, generation=None, expires_at=None
    ):
        v, profile = await self._live(group_id, version_id)
        await self._employee(profile)
        row = await self.repo.connection(version_id)
        grant = self._grant(v, row)
        requested = oauth.valid_scopes(scopes if scopes is not None else profile.initial_scopes or v.details["scopes"])
        if grant:
            requested = sorted(set(requested) | set(grant["scopes"]))
        current = row.generation if row else 0
        if generation is not None and generation != current:
            raise McpOAuthError("stale")
        return await self._begin(v, profile, session_id, operation_id, requested, current, expires_at)

    async def _begin(self, v, profile, session_id, operation_id, scopes, generation, expires_at=None):
        deadline = int(time.time()) + 600
        if expires_at is not None:
            deadline = min(deadline, int(expires_at))
            if deadline <= time.time():
                raise McpOAuthError("stale")
        if not set(scopes) <= set(v.details["scopes"]) or not re.fullmatch("[a-f0-9]{32}", session_id or ""):
            raise McpOAuthError("denied")
        state = secrets.token_urlsafe(32)
        url, verifier = oauth.authorization_url(profile, v.details["client_id"], scopes, state)
        ticket = McpOAuthTransaction(
            tenant_id=self.tid,
            user_id=self.uid,
            version_id=v.id,
            state_digest=_digest(state),
            operation_id=operation_id,
            expires_at=deadline,
        )
        ticket.request_cipher = _seal(
            self._ticket_context(ticket),
            {
                "verifier": verifier,
                "session_id": session_id,
                "scopes": scopes,
                "revision": v.revision,
                "generation": generation,
            },
        )
        await self.repo.issue(v, ticket, generation)
        return {"authorization_url": url}

    def _ticket_context(self, ticket):
        return [
            "authorization",
            self.tid,
            self.uid,
            ticket.version_id,
            ticket.state_digest,
            ticket.operation_id,
            ticket.expires_at,
        ]

    async def cancel(self, operation_id):
        await self.repo.cancel(operation_id)

    async def callback(self, user, state, issuer, code):
        from bisheng.user.platform_auth_runtime import platform_auth_service

        session_id = session_id_of(user)
        ticket = await self.repo.claim(_digest(state))
        request = _open(self._ticket_context(ticket), ticket.request_cipher)
        v = await self.repo.version(ticket.version_id)
        if request["revision"] != v.revision or request["session_id"] != session_id:
            raise McpOAuthError("stale")
        preview = v.status == "authorizing" and v.owner_id == self.uid
        stage = "authorize"
        try:
            if preview:
                from bisheng.tool.domain.services.mcp_oauth_admin import require_manager

                await require_manager(user, v.tool_type_id)
                profile = _profile(v)
            else:
                v, profile = await self._live(v.tool_type_id, v.id)
            if issuer != profile.issuer or not code or len(code) > 4096:
                raise McpOAuthError("denied")
            secret = _client_secret(v)
            grant = await oauth.exchange(
                profile, v.details, secret, code=code, verifier=request["verifier"], requested=request["scopes"]
            )
            stage = "identity"
            previous = None if preview else self._grant(v, await self.repo.connection(v.id))
            if previous and not set(request["scopes"]) <= set(grant["scopes"]):
                raise McpOAuthError("scope")
            await self._verify(v, profile, grant, previous)
            if preview:
                stage = "catalog"
                catalog = await oauth.PersonalMcpClient(
                    profile, grant, v.details["scopes"], ticket.operation_id, secret
                ).catalog()
                _check_preview(catalog)
                await require_manager(user, v.tool_type_id)
            else:
                await self._live(v.tool_type_id, v.id)
            await platform_auth_service().validate_reference(user._runtime_credential_reference)
            if grant["employee_id"] != await self._employee(profile):
                raise McpOAuthError("identity")
            if preview:
                v.details = {
                    **v.details,
                    "tools": list(catalog.values()),
                    "account": _masked(grant["subject"]),
                    "stage": "catalog",
                }
                v.status = "verified"
                # The administrator's preview grant has no persistent representation.
                await self.repo.finish(ticket, v, 0)
            else:
                generation = request["generation"]
                await self.repo.finish(ticket, v, generation, _seal(self._grant_context(v, generation), grant))
        except BaseErrorCode:
            if preview and v.status == "authorizing":
                v.status = "failed"
                v.details = {**v.details, "stage": stage}
                await self.repo.finish(ticket, v, 0)
            raise

    async def connections(self):
        result = []
        for row in await self.repo.connections():
            v = await self.repo.version(row.version_id)
            if v.status != "published" or (not row.grant_cipher and not row.generation):
                continue
            group = await GptsToolsDao.aget_one_tool_type(v.tool_type_id)
            if (
                not group
                or group.is_delete
                or group.tenant_id != self.tid
                or oauth_version(group.openapi_schema) != v.id
            ):
                continue
            status = "disconnected"
            account = ""
            if row.grant_cipher:
                status = "expired"
                try:
                    profile = _profile(v)
                    grant = self._grant(v, row)
                    if grant["employee_id"] != await self._employee(profile):
                        raise McpOAuthError("identity")
                    account = _masked(grant["subject"])
                    if grant["expires_at"] > time.time() or grant["refresh_token"]:
                        status = "connected"
                except McpOAuthError as exc:
                    if exc.reason == "identity":
                        await self.repo.invalidate(v.id, row.revision)
            result.append(
                {
                    "tool_type_id": v.tool_type_id,
                    "name": v.name,
                    "enterprise": v.details["enterprise"],
                    "account": account,
                    "status": status,
                }
            )
        return result

    async def disconnect(self, group_id):
        group = await GptsToolsDao.aget_one_tool_type(group_id)
        if not group or group.tenant_id != self.tid:
            raise McpOAuthError("stale")
        v = await self.repo.version(oauth_version(group.openapi_schema))
        if v.tool_type_id != group_id:
            raise McpOAuthError("stale")
        row = await self.repo.invalidate(v.id)
        revoked = False
        if row and row.grant_cipher:
            try:
                revoked = await oauth.revoke(_profile(v), v.details, _client_secret(v), self._grant(v, row))
            except McpOAuthError:
                pass
        return {"revoked": revoked}

    async def _access(self, v, profile, generation):
        owner = generate_uuid()
        # A short renewable credential lease belongs to the database, not to this process.
        for _ in range(200):
            row = await self.repo.connection(v.id)
            if not row or row.generation != generation:
                raise McpOAuthError("stale")
            grant = self._grant(v, row)
            if not grant:
                raise McpOAuthError("reconnect")
            if grant["expires_at"] > time.time() + 15 or (
                not grant["refresh_token"] and grant["expires_at"] > time.time()
            ):
                try:
                    await self._verify(v, profile, grant, grant)
                except McpOAuthError as exc:
                    if exc.reason in {"identity", "reconnect"}:
                        await self.repo.invalidate(v.id, row.revision)
                    raise
                return row, grant
            if not grant["refresh_token"]:
                await self.repo.invalidate(v.id, row.revision)
                raise McpOAuthError("reconnect")
            if not await self.repo.start_refresh(row, owner):
                await asyncio.sleep(0.1)
                continue
            cipher = None
            try:
                if grant["employee_id"] != await self._employee(profile):
                    raise McpOAuthError("identity")
                renewed = await oauth.exchange(
                    profile,
                    v.details,
                    _client_secret(v),
                    refresh_token=grant["refresh_token"],
                    requested=grant["scopes"],
                )
                await self._verify(v, profile, renewed, grant)
                cipher = _seal(self._grant_context(v, generation), renewed)
            except McpOAuthError as exc:
                if exc.reason in {"reconnect", "identity"}:
                    await self.repo.invalidate(v.id, row.revision)
                else:
                    await self.repo.finish_refresh(row, owner, None)
                raise
            await self.repo.finish_refresh(row, owner, cipher)
            row.revision += 1
            return row, renewed
        raise McpOAuthError("unavailable")

    async def invoke(
        self,
        group_id,
        version_id,
        generation,
        name,
        arguments,
        operation_id,
        *,
        confirmed=False,
        before_send=None,
        on_dispatch=None,
    ):
        v, profile = await self._live(group_id, version_id)
        tool = next((x for x in v.details["tools"] if x["name"] == name), None)
        if not tool:
            raise McpOAuthError("denied")
        write = tool["annotations"]["readOnlyHint"] is not True
        if write and not confirmed:
            raise McpOAuthError("confirm")
        row, grant = await self._access(v, profile, generation)
        try:
            client = oauth.PersonalMcpClient(profile, grant, v.details["scopes"], operation_id, _client_secret(v))
            current = (await client.catalog()).get(name)
            if current != tool:
                raise McpOAuthError("denied")
            if before_send:
                await before_send()
            # Directory lookup and billing can outlive permissions or employee mappings.
            await self._live(group_id, version_id)
            await self._check_employee(profile, row, grant)
            active = await self.repo.connection(version_id)
            if not active or active.revision != row.revision or active.generation != generation:
                raise McpOAuthError("stale")
            if on_dispatch:
                on_dispatch()
            result = await client.invoke(name, arguments, write=write)
        except McpOAuthError as exc:
            logger.info("MCP operation={} outcome={}", operation_id, exc.reason)
            if exc.reason == "reconnect":
                await self.repo.invalidate(v.id, row.revision)
            if exc.reason == "scope" and not set(exc.scopes) - set(grant["scopes"]):
                raise McpOAuthError("denied") from None
            raise
        logger.info("MCP operation={} outcome=completed", operation_id)
        return result
