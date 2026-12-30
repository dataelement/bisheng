import json

from bisheng.common.errcode.tool import McpOAuthError, ToolMcpStdioError
from bisheng.mcp_manage.clients.base import BaseMcpClient
from bisheng.mcp_manage.clients.sse import SseClient
from bisheng.mcp_manage.clients.streamable import StreamableClient
from bisheng.mcp_manage.constant import McpClientType


class ClientManager:
    @classmethod
    def parse_mcp_client_type(cls, client_json: dict | str) -> tuple[McpClientType, dict]:
        if isinstance(client_json, str):
            client_json = json.loads(client_json)

        if client_json.get("auth_mode") == "user_oauth":
            # No static connection, discovery, test or retry may impersonate a user.
            raise McpOAuthError("identity")
        mcp_servers = client_json["mcpServers"]
        client_type = McpClientType.SSE.value
        client_kwargs = {}

        for _, kwargs in mcp_servers.items():
            if "type" in kwargs:
                client_type = kwargs.pop("type", McpClientType.SSE.value)
            elif "command" in kwargs:
                client_type = McpClientType.STDIO.value
            kwargs.pop("name", "")
            kwargs.pop("description", "")
            client_kwargs = kwargs
            break
        return client_type, client_kwargs

    @classmethod
    async def connect_mcp_from_json(cls, client_json: dict | str):
        """Get the under the corresponding configurationmcpCONNECT"""
        return cls.sync_connect_mcp_from_json(client_json)

    @classmethod
    def sync_connect_mcp_from_json(cls, client_json: dict | str) -> BaseMcpClient:
        """Get the under the corresponding configurationmcpCONNECT"""
        client_type, client_kwargs = cls.parse_mcp_client_type(client_json)
        return cls.sync_connect_mcp(client_type, **client_kwargs)

    @classmethod
    async def connect_mcp(cls, client_type: str, **kwargs) -> BaseMcpClient:
        """Get the mappingurlright of privacymcpCONNECT"""
        # Initialize the correspondingclient
        return cls.sync_connect_mcp(client_type, **kwargs)

    @classmethod
    def sync_connect_mcp(cls, client_type: str, **kwargs) -> BaseMcpClient:
        # Initialize the correspondingclient
        if client_type == McpClientType.SSE.value:
            client = SseClient(**kwargs)
        elif client_type == McpClientType.STDIO.value:
            raise ToolMcpStdioError()
        elif client_type == McpClientType.STREAMABLE.value:
            client = StreamableClient(**kwargs)
        else:
            raise ValueError(f"client_type {client_type} not supported")
        return client
