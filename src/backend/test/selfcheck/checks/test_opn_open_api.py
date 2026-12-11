"""F001 T020 / AC-27: OPN checks that go through the open API with a service account key.

The in-process open API calls (``_open_*``, ``_mcp``) and every service are faked, so the
tests pin each check's judgement, what it registers for cleanup, and that the key plaintext
never reaches a reason.
"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError, OpenApiCredentialMissingError
from bisheng.selfcheck.domain.checks.opn import open_api as mod
from bisheng.selfcheck.domain.registry import get_check

KEY = "bs-sak-" + "k" * 43
DELEGATE = "bs-sak-" + "d" * 43
SPARE = "bs-sak-" + "s" * 43
PAT = "bs-pat-" + "p" * 43
BOT_ID = 7


class Ctx:
    def __init__(self):
        self.run_id = 41
        self.run_no = "20261210000000ab01"
        self.bot = SimpleNamespace(user_id=BOT_ID, tenant_id=1, user_name="selfcheck_bot")
        self.cleanups: list[tuple[str, str, object]] = []

    @property
    def prefix(self):
        return f"selfcheck_{self.run_no}"

    def register_cleanup(self, kind, ref, fn):
        self.cleanups.append((kind, ref, fn))


def principal(**kw):
    base = {
        "actor_kind": "service_account",
        "actor_id": 5,
        "tenant_id": 1,
        "credential_id": 9,
        "effective_user_id": None,
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def ctx():
    c = Ctx()
    yield c
    mod._STATE.pop(c.run_id, None)


@pytest.fixture
def keyed(ctx, monkeypatch):
    """State after OPN-016 passed; the delegate key is issued on demand."""
    mod._STATE[ctx.run_id] = {"key": KEY, "sa_id": 5, "tenant_id": 1, "credential_id": 9}

    async def issue(c, name, scopes, delegate_to=None):
        assert delegate_to == BOT_ID and "delegate" in scopes
        return SimpleNamespace(id=10, plaintext=DELEGATE)

    monkeypatch.setattr(mod, "_issue_on_account", issue)
    return ctx


def settings(open_platform=False, public_base_url=""):
    return SimpleNamespace(
        open_platform=SimpleNamespace(enabled=open_platform), open_api=SimpleNamespace(public_base_url=public_base_url)
    )


async def run(item, ctx):
    return await get_check(item).fn(ctx)


def assert_no_key(outcome):
    for secret in (KEY, DELEGATE, SPARE, PAT):
        assert secret not in (outcome.reason or "")


def test_registration_matches_checklist():
    for item in ("OPN-016", "OPN-017", "OPN-018", "OPN-019", "OPN-020", "OPN-014", "OPN-021", "OPN-022"):
        spec = get_check(item)
        assert (spec.tier, spec.level, spec.group) == ("smoke", "必备", None)
    for item in ("OPN-023", "OPN-026"):
        spec = get_check(item)
        assert (spec.tier, spec.level, spec.group) == ("smoke", "可选", "integration")
    assert "KB-010" in get_check("OPN-018").needs and "APP-013" in get_check("OPN-022").needs


# ---- OPN-016 -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("open_platform", [False, True])
async def test_016_issues_key_and_stores_ids(ctx, monkeypatch, open_platform):
    from bisheng.selfcheck.domain.services.bot_account import BotAccount

    seen = {}

    async def issue(run_id, bot, scopes):
        seen["scopes"] = scopes
        return KEY

    async def validate(key):
        assert key == KEY
        return principal()

    monkeypatch.setattr(BotAccount, "issue_service_key", issue)
    monkeypatch.setattr(mod, "_validate", validate)
    monkeypatch.setattr(mod, "_settings", lambda: settings(open_platform))
    assert await run("OPN-016", ctx) is None
    assert mod._STATE[ctx.run_id] == {"key": KEY, "sa_id": 5, "tenant_id": 1, "credential_id": 9}
    assert ("model:invoke" in seen["scopes"]) is open_platform
    _kind, _ref, forget = ctx.cleanups[0]
    await forget()
    assert ctx.run_id not in mod._STATE


@pytest.mark.asyncio
async def test_016_fails_on_empty_key(ctx, monkeypatch):
    from bisheng.selfcheck.domain.services.bot_account import BotAccount

    async def issue(run_id, bot, scopes):
        return ""

    monkeypatch.setattr(BotAccount, "issue_service_key", issue)
    monkeypatch.setattr(mod, "_settings", lambda: settings())
    outcome = await run("OPN-016", ctx)
    assert outcome.status == "fail" and "没有返回 Key" in outcome.reason


# ---- OPN-017 -----------------------------------------------------------------


def fake_auth(monkeypatch, *, revoked_still_valid=False, missing_raises=True):
    from bisheng.open_api.domain.services.credential_service import CredentialService

    revoked = set()

    async def validate(key):
        if key is None:
            if missing_raises:
                raise OpenApiCredentialMissingError()
            return principal()
        if key in revoked and not revoked_still_valid:
            raise OpenApiCredentialInvalidError()
        return principal()

    async def issue(c, name, scopes, delegate_to=None):
        return SimpleNamespace(id=11, plaintext=SPARE)

    async def revoke(kind, subject_id, credential_id, **kw):
        assert (subject_id, credential_id) == (5, 11)
        revoked.add(SPARE)

    monkeypatch.setattr(mod, "_validate", validate)
    monkeypatch.setattr(mod, "_issue_on_account", issue)
    monkeypatch.setattr(CredentialService, "revoke", revoke)


@pytest.mark.asyncio
async def test_017_pass(ctx, monkeypatch):
    mod._STATE[ctx.run_id] = {"key": KEY, "sa_id": 5, "tenant_id": 1}
    fake_auth(monkeypatch)
    assert await run("OPN-017", ctx) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "step"), [({"revoked_still_valid": True}, "吊销后"), ({"missing_raises": False}, "无密钥")]
)
async def test_017_fail(ctx, monkeypatch, kwargs, step):
    mod._STATE[ctx.run_id] = {"key": KEY, "sa_id": 5, "tenant_id": 1}
    fake_auth(monkeypatch, **kwargs)
    outcome = await run("OPN-017", ctx)
    assert outcome.status == "fail" and outcome.failed_step == step
    assert_no_key(outcome)


@pytest.mark.asyncio
async def test_017_fails_without_key(ctx):
    outcome = await run("OPN-017", ctx)
    assert outcome.status == "fail" and outcome.reason == mod.NO_KEY


# ---- knowledge: OPN-018 / 019 / 025 --------------------------------------------


SPACE = SimpleNamespace(id=33, name="selfcheck_20261210000000ab01_space")


def fake_knowledge(monkeypatch, *, space=SPACE, chunks=True, listed=True, files=True):
    calls = {}

    async def find(c):
        return space

    async def list_files(key, obo, kid):
        calls["files"] = (key, obo, kid)
        return [{"file_name": "selfcheck_sample.docx"}] if files else []

    async def retrieve(key, obo, kid, query):
        calls["retrieve"] = (key, obo, kid, query)
        return [{"content": "x"}] if chunks else []

    async def list_spaces(key, obo, name):
        return [{"id": 33}] if listed else [{"id": 1}]

    monkeypatch.setattr(mod, "_find_space", find)
    monkeypatch.setattr(mod, "_open_list_files", list_files)
    monkeypatch.setattr(mod, "_open_retrieve", retrieve)
    monkeypatch.setattr(mod, "_open_list_spaces", list_spaces)
    return calls


@pytest.mark.asyncio
async def test_018_retrieves_as_bot_with_delegate_key(keyed, monkeypatch):
    calls = fake_knowledge(monkeypatch)
    assert await run("OPN-018", keyed) is None
    assert calls["retrieve"] == (DELEGATE, BOT_ID, 33, "selfcheck_sample")


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [{"space": None}, {"chunks": False}])
async def test_018_fail(keyed, monkeypatch, kwargs):
    fake_knowledge(monkeypatch, **kwargs)
    outcome = await run("OPN-018", keyed)
    assert outcome.status == "fail"
    assert_no_key(outcome)


@pytest.mark.asyncio
async def test_019_pass_and_fail(keyed, monkeypatch):
    fake_knowledge(monkeypatch)
    assert await run("OPN-019", keyed) is None
    fake_knowledge(monkeypatch, listed=False)
    assert (await run("OPN-019", keyed)).failed_step == "知识库列表"
    fake_knowledge(monkeypatch, files=False)
    assert (await run("OPN-019", keyed)).failed_step == "文件列表"


@pytest.mark.asyncio
@pytest.mark.parametrize(("result", "status"), [({"content": [{"type": "text"}]}, None), ({"isError": True}, "fail")])
async def test_025(keyed, monkeypatch, result, status):
    fake_knowledge(monkeypatch)
    seen = {}

    async def mcp(key, method, params, on_behalf_of=None):
        seen.update(key=key, obo=on_behalf_of, args=params["arguments"])
        return result

    monkeypatch.setattr(mod, "_mcp", mcp)
    outcome = await run("OPN-025", keyed)
    assert (outcome.status if outcome else None) == status
    assert seen == {"key": DELEGATE, "obo": BOT_ID, "args": {"query": "selfcheck", "knowledge_base_ids": [33]}}


# ---- OPN-020 / OPN-014 -------------------------------------------------------------


def sse(*frames):
    return mod._parse_sse("".join(frames))


FINAL = 'data: {"final": true, "conversation": {"conversationId": "c1"}, "responseMessage": {"messageId": 3}}\n\n'


@pytest.mark.asyncio
async def test_020_pass_registers_session_cleanup(keyed, monkeypatch):
    async def chat(key, text):
        assert key == KEY and text.startswith(keyed.prefix)
        return sse('data: {"category": "agent_answer", "message": "收到"}\n\n', FINAL)

    monkeypatch.setattr(mod, "_open_daily_chat", chat)
    assert await run("OPN-020", keyed) is None
    assert mod._STATE[keyed.run_id]["chat_id"] == "c1"
    assert [(k, r) for k, r, _ in keyed.cleanups] == [("chat_session", "c1")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "frames",
    [
        [],
        ['event: error\ndata: {"status_code": 500}\n\n'],
        ['data: {"final": true, "conversation": {"conversationId": "c1"}}\n\n'],
    ],
)
async def test_020_fail(keyed, monkeypatch, frames):
    async def chat(key, text):
        return sse(*frames)

    monkeypatch.setattr(mod, "_open_daily_chat", chat)
    outcome = await run("OPN-020", keyed)
    assert outcome.status == "fail"
    assert_no_key(outcome)


@pytest.mark.asyncio
async def test_session_dropper_soft_deletes(monkeypatch):
    from bisheng.database.models.message import ChatMessageDao
    from bisheng.database.models.session import MessageSessionDao

    done = []

    async def get_one(chat_id):
        return SimpleNamespace(user_id=BOT_ID)

    async def del_msgs(user_id, chat_id):
        done.append(("messages", user_id, chat_id))

    async def del_session(chat_id):
        done.append(("session", chat_id))

    monkeypatch.setattr(MessageSessionDao, "async_get_one", get_one)
    monkeypatch.setattr(ChatMessageDao, "adelete_by_user_chat_id", del_msgs)
    monkeypatch.setattr(MessageSessionDao, "delete_session", del_session)
    assert "软删除" in await mod._session_dropper("c1")()
    assert done == [("messages", BOT_ID, "c1"), ("session", "c1")]


def fake_audit(monkeypatch, chat_ids):
    from bisheng.api.services.audit_log import AuditLogService
    from bisheng.selfcheck.domain.models.run import SelfcheckRunDao

    exported = []

    async def admin(c):
        return SimpleNamespace(user_id=1)

    async def aget(run_id):
        return SimpleNamespace(create_time=datetime(2026, 12, 10))

    async def session_list(user, *args, usage_type=None, **kw):
        assert usage_type == "daily"
        return [SimpleNamespace(chat_id=c) for c in chat_ids], len(chat_ids)

    async def export(*args, **kw):
        exported.append(kw)
        return []

    monkeypatch.setattr(mod._common, "admin", admin)
    monkeypatch.setattr(SelfcheckRunDao, "aget", aget)
    monkeypatch.setattr(AuditLogService, "get_session_list", session_list)
    monkeypatch.setattr(AuditLogService, "get_session_messages", export)
    return exported


@pytest.mark.asyncio
async def test_014_pass_and_fail(keyed, monkeypatch):
    mod._STATE[keyed.run_id]["chat_id"] = "c1"
    exported = fake_audit(monkeypatch, ["c1"])
    assert await run("OPN-014", keyed) is None
    assert exported
    fake_audit(monkeypatch, ["other"])
    assert (await run("OPN-014", keyed)).failed_step == "列表"
    mod._STATE[keyed.run_id].pop("chat_id")
    assert (await run("OPN-014", keyed)).status == "fail"


# ---- OPN-021 / OPN-022 ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_021(keyed, monkeypatch):
    workers = ["w1"]
    flow = SimpleNamespace(id="0" * 32)
    result = {"session_id": "s1", "events": [{"event": "output_msg"}, {"event": "close"}]}

    async def consumers(queue):
        assert queue == "workflow_celery"
        return workers

    async def find(c):
        return flow

    async def invoke(key, obo, workflow_id):
        assert (key, obo, workflow_id) == (DELEGATE, BOT_ID, flow.id)
        return result

    monkeypatch.setattr(mod._common, "queue_consumers", consumers)
    monkeypatch.setattr(mod, "_find_workflow", find)
    monkeypatch.setattr(mod, "_open_invoke_workflow", invoke)
    assert await run("OPN-021", keyed) is None
    assert [(k, r) for k, r, _ in keyed.cleanups] == [("chat_session", "s1")]

    result["events"] = [{"event": "error"}]
    assert (await run("OPN-021", keyed)).status == "fail"
    workers.clear()
    assert "后台进程处理「工作流」" in (await run("OPN-021", keyed)).reason
    workers.append("w1")
    flow = None
    assert "工作流能创建、保存版本并上线" in (await run("OPN-021", keyed)).reason


@pytest.mark.asyncio
async def test_022(keyed, monkeypatch):
    found = SimpleNamespace(id="a" * 32)
    state = {"listed": ["a" * 32], "answer": "你好"}

    async def find(c):
        return found

    async def list_assistants(key, obo, name):
        assert (key, obo, name) == (DELEGATE, BOT_ID, keyed.prefix)
        return state["listed"]

    async def chat(key, obo, assistant_id, text):
        return state["answer"]

    monkeypatch.setattr(mod, "_find_assistant", find)
    monkeypatch.setattr(mod, "_open_list_assistants", list_assistants)
    monkeypatch.setattr(mod, "_open_assistant_chat", chat)
    assert await run("OPN-022", keyed) is None
    state["answer"] = ""
    assert (await run("OPN-022", keyed)).failed_step == "助手对话"
    state["listed"] = []
    assert (await run("OPN-022", keyed)).failed_step == "助手列表"
    found = None
    assert "助手能创建、上线并对话" in (await run("OPN-022", keyed)).reason


# ---- OPN-024 ----------------------------------------------------------------------


def fake_mcp(monkeypatch, *, server_info=True, tools=mod.MCP_TOOLS):
    async def mcp(key, method, params, on_behalf_of=None):
        assert key == KEY and on_behalf_of is None
        if method == "initialize":
            return {"serverInfo": {"name": "x"}} if server_info else {}
        return {"tools": [{"name": n} for n in tools]}

    monkeypatch.setattr(mod, "_mcp", mcp)


@pytest.mark.asyncio
async def test_024_pass(keyed, monkeypatch):
    fake_mcp(monkeypatch)
    monkeypatch.setattr(mod, "_mcp_transport_gap", lambda: None)
    assert await run("OPN-024", keyed) is None


@pytest.mark.asyncio
async def test_024_fail(keyed, monkeypatch):
    monkeypatch.setattr(mod, "_mcp_transport_gap", lambda: None)
    fake_mcp(monkeypatch, server_info=False)
    assert (await run("OPN-024", keyed)).failed_step == "建立连接"
    fake_mcp(monkeypatch, tools=("bisheng_knowledge_list",))
    assert "bisheng_knowledge_retrieve" in (await run("OPN-024", keyed)).reason
    fake_mcp(monkeypatch)
    monkeypatch.setattr(mod, "_mcp_transport_gap", lambda: "gap")
    assert (await run("OPN-024", keyed)).failed_step == "外部访问"


@pytest.mark.parametrize(
    ("protection", "hosts", "public", "gap"),
    [
        (False, ["127.0.0.1"], "", False),
        (True, ["127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*", "localhost"], "", True),
        (True, ["127.0.0.1", "ai.example.com"], "", False),
        (True, ["127.0.0.1"], "https://ai.example.com", False),
    ],
)
def test_mcp_transport_gap(monkeypatch, protection, hosts, public, gap):
    import bisheng.open_mcp.server as server

    security = SimpleNamespace(enable_dns_rebinding_protection=protection, allowed_hosts=hosts)
    monkeypatch.setattr(server, "_transport_security_settings", lambda: security)
    monkeypatch.setattr(mod, "_settings", lambda: settings(public_base_url=public))
    result = mod._mcp_transport_gap()
    assert bool(result) is gap
    if gap:
        assert "open_mcp.transport_allowed_hosts" in result


# ---- OPN-023 ------------------------------------------------------------------------


def fake_pat(monkeypatch, *, enabled=True, holder=BOT_ID, revoked=1):
    from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
    from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

    calls = []

    async def response(tenant_id):
        return SimpleNamespace(effective_enabled=enabled)

    async def issue(**kw):
        calls.append("issue")
        return SimpleNamespace(plaintext=PAT)

    async def revoke(**kw):
        calls.append("revoke")
        return revoked

    async def validate(key):
        assert key == PAT
        return principal(actor_kind="natural_person", effective_user_id=holder)

    monkeypatch.setattr(TenantSettingService, "get_response", response)
    monkeypatch.setattr(PersonalTokenService, "issue", issue)
    monkeypatch.setattr(PersonalTokenService, "revoke_self", revoke)
    monkeypatch.setattr(mod, "_validate", validate)
    return calls


@pytest.mark.asyncio
async def test_023_pass(ctx, monkeypatch):
    calls = fake_pat(monkeypatch)
    assert await run("OPN-023", ctx) is None
    assert calls == ["issue", "revoke"]
    assert [k for k, _r, _f in ctx.cleanups] == ["personal_token"]


@pytest.mark.asyncio
async def test_023_disabled_never_issues(ctx, monkeypatch):
    calls = fake_pat(monkeypatch, enabled=False)
    outcome = await run("OPN-023", ctx)
    assert outcome.status == "disabled" and "open_api.pat_enabled" in outcome.reason
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("kwargs", "step"), [({"holder": 99}, "鉴权"), ({"revoked": 0}, "吊销")])
async def test_023_fail(ctx, monkeypatch, kwargs, step):
    fake_pat(monkeypatch, **kwargs)
    outcome = await run("OPN-023", ctx)
    assert outcome.failed_step == step
    assert_no_key(outcome)


# ---- OPN-026 ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_026_disabled(keyed, monkeypatch):
    monkeypatch.setattr(mod, "_settings", lambda: settings(open_platform=False))
    outcome = await run("OPN-026", keyed)
    assert outcome.status == "disabled" and "open_platform.enabled" in outcome.reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("models", "content", "step"), [(["m1"], "hi", None), ([], "hi", "模型列表"), (["m1"], "", "对话")]
)
async def test_026(keyed, monkeypatch, models, content, step):
    from contextlib import asynccontextmanager

    from bisheng.open_api.domain.services.model_gateway_service import ModelGatewayService

    @asynccontextmanager
    async def access(key, endpoint, on_behalf_of=None):
        assert key == KEY
        yield principal()

    async def list_models(p, headers):
        return SimpleNamespace(data=[SimpleNamespace(id=m) for m in models])

    async def complete(p, request, req):
        assert req.model == "m1" and req.stream is False
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr(mod, "_settings", lambda: settings(open_platform=True))
    monkeypatch.setattr(mod, "_access", access)
    monkeypatch.setattr(ModelGatewayService, "list_models", list_models)
    monkeypatch.setattr(ModelGatewayService, "complete", complete)
    outcome = await run("OPN-026", keyed)
    assert (outcome.failed_step if outcome else None) == step


def test_parse_sse_reads_event_and_data():
    frames = mod._parse_sse('event: error\ndata: {"a": 1}\n\ndata: plain\n\n')
    assert frames == [{"event": "error", "data": {"a": 1}}, {"event": None, "data": "plain"}]
