"""Streamable HTTP transport for user-authorized Desktop Work capabilities."""

import json
from contextlib import asynccontextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from loguru import logger
from mcp import types
from mcp.server import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError
from starlette.requests import HTTPConnection
from starlette.responses import Response

from bisheng.common.errcode import BaseErrorCode
from bisheng.core.config.dsh import normalize_dsh_origin
from bisheng.core.session_activity import record_authenticated_activity
from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
from bisheng.dsh.request_origin import resolve_client_origin
from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS, ImageGenerationError

current_work_service: ContextVar[WorkCapabilitiesService] = ContextVar("current_work_service")
current_work_connection: ContextVar[HTTPConnection | None] = ContextVar("current_work_connection", default=None)


def work_transport_security(public_url: str | None) -> TransportSecuritySettings:
    if not public_url:
        # DSH is optional. Keep startup available and reject every unconfigured origin.
        return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[], allowed_origins=[])
    public_origin = normalize_dsh_origin(public_url)
    origin = urlsplit(public_origin)
    # Existing ingress installations may forward the hostname without its port.
    # Both entries derive from the single configured platform origin.
    hostname = f"[{origin.hostname}]" if ":" in origin.hostname else origin.hostname
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(dict.fromkeys([origin.netloc, hostname])),
        allowed_origins=[public_origin],
    )


def create_work_mcp_runtime(security_settings=None):
    server = Server("bisheng-enterprise-work")

    @server.list_tools()
    async def list_tools():
        return [types.Tool.model_validate(row) for row in await current_work_service.get().list_tools()]

    @server.call_tool()
    async def call_tool(name, arguments):
        try:
            result = jsonable_encoder(await current_work_service.get().call_tool(name, arguments))
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                structuredContent={"result": result},
            )
        except ImageGenerationError as exc:
            return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=str(exc))])
        except (HTTPException, BaseErrorCode, ValidationError, TimeoutError) as exc:
            # Business failures remain MCP failures and keep credentials/upstream details private.
            code = getattr(exc, "status_code", getattr(exc, "code", "TOOL_FAILED"))
            message = "Enterprise tool execution failed"
            if name.removeprefix("mcp__bisheng__") in IMAGE_TOOL_KEYS:
                if code == 409:
                    message = "操作冲突，请重新选择原图。若工具重名，请联系管理员处理。"
                elif isinstance(exc, TimeoutError):
                    message = "图片生成结果未知，请先查询结果，勿重复提交。"
                else:
                    message = "工具或原图不可用，请检查权限后按原顺序重新选择。"
            return types.CallToolResult(
                isError=True,
                content=[
                    types.TextContent(
                        type="text", text=json.dumps({"code": code, "error": message}, ensure_ascii=False)
                    )
                ],
            )
        except Exception:
            logger.error("Desktop MCP tool execution failed tool={}", name)
            return types.CallToolResult(
                isError=True, content=[types.TextContent(type="text", text="Enterprise tool execution failed")]
            )

    sdk_tool_handler = server.request_handlers[types.CallToolRequest]

    async def authenticated_tool_request(request: types.CallToolRequest):
        # The SDK has checked transport security and parsed the RPC. Record before
        # its tool-schema validation and the existing tool permission checks.
        try:
            await record_authenticated_activity(current_work_connection.get(), message={"method": "tools/call"})
        except BaseErrorCode as error:
            return types.ServerResult(
                types.CallToolResult(
                    isError=True,
                    content=[
                        types.TextContent(
                            type="text",
                            text=json.dumps({"code": error.code, "error": "Enterprise session is unavailable"}),
                        )
                    ],
                )
            )
        except Exception:
            logger.exception("Authenticated MCP session activity failed")
            return types.ServerResult(
                types.CallToolResult(
                    isError=True, content=[types.TextContent(type="text", text="Enterprise session is unavailable")]
                )
            )
        from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS

        if request.params.name.removeprefix("mcp__bisheng__") in IMAGE_TOOL_KEYS:
            request.params.name = "image_generation"
        return await sdk_tool_handler(request)

    server.request_handlers[types.CallToolRequest] = authenticated_tool_request

    @server.list_resources()
    async def list_resources():
        return [
            types.Resource(
                uri=row["uri"],
                name=row["name"],
                title=row["title"],
                description=row["description"],
                mimeType="application/json",
            )
            for row in await current_work_service.get().list_skills()
        ]

    @server.read_resource()
    async def read_resource(uri):
        try:
            bundle = await current_work_service.get().read_skill(str(uri))
        except Exception:
            raise ValueError("Enterprise Skill is unavailable; refresh the catalog") from None
        return [ReadResourceContents(content=json.dumps(bundle, ensure_ascii=False), mime_type="application/json")]

    # Only the authenticated FastAPI route reaches this manager. Host and Origin
    # validation also apply to cookie-authenticated browser requests.
    if security_settings is None:
        from bisheng.common.services.config_service import settings

        return RequestScopedWorkMcpRuntime(server, settings.dsh)

    return StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        security_settings=security_settings,
    )


class RequestScopedWorkMcpRuntime:
    """One protocol Server, with a bounded stateless SDK manager per request."""

    def __init__(self, server, settings):
        self.server = server
        self.settings = settings

    @asynccontextmanager
    async def run(self):
        # Application lifespan owns this facade; transports own their actual task groups.
        yield self

    async def handle_request(self, scope, receive, send):
        try:
            origin = await resolve_client_origin(HTTPConnection(scope), self.settings)
        except HTTPException as error:
            await Response(error.detail, status_code=error.status_code)(scope, receive, send)
            return
        manager = StreamableHTTPSessionManager(
            app=self.server,
            json_response=True,
            stateless=True,
            security_settings=work_transport_security(origin),
        )
        async with manager.run():
            await manager.handle_request(scope, receive, send)


class WorkMcpResponse(Response):
    def __init__(self, manager, user, *, connection: HTTPConnection | None = None):
        super().__init__()
        self.manager = manager
        self.user = user
        self.connection = connection

    async def __call__(self, scope, receive, send):
        # Bound the ASGI body before the MCP SDK parses it, including chunked requests.
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > 256 * 1024:
                await Response(status_code=413)(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        token = current_work_service.set(WorkCapabilitiesService(self.user))
        connection_token = current_work_connection.set(self.connection)
        try:
            await self.manager.handle_request(scope, bounded_receive, send)
        finally:
            current_work_connection.reset(connection_token)
            current_work_service.reset(token)
