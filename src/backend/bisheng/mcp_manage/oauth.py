"""Outbound authorization and single-send Streamable HTTP for registered MCP resources.

Every network request goes through the platform egress policy. Neither provider metadata
nor a challenge can choose a destination. A callback and a tool call are separate operations.
"""

import base64
import hashlib
import json
import re
import time
from urllib.parse import quote_plus, urlencode, urlsplit
from urllib.request import parse_http_list, parse_keqv_list

from mcp.client.auth.oauth2 import PKCEParameters
from mcp.types import LATEST_PROTOCOL_VERSION, CallToolResult, ListToolsResult
from pydantic import BaseModel, ConfigDict, ValidationError

from bisheng.common.errcode.tool import McpOAuthError
from bisheng.common.services.config_service import settings
from bisheng.core.config.secret_crypto import is_legacy_secret_mode
from bisheng_langchain.utils import safe_http
from bisheng_langchain.utils.egress_policy import parse_destination
from bisheng_langchain.utils.safe_http_errors import SafeHttpResponse


class McpOAuthTrust(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_min_length=1)
    tenant_id: int
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    identity_endpoint: str
    revocation_endpoint: str | None = None
    enterprise: str
    source: str
    initial_scopes: list[str] | None = None

    @property
    def fingerprint(self):
        data = self.model_dump() | {"redirect_uri": redirect_uri()}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _https(url):
    try:
        target = parse_destination(url)
        if target.scheme == "https" and "?" not in url and not re.search(r"/\.\.?(?:/|$)", url):
            return target
    except ValueError:
        pass
    raise McpOAuthError("unavailable")


def redirect_uri():
    url = settings.open_api.public_base_url.rstrip("/") + "/api/v1/tool/mcp/oauth/callback"
    _https(url)
    return url


def registered_resource(tenant_id: int, resource: str):
    """A resource may be registered before the authorization server or employee mapping is ready."""
    _https(resource)
    redirect_uri()
    rows = [p for p in settings.mcp_oauth if p.get("tenant_id") == tenant_id and p.get("resource") == resource]
    if len(rows) != 1 or is_legacy_secret_mode():
        raise McpOAuthError("unavailable")
    return rows[0]


def trusted_profile(tenant_id: int, resource: str) -> McpOAuthTrust:
    provisioned = registered_resource(tenant_id, resource)
    try:
        profile = McpOAuthTrust.model_validate(provisioned)
    except ValidationError:
        raise McpOAuthError("unavailable") from None
    if profile.source.strip().lower() in {"", "local"} or not profile.enterprise.strip():
        raise McpOAuthError("identity")
    if _https(resource).origin != _https(profile.identity_endpoint).origin:
        raise McpOAuthError("unavailable")
    for url in (profile.issuer, profile.authorization_endpoint, profile.token_endpoint, profile.revocation_endpoint):
        if url:
            _https(url)
    if profile.initial_scopes is not None:
        valid_scopes(profile.initial_scopes)
    return profile


def valid_scopes(values):
    if (
        not isinstance(values, list)
        or len(values) > 100
        or not all(isinstance(v, str) and re.fullmatch(r"[!#-\[\]-~]{1,200}", v) for v in values)
    ):
        raise McpOAuthError("scope")
    return list(dict.fromkeys(values))


async def _request(method, url, *, write=False, **kwargs):
    try:
        return await safe_http.arequest(method, url, timeout=20, **kwargs)
    except (ValueError, TimeoutError, OSError):
        raise McpOAuthError("unknown" if write else "unavailable") from None


def _json(response):
    if response.status == 200:
        try:
            body = json.loads(response.body)
            if isinstance(body, dict):
                return body
        except (ValueError, RecursionError):
            pass
    raise McpOAuthError("unavailable")


def _header(response, key):
    return next((v for k, v in response.headers.items() if k.lower() == key.lower()), "")


def _check_access(response, approved):
    if response.status not in {401, 403}:
        return
    scheme, _, params = _header(response, "www-authenticate").partition(" ")
    if scheme.lower() == "bearer":
        try:
            challenge = parse_keqv_list(parse_http_list(params))
        except ValueError:
            challenge = {}
        if challenge.get("error") == "insufficient_scope":
            needed = challenge.get("scope", "").split()
            if needed and set(needed) <= set(approved):
                raise McpOAuthError("scope", needed)
            raise McpOAuthError("scope_limit")
    raise McpOAuthError("reconnect" if response.status == 401 else "denied")


async def discover(profile: McpOAuthTrust):
    resource = urlsplit(profile.resource)
    root = f"https://{resource.netloc}/.well-known/oauth-protected-resource"
    r = await _request("GET", root + resource.path)
    if r.status == 404 and resource.path:
        r = await _request("GET", root)
    protected = _json(r)
    servers = protected.get("authorization_servers")
    if protected.get("resource") != profile.resource or not isinstance(servers, list) or profile.issuer not in servers:
        raise McpOAuthError("unavailable")
    issuer = urlsplit(profile.issuer)
    metadata = _json(
        await _request(
            "GET", f"https://{issuer.netloc}/.well-known/oauth-authorization-server{issuer.path.rstrip('/')}"
        )
    )
    for field in ("issuer", "authorization_endpoint", "token_endpoint", "revocation_endpoint"):
        expected = getattr(profile, field)
        if expected and metadata.get(field) != expected:
            raise McpOAuthError("unavailable")
    for field, required in [("code_challenge_methods_supported", "S256"), ("response_types_supported", "code")]:
        if not isinstance(metadata.get(field), list) or required not in metadata[field]:
            raise McpOAuthError("unavailable")
    if metadata.get("authorization_response_iss_parameter_supported") is not True:
        raise McpOAuthError("unavailable")
    scopes = valid_scopes(protected.get("scopes_supported", metadata.get("scopes_supported", [])))
    methods = metadata.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
    if not isinstance(methods, list):
        raise McpOAuthError("unavailable")
    return {
        "supported_scopes": scopes,
        "methods": [x for x in ("client_secret_basic", "client_secret_post", "none") if x in methods],
    }


def authorization_url(profile, client_id, scopes, state):
    pkce = PKCEParameters.generate()
    params = {
        "response_type": "code",
        "client_id": client_id,
        "resource": profile.resource,
        "redirect_uri": redirect_uri(),
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": pkce.code_challenge,
    }
    if scopes:
        params["scope"] = " ".join(scopes)
    return profile.authorization_endpoint + "?" + urlencode(params), pkce.code_verifier


async def _client_post(url, details, secret, data):
    headers = {"Accept": "application/json"}
    method = details["auth_method"]
    client_id = details["client_id"]
    if method == "client_secret_basic":
        credentials = f"{quote_plus(client_id)}:{quote_plus(secret)}"
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
    else:
        data["client_id"] = client_id
        if method == "client_secret_post":
            data["client_secret"] = secret
    return await _request("POST", url, headers=headers, data=data)


async def exchange(profile, details, secret, *, code=None, verifier=None, refresh_token=None, requested):
    data = {"resource": profile.resource}
    if refresh_token:
        data.update(grant_type="refresh_token", refresh_token=refresh_token)
    else:
        data.update(grant_type="authorization_code", code=code, code_verifier=verifier, redirect_uri=redirect_uri())
    response = await _client_post(profile.token_endpoint, details, secret, data)
    if response.status in {400, 401}:
        try:
            if json.loads(response.body).get("error") == "invalid_grant":
                raise McpOAuthError("reconnect")
        except (ValueError, AttributeError):
            pass
    grant = _json(response)
    token = grant.get("access_token")
    refresh = grant.get("refresh_token", refresh_token)
    expiry = grant.get("expires_in")
    scope = grant.get("scope", " ".join(requested))
    if (
        not isinstance(token, str)
        or not token
        or str(grant.get("token_type")).lower() != "bearer"
        or type(expiry) is not int
        or expiry <= 0
        or not isinstance(scope, str)
        or (refresh is not None and (not isinstance(refresh, str) or not refresh))
    ):
        raise McpOAuthError("unavailable")
    scopes = valid_scopes(scope.split())
    if not set(scopes) <= set(requested):
        raise McpOAuthError("denied")
    return {"access_token": token, "refresh_token": refresh, "expires_at": int(time.time()) + expiry, "scopes": scopes}


async def revoke(profile, details, secret, grant):
    if not profile.revocation_endpoint:
        return False
    key = "refresh_token" if grant.get("refresh_token") else "access_token"
    r = await _client_post(profile.revocation_endpoint, details, secret, {"token": grant[key], "token_type_hint": key})
    return r.status == 200


async def identity(profile, grant, approved):
    r = await _request("GET", profile.identity_endpoint, headers={"Authorization": "Bearer " + grant["access_token"]})
    _check_access(r, approved)
    return _json(r)


def _message(response: SafeHttpResponse, request_id):
    if _header(response, "Content-Type").split(";", 1)[0].strip().lower() == "text/event-stream":
        for block in response.text().replace("\r\n", "\n").split("\n\n"):
            payload = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
            if not payload:
                continue
            message = json.loads(payload)
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
        raise ValueError()
    return json.loads(response.body)


class PersonalMcpClient:
    """One isolated session per preview/call. No reconnect or automatic POST replay."""

    def __init__(self, profile, grant, approved, operation_id, secret):
        self.url = profile.resource
        self.approved = approved
        self.forbidden = [
            json.dumps(value, ensure_ascii=False)[1:-1]
            for value in (grant["access_token"], grant.get("refresh_token"), secret)
            if value
        ]
        self.headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + grant["access_token"],
            "X-Request-ID": operation_id,
        }
        self.sequence = 0

    async def _send(self, method, params=None, *, write=False):
        self.sequence += 1
        body = {"jsonrpc": "2.0", "method": method}
        if method != "notifications/initialized":
            body["id"] = self.sequence
        if params is not None:
            body["params"] = params
        response = await _request("POST", self.url, headers=self.headers.copy(), json=body, write=write)
        _check_access(response, self.approved)
        if "id" not in body and response.status == 202:
            return
        if method == "initialize":
            sid = _header(response, "Mcp-Session-Id")
            if sid:
                self.headers["Mcp-Session-Id"] = sid
        try:
            if response.status != 200:
                raise ValueError()
            message = _message(response, self.sequence)
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or message.get("id") != self.sequence:
                raise ValueError()
            if "error" in message:
                raise McpOAuthError("denied")
            result = message.get("result")
            serialized = json.dumps(result, ensure_ascii=False, allow_nan=False)
            if not isinstance(result, dict) or any(key in serialized for key in self.forbidden):
                raise ValueError()
            return result
        except (ValueError, RecursionError):
            raise McpOAuthError("unknown" if write else "unavailable") from None

    async def catalog(self):
        result = await self._send(
            "initialize",
            {
                "protocolVersion": LATEST_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "bisheng", "version": "1"},
            },
        )
        version = result.get("protocolVersion")
        if version not in (LATEST_PROTOCOL_VERSION, "2025-06-18", "2025-03-26"):
            raise McpOAuthError("unavailable")
        self.headers["MCP-Protocol-Version"] = version
        await self._send("notifications/initialized")
        tools = {}
        params = {}
        for _ in range(10):
            try:
                page = ListToolsResult.model_validate(await self._send("tools/list", params), strict=True)
            except ValidationError:
                raise McpOAuthError("unavailable") from None
            for item in page.tools:
                if item.name in tools or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,110}", item.name) or len(tools) >= 500:
                    raise McpOAuthError("unavailable")
                tools[item.name] = {
                    "name": item.name,
                    "description": item.description or "",
                    "inputSchema": item.inputSchema,
                    "annotations": {
                        "readOnlyHint": bool(
                            item.annotations
                            and item.annotations.readOnlyHint is True
                            and item.annotations.destructiveHint is not True
                        )
                    },
                }
            if not page.nextCursor:
                return tools
            params = {"cursor": page.nextCursor}
        raise McpOAuthError("unavailable")

    async def invoke(self, name, arguments, *, write):
        try:
            result = CallToolResult.model_validate(
                await self._send("tools/call", {"name": name, "arguments": arguments}, write=write), strict=True
            )
        except ValidationError:
            raise McpOAuthError("unknown" if write else "unavailable") from None
        if result.isError:
            raise McpOAuthError("denied")
        return result.model_dump_json(include={"content", "structuredContent"}, exclude_none=True)
