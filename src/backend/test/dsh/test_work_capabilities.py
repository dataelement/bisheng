"""AC-02..05: publication, live permission checks and immutable skill downloads."""

import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from jsonschema import ValidationError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route

from bisheng.dsh.domain.services import work_capabilities
from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
from bisheng.dsh.work_mcp import WorkMcpResponse, create_work_mcp_runtime


@pytest.mark.parametrize(
    "kind,extra,expected",
    [
        (0, {"operationId": "web_search"}, "web_search"),
        (0, {"operationId": "SearchCustomers"}, "searchcustomers"),
        (2, {"name": "image-generate"}, "image_generate"),
        (2, {"name": "纯中文"}, None),
        (0, {"operationId": "a" * 32}, None),
        (2, {"name": "bisheng_tool_123"}, None),
        (2, {"name": "a" * 51}, None),
        (0, {}, None),
        (2, "not json", None),
    ],
)
def test_machine_identity_is_not_display_name_or_executor_hash(kind, extra, expected):
    row = SimpleNamespace(
        is_preset=kind,
        name="Mutable display",
        tool_key="b" * 32,
        extra=json.dumps(extra) if isinstance(extra, dict) else extra,
    )
    assert WorkCapabilitiesService._tool_name(row) == expected
    row.name = "Another display name"
    assert WorkCapabilitiesService._tool_name(row) == expected


async def test_collision_is_explicit_and_does_not_execute():
    app = service()
    app._tools.return_value[8] = SimpleNamespace(is_preset=2, extra={"name": "Customer-Search"})
    assert await app.list_tools() == []
    with pytest.raises(HTTPException) as error:
        await app.call_tool("customer_search", {"query": "secret"})
    assert error.value.status_code == 409
    app._executor.assert_not_awaited()


class Publications:
    def __init__(self):
        self.audit = AsyncMock()
        self.rows = {(2, "tool"): {7}, (2, "skill"): {9}}

    async def list_enabled(self, tenant, kind):
        return self.rows.get((tenant, kind), set())

    async def save(self, tenant, kind, resource_id, enabled):
        row = self.rows.setdefault((tenant, kind), set())
        if enabled:
            row.add(resource_id)
        else:
            row.discard(resource_id)


class Query(BaseModel):
    query: str


def service():
    value = WorkCapabilitiesService(SimpleNamespace(tenant_id=2, user_id=42), Publications())
    value._tools = AsyncMock(
        return_value={
            7: SimpleNamespace(
                id=7, name="Customer query", desc="Search customers", is_preset=1, tool_key="customer_search"
            )
        }
    )
    value._skills = AsyncMock(
        return_value={
            9: SimpleNamespace(
                id=9, name="report", display_name="Report", description="Build a report", content_hash="a" * 64
            )
        }
    )
    executor = SimpleNamespace(
        args_schema=Query, get_input_schema=lambda: Query, ainvoke=AsyncMock(return_value={"customer": "Allowed"})
    )
    value._executor = AsyncMock(return_value=executor)
    # Listing and calling read the same tool set; tests swap ``_tools.return_value`` to revoke.
    value._tool_access = AsyncMock(side_effect=lambda: (value._tools.return_value, set()))
    value._visible_tools = AsyncMock(side_effect=lambda: ([], value._tools.return_value))
    return value


@pytest.mark.parametrize("tool_key", ["dalle_image_generator", "image_generation"])
async def test_image_directory_normalizes_name_and_accepts_old_invocation(tool_key):
    from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_DESCRIPTION

    app = service()
    tool = app._tools.return_value[7]
    tool.tool_key = tool_key
    tool.name = "Dalle3绘画"
    rows = await app.list_tools()
    assert rows[0]["title"] == "图像生成"
    assert rows[0]["description"] == IMAGE_DESCRIPTION
    assert rows[0]["name"] == "image_generation"
    assert tool.name == "Dalle3绘画"
    tool.desc = ""
    rows = await app.list_tools()
    assert rows[0]["title"] == "图像生成"
    assert rows[0]["description"] == IMAGE_DESCRIPTION
    await app.call_tool(tool_key, {"query": "a forest"})
    app._executor.return_value.ainvoke.assert_awaited_once()


async def test_custom_image_tool_keeps_its_display_title():
    app = service()
    tool = app._tools.return_value[7]
    tool.is_preset = 2
    tool.tool_key = "dalle_image_generator"
    tool.extra = {"name": "custom_image_generator"}
    tool.name = "Custom image service"
    rows = await app.list_tools()
    assert rows[0]["name"] == "custom_image_generator"
    assert rows[0]["title"] == "Custom image service"


async def test_tool_directory_and_execution_recheck_permission_and_publication():
    app = service()
    catalog = await app.list_tools()
    assert catalog[0]["name"] == "customer_search"
    assert catalog[0]["inputSchema"]["required"] == ["query"]
    assert await app.call_tool("customer_search", {"query": "test"}) == {"customer": "Allowed"}
    app._tools.return_value = {}
    with pytest.raises(HTTPException) as denied:
        await app.call_tool("customer_search", {"query": "test"})
    assert denied.value.status_code == 403
    app._executor.return_value.ainvoke.assert_awaited_once()
    assert await app.list_tools() == []


async def test_publication_control_is_retired_in_favor_of_resource_permissions():
    app = service()
    with pytest.raises(HTTPException) as retired:
        await app.publish("tool", 7, False)
    assert retired.value.status_code == 410
    assert len(await app.list_tools()) == 1


async def test_arguments_are_validated_before_execution_and_failures_propagate():
    app = service()
    with pytest.raises(ValidationError):
        await app.call_tool("customer_search", {"query": 10})
    app._executor.return_value.ainvoke.assert_not_awaited()
    app._executor.return_value.ainvoke.side_effect = RuntimeError("upstream failure")
    with pytest.raises(RuntimeError):
        await app.call_tool("customer_search", {"query": "test"})


@pytest.mark.parametrize(
    "uri",
    [
        "bisheng-skill://3/9/" + "a" * 64,
        "bisheng-skill://2/9/" + "b" * 64,
        "file:///etc/passwd",
        "bisheng-skill://2/10/" + "a" * 64,
    ],
)
async def test_skill_rejects_other_tenants_versions_and_unpublished_ids(uri):
    app = service()
    with pytest.raises(HTTPException):
        await app.read_skill(uri)


async def test_skill_rechecks_revocation_after_download():
    app = service()
    uri = (await app.list_skills())[0]["uri"]

    def download(skill):
        app._skills.return_value = {}
        return {"files": [], "tool_ids": []}

    app._read_bundle = download
    with pytest.raises(HTTPException) as denied:
        await app.read_skill(uri)
    assert denied.value.status_code == 409


@pytest.mark.parametrize("kind", [0, 1, 2])
async def test_real_streamable_http_handshake_discovery_and_error_result(monkeypatch, kind):
    app_service = service()
    row = app_service._tools.return_value[7]
    row.is_preset = kind
    row.extra = json.dumps({"operationId" if kind == 0 else "name": "customer_search"})
    if kind != 1:
        row.tool_key = "b" * 32
    monkeypatch.setattr("bisheng.dsh.work_mcp.WorkCapabilitiesService", lambda user: app_service)
    manager = create_work_mcp_runtime(
        TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["localhost"])
    )

    async def endpoint(request: Request):
        return WorkMcpResponse(manager, app_service.user)

    app = Starlette(routes=[Route("/mcp", endpoint, methods=["POST", "GET"])])
    headers = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-11-25"}
    async with (
        manager.run(),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://localhost", headers=headers) as client,
    ):

        async def rpc(method, params=None):
            response = await client.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
            )
            assert response.status_code == 200, response.text
            return response.json()

        oversized = await client.post("/mcp", content=b"x" * (256 * 1024 + 1))
        assert oversized.status_code == 413
        initialized = await rpc(
            "initialize",
            {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        )
        assert initialized["result"]["serverInfo"]["name"] == "bisheng-enterprise-work"
        assert (await rpc("tools/list"))["result"]["tools"][0]["name"] == "customer_search"
        result = await rpc("tools/call", {"name": "customer_search", "arguments": {"query": "test"}})
        assert result["result"]["structuredContent"]["result"]["customer"] == "Allowed"
        legacy = await rpc("tools/call", {"name": "bisheng_tool_7", "arguments": {"query": "test"}})
        assert legacy["result"]["isError"] is True
        original = app_service._tools.return_value[7]
        original.name = "A changed display title"
        assert (await rpc("tools/list"))["result"]["tools"][0]["name"] == "customer_search"
        app_service._tools.return_value[8] = SimpleNamespace(
            id=8,
            name="Conflicting API",
            is_preset=0,
            tool_key="a" * 32,
            extra=json.dumps({"operationId": "Customer-Search"}),
        )
        assert (await rpc("tools/list"))["result"]["tools"] == []
        collision = await rpc("tools/call", {"name": "customer_search", "arguments": {"query": "test"}})
        assert collision["result"]["isError"] is True
        assert app_service._executor.return_value.ainvoke.await_count == 1
        app_service._tools.return_value = {}
        result = await rpc("tools/call", {"name": "customer_search", "arguments": {"query": "test"}})
        assert result["result"]["isError"] is True
        assert json.loads(result["result"]["content"][0]["text"])["code"] == 403
        assert (await rpc("resources/list"))["result"]["resources"][0]["uri"].endswith("a" * 64)


async def test_audit_failure_prevents_execution_and_records_only_safe_metadata():
    app = service()
    app.publications.audit.side_effect = RuntimeError("audit storage unavailable")
    with pytest.raises(RuntimeError):
        await app.call_tool("customer_search", {"query": "private customer"})
    app._executor.return_value.ainvoke.assert_not_awaited()
    assert "private customer" not in str(app.publications.audit.call_args)
    app.publications.audit.side_effect = None
    app.publications.audit.reset_mock()
    await app.call_tool("customer_search", {"query": "private customer"})
    records = [call.args[-1] for call in app.publications.audit.call_args_list]
    assert [row["status"] for row in records] == ["STARTED", "SUCCEEDED"]
    assert records[0]["operation_id"] == records[1]["operation_id"]


def test_work_transport_uses_platform_origin_independently_of_external_mcp():
    from bisheng.dsh.work_mcp import work_transport_security

    security = work_transport_security("http://192.168.106.119:3007")
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts == ["192.168.106.119:3007", "192.168.106.119"]
    assert security.allowed_origins == ["http://192.168.106.119:3007"]
    with pytest.raises(ValueError):
        work_transport_security("https://user:password@example.com")


@pytest.mark.parametrize(
    "metadata",
    [
        {"metadata": {"bisheng-work": {"tool_ids": [True]}}},
        {"metadata": []},
        {"metadata": {"bisheng-work": {"tool_ids": [0]}}},
    ],
)
def test_skill_dependencies_require_explicit_positive_tool_ids(metadata):
    with pytest.raises(HTTPException):
        WorkCapabilitiesService._dependencies(metadata)


def test_skill_dependencies_preserve_declared_ids_and_default_to_empty():
    assert WorkCapabilitiesService._dependencies({}) == []
    assert WorkCapabilitiesService._dependencies({"metadata": {"bisheng-work": {"tool_ids": [7, 8]}}}) == [7, 8]


def test_personal_bundle_reads_the_owner_namespace(tmp_path, monkeypatch):
    import base64

    from bisheng.linsight.domain.services.skill_store import SkillStore
    from test.linsight.fixtures.fake_minio import FakeMinioStorage

    store = SkillStore(root=tmp_path, minio=FakeMinioStorage())
    shared = {"SKILL.md": b"---\nname: report\ndescription: Shared\n---\nShared body"}
    personal = {"SKILL.md": b"---\nname: report\ndescription: Personal\n---\nPersonal body", "image.bin": b"\x00\xff"}
    store.write_bundle(2, "report", shared)
    bundle = store.write_bundle(2, "report", personal, owner_user_id=42)
    monkeypatch.setattr("bisheng.linsight.domain.services.skill_store.SkillStore", lambda: store)
    row = SimpleNamespace(name="report", content_hash=bundle.content_hash, owner_user_id=42)
    result = service()._read_bundle(row)
    assert "Personal body" in result["content"]
    assert {entry["path"]: base64.b64decode(entry["data"]) for entry in result["files"]} == personal


def test_desktop_bundle_never_carries_credentials(tmp_path, monkeypatch):
    from bisheng.linsight.domain.services.skill_store import SkillStore
    from test.linsight.fixtures.fake_minio import FakeMinioStorage

    store = SkillStore(root=tmp_path, minio=FakeMinioStorage())
    files = {"SKILL.md": b"---\nname: db\ndescription: Query\n---\nBody", "secrets/conn.json": b'{"password": "p"}'}
    bundle = store.write_bundle(2, "db", files)
    monkeypatch.setattr("bisheng.linsight.domain.services.skill_store.SkillStore", lambda: store)
    row = SimpleNamespace(name="db", content_hash=bundle.content_hash, owner_user_id=0)
    assert [entry["path"] for entry in service()._read_bundle(row)["files"]] == ["SKILL.md"]


async def test_server_only_builtin_skill_is_not_served_to_the_desktop(monkeypatch):
    from bisheng.linsight.domain.services.user_skills import UserSkillsService

    rows = [
        SimpleNamespace(id=1, name="bisheng-pptx", source="builtin"),
        SimpleNamespace(id=2, name="bisheng-docx", source="builtin"),
        SimpleNamespace(id=3, name="bisheng-pptx", source="personal"),
    ]

    async def records(self, available_only=True, **kwargs):
        return [(row, True) for row in rows]

    monkeypatch.setattr(UserSkillsService, "records", records)
    service = WorkCapabilitiesService(SimpleNamespace(user_id=7, tenant_id=2), publications=SimpleNamespace())
    assert set(await service._skills()) == {2, 3}


def _visible(monkeypatch, tools):
    group = SimpleNamespace(id=12, default_checked=0, auto_enabled=0, children=tools)
    module = ModuleType("bisheng.tool.domain.services.tool")
    module.ToolServices = lambda **kwargs: SimpleNamespace(get_tool_list=AsyncMock(return_value=[group]))
    module.DEDICATED_ENTRY_TOOL_KEY = "bisheng_knowledge_search"
    monkeypatch.setitem(sys.modules, module.__name__, module)


def _row(id, key):
    return SimpleNamespace(id=id, tool_key=key, is_delete=0, is_preset=1, name=key, desc="")


async def test_work_tools_are_opened_plus_knowledge_and_skill_dependencies(monkeypatch):
    """F006 AC-45 / AC-49: dependencies and knowledge retrieval need only use permission."""
    from bisheng.linsight.domain.services.user_skills import UserSkillsService
    from bisheng.tool.domain.services import user_availability
    from bisheng.tool.domain.services.user_availability import UserToolAvailabilityService

    async def done(tenant_id):
        return "done"

    monkeypatch.setattr(user_availability, "_aread_marker", done)
    monkeypatch.setattr("bisheng.core.context.tenant.get_current_tenant_id", lambda: 2)
    _visible(
        monkeypatch,
        [_row(1, "opened"), _row(2, "closed"), _row(3, "bisheng_knowledge_search"), _row(4, "dep"), _row(5, "ppt")],
    )
    monkeypatch.setattr(UserToolAvailabilityService, "explicit_states", AsyncMock(return_value={1: True}))
    report = SimpleNamespace(id=9, name="report", source="builtin", content_hash="a" * 64, owner_user_id=0)
    pptx = SimpleNamespace(id=10, name="bisheng-pptx", source="builtin", content_hash="b" * 64, owner_user_id=0)

    async def records(self, available_only=True, **kwargs):
        return [(report, True), (pptx, True)]

    monkeypatch.setattr(UserSkillsService, "records", records)
    work_capabilities._SKILL_TOOL_IDS.clear()
    reads = []

    def read_ids(self, skill):
        reads.append(skill.name)
        return {"report": [4, 99], "bisheng-pptx": [5]}[skill.name]

    monkeypatch.setattr(WorkCapabilitiesService, "_read_tool_ids", read_ids)
    work = WorkCapabilitiesService(SimpleNamespace(tenant_id=2, user_id=7), publications=SimpleNamespace())
    tools, exempt = await work._tool_access()
    # 99 has no use permission; the PPT skill is server-only, so its dependency is not computed.
    assert set(tools) == {1, 3, 4}
    assert exempt == {3, 4}
    assert reads == ["report"]
    await work._tool_access()
    assert reads == ["report"]  # cached by content hash


async def test_exempt_tools_are_executed_without_the_personal_switch():
    app = service()
    app._tool_access = AsyncMock(return_value=(app._tools.return_value, {7}))
    await app.call_tool("customer_search", {"query": "x"})
    app._executor.assert_awaited_once_with(7, False)
