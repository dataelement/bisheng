import pytest

from bisheng.llm.domain.services.privacy_redaction import (
    RedactionAction,
    RedactionRule,
    TurnRedaction,
)


def test_same_turn_reuses_history_result_and_restores_tools():
    email = "ops@example.com"
    rules = (RedactionRule.compile("EMAIL", r"[\w.]+@[\w.]+", RedactionAction.MASK),)
    turn = TurnRedaction(b"tenant-one", rules)

    history = turn.redact(f"Send to {email}", timeout=2)
    assert turn.redact(f"Send to {email}", timeout=2) is history
    token = turn.redact(email, timeout=2).text
    assert token in history.text
    assert turn.restore(token, strict=True) == email

    other_turn = TurnRedaction(b"tenant-two", rules)
    assert other_turn.redact(email, timeout=2).text != token
    with pytest.raises(ValueError, match="Unknown privacy placeholder"):
        other_turn.restore(token, strict=True)


def test_block_has_priority_over_overlapping_mask():
    turn = TurnRedaction(
        b"tenant",
        (
            RedactionRule.compile("TOKEN", "secret", RedactionAction.MASK),
            RedactionRule.compile("BLOCK", "secret value", RedactionAction.BLOCK),
        ),
    )
    assert turn.redact("secret value", timeout=2).blocked


def test_scan_can_fail_on_an_exhausted_request_budget():
    rule = RedactionRule.compile("EMAIL", "email", RedactionAction.MASK)
    with pytest.raises(TimeoutError):
        TurnRedaction(b"tenant", (rule,)).redact("email", timeout=0)


def test_chat_stream_restores_split_text_and_interleaved_tools():
    from langchain_core.messages import AIMessageChunk, HumanMessage
    from langchain_core.outputs import ChatGenerationChunk

    from bisheng.llm.domain.services.privacy_model_call import PrivacyChatStream, PrivacyModelCall

    email = "ops@example.com"
    turn = TurnRedaction(b"tenant", (RedactionRule.compile("EMAIL", r"[\w.]+@[\w.]+", RedactionAction.MASK),))
    call = PrivacyModelCall((turn, 1, "workbench"), 7)
    messages, _ = call.prepare([HumanMessage(content=email)], {})
    token = messages[0].content
    assert token != email
    stream = PrivacyChatStream(call)

    def feed(text="", tools=None):
        return stream.feed(
            ChatGenerationChunk(message=AIMessageChunk(content=text, tool_call_chunks=tools or []))
        ).message

    assert feed("Sent to " + token[:7]).content == "Sent to "
    assert feed(token[7:] + ".").content == email + "."
    assert not feed(tools=[{"index": 0, "name": "mail", "id": "call_1", "args": '{"to":"'}]).tool_calls
    assert not feed(tools=[{"index": 1, "name": "lookup", "id": "call_2", "args": '{"q":"hi"}'}]).tool_calls
    assert not feed(tools=[{"index": 0, "args": token + '"}'}]).tool_calls
    end = next(stream.finish()).message
    assert [tool["args"] for tool in end.tool_calls] == [{"to": email}, {"q": "hi"}]
    assert call.row.hits == [
        {
            "kind": "EMAIL",
            "action": "mask",
            "length": len(email),
            "preview": "ops@***",
            "token": token,
            "role": "human",
            "position": 0,
            "field": 1,
            "before": "",
            "after": "",
        }
    ]


def test_gateway_payload_uses_only_visible_text_and_tool_descriptions():
    from langchain_core.messages import HumanMessage

    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall

    email = "ops@example.com"
    turn = TurnRedaction(b"tenant", (RedactionRule.compile("EMAIL", r"[\w.]+@[\w.]+", RedactionAction.MASK),))
    call = PrivacyModelCall((turn, 1, "workbench"), 7)
    image = {"type": "image_url", "image_url": {"url": "https://example.com/img.png"}}
    original = HumanMessage(content=[{"type": "text", "text": email}, image])
    messages, kwargs = call.prepare([original], {"tools": [{"function": {"name": "send", "description": email}}]})
    assert original.content[0]["text"] == email
    assert messages[0].content[0]["text"] != email
    assert messages[0].content[1] == image
    assert kwargs["tools"][0]["function"]["name"] == "send"
    assert kwargs["tools"][0]["function"]["description"] == messages[0].content[0]["text"]


async def test_commercial_off_skips_settings_lookup(monkeypatch):
    from types import SimpleNamespace

    from bisheng.llm.domain.services import privacy_settings

    monkeypatch.delenv("BISHENG_PRO", raising=False)

    async def unexpected_lookup(*args):
        pytest.fail("Non-commercial request must not load privacy settings")

    monkeypatch.setattr(privacy_settings, "read_settings", unexpected_lookup)
    assert await privacy_settings.amodel_privacy(SimpleNamespace(config={})) is None


async def test_rule_snapshot_lives_until_turn_ends(monkeypatch):
    from types import SimpleNamespace

    from bisheng.llm.domain.services import privacy_settings

    monkeypatch.setenv("BISHENG_PRO", "true")
    monkeypatch.setattr(privacy_settings, "get_current_tenant_id", lambda: 42)
    reads = []
    turn = TurnRedaction(b"tenant", ())

    async def read(tenant):
        reads.append(tenant)

    def load(scope, tenant, _):
        scope.tenant_id, scope.loaded, scope.state = tenant, True, turn

    monkeypatch.setattr(privacy_settings, "read_settings", read)
    monkeypatch.setattr(privacy_settings, "_load_state", load)
    server = SimpleNamespace(config={})

    @privacy_settings.privacy_turn("workbench")
    async def run():
        assert (await privacy_settings.amodel_privacy(server))[0] is turn
        assert (await privacy_settings.amodel_privacy(server))[0] is turn

    await run()
    await run()
    assert reads == [42, 42]


async def test_model_wrapper_masks_transport_restores_stream_and_records_audit(monkeypatch):
    from types import SimpleNamespace

    from langchain_core.messages import AIMessageChunk, HumanMessage
    from langchain_core.outputs import ChatGenerationChunk

    from bisheng.llm.domain.llm import llm
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall

    email = "ops@example.com"
    turn = TurnRedaction(b"tenant", (RedactionRule.compile("EMAIL", r"[\w.]+@[\w.]+", RedactionAction.MASK),))
    audit = []

    async def selection(server):
        return turn, 9, "workbench"

    async def record(call):
        audit.append(call.row)

    class Provider:
        async def _astream(self, messages, **kwargs):
            assert email not in messages[0].content
            token = messages[0].content
            yield ChatGenerationChunk(message=AIMessageChunk(content="Email " + token[:9]))
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=token[9:], response_metadata={"finish_reason": "stop"})
            )

    monkeypatch.setattr(llm, "amodel_privacy", selection)
    monkeypatch.setattr(PrivacyModelCall, "arecord", record)
    model = llm.BishengLLM.model_construct(
        llm=Provider(),
        server_info=SimpleNamespace(config={}),
        app_type="test",
        model_id=7,
        user_id=10,
        app_id="app",
    )
    result = [
        chunk.message.content
        async for chunk in llm.BishengLLM._astream.__wrapped__(model, [HumanMessage(content=email)])
    ]
    assert result == ["Email ", email]
    assert len(audit) == 1
    assert audit[0].tenant_id == 9 and audit[0].user_id == 10 and audit[0].sent
    assert email not in audit[0].model_dump_json()


def test_attempt_to_restore_unknown_tool_token_fails_closed():
    from bisheng.common.errcode.llm import PrivacyToolArgumentsError
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall

    with pytest.raises(PrivacyToolArgumentsError):
        PrivacyModelCall((TurnRedaction(b"key", ()), 1, "test"), 7).restore_argument("{{EMAIL_abcdefgh}}")


async def test_native_responses_masks_request_and_buffers_tool_events():
    from types import SimpleNamespace

    from bisheng.dsh.infrastructure.responses_adapter import ResponsesExecution

    email = "ops@example.com"
    turn = TurnRedaction(b"tenant", (RedactionRule.compile("EMAIL", r"[\w.]+@[\w.]+", RedactionAction.MASK),))
    execution = ResponsesExecution(
        None,
        SimpleNamespace(),
        {"input": [{"type": "message", "content": [{"type": "input_text", "text": email}]}]},
    )
    execution.model_id = 7
    execution.privacy_selection = (turn, 3, "test")
    await execution._prepare_privacy()
    token = execution.parameters["input"][0]["content"][0]["text"]
    assert token != email
    for part in ('{"to":"', token, '"}'):
        assert execution._privacy_event({"delta": part}, "response.function_call_arguments.delta") is None
    assert (
        execution._privacy_event({"arguments": '{"to":"' + token + '"}'}, "response.function_call_arguments.done")[
            "arguments"
        ]
        == '{"to": "ops@example.com"}'
    )


async def test_privacy_settings_route_requires_pro_and_writes_current_tenant(monkeypatch):
    import importlib
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.llm_tenant import LLMSystemConfigForbiddenError
    from bisheng.llm.application.model_default import ModelDefaultApplication

    api = importlib.import_module("bisheng.llm.api.router")
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[UserPayload.get_tenant_admin_user] = lambda: SimpleNamespace(user_id=9)

    @app.exception_handler(LLMSystemConfigForbiddenError)
    async def forbidden(_, error):
        from fastapi.responses import JSONResponse

        return JSONResponse({"status_code": error.code, "status_message": error.message, "data": None}, status_code=403)

    access = AsyncMock()
    save = AsyncMock()
    monkeypatch.setattr(ModelDefaultApplication, "_authorize", access)
    monkeypatch.setattr(api, "current_model_default_tenant", lambda: 42)
    monkeypatch.setattr(api, "save_settings", save)
    monkeypatch.setattr(api, "read_settings", AsyncMock(return_value=SimpleNamespace(exemptions={})))
    path = "/llm/privacy/settings"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        monkeypatch.delenv("BISHENG_PRO", raising=False)
        denied = await client.put(path, json={"rules": {"enabled": True, "custom": []}})
        assert denied.status_code == 403
        assert denied.json()["status_code"] == LLMSystemConfigForbiddenError.Code
        assert save.await_count == 0

        monkeypatch.setenv("BISHENG_PRO", "true")
        allowed = await client.put(path, json={"rules": {"enabled": True, "custom": []}})
        assert allowed.json()["status_code"] == 200
        assert allowed.json()["data"]["rules"]["enabled"]
        assert save.await_args.args[0] == 42
        assert access.await_args.args[1] == 42


@pytest.mark.parametrize("streaming", [True, False])
async def test_bad_call_returns_error_with_original_id_and_other_call_runs(streaming):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from langchain_core.messages import AIMessage, AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    from bisheng.linsight.domain.services.assistant_tool_calls import call_assistant_tool
    from bisheng.llm.domain.services.privacy_model_call import PrivacyChatStream, PrivacyModelCall

    call = PrivacyModelCall((TurnRedaction(b"k", ()), 1, "assistant"), 7)
    tools = [
        {"name": "mail", "id": "1", "args": {"to": "{{EMAIL_abcdefgh}}"}},
        {"name": "lookup", "id": "2", "args": {"q": "hello"}},
    ]
    if streaming:
        stream = PrivacyChatStream(call)
        stream.feed(ChatGenerationChunk(message=AIMessageChunk(content="", tool_calls=tools)))
        message = next(stream.finish()).message
    else:
        message = call.restore_message(AIMessage(content="", tool_calls=tools))
    execute = AsyncMock(return_value="ok")
    result = [
        await call_assistant_tool(SimpleNamespace(tool_call=tool, tool=None), execute) for tool in message.tool_calls
    ]
    assert result[0].status == "error" and result[0].tool_call_id == "1"
    assert result[1] == "ok"
    assert execute.await_count == 1 and execute.await_args.args[0].tool_call["id"] == "2"


async def test_resume_policy_and_load_budget(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bisheng.common.errcode.llm import PrivacyRedactionUnavailableError
    from bisheng.llm.domain.services import privacy_settings as ps

    monkeypatch.setenv("BISHENG_PRO", "true")
    monkeypatch.setattr(ps, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(ps, "read_settings", AsyncMock(return_value=None))

    @ps.privacy_turn("workflow")
    async def pin(previous=None, resume=False):
        return await ps.pin_async_policy("chat", previous, resume)

    fingerprint = await pin()
    assert await pin(fingerprint, True) == fingerprint
    for missing in [None, "different"]:
        with pytest.raises(PrivacyRedactionUnavailableError):
            await pin(missing, True)
    times = iter([0, 3])
    monkeypatch.setattr(ps, "monotonic", lambda: next(times))
    with pytest.raises(PrivacyRedactionUnavailableError):
        await ps.amodel_privacy(SimpleNamespace(config={}))


async def test_preview_unsaved_exemptions_and_audit_scope(monkeypatch):
    import importlib
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bisheng.core.config import secret_crypto
    from bisheng.department.domain.services.audit_dept_scope import AuditDeptScopeService
    from bisheng.llm.domain.services.privacy_redaction import exemption_digest
    from bisheng.llm.domain.services.privacy_settings import PrivacySettings

    api = importlib.import_module("bisheng.llm.api.router")
    monkeypatch.setattr(api, "is_pro", lambda: True)
    monkeypatch.setattr(api, "current_model_default_tenant", lambda: 3)
    monkeypatch.setattr(api, "_authorize_privacy_settings", AsyncMock(return_value=3))
    key = b"test"
    digest = exemption_digest(key, "a@acme.corp")
    monkeypatch.setattr(
        api, "read_settings", AsyncMock(return_value=SimpleNamespace(encrypted_key="abc", exemptions={digest: "***"}))
    )
    monkeypatch.setattr(secret_crypto, "get_keyring", lambda: SimpleNamespace(decrypt=lambda _: key.hex()))
    response = await api.preview_privacy(
        PrivacySettings(enabled=True), "a@acme.corp b@acme.corp", ["b@acme.corp"], [digest], object()
    )
    assert "a@acme.corp" not in response.data["text"] and "b@acme.corp" in response.data["text"]
    assert response.data["counts"] == {"EMAIL": 1}
    resolve = AsyncMock(return_value="limited")
    monkeypatch.setattr(AuditDeptScopeService, "resolve", resolve)
    rows = AsyncMock(return_value=[])
    monkeypatch.setattr(api, "list_privacy_audit", rows)
    await api.get_privacy_audit(login_user="auditor")
    resolve.assert_awaited_once_with("auditor", 3)
    assert rows.await_args.kwargs["scope"] == "limited"


async def test_audit_summary_and_no_raw_secrets():
    from bisheng.llm.domain.repositories.privacy_audit import summarize
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall
    from bisheng.llm.domain.services.privacy_settings import PrivacySettings

    rules = PrivacySettings(enabled=True)
    rules.builtin["EMAIL"].action = RedactionAction.WARN
    call = PrivacyModelCall((TurnRedaction(b"k", rules.compile()), 1, "workbench"), 1)
    call.scan("a@acme.corp password=secret12345")
    call.row.sent = True
    assert "secret12345" not in call.row.model_dump_json() and "a@acme.corp" not in call.row.model_dump_json()

    async def rows():
        yield call.row

    data = await summarize(rows(), "warn", 0, 1)
    assert data["counts"] == {"total": 1, "warn": 1, "rewritten": 1, "values": 1, "block": 0}
    assert data["types"] == {"EMAIL": 1, "PASSWORD": 1}
    assert not (await summarize(rows(), "block", 0, 1))["items"]


def test_new_credential_invalidates_only_affected_text():
    from bisheng.llm.domain.services.privacy_settings import PrivacySettings

    turn = TurnRedaction(b"test", PrivacySettings(enabled=True).compile())
    stable = turn.redact("unrelated history", timeout=2)
    assert turn.redact("value123456", timeout=2).text == "value123456"
    turn.redact("password=value123456", timeout=2)
    assert turn.redact("unrelated history", timeout=2) is stable
    assert "value123456" not in turn.redact("value123456", timeout=2).text


def test_block_types_and_snapshots_include_only_masked_fields():
    from langchain_core.messages import HumanMessage

    from bisheng.common.errcode.llm import PrivacyRedactionBlockedError
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall
    from bisheng.llm.domain.services.privacy_settings import PrivacySettings

    policy = PrivacySettings(enabled=True)
    policy.builtin["EMAIL"].action = RedactionAction.BLOCK
    call = PrivacyModelCall((TurnRedaction(b"test", policy.compile()), 1, "workbench"), 1)
    with pytest.raises(PrivacyRedactionBlockedError) as err:
        call.prepare([HumanMessage(content="send to ops@acme.corp with password=opaque123456")], {})
    assert err.value.kwargs["kinds"] == "EMAIL" and not call.row.sent
    assert "ops@acme.corp" not in call.row.model_dump_json()
    assert "opaque123456" not in call.row.model_dump_json()
    assert call.row.hits[0]["before"] == "send to "


def test_exempt_values_reach_model_but_never_enter_audit_context():
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall
    from bisheng.llm.domain.services.privacy_redaction import exemption_digest

    allowed = "allowed@example.com"
    rules = (
        RedactionRule.compile("EMAIL", r"[a-z]+@example\.com", RedactionAction.MASK),
        RedactionRule.compile("NOTICE", "notify", RedactionAction.WARN),
    )
    turn = TurnRedaction(b"tenant", rules, frozenset({exemption_digest(b"tenant", allowed)}))
    source = f"{allowed} send to other@example.com via {allowed} notify {allowed}"
    for _ in range(2):  # The second model request reuses this turn's cached scan.
        call = PrivacyModelCall((turn, 1, "workbench"), 1)
        outgoing = call.scan(source)
        assert outgoing.count(allowed) == 3 and "other@example.com" not in outgoing
        assert "notify" in outgoing and [h["kind"] for h in call.row.hits] == ["EMAIL", "NOTICE"]
        assert "@example.com" not in call.row.model_dump_json()
        assert call.row.hits[0]["before"].endswith(" send to ")
        assert " via " in call.row.hits[1]["before"]
        assert call.scan(allowed) == allowed and len(call.row.hits) == 2


def test_exempt_tool_credential_does_not_leak_around_an_embedded_match():
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall
    from bisheng.llm.domain.services.privacy_redaction import exemption_digest

    credential = "example-demo-credential"
    rules = (
        RedactionRule.compile("PASSWORD", "unused", RedactionAction.MASK),
        RedactionRule.compile("NOTICE", "demo", RedactionAction.WARN),
    )
    turn = TurnRedaction(b"tenant", rules, frozenset({exemption_digest(b"tenant", credential)}))
    call = PrivacyModelCall((turn, 1, "workbench"), 1)
    assert call.scan(credential, field="password") == credential
    (hit,) = call.row.hits
    assert hit["kind"] == "NOTICE" and set(hit["before"] + hit["after"]) == {"*"}


def test_duplicate_tool_representation_counts_once():
    from langchain_core.messages import AIMessage

    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall
    from bisheng.llm.domain.services.privacy_settings import PrivacySettings

    call = PrivacyModelCall((TurnRedaction(b"test", PrivacySettings(enabled=True).compile()), 1, "assistant"), 1)
    raw = {"id": "a", "type": "function", "function": {"name": "mail", "arguments": '{"to":"ops@acme.corp"}'}}
    message = AIMessage(content="", additional_kwargs={"tool_calls": [raw]})
    result, _ = call.prepare([message], {})
    assert len(call.row.hits) == 1
    assert "ops@acme.corp" not in result[0].model_dump_json()
