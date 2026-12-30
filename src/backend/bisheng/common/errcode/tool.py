from bisheng.common.errcode import BaseErrorCode


class ToolCreationPendingError(BaseErrorCode):
    Code: int = 15090
    Msg: str = "Tool creation has not finished. The tool cannot be used yet."


class ToolTypeRepeatError(BaseErrorCode):
    Code: int = 15000
    Msg: str = "Tool name already exists"


class ToolTypeEmptyError(BaseErrorCode):
    Code: int = 15001
    Msg: str = "Under the toolAPITidak boleh kosong."


class ToolTypeNotExistsError(BaseErrorCode):
    Code: int = 15002
    Msg: str = "Tool does not exist."


class ToolTypeNameError(BaseErrorCode):
    Code: int = 15003
    Msg: str = "Name does not meet specification: at least1characters, cannot exceed1000characters"


class ToolTypeIsPresetError(BaseErrorCode):
    Code: int = 15010
    Msg: str = "Preset tool category cannot be deleted"


class ToolSchemaDownloadError(BaseErrorCode):
    Code: int = 15020
    Msg: str = "ToolsSchemaright of privacyurlDownload failed"


class ToolSchemaEmptyError(BaseErrorCode):
    Code: int = 15021
    Msg: str = "ToolsSchemaTidak boleh kosong."


class ToolSchemaParseError(BaseErrorCode):
    Code: int = 15022
    Msg: str = "openapi schemaError parsing, please check if the content matchesjsonoryamlFormat: {exception}"


class ToolSchemaServerError(BaseErrorCode):
    Code: int = 15023
    Msg: str = "serverhitting the nail on the headurlMust start withhttporhttpsWhat/the beginning?: {url}"


class ToolMcpSchemaError(BaseErrorCode):
    Code: int = 15024
    Msg: str = (
        "mcpTool configuration parsing failed, please check if the content matchesmcpConfigure Format: {exception}"
    )


class ToolMcpStdioError(BaseErrorCode):
    Code: int = 15025
    Msg: str = "MCP stdio mode is not supported"


class ToolMcpConnectionError(BaseErrorCode):
    Code: int = 15026
    Msg: str = "Cannot connect to the MCP service. Check the address and network."


class ToolMcpTimeoutError(BaseErrorCode):
    Code: int = 15027
    Msg: str = "MCP service timed out. Try again later."


class ToolMcpAuthError(BaseErrorCode):
    Code: int = 15028
    Msg: str = "MCP service denied access. Check the API key and permissions."


class ToolMcpNotFoundError(BaseErrorCode):
    Code: int = 15029
    Msg: str = "MCP service address was not found. Check the endpoint."


class ToolMcpProtocolError(BaseErrorCode):
    Code: int = 15030
    Msg: str = "MCP service response does not match SSE. Check the transport type and endpoint."


class ToolMcpUrlError(BaseErrorCode):
    Code: int = 15031
    Msg: str = "Invalid MCP service URL. Use a complete http:// or https:// address."


class ToolMcpRequestError(BaseErrorCode):
    Code: int = 15032
    Msg: str = "Failed to retrieve MCP tools. Check the service status and configuration."


class ToolImageConfigError(BaseErrorCode):
    Code: int = 15033
    Msg: str = "Invalid image generation settings. Check the API address, API key and model; Azure is not supported."


class ToolDestinationDeniedError(BaseErrorCode):
    Code: int = 15037
    Msg: str = "Tool request destination is not permitted. Contact an administrator."


class ToolRequestFailedError(BaseErrorCode):
    Code: int = 15038
    Msg: str = "Tool request failed. Check the service status and configuration."


class ToolResponseTooLargeError(BaseErrorCode):
    Code: int = 15039
    Msg: str = "Tool response exceeds the size limit. Reduce the response and try again."


class ToolRequestTimeoutError(BaseErrorCode):
    Code: int = 15040
    Msg: str = "Tool request timed out. Try again later."


class ToolUsageModeReadOnlyError(BaseErrorCode):
    Code: int = 15041
    Msg: str = "This tool's usage cannot be changed here."


class ToolUsageModeMigratingError(BaseErrorCode):
    Code: int = 15042
    Msg: str = "Upgrade migration in progress. Try again later."


class ToolCredentialTargetChangedError(BaseErrorCode):
    Code: int = 15043
    Msg: str = "The tool service address changed. Re-enter credentials for the new address before saving."


class McpOAuthReconnectError(BaseErrorCode):
    Code: int = 15045
    Msg: str = "Your MCP connection is no longer valid. Reconnect your work account."


class McpOAuthScopeError(BaseErrorCode):
    Code: int = 15046
    Msg: str = "This operation requires additional access. Check the scope approved by the administrator."


class McpOAuthDeniedError(BaseErrorCode):
    Code: int = 15047
    Msg: str = "This account cannot perform the requested operation. Check service permissions or the published tools."


class McpOAuthUnavailableError(BaseErrorCode):
    Code: int = 15048
    Msg: str = "MCP authorization is unavailable. Check the service and its registration settings."


class McpOAuthUnknownError(BaseErrorCode):
    Code: int = 15049
    Msg: str = "The service may have received the request. Check the result there before submitting again."


class McpOAuthConfirmError(BaseErrorCode):
    Code: int = 15050
    Msg: str = "Review the target and content, then confirm this operation."


class McpOAuthIdentityError(BaseErrorCode):
    Code: int = 15051
    Msg: str = "We could not verify your identity. Use your own work account or ask an administrator to check the account mapping."


class McpOAuthStaleError(BaseErrorCode):
    Code: int = 15052
    Msg: str = "The request expired or the service changed. Start a new request."


class McpOAuthError(BaseErrorCode):
    """Only a closed classification crosses the protocol boundary, never a provider response."""

    Code: int = 15044
    Msg: str = "MCP user authorization failed. Check the account, service settings and authorization status."

    def __init__(self, reason: str, scopes: list[str] | None = None):
        self.reason = reason
        self.scopes = scopes or []
        error = {
            "reconnect": McpOAuthReconnectError,
            "scope": McpOAuthScopeError,
            "scope_limit": McpOAuthScopeError,
            "denied": McpOAuthDeniedError,
            "unavailable": McpOAuthUnavailableError,
            "unknown": McpOAuthUnknownError,
            "confirm": McpOAuthConfirmError,
            "identity": McpOAuthIdentityError,
            "stale": McpOAuthStaleError,
        }.get(reason, McpOAuthError)
        super().__init__(code=error.Code, msg=error.Msg)
