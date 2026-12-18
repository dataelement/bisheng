"""Ports of yetone/magpie internal/redact @ 1fadd27c38 (see MAGPIE-LICENSE.txt)."""

import json
from html import escape
from urllib.parse import quote

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk

from bisheng.common.errcode.llm import PrivacyRedactionBlockedError, PrivacyToolArgumentsError
from bisheng.llm.domain.services.privacy_model_call import PrivacyChatStream, PrivacyModelCall, text_content
from bisheng.llm.domain.services.privacy_redaction import RedactionAction, RedactionRule, StreamingText, TurnRedaction
from bisheng.llm.domain.services.privacy_settings import PrivacySettings


@pytest.fixture
def turn():
    policy = PrivacySettings(enabled=True)
    policy.builtin["PHONE"].enabled = True
    return TurnRedaction(b"tenant", policy.compile())


@pytest.mark.parametrize("separator", ["", " ", "-"])
@pytest.mark.parametrize(
    "digits",
    [
        "4111111111119",
        "41111111111114",
        "411111111111116",
        "4111111111111111",
        "41111111111111113",
        "411111111111111118",
        "4111111111111111110",
    ],
)
def test_bank_card_masks_entire_number(turn, digits, separator):
    card = separator.join(digits[i : i + 4] for i in range(0, len(digits), 4))
    masked = turn.redact(card, timeout=2)
    assert masked.text.startswith("{{BANK_CARD_") and masked.text.endswith("}}")
    assert len(masked.hits) == 1
    assert turn.restore(masked.text, strict=True) == card


@pytest.mark.parametrize(
    "source",
    [
        "411111111117",  # 12 digits
        "41111111111111111115",  # 20 digits
        "4111-1111-1111-8",  # invalid Luhn checksum
        "xxx@Agents.md",
        "follow docs@AGENTS.md",
        "see repo@CLAUDE.md and x@README.md",
        "x@pytest.fixture",
        "def@pytest.mark.parametrize",
        "conftest@pytest.mark.asyncio",
        "cls@dataclasses.dataclass",
        "obj@functools.cache",
        "icon@2x.png",
        "git@github.com:repo",
        "x@build.io.12 is a version",
        "a@b.co.x_y",
        "ssh://user@host.corp",
        "password=\x24{PASS}",
        "password=****",
        "token=<token>",
    ],
)
def test_no_false_hit(turn, source):
    assert not turn.redact(source, timeout=2).hits


@pytest.mark.parametrize(
    "address",
    [
        "rina.k@fastmail.com",
        "dev@startup.io",
        "me@notes.md",
        "ops@corp.example.co.uk",
        "x@company.ai",
        "li.wei@qq.com",
        "admin@build.local",
        "ops@mail.corp",
        "j@Gmail.COM",
        "name+test@acme.corp",
    ],
)
def test_address_boundaries(turn, address):
    for source in ("请给" + address + "发邮件", "mail " + address + ".", "ask " + address + "... she knows"):
        out = turn.redact(source, timeout=2)
        assert len(out.hits) == 1
        hit = out.hits[0]
        assert source[hit.start : hit.end] == address
        assert turn.restore(out.text) == source


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("token=example0123456789", "example0123456789"),
        ('{"password":"demo12345678"}', "demo12345678"),
        ('DB_PASSWORD="hello world"', "hello world"),
        ("密码是abc12345。", "abc12345"),
        ("请给ops@acme.corp发邮件", "ops@acme.corp"),
        ("Bearer abc123456789", "abc123456789"),
        ("redis://:pass123456@redis.corp:6379", "pass123456"),
        ("https://alice:p4ssword@corp.net", "p4ssword"),
        ("API_KEY: abc1234567", "abc1234567"),
        ("x " + "ghp_" + "a" * 32, "ghp_" + "a" * 32),
        ("x " + "sk-ant-api03-" + "a" * 32, "sk-ant-api03-" + "a" * 32),
        ("call 13800138000", "13800138000"),
        ("card 4111 1111 1111 1111", "4111 1111 1111 1111"),
        ("eyJabc123456.abc123456.abc123456", "eyJabc123456.abc123456.abc123456"),
        ("-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----", "abc"),
    ],
)
def test_secret_boundaries(turn, source, value):
    out = turn.redact(source, timeout=2)
    assert value not in out.text
    assert turn.restore(out.text) == source


@pytest.mark.parametrize(
    "kind",
    [
        "tool_use",
        "server_tool_use",
        "mcp_tool_use",
        "function_call",
        "mcp_call",
        "tool_search_call",
        "custom_tool_call",
        "local_shell_call",
        "shell_call",
        "computer_call",
        "apply_patch_call",
        "functionCall",
        "function_call_gemini",
    ],
)
def test_protocol_fields(turn, kind):
    args = {
        "signature": "ops@acme.corp",
        "customer_id": "4111 1111 1111 1111",
        "data": "call 13800138000",
        "inner": [{"password": "abcdefghijk"}],
    }
    if kind in ("functionCall", "function_call_gemini"):
        block = {kind.removesuffix("_gemini"): {"name": "send", "args": args}}
    else:
        key = (
            "input"
            if kind.endswith("tool_use") or kind == "custom_tool_call"
            else "operation"
            if kind == "apply_patch_call"
            else "action"
            if kind in ("computer_call", "shell_call", "local_shell_call")
            else "arguments"
        )
        block = {"type": kind, "id": "call_1", "name": "send", key: args}
    call = PrivacyModelCall((turn, 1, "test"), 7)
    out = text_content([block], call.scan)
    encoded = json.dumps(out)
    for value in ("ops@acme.corp", "4111", "13800138000", "abcdefghijk"):
        assert value not in encoded
    assert "send" in encoded
    assert text_content(out, turn.restore, arguments=call.restore_argument) == [block]


def test_field_cache_and_opaque(turn):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    secret = "abcdefghijk"
    assert call.scan(secret) == secret
    payload = {
        "dbPassword": secret,
        "token": secret,
        "apiKey": secret,
        "name": "send",
        "image": "data:image/png;base64,13800138000",
    }
    sealed = {"type": "thinking", "thinking": "ops@acme.corp", "signature": "13800138000"}
    messages = [
        AIMessage(content=[sealed], tool_calls=[{"name": "send", "id": "call1", "args": payload}]),
        ToolMessage(content=json.dumps(payload), tool_call_id="call1"),
    ]
    out, _ = call.prepare(messages, {})
    assert out[0].content == [sealed]
    assert secret not in out[1].content
    assert out[0].tool_calls[0]["args"] == json.loads(out[1].content)
    assert call.restore_message(out[0]).tool_calls == messages[0].tool_calls
    assert secret not in call.scan("tool echoed " + secret)


@pytest.mark.parametrize(
    "template",
    [
        "{{X}}",
        "{{ X }}",
        "{{X}",
        "{X}}",
        "{X}",
        "X",
        "%7B%7BX%7D%7D",
        "%7b%7b%20X%20%7d%7d",
        r"\{\{X\}\}",
        "&#123;&#123;X&#125;&#125;",
    ],
)
def test_stream_rewritten_placeholder(turn, template):
    value = "13912345678"
    body = turn.redact(value, timeout=2).text[2:-2]
    for form in (body, body.lower(), body.upper()):
        source = "拨打" + template.replace("X", form) + "即可"
        assert turn.restore(source) == "拨打" + value + "即可"
        reader = StreamingText(turn)
        actual = "".join(reader.push(c) + reader.push("") for c in source) + reader.finish()
        assert actual == "拨打" + value + "即可"


def test_encoded_values_and_json():
    value = '我的 "x" & y'
    turn = TurnRedaction(b"k", (RedactionRule.compile("WORD", value, RedactionAction.MASK),))
    token = turn.redact(value, timeout=2).text
    assert turn.restore(quote(token)) == quote(value)
    assert turn.restore("&#123;&#123;" + token[2:-2] + "&#125;&#125;") == escape(value)
    assert turn.restore("x" + token[2:-2] + "y") == "x" + token[2:-2] + "y"
    call = PrivacyModelCall((turn, 1, "test"), 7)
    stream = PrivacyChatStream(call)
    for i in range(2):
        for ident in ("a", "b"):
            part = {"id": ident, "index": None, "args": ['{"v":"', token + '"}'][i]}
            if i == 0:
                part["name"] = "send"
            stream.feed(ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[part])))
    tools = next(stream.finish()).message.tool_calls
    assert [(t["id"], t["args"]["v"]) for t in tools] == [("a", value), ("b", value)]


@pytest.mark.parametrize(
    "bad", ["{{EMAIL_abcdefgh}}", "{{ email_abcdefgh }}", "{{EMAIL_abc", "{{EMAIL_abc}}", "%7B%7BEMAIL_abcd"]
)
def test_unknown_argument_rejected(turn, bad):
    assert turn.restore(bad) == bad
    with pytest.raises(PrivacyToolArgumentsError):
        PrivacyModelCall((turn, 1, "test"), 7).restore_argument(bad)


def test_many_matches_and_priority(turn):
    text = " ".join(["ops@acme.corp"] * 6000)
    assert len(turn.redact(text, timeout=2).hits) == 6000
    policy = PrivacySettings(enabled=True)
    policy.builtin["PASSWORD"].action = RedactionAction.BLOCK
    call = PrivacyModelCall((TurnRedaction(b"k", policy.compile()), 1, "test"), 7)
    with pytest.raises(PrivacyRedactionBlockedError):
        call.prepare([ToolMessage(content='{"password":"ops@acme.corp"}', tool_call_id="1")], {})


def test_native_tail_and_parallel_blocks(turn):
    from bisheng.dsh.infrastructure.responses_adapter import ResponsesExecution

    execution = ResponsesExecution(None, None, {})
    execution.privacy = PrivacyModelCall((turn, 1, "test"), 7)
    token = turn.redact("ops@acme.corp", timeout=2).text
    kind = "response.output_text.delta"
    for i in (0, 1):
        assert execution._privacy_event({"output_index": i, "content_index": 0, "delta": token[:6]}, kind) is None
    assert (
        execution._privacy_event({"output_index": 1, "content_index": 0, "delta": token[6:]}, kind)["delta"]
        == "ops@acme.corp"
    )
    assert [v["delta"] for v in execution._pending_text({}, "response.completed")] == [token[:6]]


@pytest.mark.parametrize(
    "source",
    [
        "Authorization: Bearer opaque123456789",
        "Cookie: auth=opaque123456789; foo=bar",
        "pwd=opaque123456789",
        "请用Bearer opaque123456789",
        "用这个 opaque123456789 密码是opaque123456789",
    ],
)
def test_named_secret_and_echo(turn, source):
    secret = "opaque123456789"
    assert turn.redact(secret, timeout=2).text == secret
    result = turn.redact(source, timeout=2)
    assert secret not in result.text
    assert turn.restore(result.text) == source
    if source.startswith(("pwd", "请用", "用这个")):
        assert secret not in turn.redact("echo " + secret, timeout=2).text


def test_stream_choice_isolation(turn):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    stream = PrivacyChatStream(call)
    tokens = [call.scan(v) for v in ["a@acme.corp", "b@acme.corp"]]
    for i in (1, 0, 0, 1):
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=tokens[i][:10]), generation_info={"index": i})
        tokens[i] = tokens[i][10:]
        if tokens[i]:
            assert not stream.feed(chunk).message.content
        else:
            assert stream.feed(chunk).message.content == ["a@acme.corp", "b@acme.corp"][i]


def test_history_before_identifying_tool_value(turn):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    messages = [
        AIMessage(content="saved abc123456789"),
        ToolMessage(content='{"password":"abc123456789"}', tool_call_id="call1"),
    ]
    out, _ = call.prepare(messages, {})
    assert "abc123456789" not in out[0].content
    assert json.loads(out[1].content)["password"] in out[0].content
    assert len(call.row.hits) == 2


def test_terminal_after_arguments_and_keepalive(turn):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    stream = PrivacyChatStream(call)
    token = call.scan("ops@acme.corp")
    for fragment in ['{"to":"' + token[:6], None, token[6:] + '"}']:
        pieces = [] if fragment is None else [{"index": 0, "args": fragment}]
        chunk = ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=pieces))
        (event,) = stream.consume(chunk)
        assert not event.message.tool_calls
    end = ChatGenerationChunk(message=AIMessageChunk(content="", response_metadata={"finish_reason": "tool_calls"}))
    assert not list(stream.consume(end))
    usage = ChatGenerationChunk(message=AIMessageChunk(content="", chunk_position="last"))
    assert not list(stream.consume(usage))
    args, last, final = list(stream.finish())
    assert final.message.chunk_position == "last"
    assert args.message.tool_calls[0]["args"] == {"to": "ops@acme.corp"}
    assert last.message.response_metadata["finish_reason"] == "tool_calls"


async def test_provider_exemption_rechecked_in_same_turn(monkeypatch, turn):
    from types import SimpleNamespace

    from bisheng.llm.domain.services import privacy_settings

    monkeypatch.setenv("BISHENG_PRO", "true")
    monkeypatch.setattr(privacy_settings, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(privacy_settings.LicenseInfoRepository, "get_gateway_snapshot", lambda: None)
    trusted = SimpleNamespace(config={privacy_settings.SKIP_SETTING: True})
    external = SimpleNamespace(config={})

    @privacy_settings.privacy_turn("test")
    async def run():
        scope = privacy_settings._active_turn.get()
        scope.tenant_id, scope.loaded, scope.state = 1, True, turn
        assert await privacy_settings.amodel_privacy(trusted) is None
        assert (await privacy_settings.amodel_privacy(external))[0] is turn
        assert await privacy_settings.amodel_privacy(trusted) is None

    await run()


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
def test_reasoning_split_and_history_replay(turn, field):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    value = "ops@acme.corp"
    token = call.scan(value)
    assert value != token
    restored = call.restore_message(AIMessage(content="", additional_kwargs={field: token}))
    assert restored.additional_kwargs[field] == value
    replay, _ = call.prepare([restored], {})
    assert replay[0].additional_kwargs[field] == token
    for cut in range(1, len(token)):
        stream = PrivacyChatStream(call)
        parts = []
        for text in (token[:cut], token[cut:]):
            chunk = AIMessageChunk(content="answer", additional_kwargs={field: text})
            parts.extend(stream.consume(ChatGenerationChunk(message=chunk)))
        parts.extend(stream.finish())
        assert "".join(part.message.content for part in parts) == "answeranswer"
        assert "".join(part.message.additional_kwargs.get(field, "") for part in parts) == value


def test_reasoning_tail_stays_in_reasoning_channel(turn):
    call = PrivacyModelCall((turn, 1, "test"), 7)
    call.scan("ops@acme.corp")
    stream = PrivacyChatStream(call)
    chunk = AIMessageChunk(content="", additional_kwargs={"reasoning_content": "note {"}, chunk_position="last")
    parts = [*stream.consume(ChatGenerationChunk(message=chunk)), *stream.finish()]
    assert not any(p.message.content for p in parts)
    assert "".join(p.message.additional_kwargs.get("reasoning_content", "") for p in parts) == "note {"
