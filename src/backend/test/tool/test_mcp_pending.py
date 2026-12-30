"""F029 test first: only a verified session may continue the frozen operation."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest

from bisheng.core.context.tenant import current_tenant_id
from bisheng.tool.domain.services import mcp_pending as service
from bisheng.tool.domain.services.mcp_turn import interactive_turn


def person(user_id=7, sid="a" * 32):
    return SimpleNamespace(
        user_id=user_id,
        tenant_id=1,
        _runtime_credential_reference={
            "kind": "platform_session",
            "session_id": sid,
            "session_version": 1,
            "tenant_id": 1,
            "user_id": user_id,
            "token_version": 1,
            "expires_at": "2099-01-01T00:00:00",
        },
    )


@pytest.fixture
async def pending(monkeypatch):
    token = current_tenant_id.set(1)
    redis = fakeredis.aioredis.FakeRedis()
    status = {
        "name": "work orders",
        "purpose": "assigned tickets",
        "scopes": ["read"],
        "enterprise": "Example",
        "account": "W**",
        "connected": False,
        "generation": 2,
    }
    oauth = SimpleNamespace(
        status=AsyncMock(side_effect=lambda *_: status.copy()),
        authorize=AsyncMock(return_value={"authorization_url": "https://id.example/login"}),
        invoke=AsyncMock(return_value='{"content":[{"type":"text","text":"A-102"}]}'),
        cancel=AsyncMock(),
    )
    monkeypatch.setattr(service, "McpOAuthService", lambda _: oauth)
    monkeypatch.setattr(service, "get_redis_client", AsyncMock(return_value=SimpleNamespace(async_connection=redis)))
    monkeypatch.setattr(service, "resolve_web_runtime_identity", AsyncMock(return_value=person()))
    monkeypatch.setattr(service, "session_id_of", lambda user: user._runtime_credential_reference["session_id"])
    monkeypatch.setattr(service, "prepare_tool_billing", AsyncMock(return_value=None))
    validate = AsyncMock()
    monkeypatch.setattr(service, "_check_access", validate)
    tool = SimpleNamespace(
        id=8,
        type=4,
        name="tickets",
        tool_key="tk",
        extra=json.dumps({"name": "tickets", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}),
    )
    executor = SimpleNamespace(
        user_id=7,
        app_id="chat",
        app_type=service.ApplicationTypeEnum.DAILY_CHAT,
        tool_id=8,
        tool_group_id=4,
        tool_key="tk",
        require_personal_switch=True,
    )

    async def call(**args):
        with interactive_turn(person(), "chat", "turn"):
            return await service.personal_call(executor, tool, "v1", args)

    try:
        yield SimpleNamespace(
            call=call,
            store=service.PendingService(person()),
            oauth=oauth,
            status=status,
            tool=tool,
            validate=validate,
            redis=redis,
        )
    finally:
        await redis.aclose()
        current_tenant_id.reset(token)


async def test_pending_bound_to_employee_and_session_and_claimed_once(pending):
    """AC-11, AC-15, AC-16, AC-20, AC-27: no implicit resume or cross-session read."""
    result = await pending.call(ticket="A-102")
    assert "A-102" not in result
    (card,) = await pending.store.list_cards("chat")
    assert card["status"] == "connect" and "arguments" not in card
    assert not await service.PendingService(person(8)).list_cards("chat")
    assert not await service.PendingService(person(sid="b" * 32)).list_cards("chat")
    with pytest.raises(service.McpOAuthError):
        await service.PendingService(person(8)).resume(card["id"], False)
    await pending.store.authorize(card["id"])
    pending.status["connected"] = True
    assert (await pending.store.list_cards("chat"))[0]["status"] == "connected"
    pending.oauth.invoke.assert_not_awaited()
    results = await asyncio.gather(*(pending.store.resume(card["id"], False) for _ in range(5)), return_exceptions=True)
    assert any(isinstance(item, dict) and item.get("status") == "completed" for item in results)
    pending.oauth.invoke.assert_awaited_once()
    assert pending.oauth.invoke.await_args.args[4] == {"ticket": "A-102"}
    assert "A-102" in (await pending.store.list_cards("chat"))[0]["result"]
    for key in await pending.redis.keys("*"):
        if await pending.redis.type(key) == b"string":
            assert b"A-102" not in await pending.redis.get(key)


async def test_pending_write_requires_separate_confirmation(pending):
    """AC-17: connecting and confirming business changes are different actions."""
    pending.tool.extra = '{"name":"tickets","inputSchema":{"type":"object"}}'
    await pending.call(ticket="A-102")
    (card,) = await pending.store.list_cards("chat")
    pending.status["connected"] = True
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], True)
    confirm = await pending.store.resume(card["id"], False)
    assert confirm["status"] == "confirm" and confirm["arguments"] == {"ticket": "A-102"}
    pending.oauth.invoke.assert_not_awaited()
    assert (await pending.store.resume(card["id"], True))["status"] == "completed"
    pending.oauth.invoke.assert_awaited_once()


@pytest.mark.parametrize("mode", ["cancel", "disconnect", "permission", "changed_session"])
async def test_stale_operation_never_sends(pending, mode):
    """AC-10, AC-13, AC-23, AC-24, AC-28: terminal rejection before dispatch."""
    await pending.call()
    (card,) = await pending.store.list_cards("chat")
    pending.status["connected"] = True
    if mode == "cancel":
        await pending.store.cancel(card["id"])
    elif mode == "disconnect":
        pending.status["generation"] += 1
    elif mode == "permission":
        pending.validate.side_effect = PermissionError
    else:
        pending.store = service.PendingService(person(sid="b" * 32))
    with pytest.raises((service.McpOAuthError, PermissionError)):
        await pending.store.resume(card["id"], False)
    pending.oauth.invoke.assert_not_awaited()


async def test_connected_read_and_unverified_channel(pending):
    """AC-19, AC-23: a fresh query can run once, unattended calls cannot."""
    pending.status["connected"] = True
    assert "A-102" in await pending.call()
    assert "A-102" in await pending.call()
    pending.oauth.invoke.assert_awaited_once()
    assert not await pending.store.list_cards("chat")
    with pytest.raises(service.McpOAuthError):
        await service.personal_call(SimpleNamespace(user_id=7), pending.tool, "v1", {})
    assert pending.oauth.invoke.await_count == 1


async def test_pending_scope_once_and_unknown_no_retry(pending):
    """AC-22, AC-29: step up only on explicit scope challenge, never replay a timeout."""
    pending.status["connected"] = True
    error = service.McpOAuthError("scope")
    error.scopes = ["extra"]
    pending.oauth.invoke.side_effect = [error, service.McpOAuthError("unknown")]
    await pending.call()
    (card,) = await pending.store.list_cards("chat")
    assert card["status"] == "connect" and "extra" in card["scopes"]
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], False)
    await pending.store.authorize(card["id"])
    pending.status["scopes"].append("extra")
    pending.status["authorization_id"] = card["id"]
    assert (await pending.store.resume(card["id"], False))["status"] == "unknown"
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], False)
    assert pending.oauth.invoke.await_count == 2


async def test_service_instance_cannot_retarget_a_saved_call():
    """AC-02/08/23: static tools are unchanged, but a cached tool never crosses a mode switch."""
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool = SimpleNamespace(tool_key="lookup", is_preset=2, extra="{}")
    group = SimpleNamespace(
        id=6, tenant_id=1, is_preset=2, openapi_schema='{"mcpServers":{"a":{"url":"https://a.example"}}}'
    )
    executor = SimpleNamespace(
        _mcp_binding=ToolExecutor._mcp_binding, mcp_binding=ToolExecutor._mcp_binding(tool, group)
    )
    checked = tool, group
    assert await ToolExecutor._current_mcp_call(executor, {}, checked) is None
    group.openapi_schema = '{"auth_mode":"user_oauth","version_id":"b"}'
    with pytest.raises(service.McpOAuthError, match="expired"):
        await ToolExecutor._current_mcp_call(executor, {}, checked)


async def test_pending_rejects_forged_or_malformed_parameters(pending):
    """AC-16/30: schema validation cannot turn untrusted references into remote lookups."""
    pending.tool.extra = json.dumps({"name": "tickets", "inputSchema": {"type": "object", "required": ["ticket"]}})
    with pytest.raises(service.McpOAuthError):
        await pending.call(assume_user="Wang")
    pending.tool.extra = json.dumps({"name": "tickets", "inputSchema": {"$ref": "https://unregistered.invalid/model"}})
    with pytest.raises(service.McpOAuthError):
        await pending.call()
    assert await pending.store.list_cards("chat") == []
    pending.oauth.invoke.assert_not_awaited()


async def test_expired_pending_is_not_executable(pending, monkeypatch):
    """AC-13: an expired operation cannot be re-authorized or sent."""
    await pending.call()
    (card,) = await pending.store.list_cards("chat")
    monkeypatch.setattr(service, "_TTL", -1)
    assert (await pending.store.list_cards("chat"))[0]["status"] == "expired"
    with pytest.raises(service.McpOAuthError):
        await pending.store.authorize(card["id"])
    pending.status["connected"] = True
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], False)
    pending.oauth.invoke.assert_not_awaited()


async def test_expired_grant_during_write_confirmation_requires_connection_then_fresh_consent(pending):
    """AC-17/26. A visible confirmation must never be a dead button or obsolete consent."""
    pending.tool.extra = '{"name":"tickets","inputSchema":{"type":"object"}}'
    pending.status["connected"] = True
    await pending.call(ticket="A-102")
    (card,) = await pending.store.list_cards("chat")
    assert card["status"] == "confirm"
    pending.status["connected"] = False
    (reconnect,) = await pending.store.list_cards("chat")
    assert reconnect["status"] == "connect" and "arguments" not in reconnect
    await pending.store.authorize(card["id"])
    pending.status["connected"] = True
    pending.status["authorization_id"] = card["id"]
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], True)
    assert (await pending.store.resume(card["id"], False))["status"] == "confirm"
    assert (await pending.store.resume(card["id"], True))["status"] == "completed"
    pending.oauth.invoke.assert_awaited_once()


async def test_late_scope_request_names_only_new_access(pending):
    pending.status["connected"] = True
    pending.oauth.invoke.side_effect = service.McpOAuthError("scope", ["read", "write"])
    await pending.call()
    (card,) = await pending.store.list_cards("chat")
    assert card["additional_scopes"] == ["write"]
    assert card["scopes"] == ["read", "write"]


async def test_queued_write_permission_revocation_ends_old_operation(pending):
    pending.tool.extra = '{"name":"tickets","inputSchema":{"type":"object"}}'
    await pending.call(ticket="A-102")
    (card,) = await pending.store.list_cards("chat")
    pending.status["connected"] = True
    assert (await pending.store.resume(card["id"], False))["status"] == "confirm"
    pending.validate.side_effect = PermissionError()
    assert (await pending.store.list_cards("chat"))[0]["status"] == "failed"
    pending.validate.side_effect = None
    with pytest.raises(service.McpOAuthError):
        await pending.store.resume(card["id"], True)
    pending.oauth.invoke.assert_not_awaited()


async def test_cannot_hide_an_earlier_pending_workflow_behind_newer_cards(pending):
    for n in range(33):
        await pending.call(ticket=str(n))
    cards = await pending.store.list_cards("chat")
    assert len(cards) == 33


@pytest.mark.parametrize("action", ["authorize", "resume"])
async def test_stopped_workflow_cannot_start_authorization_or_request_confirmation(pending, monkeypatch, action):
    from bisheng.workflow.graph import mcp_resume

    pending.tool.extra = '{"name":"tickets","inputSchema":{"type":"object"}}'
    await pending.call(ticket="A-102")
    (card,) = await pending.store.list_cards("chat")
    op, raw = await pending.store._load(card["id"])
    await pending.store._replace(op, raw, workflow="stopped")
    monkeypatch.setattr(mcp_resume, "validate_checkpoint", AsyncMock(side_effect=service.McpOAuthError("stale")))
    pending.status["connected"] = action == "resume"
    with pytest.raises(service.McpOAuthError):
        if action == "authorize":
            await pending.store.authorize(card["id"])
        else:
            await pending.store.resume(card["id"], False)
    pending.oauth.authorize.assert_not_awaited()
    pending.oauth.invoke.assert_not_awaited()
