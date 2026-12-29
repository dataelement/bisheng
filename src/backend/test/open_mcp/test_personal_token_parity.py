"""Keep the shared PAT endpoints and the explicitly HTTP-only F089 endpoints aligned.

HTTP: an endpoint is callable by a personal token only if its ``open_api_scope(..., pat=True)`` marker says so.
MCP: a tool is visible to and callable by a personal token only if its registry entry has ``allow_pat=True``.
These two lists are maintained in different files, so this test fails whenever they drift apart.
"""

from unittest.mock import AsyncMock

import pytest
from mcp import types

from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.scopes import get_open_api_scope_marker
from bisheng.open_mcp import server as mcp_server
from bisheng.open_mcp.registry import TOOL_DEFINITIONS, TOOL_REGISTRY, list_tools_for

API_PREFIX = "/api/v2"
# The expert suite reaches folders, tags, upload and move through MCP, so no PAT route is HTTP-only any more.
HTTP_ONLY_PAT_ROUTES: set[tuple[str, str]] = set()


def _all_endpoint_modules():
    """open_endpoints 下所有带 router 的模块，不只是 MCP 工具对应的三个，免得别处新增 pat=True 逃过检查。"""
    import importlib
    import pkgutil

    from bisheng.open_endpoints.api import endpoints as package

    modules = []
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        if hasattr(module, "router"):
            modules.append(module)
    return modules


def _http_endpoints():
    """(method, path) -> marker for every v2 endpoint that carries an open API marker."""
    found = {}
    for module in _all_endpoint_modules():
        for route in module.router.routes:
            marker = get_open_api_scope_marker(getattr(route, "endpoint", None))
            if marker is None:
                continue
            for method in (getattr(route, "methods", None) or set()) - {"HEAD", "OPTIONS"}:
                found[(method, API_PREFIX + route.path)] = marker
    return found


def _principal(*, actor_kind, scopes=frozenset({"knowledge:read", "knowledge:write"})):
    natural_person = actor_kind == "natural_person"
    return OpenApiPrincipal(
        credential_id=1,
        actor_kind=actor_kind,
        actor_id=2,
        actor_name="caller",
        tenant_id=3,
        resource_owner_user_id=2,
        scopes=scopes,
        authorization_subject_type="user" if natural_person else "service_account",
        authorization_subject_id=2,
        effective_user_id=2 if natural_person else None,
    )


def test_every_tool_maps_to_a_real_http_endpoint():
    endpoints = _http_endpoints()
    for tool in TOOL_DEFINITIONS:
        if tool.service_only:
            continue
        assert (tool.source_method, tool.source_route) in endpoints, tool.name


def test_personal_token_http_and_mcp_differ_only_for_approved_http_endpoints():
    http_allowed = {key for key, marker in _http_endpoints().items() if marker.pat_allowed}
    mcp_allowed = {
        (tool.source_method, tool.source_route) for tool in TOOL_DEFINITIONS if tool.allow_pat and not tool.service_only
    }

    assert http_allowed == mcp_allowed | HTTP_ONLY_PAT_ROUTES


def test_personal_token_tools_and_endpoints_require_the_same_scope_and_modes():
    endpoints = _http_endpoints()
    for tool in TOOL_DEFINITIONS:
        if tool.service_only:
            continue
        marker = endpoints[(tool.source_method, tool.source_route)]
        assert marker.scope == tool.scope, tool.name
        assert marker.modes == tool.modes, tool.name


PAT_WRITE_TOOLS = {
    "bisheng_knowledge_file_rename",
    "bisheng_knowledge_create",
    "bisheng_knowledge_update",
    "bisheng_knowledge_file_upload",
    "bisheng_knowledge_folder_create",
    "bisheng_knowledge_file_move",
    "bisheng_knowledge_recycle_trash",
    "bisheng_knowledge_recycle_restore",
    "bisheng_knowledge_tag_create",
    "bisheng_knowledge_file_tags_set",
    "bisheng_knowledge_upload_token",
}
NEVER_FOR_PAT = {
    "bisheng_knowledge_delete",
    "bisheng_knowledge_clear",
    "bisheng_knowledge_file_delete",
    "bisheng_knowledge_files_delete",
}


def test_personal_token_mcp_writes_require_an_explicit_http_opt_in():
    for key, marker in _http_endpoints().items():
        if marker.pat_allowed and marker.scope != "knowledge:read":
            assert marker.scope == "knowledge:write", key
    mcp_write = {tool.name for tool in TOOL_DEFINITIONS if tool.allow_pat and tool.scope == "knowledge:write"}
    assert mcp_write == PAT_WRITE_TOOLS
    for tool in TOOL_DEFINITIONS:
        if tool.name in NEVER_FOR_PAT:
            assert not tool.allow_pat, tool.name
    delete_routes = {(TOOL_REGISTRY[name].source_method, TOOL_REGISTRY[name].source_route) for name in NEVER_FOR_PAT}
    endpoints = _http_endpoints()
    for key in delete_routes:
        assert not endpoints[key].pat_allowed, key


def test_personal_token_with_write_discovers_only_what_http_allows():
    http_allowed = {key for key, marker in _http_endpoints().items() if marker.pat_allowed}
    visible = {
        (TOOL_REGISTRY[tool.name].source_method, TOOL_REGISTRY[tool.name].source_route)
        for tool in list_tools_for(_principal(actor_kind="natural_person"))
        if not TOOL_REGISTRY[tool.name].service_only
    }

    assert visible == http_allowed - HTTP_ONLY_PAT_ROUTES


def test_read_only_personal_token_still_sees_only_the_read_tools():
    names = {
        tool.name
        for tool in list_tools_for(_principal(actor_kind="natural_person", scopes=frozenset({"knowledge:read"})))
    }

    assert names == {tool.name for tool in TOOL_DEFINITIONS if tool.allow_pat and tool.scope == "knowledge:read"}
    assert not names & PAT_WRITE_TOOLS


def test_personal_token_with_write_scope_only_sees_approved_write_tools():
    names = {tool.name for tool in list_tools_for(_principal(actor_kind="natural_person"))}

    assert PAT_WRITE_TOOLS <= names
    assert not names & NEVER_FOR_PAT


@pytest.mark.parametrize("tool_name", sorted(tool.name for tool in TOOL_DEFINITIONS if not tool.allow_pat))
def test_personal_token_cannot_call_a_hidden_tool_even_by_name(tool_name):
    definition = TOOL_REGISTRY[tool_name]
    assert not definition.visible_to(_principal(actor_kind="natural_person", scopes=frozenset({"knowledge:read"})))
    assert not definition.visible_to(_principal(actor_kind="natural_person"))


@pytest.mark.asyncio
async def test_calling_a_hidden_tool_with_a_personal_token_never_executes_it(monkeypatch):
    from bisheng.open_api.domain.context import reset_current_open_api_principal, set_current_open_api_principal

    runtime = mcp_server.create_open_mcp_runtime()
    execute = AsyncMock()
    monkeypatch.setattr(mcp_server, "execute_tool", execute)
    token = set_current_open_api_principal(
        _principal(actor_kind="natural_person", scopes=frozenset({"knowledge:read"}))
    )
    try:
        handler = runtime.manager.app.request_handlers[types.CallToolRequest]
        result = await handler(
            types.CallToolRequest(
                method="tools/call",
                params=types.CallToolRequestParams(name="bisheng_knowledge_create", arguments={"name": "n"}),
            )
        )
    finally:
        reset_current_open_api_principal(token)

    assert result.root.isError is True
    assert "PERMISSION_DENIED" in result.root.content[0].text
    execute.assert_not_awaited()


def test_the_parity_scan_covers_every_router_module_not_just_the_three_that_mcp_tools_use():
    scanned = {module.__name__.rsplit(".", 1)[-1] for module in _all_endpoint_modules()}

    assert {"filelib", "knowledge", "knowledge_answer"} <= scanned
    assert len(scanned) > 3


def test_only_1130_endpoints_let_a_personal_token_write():
    write_allowed = {
        key for key, marker in _http_endpoints().items() if marker.pat_allowed and marker.scope == "knowledge:write"
    }

    assert write_allowed == {key for key in HTTP_ONLY_PAT_ROUTES if key[0] == "POST"} | {
        (TOOL_REGISTRY[name].source_method, TOOL_REGISTRY[name].source_route)
        for name in PAT_WRITE_TOOLS
        if not TOOL_REGISTRY[name].service_only
    }


def test_only_explicit_rename_adapter_is_mcp_only_without_widening_http_authorization():
    service_tools = {tool.name for tool in TOOL_DEFINITIONS if tool.service_only}
    assert service_tools == {"bisheng_knowledge_file_rename"}
    tool = TOOL_REGISTRY["bisheng_knowledge_file_rename"]
    assert tool.scope == "knowledge:write" and tool.allow_pat
    assert tool.modes == frozenset({"S", "D"})
    assert (tool.source_method, tool.source_route) not in _http_endpoints()
