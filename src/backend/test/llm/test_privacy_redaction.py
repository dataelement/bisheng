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
    from unittest.mock import Mock

    gateway = Mock(return_value=None)
    monkeypatch.setattr(privacy_settings.LicenseInfoRepository, "get_gateway_snapshot", gateway)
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
    assert gateway.call_count == 2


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
    stored = SimpleNamespace(exemptions={"digest": "support@example.com"})
    monkeypatch.setattr(api, "read_settings", AsyncMock(return_value=stored))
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
        assert allowed.json()["data"]["exemptions"] == {"digest": "support@example.com"}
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
    rows = AsyncMock(return_value={"items": []})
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


async def test_exemption_display_after_save(monkeypatch):
    from unittest.mock import AsyncMock

    from cryptography.fernet import Fernet, MultiFernet

    from bisheng.core.config.secret_crypto import KeyRing
    from bisheng.llm.domain.services import privacy_settings as settings

    cipher = Fernet(Fernet.generate_key())
    ring = KeyRing(cipher, MultiFernet([cipher]))
    monkeypatch.setattr(settings, "get_keyring", lambda: ring)
    monkeypatch.setattr(settings, "read_settings", AsyncMock(return_value=None))
    write = AsyncMock()
    monkeypatch.setattr(settings.TenantSystemModelConfigDao, "aupsert", write)
    value = "support@example.com"
    await settings.save_settings(1, settings.PrivacySettings(), [value])
    payload = write.await_args.args[2]
    saved = settings.StoredPrivacySettings.model_validate_json(payload)
    key = bytes.fromhex(ring.decrypt(saved.encrypted_key))
    assert saved.exemptions == {settings.exemption_digest(key, value): value}


@pytest.mark.parametrize("fault", ["load", "scan", "timeout", "expired", "license_error"])
async def test_privacy_failure_stops_before_provider_and_keeps_business_code(monkeypatch, fault):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from langchain_core.messages import HumanMessage

    from bisheng.common.errcode.llm import PrivacyRedactionUnavailableError
    from bisheng.common.services.failure_context import FailureContextAdapter
    from bisheng.common.services.llm_error_classifier import classify_for_event
    from bisheng.llm.domain.llm import llm
    from bisheng.llm.domain.services import privacy_settings as settings
    from bisheng.llm.domain.services.privacy_model_call import PrivacyModelCall

    monkeypatch.setenv("BISHENG_PRO", "true")
    monkeypatch.setattr(settings, "get_current_tenant_id", lambda: 9)
    gateway = Mock(return_value=SimpleNamespace(display_state="expired") if fault == "expired" else None)
    if fault == "license_error":
        gateway.side_effect = RuntimeError()
    monkeypatch.setattr(settings.LicenseInfoRepository, "get_gateway_snapshot", gateway)
    scope = settings.TurnScope("workbench", tenant_id=9)
    monkeypatch.setattr(settings, "_active_turn", SimpleNamespace(get=lambda: scope))
    if fault == "load":
        monkeypatch.setattr(settings, "read_settings", AsyncMock(side_effect=RuntimeError()))
    else:
        scope.loaded = True
        scope.state = TurnRedaction(b"tenant", ())
        if fault == "scan":
            monkeypatch.setattr(scope.state, "redact", Mock(side_effect=RuntimeError()))
        elif fault == "timeout":
            monkeypatch.setattr(settings, "monotonic", Mock(side_effect=[0, 1, 1]))
            monkeypatch.setattr("bisheng.llm.domain.services.privacy_model_call.monotonic", lambda: 2.1)
    monkeypatch.setattr(PrivacyModelCall, "arecord", AsyncMock())
    provider = Mock()
    model = llm.BishengLLM.model_construct(
        llm=provider, server_info=SimpleNamespace(config={}), app_type="test", model_id=7, user_id=10, app_id="app"
    )
    with pytest.raises(PrivacyRedactionUnavailableError) as caught:
        async for _ in llm.BishengLLM._astream.__wrapped__(model, [HumanMessage(content="ops@example.com")]):
            pytest.fail("No response should be streamed")
    provider._astream.assert_not_called()
    event = classify_for_event(caught.value)
    assert event.error_code == 10815
    payload = FailureContextAdapter.public_payload({"error_code": event.error_code}, exc=caught.value)
    assert payload["error_code"] == 10815
    assert payload["failure_info"]["category"] == "privacy"
    assert payload["failure_info"]["failure_id"]
    assert payload["detail"] == PrivacyRedactionUnavailableError.Msg


def test_blocked_privacy_card_keeps_only_rule_names_and_support_metadata():
    from bisheng.common.errcode.llm import PrivacyRedactionBlockedError
    from bisheng.common.services.failure_context import FailureContextAdapter
    from bisheng.common.services.llm_error_classifier import classify_for_event

    error = PrivacyRedactionBlockedError(kinds="EMAIL, TEAM_2", exception=ValueError("private@example.com"))
    info = FailureContextAdapter.capture(error, category="model_service", service_name="test-model")
    event = classify_for_event(error)
    assert event.error_code == 10816
    payload = FailureContextAdapter.public_payload({}, exc=error)
    assert payload["error_code"] == 10816
    assert info == payload["failure_info"]
    assert info["category"] == "privacy"
    assert info["rule_kinds"] == "EMAIL, TEAM_2"
    assert "service_name" not in info
    assert "private@example.com" not in str(payload)
    assert "rule_kinds" not in FailureContextAdapter.validate({**info, "rule_kinds": "private@example.com"})


async def test_privacy_audit_display_names_and_search_are_tenant_scoped(monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.database.models.org_snapshot import AuditDeptScope
    from importlib import import_module
    from unittest.mock import AsyncMock

    from bisheng.department.domain.services.audit_dept_scope import AuditDeptScopeService
    from bisheng.dsh.domain.services import model_display
    from bisheng.llm.domain.repositories import privacy_audit as audit
    from bisheng.llm.domain.schemas import WorkbenchModelConfig

    api = import_module("bisheng.llm.api.router")
    monkeypatch.setattr(api, "is_pro", lambda: True)
    monkeypatch.setattr(AuditDeptScopeService, "resolve", AsyncMock(return_value=AuditDeptScope()))
    metadata = AsyncMock(return_value=WorkbenchModelConfig(models=[
        {"id": "5", "displayName": " 推理模型 "},
        {"id": "6", "displayName": "外部模型"},
        {"id": "7", "displayName": "   "},
    ]))
    monkeypatch.setattr(model_display, "read_workbench_metadata", metadata)

    engine = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setattr(audit, "get_async_db_session", lambda: AsyncSession(engine))

    async def search(keyword=None):
        response = await api.get_privacy_audit(
            login_user="auditor", offset=0, limit=10, days=7, scene=None, chat_id=None, keyword=keyword
        )
        return response.data

    try:
        async with engine.begin() as conn:
            await conn.run_sync(audit.PrivacyRedactionAudit.__table__.create)
            for table, columns, values in [
                ("tenant", "id, tenant_name", "(3, '总部')"),
                ("user", "user_id, user_name", "(7, '小张'), (8, '外部用户')"),
                ("user_tenant", "tenant_id, user_id, status", "(3, 7, 'active'), (4, 8, 'active')"),
                ("flow", "tenant_id, id, name", "(3, 'wf', '合同审核'), (4, 'other', '外部应用')"),
                ("assistant", "tenant_id, id, name", "(3, 'bot', '报销助手')"),
                (
                    "llm_model",
                    "tenant_id, id, name, model_name",
                    "(3, 5, 'model 1', 'raw'), (4, 6, '外部模型', 'raw'), "
                    "(3, 7, 'model 2', 'deepseek-v4-pro'), (3, 8, 'model 3', 'vendor-model')",
                ),
            ]:
                await conn.exec_driver_sql(f"CREATE TABLE {table} ({columns})")
                await conn.exec_driver_sql(f"INSERT INTO {table} VALUES {values}")
            await conn.execute(
                audit.PrivacyRedactionAudit.__table__.insert(),
                [
                    {
                        "request_id": app,
                        "app_id": app,
                        "tenant_id": 3,
                        "user_id": user,
                        "model_id": model,
                        "sent": True,
                        "hits": [],
                    }
                    for app, user, model in [("wf", 7, 5), ("bot", 7, 7), ("other", 8, 6), ("linsight", 7, 8)]
                ],
            )
        with tenant_execution_scope(3):
            rows = {row["app_id"]: row for row in (await search())["items"]}
            assert rows["wf"]["user_name"] == "小张"
            assert rows["wf"]["tenant_name"] == "总部"
            assert rows["wf"]["app_name"] == "合同审核"
            metadata.assert_awaited_once()
            assert rows["wf"]["model_name"] == "推理模型"
            assert rows["bot"]["model_name"] == "deepseek-v4-pro"
            assert rows["linsight"]["model_name"] == "vendor-model"
            assert rows["bot"]["app_name"] == "报销助手"
            assert rows["linsight"]["app_name"] is None
            assert all(rows["other"][key] is None for key in ("user_name", "app_name", "model_name"))
            assert (await search("小张"))["counts"]["total"] == 3
            assert (await search("报销"))["items"][0]["app_id"] == "bot"
            assert not (await search("外部"))["items"]
    finally:
        await engine.dispose()


async def test_privacy_license_expires_and_recovers_across_turns(monkeypatch):
    from datetime import date, timedelta
    from types import SimpleNamespace
    from unittest.mock import Mock

    from bisheng.common.errcode.llm import PrivacyRedactionUnavailableError
    from bisheng.llm.domain.services import privacy_settings as ps

    monkeypatch.setenv("BISHENG_PRO", "true")
    monkeypatch.setattr(ps, "get_current_tenant_id", lambda: 9)
    today = date.today()

    def report(expiry):
        return SimpleNamespace(
            display_state="normal", source_status=None, extra={}, expire_date=expiry, days_remaining=3
        )

    gateway = Mock(side_effect=[report(today), report(today + timedelta(days=1))])
    monkeypatch.setattr(ps.LicenseInfoRepository, "get_gateway_snapshot", gateway)
    server = SimpleNamespace(config={})

    @ps.privacy_turn("workbench")
    async def run(expired):
        scope = ps._active_turn.get()
        scope.tenant_id, scope.loaded, scope.state = 9, True, TurnRedaction(b"tenant", ())
        if expired:
            with pytest.raises(PrivacyRedactionUnavailableError):
                ps.model_privacy(server)
            with pytest.raises(PrivacyRedactionUnavailableError):
                await ps.amodel_privacy(server)
        else:
            assert (await ps.amodel_privacy(server))[0] is scope.state
            assert ps.model_privacy(server)[0] is scope.state

    await run(True)
    await run(False)
    assert gateway.call_count == 2
