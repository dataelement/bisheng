"""Real ASGI/MCP boundaries, synthetic IAM and SQLite; no runtime access."""

import asyncio
import json
import re
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from loguru import logger

from bisheng.open_mcp import server
from bisheng.open_mcp.contracts import ResourceListData
from test.open_api import test_dual_mcp as dual

managed = dual.managed
employees = dual.employees
sso = dual.sso
HEADER = "X-Bisheng-Request-Id"
RID = "a" * 32
MARKER = "synthetic-sensitive-marker-never-log"


@pytest.fixture
def records():
    captured = []
    sink = logger.add(lambda message: captured.append(message.record), format="{message}")
    try:
        yield captured
    finally:
        logger.remove(sink)


def events(records):
    return [r["extra"]["mcp_diagnostic"] for r in records if "mcp_diagnostic" in r["extra"]]


def event(records, stage, reason=None):
    return [e for e in events(records) if e["stage"] == stage and (reason is None or e["reason_code"] == reason)]


@pytest.mark.parametrize("request_id", [RID, None, "A" * 32, "a" * 31, MARKER, "a" * 33])
async def test_actual_asgi_request_id_is_validated_and_returned(request_id, managed, records):
    headers = dict(dual.AUTH)
    if request_id is not None:
        headers[HEADER] = request_id
    async with managed() as (client, _, _):
        response = await client.post(dual.MCP_PATH, headers=headers, json=dual.LIST)
    assert response.status_code == 200
    actual = response.headers.get(HEADER)
    assert actual is not None and re.fullmatch(r"[0-9a-f]{32}", actual)
    assert (actual == RID) if request_id == RID else (actual != request_id)
    assert events(records) and all(e["request_id"] == actual for e in events(records))
    required = {"stage", "outcome", "reason_code", "request_id"}
    assert all(required <= set(e) <= required | {"elapsed_ms"} for e in events(records))


async def test_duplicate_id_is_replaced_without_changing_auth(managed, records):
    async with managed() as (client, _, _):
        response = await client.post(
            dual.MCP_PATH, headers=[*dual.AUTH.items(), (HEADER, RID), (HEADER, RID)], json=dual.LIST
        )
    assert response.status_code == 200
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers.get(HEADER, ""))
    assert response.headers[HEADER] != RID


@pytest.mark.parametrize(
    "status,reason", [(401, "iam_http_401"), (403, "iam_http_403"), (429, "iam_http_429"), (503, "iam_http_503")]
)
async def test_iam_status_evidence_does_not_change_probe_decision(status, reason, managed, sso, records):
    sso.answers[dual.SSO_TOKEN] = (status, {})
    async with managed() as (client, _, audits):
        response = await client.post(
            dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID, "X-Bisheng-MCP-Auth-Probe": "sso-v1"}, content=b""
        )
        assert not audits
    assert response.status_code == (401 if status == 401 else 503)
    assert event(records, "backend_iam", reason)
    assert event(records, "backend_auth_probe")
    assert all(e["request_id"] == RID for e in events(records))
    assert not event(records, "backend_mcp_tools_call")


async def test_actual_initialize_and_tools_list_boundaries_share_only_correlation(managed, records):
    async with managed() as (client, _, _):
        initialized = await client.post(
            dual.MCP_PATH,
            headers={**dual.AUTH, HEADER: RID},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": MARKER, "version": "1"},
                },
            },
        )
        listed = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=dual.LIST)
    assert initialized.status_code == listed.status_code == 200
    assert any(e["outcome"] == "success" for e in event(records, "backend_mcp_initialize"))
    assert any(e["outcome"] == "success" for e in event(records, "backend_mcp_tools_list"))
    assert MARKER not in json.dumps(events(records))


def call(name="bisheng_knowledge_list", arguments=None):
    return {
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {"type": 0}},
    }


async def test_tool_success_reuses_existing_audit_metadata(managed, records, monkeypatch):
    monkeypatch.setattr(
        server, "execute_tool", AsyncMock(return_value=ResourceListData(data=[], page_size=10, has_more=False))
    )
    async with managed() as (client, _, audits):
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=call())
    assert response.status_code == 200 and response.json()["result"]["isError"] is False
    assert len(audits) == 1
    metadata = audits[0].audit_metadata
    assert metadata["request_id"] == RID
    assert metadata["stage"] == "backend_mcp_tools_call" and metadata["outcome"] == "success"
    assert metadata["auth_method"] == "sso"
    assert event(records, "backend_mcp_tools_call")
    for stage in ("backend_auth", "backend_mcp_tools_call", "backend_mcp_transport"):
        finished = [e for e in event(records, stage) if e["outcome"] != "started"]
        assert finished and all(
            type(e.get("elapsed_ms")) is int and 0 <= e["elapsed_ms"] <= 3_600_000 for e in finished
        )


@pytest.mark.parametrize("audit_failure", [False, True])
async def test_audit_failure_never_changes_success_or_auth_refusal(audit_failure, managed, monkeypatch):
    monkeypatch.setattr(
        server, "execute_tool", AsyncMock(return_value=ResourceListData(data=[], page_size=10, has_more=False))
    )
    async with managed() as (client, _, _):
        if audit_failure:
            monkeypatch.setattr(
                server.open_api_call_audit_service, "enqueue", lambda entry: (_ for _ in ()).throw(RuntimeError(MARKER))
            )
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=call())
        denied = await client.post(dual.MCP_PATH, headers={HEADER: RID}, json=dual.LIST)
    assert response.status_code == 200 and response.json()["result"]["isError"] is False
    assert denied.status_code == 401


async def test_explicit_upstream_503_is_distinct_from_unknown_write(managed, records, monkeypatch):
    import httpx

    upstream = httpx.Response(503, request=httpx.Request("POST", "https://synthetic.invalid/"))
    monkeypatch.setattr(
        server,
        "execute_tool",
        AsyncMock(side_effect=httpx.HTTPStatusError(MARKER, request=upstream.request, response=upstream)),
    )
    async with managed() as (client, _, _):
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=call())
    assert response.status_code == 200 and response.json()["error"]["code"] == -32603
    assert event(records, "backend_mcp_tools_call", "upstream_http_503")
    assert not event(records, "backend_mcp_tools_call", "write_outcome_unknown")
    assert MARKER not in json.dumps(events(records))


async def test_business_http_503_does_not_claim_an_upstream_response(managed, records, monkeypatch):
    monkeypatch.setattr(server, "execute_tool", AsyncMock(side_effect=HTTPException(status_code=503, detail=MARKER)))
    async with managed() as (client, _, _):
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=call())
    assert response.status_code == 200 and response.json()["result"]["isError"] is True
    assert event(records, "backend_mcp_tools_call", "business_http_503")
    assert not event(records, "backend_mcp_tools_call", "upstream_http_503")


async def test_telemetry_sink_failure_does_not_change_business(managed, monkeypatch):
    from bisheng.open_mcp import diagnostics

    monkeypatch.setattr(diagnostics, "_write", lambda value: (_ for _ in ()).throw(RuntimeError(MARKER)))
    monkeypatch.setattr(
        server, "execute_tool", AsyncMock(return_value=ResourceListData(data=[], page_size=10, has_more=False))
    )
    async with managed() as (client, _, audits):
        response = await client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: RID}, json=call())
        denied = await client.post(dual.MCP_PATH, headers={HEADER: RID}, json=dual.LIST)
    assert response.status_code == 200 and response.json()["result"]["isError"] is False
    assert denied.status_code == 401 and audits[0].audit_metadata["request_id"] == RID


async def test_unknown_write_is_not_retried_or_logged_with_exception_parameters(
    managed, employees, open_api_db, records, monkeypatch
):
    from sqlmodel import select

    from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting

    async with open_api_db() as db:
        policy = (await db.exec(select(OpenApiTenantSetting))).one()
        policy.pat_write_enabled = True
        await db.commit()
    execute = AsyncMock(side_effect=RuntimeError(MARKER))
    monkeypatch.setattr(server, "execute_tool", execute)
    async with managed() as (client, _, _):
        response = await client.post(
            dual.MCP_PATH,
            headers={**dual.AUTH, HEADER: RID},
            json=call(
                "bisheng_knowledge_file_rename",
                {
                    "knowledge_id": 7,
                    "resource_id": 9,
                    "resource_type": "file",
                    "expected_name": MARKER + ".txt",
                    "name": "synthetic-new.txt",
                    "expected_parent_id": None,
                    "confirmed": True,
                },
            ),
        )
    assert response.status_code == 200
    execute.assert_awaited_once()
    assert event(records, "backend_mcp_tools_call", "write_outcome_unknown")
    assert MARKER not in "\n".join(r["message"] for r in records)


async def test_concurrent_request_ids_do_not_bleed(managed, records):
    import asyncio

    async with managed() as (client, _, _):
        responses = await asyncio.gather(
            *(
                client.post(dual.MCP_PATH, headers={**dual.AUTH, HEADER: rid}, json=dual.LIST)
                for rid in ("1" * 32, "2" * 32)
            )
        )
    assert [r.headers.get(HEADER) for r in responses] == ["1" * 32, "2" * 32]
    assert {e["request_id"] for e in event(records, "backend_mcp_tools_list")} == {"1" * 32, "2" * 32}


def test_diagnostic_helper_failure_edges_are_safe_and_context_resets(monkeypatch, records):
    from bisheng.open_mcp import diagnostics

    with diagnostics.request_context({"headers": [(b"x-bisheng-request-id", RID.encode())]}):
        with monkeypatch.context() as patch:
            patch.setattr(diagnostics.secrets, "token_hex", lambda count: (_ for _ in ()).throw(OSError(MARKER)))
            with diagnostics.request_context({"headers": []}) as absent:
                assert absent is None and diagnostics.current_request_id() is None
        assert diagnostics.current_request_id() == RID
    assert diagnostics.current_request_id() is None
    invalid = diagnostics.fields(MARKER, "success", MARKER, elapsed_ms=True)
    assert invalid["reason_code"] == "diagnostic_unclassified" and MARKER not in json.dumps(invalid)
    assert "elapsed_ms" not in invalid
    with monkeypatch.context() as patch:
        patch.setattr(diagnostics.time, "perf_counter", lambda: float("nan"))
        assert diagnostics.elapsed(0) is None
    assert diagnostics.best_effort_audit(lambda: False)() is False
    assert event(records, "backend_telemetry", "audit_unavailable")


async def enable_synthetic_write(open_api_db):
    from sqlmodel import select

    from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting

    async with open_api_db() as db:
        policy = (await db.exec(select(OpenApiTenantSetting))).one()
        policy.pat_write_enabled = True
        await db.commit()


def synthetic_rename():
    return call(
        "bisheng_knowledge_file_rename",
        {
            "knowledge_id": 7,
            "resource_id": 9,
            "resource_type": "file",
            "expected_name": MARKER + ".txt",
            "name": "synthetic-new.txt",
            "expected_parent_id": None,
            "confirmed": True,
        },
    )


@pytest.mark.parametrize("writing", [False, True])
@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
async def test_actual_asgi_response_delivery_failure_propagates_once(
    writing, failure, managed, open_api_db, records, monkeypatch
):
    from bisheng.open_mcp import diagnostics

    if writing:
        await enable_synthetic_write(open_api_db)
    execute = AsyncMock(return_value=ResourceListData(data=[], page_size=10, has_more=False))
    monkeypatch.setattr(server, "execute_tool", execute)
    delivery_attempts = []
    async with managed() as (client, _, audits):
        original = client._transport.app

        async def disconnected(scope, receive, send):
            closed = False

            async def failing_send(message):
                nonlocal closed
                if closed:
                    raise failure(MARKER)
                if message["type"] == "http.response.body" and message.get("body"):
                    closed = True
                    delivery_attempts.append(message["type"])
                    raise failure(MARKER)
                await send(message)

            await original(scope, receive, failing_send)

        monkeypatch.setattr(client._transport, "app", disconnected)
        with pytest.raises(BaseException) as caught:
            await asyncio.wait_for(
                client.post(
                    dual.MCP_PATH,
                    headers={**dual.AUTH, HEADER: RID},
                    json=synthetic_rename() if writing else call(),
                ),
                timeout=5,
            )

        def leaves(error):
            return (
                [leaf for child in error.exceptions for leaf in leaves(child)]
                if isinstance(error, BaseExceptionGroup)
                else [error]
            )

        assert any(isinstance(error, failure) for error in leaves(caught.value))
        assert len(audits) == 1 and audits[0].audit_metadata["outcome"] == "success"
    execute.assert_awaited_once()
    assert len(delivery_attempts) == 1
    reason = "write_outcome_unknown" if writing else "response_delivery_unknown"
    assert event(records, "backend_mcp_transport", reason)
    assert not [e for e in event(records, "backend_mcp_transport") if e["outcome"] == "success"]
    assert diagnostics.current_request_id() is None
    assert MARKER not in "\n".join(r["message"] for r in records)


@pytest.mark.parametrize("is_write", [False, True])
async def test_actual_asgi_cancellation_after_dispatch_is_unknown_and_not_retried(
    is_write, managed, open_api_db, records, monkeypatch
):
    from bisheng.open_mcp import diagnostics

    if is_write:
        await enable_synthetic_write(open_api_db)
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def writing(*args, **kwargs):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    execute = AsyncMock(side_effect=writing)
    monkeypatch.setattr(server, "execute_tool", execute)
    async with managed() as (client, _, audits):
        task = asyncio.create_task(
            client.post(
                dual.MCP_PATH,
                headers={**dual.AUTH, HEADER: RID},
                json=synthetic_rename() if is_write else call(),
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    assert len(audits) == 1
    assert audits[0].audit_metadata["auth_method"] == "sso"
    assert audits[0].audit_metadata["result"] == "failed"
    assert audits[0].audit_metadata["error_code"] is None
    assert cancelled.is_set()
    execute.assert_awaited_once()
    reason = "write_outcome_unknown" if is_write else "response_delivery_unknown"
    assert event(records, "backend_mcp_tools_call", reason)
    assert event(records, "backend_mcp_transport", reason)
    if not is_write:
        assert not [e for e in events(records) if e["reason_code"] == "write_outcome_unknown"]
    assert all(e["outcome"] == "unknown" for e in event(records, "backend_mcp_tools_call") if e["outcome"] != "started")
    assert not [e for e in event(records, "backend_mcp_transport") if e["outcome"] == "success"]
    assert diagnostics.current_request_id() is None
    assert MARKER not in "\n".join(r["message"] for r in records)
