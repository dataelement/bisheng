"""User workbench (WS) checks of F001 T019: pass, fail and not-enabled paths.

Every service a check calls goes through a small module-level adapter; the tests
replace the adapters with fakes, so no database, Redis, model or worker is needed.
"""

import io
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from bisheng.selfcheck.domain.checks import ws
from bisheng.selfcheck.domain.checks.ws import _common as c
from bisheng.selfcheck.domain.checks.ws import (
    apps,
    capability_usage_modes,
    channel,
    chat,
    knowledge,
    linsight,
    memory,
    probes,
)
from bisheng.selfcheck.domain.registry import Outcome

BOT = SimpleNamespace(user_id=7, user_name="selfcheck_bot", tenant_id=1)


class Ctx:
    def __init__(self, bot=BOT):
        self.run_id = 3
        self.run_no = "20261210000000ab01"
        self.bot = bot
        self.cleanups: list[tuple[str, str, object]] = []

    @property
    def prefix(self):
        return f"selfcheck_{self.run_no}"

    def register_cleanup(self, kind, ref, fn):
        self.cleanups.append((kind, ref, fn))

    def kinds(self):
        return [kind for kind, _ref, _fn in self.cleanups]

    async def run_cleanups(self):
        return [await fn() for _kind, _ref, fn in reversed(self.cleanups)]


def status(outcome) -> str:
    return (outcome or Outcome()).status


async def anone(*_args, **_kwargs):
    return None


def returns(value):
    async def fake(*_args, **_kwargs):
        return value

    return fake


def raises(error):
    async def fake(*_args, **_kwargs):
        raise error

    return fake


@pytest.fixture(autouse=True)
def _fresh_run_state():
    c._SHARED.clear()
    yield
    c._SHARED.clear()


@pytest.fixture
def ctx():
    return Ctx()


class FakeChat:
    """Stands in for sending a message and following its run."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.events: list[dict] = [{"type": "text", "data": {"text": "OK"}}, {"type": "run_finished"}]
        self.disposition = "started"
        self.messages = [SimpleNamespace(id=1, is_bot=False), SimpleNamespace(id=2, is_bot=True)]
        self.title = "自检"
        self.deleted: list[str] = []
        self.on_event_calls: list[dict] = []

    async def send(self, bot, text, model, **fields):
        self.sent.append((text, {"model": model, **fields}))
        return {"conversation_id": f"conv{len(self.sent)}", "disposition": self.disposition, "run_id": "r"}

    async def follow(self, conversation_id, timeout, on_event=None, until=None):
        if isinstance(self.events, Exception):
            raise self.events
        for event in self.events:
            if on_event is not None:
                await on_event(event)
            if until is not None and until(event):
                break
        return list(self.events)

    async def delete(self, bot, conversation_id):
        self.deleted.append(conversation_id)


@pytest.fixture
def fake_chat(monkeypatch):
    fake = FakeChat()
    monkeypatch.setattr(c, "default_models", returns(("11", "12")))
    monkeypatch.setattr(c, "send_message", fake.send)
    monkeypatch.setattr(c, "follow_run", fake.follow)
    monkeypatch.setattr(c, "messages_of", lambda _cid: returns(fake.messages)())
    monkeypatch.setattr(c, "wait_title", lambda _cid: returns(fake.title)())
    monkeypatch.setattr(c, "delete_conversation", fake.delete)
    return fake


# ---- _common ---------------------------------------------------------------------


def test_answer_text_joins_deltas_and_failure_reads_the_error():
    events = [{"type": "text", "data": {"text": "a"}}, {"type": "text", "data": {"text": "b"}}]
    assert c.answer_text(events) == "ab"
    assert c.failure_of(events) is None
    assert c.failure_of([{"type": "run_failed", "data": {"error": "boom"}}]) == "boom"


def test_fake_request_negotiates_the_json_protocol():
    from bisheng.workstation.domain.services.run_send import wants_run_protocol

    assert wants_run_protocol(c.fake_request())


async def test_follow_run_stops_on_until_and_times_out(monkeypatch):
    import asyncio

    from bisheng.workstation.domain.services import run_send

    async def events(_svc, _cid):
        yield {"type": "heartbeat"}
        yield {"type": "queued"}
        yield {"type": "run_started"}
        await asyncio.sleep(10)

    monkeypatch.setattr(run_send, "run_services", returns(None))
    monkeypatch.setattr(run_send, "follow_run_events", events)
    got = await c.follow_run("conv", 5, until=lambda e: e["type"] == "run_started")
    assert c.event_types(got) == ["queued", "run_started"]
    with pytest.raises(TimeoutError):
        await c.follow_run("conv", 0.01)


def test_shared_state_is_per_run_and_dropped_by_cleanup(ctx):
    c.shared(ctx)["x"] = 1
    c.shared(ctx)["y"] = 2
    assert ctx.kinds() == ["run_state"]


# ---- WS-001 / WS-003 / WS-004 -------------------------------------------------------


async def test_ws001_passes_with_a_heartbeat(monkeypatch, ctx):
    monkeypatch.setattr(linsight, "worker_heartbeats", returns(["linsight:node:heartbeat:a"]))
    assert await linsight.ws_001_worker_queue(ctx) is None


async def test_ws001_fails_without_heartbeat_and_reports_queue(monkeypatch, ctx):
    monkeypatch.setattr(linsight, "worker_heartbeats", returns([]))
    monkeypatch.setattr(linsight, "queue_size", returns(4))
    outcome = await linsight.ws_001_worker_queue(ctx)
    assert outcome.status == "fail" and "4" in outcome.reason


@pytest.mark.parametrize(
    ("kind", "results", "expected"),
    [
        ("container", [{"url": "http://r", "status": "ok"}], "pass"),
        ("local", None, "pass"),
        ("container", [{"url": "http://r", "status": "token_rejected"}], "fail"),
        ("container", [], "fail"),
        (None, None, "fail"),
        ("docker", None, "fail"),
    ],
)
async def test_ws003_code_sandbox(monkeypatch, ctx, kind, results, expected):
    monkeypatch.setattr(linsight, "code_tool_type", returns(kind))
    monkeypatch.setattr(linsight, "probe_sandbox", returns(results))
    assert status(await linsight.ws_003_code_sandbox(ctx)) == expected


async def test_ws004_checks_every_tenant_row_and_object(monkeypatch, ctx):
    rows = {
        (1, "bisheng-docx"): SimpleNamespace(enabled=1, object_path="a"),
        (2, "bisheng-docx"): SimpleNamespace(enabled=0, object_path="b"),
    }
    monkeypatch.setattr(linsight, "builtin_skill_names", returns(["bisheng-docx"]))
    monkeypatch.setattr(linsight, "tenant_ids", returns([1]))
    monkeypatch.setattr(linsight, "tenant_names", returns({1: "甲", 2: "乙", 3: "丙"}))
    monkeypatch.setattr(linsight, "tenant_skill", lambda t, n: returns(rows.get((t, n)))())
    monkeypatch.setattr(linsight, "object_exists", returns(True))
    assert await linsight.ws_004_builtin_skills(ctx) is None

    monkeypatch.setattr(linsight, "tenant_ids", returns([1, 2, 3]))
    outcome = await linsight.ws_004_builtin_skills(ctx)
    assert outcome.status == "fail" and "租户「乙」的" in outcome.reason and "租户「丙」没有" in outcome.reason

    monkeypatch.setattr(linsight, "tenant_ids", returns([1]))
    monkeypatch.setattr(linsight, "object_exists", returns(False))
    assert status(await linsight.ws_004_builtin_skills(ctx)) == "fail"


# ---- WS-006 / WS-007 / WS-009 / WS-010 ---------------------------------------------


@pytest.fixture
def info(monkeypatch):
    conf = SimpleNamespace(base_url="http://info", api_key="k", is_configured=lambda: True)
    monkeypatch.setattr(probes, "channel_open", returns(True))
    monkeypatch.setattr(probes, "information_conf", lambda: conf)
    monkeypatch.setattr(probes, "list_one_information_source", anone)
    return conf


async def test_ws006_passes_when_the_service_answers(info, ctx):
    assert await probes.ws_006_information_service(ctx) is None


async def test_ws006_reports_a_wrong_key_and_a_dead_service(info, monkeypatch, ctx):
    from bisheng.common.errcode.channel import BishengInformationServiceError, BishengInformationUnAuthorizedError

    monkeypatch.setattr(probes, "list_one_information_source", raises(BishengInformationUnAuthorizedError()))
    assert (await probes.ws_006_information_service(ctx)).failed_step == "API key"
    monkeypatch.setattr(probes, "list_one_information_source", raises(BishengInformationServiceError()))
    assert (await probes.ws_006_information_service(ctx)).failed_step == "连通"


async def test_ws006_not_configured_fails_and_closed_channel_is_disabled(info, monkeypatch, ctx):
    monkeypatch.setattr(probes, "information_conf", lambda: SimpleNamespace(is_configured=lambda: False))
    assert (await probes.ws_006_information_service(ctx)).failed_step == "配置"
    monkeypatch.setattr(probes, "channel_open", returns(False))
    assert status(await probes.ws_006_information_service(ctx)) == "disabled"


class FakeLLM:
    def __init__(self, answer):
        self.answer = answer
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(content=self.answer)


@pytest.mark.parametrize(
    ("llm", "expected"), [(FakeLLM("selfcheck"), "pass"), (FakeLLM("看不清"), "fail"), (None, "disabled")]
)
async def test_ws007_image_model(monkeypatch, ctx, llm, expected):
    monkeypatch.setattr(probes, "image_model", returns(llm))
    assert status(await probes.ws_007_image_model(ctx)) == expected
    if llm is not None:
        image = llm.messages[0].content[1]["image_url"]["url"]
        assert image.startswith("data:image/png;base64,")


def _cofco(**kw):
    base = {
        "enabled": True,
        "api_base": "http://im.example:8070/x",
        "app_id": "a",
        "secret": "s",
        "bisheng_inbox_url": "http://b",
    }
    return SimpleNamespace(**{**base, **kw})


async def test_ws009_im_forwarding(monkeypatch, ctx):
    calls = []

    async def connect(host, port):
        calls.append((host, port))

    monkeypatch.setattr(probes, "can_connect", connect)
    monkeypatch.setattr(probes, "cofco_conf", _cofco)
    assert await probes.ws_009_im_forwarding(ctx) is None
    assert calls == [("im.example", 8070)]

    monkeypatch.setattr(probes, "can_connect", returns("ConnectionRefusedError"))
    assert (await probes.ws_009_im_forwarding(ctx)).failed_step == "连通"
    monkeypatch.setattr(probes, "cofco_conf", lambda: _cofco(secret=""))
    assert "secret" in (await probes.ws_009_im_forwarding(ctx)).reason
    monkeypatch.setattr(probes, "cofco_conf", lambda: _cofco(enabled=False))
    assert status(await probes.ws_009_im_forwarding(ctx)) == "disabled"


async def test_ws010_credit_admission(monkeypatch, ctx):
    from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError

    monkeypatch.setattr(c, "default_models", returns(("11", "12")))
    monkeypatch.setattr(probes, "credit_billing_enabled", lambda: False)
    assert status(await probes.ws_010_credit_admission(ctx)) == "pass"

    admitted = []
    monkeypatch.setattr(probes, "credit_billing_enabled", lambda: True)
    monkeypatch.setattr(probes, "admit_daily_chat", lambda bot, model: returns(admitted.append((bot, model)))())
    assert await probes.ws_010_credit_admission(ctx) is None
    assert admitted == [(BOT, "11")]

    monkeypatch.setattr(probes, "admit_daily_chat", raises(SelfcheckBotNameTakenError()))
    assert (await probes.ws_010_credit_admission(ctx)).failed_step == "积分准入"
    assert status(await probes.ws_010_credit_admission(Ctx(bot=None))) == "fail"


# ---- WS-011 / WS-012 ------------------------------------------------------------------


async def test_ws011_passes_and_shares_the_conversation(fake_chat, ctx):
    assert await chat.ws_011_daily_chat(ctx) is None
    text, fields = fake_chat.sent[0]
    assert text.startswith(ctx.prefix) and fields["model"] == "11"
    assert c.shared(ctx)["conversation_id"] == "conv1"
    assert "conversation" in ctx.kinds()
    await ctx.run_cleanups()
    assert fake_chat.deleted == ["conv1"]


@pytest.mark.parametrize(
    ("change", "step"),
    [
        (lambda f: setattr(f, "events", [{"type": "run_failed", "data": {"error": "401"}}]), "模型回答"),
        (lambda f: setattr(f, "events", [{"type": "run_finished"}]), "模型回答"),
        (lambda f: setattr(f, "messages", [SimpleNamespace(id=1, is_bot=False)]), "保存消息"),
        (lambda f: setattr(f, "title", None), "生成标题"),
        (lambda f: setattr(f, "disposition", "queued"), "发送消息"),
    ],
)
async def test_ws011_fails(fake_chat, ctx, change, step):
    change(fake_chat)
    outcome = await chat.ws_011_daily_chat(ctx)
    assert outcome.status == "fail" and outcome.failed_step == step


async def test_ws011_without_default_model_fails(fake_chat, monkeypatch, ctx):
    monkeypatch.setattr(c, "default_models", returns((None, None)))
    assert (await chat.ws_011_daily_chat(ctx)).failed_step == "默认对话模型"


@pytest.fixture
def sessions(monkeypatch, fake_chat):
    rows = {"conv1": SimpleNamespace(name="自检")}

    async def rename(bot, cid, name):
        rows[cid].name = name

    monkeypatch.setattr(chat, "list_sessions", lambda bot: returns(dict(rows))())
    monkeypatch.setattr(chat, "rename_session", rename)
    monkeypatch.setattr(c, "create_empty_conversation", returns("spare"))
    monkeypatch.setattr(c, "get_conversation", returns(SimpleNamespace(is_delete=True)))
    return rows


async def test_ws012_lists_renames_and_deletes(sessions, fake_chat, ctx):
    c.shared(ctx)["conversation_id"] = "conv1"
    assert await chat.ws_012_conversation_list(ctx) is None
    assert sessions["conv1"].name.endswith("_renamed")
    assert fake_chat.deleted == ["spare"]


async def test_ws012_fails_when_delete_leaves_the_row(sessions, monkeypatch, ctx):
    c.shared(ctx)["conversation_id"] = "conv1"
    monkeypatch.setattr(c, "get_conversation", returns(SimpleNamespace(is_delete=False)))
    assert (await chat.ws_012_conversation_list(ctx)).failed_step == "删除"
    c._SHARED.clear()
    assert (await chat.ws_012_conversation_list(ctx)).failed_step == "准备"


# ---- WS-013 / WS-014 / WS-025 / WS-032 / WS-034 -----------------------------------------


async def test_ws013_answers_from_the_attachment(fake_chat, monkeypatch, ctx):
    from docx import Document

    uploaded = {}

    async def upload(bot, filename, data):
        uploaded["text"] = Document(io.BytesIO(data)).paragraphs[0].text
        return {"file_id": "f", "filename": filename, "filepath": "/tmp-bucket/x.docx"}

    monkeypatch.setattr(chat, "upload_attachment", upload)
    monkeypatch.setattr(chat, "remove_attachment", anone)
    token = None

    async def follow(cid, timeout, on_event=None, until=None):
        nonlocal token
        token = uploaded["text"].split()[1].rstrip("。")
        return [{"type": "text", "data": {"text": token}}]

    monkeypatch.setattr(c, "follow_run", follow)
    assert await chat.ws_013_attachment_answer(ctx) is None
    assert fake_chat.sent[0][1]["files"][0]["file_id"] == "f"
    assert {"attachment", "conversation"} <= set(ctx.kinds())

    monkeypatch.setattr(c, "follow_run", returns([{"type": "text", "data": {"text": "不知道"}}]))
    assert (await chat.ws_013_attachment_answer(Ctx())).failed_step == "附件问答"


async def test_ws014_exports_four_formats(fake_chat, monkeypatch, ctx):
    data = {"docx": b"PK\x03", "pdf": b"%PDF-1", "md": b"# a", "txt": b"a"}
    monkeypatch.setattr(chat, "export_conversation", lambda bot, cid, ids, fmt: returns(data[fmt])())
    c.shared(ctx)["conversation_id"] = "conv1"
    assert await chat.ws_014_export(ctx) is None

    data["pdf"] = b"<html>"
    outcome = await chat.ws_014_export(ctx)
    assert outcome.status == "fail" and "pdf" in outcome.reason


async def test_ws025_web_search(fake_chat, monkeypatch, ctx):
    monkeypatch.setattr(chat, "web_search_tool", returns(None))
    assert status(await chat.ws_025_web_search(ctx)) == "disabled"

    monkeypatch.setattr(chat, "open_tool_for_bot", returns(None))
    monkeypatch.setattr(chat, "web_search_tool", returns(SimpleNamespace(id=9)))
    fake_chat.events = [{"type": "tool_call", "data": {}}, {"type": "text", "data": {"text": "新闻w1"}}]
    assert await chat.ws_025_web_search(ctx) is None
    assert fake_chat.sent[0][1]["tools"][0]["id"] == 9

    fake_chat.events = [{"type": "text", "data": {"text": "新闻"}}]
    assert (await chat.ws_025_web_search(ctx)).failed_step == "工具调用"


class FakeAvailability:
    """The bot's personal switches, keyed by tool id or ``group-<id>``."""

    records: dict = {}

    def __init__(self, user_id):
        self.repository = SimpleNamespace(prefix=lambda user_id: f"user-tool-availability:1:{user_id}:")

    async def explicit_states(self):
        return dict(self.records)

    async def save_group(self, group_id, enabled):
        self.records[f"group-{group_id}"] = enabled


@pytest.fixture
def web_search_group(monkeypatch):
    """F006 T212: the web search group with a chosen usage mode, a migrated tenant, an in-memory switch store."""
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services import user_availability

    group = SimpleNamespace(default_checked=0, auto_enabled=0)
    FakeAvailability.records = {}
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool_type", returns(group))
    monkeypatch.setattr(user_availability, "UserToolAvailabilityService", FakeAvailability)
    monkeypatch.setattr(user_availability, "ausage_modes_migrated", returns(True))
    return group


async def test_ws025_switches_a_user_selectable_web_search_on_for_the_run(
    web_search_group, fake_chat, monkeypatch, ctx
):
    deleted = []

    @asynccontextmanager
    async def fake_session():
        yield SimpleNamespace(execute=lambda statement: returns(deleted.append(statement))(), commit=anone)

    monkeypatch.setattr("bisheng.core.database.get_async_db_session", fake_session)
    monkeypatch.setattr(chat, "web_search_tool", returns(SimpleNamespace(id=9, type=16)))
    fake_chat.events = [{"type": "tool_call", "data": {}}, {"type": "text", "data": {"text": "新闻w1"}}]

    assert await chat.ws_025_web_search(ctx) is None
    assert FakeAvailability.records == {"group-16": True}
    assert ctx.kinds()[0] == "tool_availability"
    await ctx.cleanups[0][2]()
    assert len(deleted) == 1  # the record the check wrote is removed, so the bot is back to "never switched"


async def test_ws025_restores_a_switch_the_bot_had_turned_off(web_search_group, fake_chat, monkeypatch, ctx):
    FakeAvailability.records = {"group-16": False}
    undo = await chat.open_tool_for_bot(ctx.bot, SimpleNamespace(id=9, type=16))
    assert FakeAvailability.records == {"group-16": True}
    await undo()
    assert FakeAvailability.records == {"group-16": False}


@pytest.mark.parametrize("flags", [{"default_checked": 1}, {"auto_enabled": 1}])
async def test_ws025_writes_nothing_when_web_search_is_already_on(web_search_group, flags, ctx):
    for name, value in flags.items():
        setattr(web_search_group, name, value)
    assert await chat.open_tool_for_bot(ctx.bot, SimpleNamespace(id=9, type=16)) is None
    assert FakeAvailability.records == {}


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"tenant_id": 1, "phase": "done"}, {"tenant_id": 2, "phase": "done"}], "pass"),
        ([{"tenant_id": 1, "phase": "done"}, {"tenant_id": 2, "phase": None}], "fail"),
        ([{"tenant_id": 1, "phase": "cleaned"}], "fail"),
    ],
    ids=["all-done", "marker-missing", "unfinished"],
)
async def test_ws038_every_tenant_needs_a_done_marker(monkeypatch, ctx, rows, expected):
    monkeypatch.setattr(capability_usage_modes, "migration_rows", returns(rows))
    outcome = await capability_usage_modes.ws_038_capability_usage_modes_migrated(ctx)
    assert status(outcome) == expected
    if expected == "fail":
        pending = next(row for row in rows if row["phase"] != "done")
        assert f"租户 {pending['tenant_id']}" in outcome.reason and outcome.failed_step == "升级迁移"


async def test_ws038_lists_ten_tenants_and_the_total(monkeypatch, ctx):
    rows = [{"tenant_id": tid, "phase": None} for tid in range(1, 13)]
    monkeypatch.setattr(capability_usage_modes, "migration_rows", returns(rows))
    reason = (await capability_usage_modes.ws_038_capability_usage_modes_migrated(ctx)).reason
    assert "租户 10" in reason and "租户 11" not in reason and "等 12 个租户" in reason


async def test_ws032_project(fake_chat, monkeypatch, ctx):
    actions = []
    monkeypatch.setattr(chat, "project_action", lambda bot, action: returns(actions.append(action))())
    monkeypatch.setattr(chat, "project_chat_ids", returns({"conv1"}))
    assert await chat.ws_032_project(ctx) is None
    assert actions[0]["operation"] == "create" and fake_chat.sent[0][1]["project_id"] == actions[0]["project_id"]
    await ctx.run_cleanups()
    assert actions[-1]["operation"] == "delete"

    monkeypatch.setattr(chat, "project_chat_ids", returns(set()))
    assert (await chat.ws_032_project(Ctx())).failed_step == "项目会话"


async def test_ws034_share_link(monkeypatch, ctx):
    link = SimpleNamespace(id="L", share_token="T", resource_id="conv1")
    deactivated = []
    monkeypatch.setattr(chat, "create_share_link", returns(link))
    monkeypatch.setattr(chat, "open_share_link", returns(link))
    monkeypatch.setattr(chat, "deactivate_share_link", lambda link_id: returns(deactivated.append(link_id))())
    c.shared(ctx)["conversation_id"] = "conv1"
    assert await chat.ws_034_share_link(ctx) is None
    assert "分享链接没有删除功能, 已设为失效" in await ctx.run_cleanups()
    assert deactivated == ["L"]

    monkeypatch.setattr(chat, "open_share_link", returns(SimpleNamespace(resource_id="other")))
    assert status(await chat.ws_034_share_link(ctx)) == "fail"


# ---- deep research -------------------------------------------------------------------------


def _version(status="completed", files=None, answer="和为 5050"):
    return SimpleNamespace(
        id="v1",
        status=SimpleNamespace(value=status),
        output_result={"answer": answer, "final_files": files or [], "error_message": "boom"},
    )


@pytest.fixture
def task(fake_chat, monkeypatch):
    state = SimpleNamespace(version=_version(files=[{"file_name": "r.md", "file_url": "k"}]), objects={"k": b"5050"})
    monkeypatch.setattr(linsight, "has_task_menu", returns(True))
    monkeypatch.setattr(linsight, "latest_version", lambda cid: returns(state.version)())
    monkeypatch.setattr(linsight, "read_object", lambda key: returns(state.objects.get(key, b""))())
    return state


async def test_ws015_runs_a_task_to_completion(task, fake_chat, ctx):
    fake_chat.events = [{"type": "ask_user", "data": {}}, {"type": "run_finished"}]
    assert await linsight.ws_015_task_end_to_end(ctx) is None
    assert fake_chat.sent[0][1]["task_mode"] is True and fake_chat.sent[0][1]["model"] == "12"
    # The ask_user was answered in the same conversation.
    assert fake_chat.sent[1][1]["conversationId"] == "conv1"
    assert c.shared(ctx)["task"]["version_id"] == "v1"
    assert linsight.TASK_LEFT in await ctx.run_cleanups()


async def test_ws015_failures(task, fake_chat, monkeypatch, ctx):
    task.version = _version(status="failed")
    assert (await linsight.ws_015_task_end_to_end(Ctx())).failed_step == "任务结果"
    task.version = _version(files=[])
    assert (await linsight.ws_015_task_end_to_end(Ctx())).failed_step == "交付文件"
    task.version = _version(files=[{"file_name": "r.md", "file_url": "k"}], answer="")
    task.objects = {"k": b"5000"}
    assert (await linsight.ws_015_task_end_to_end(Ctx())).failed_step == "答案"
    fake_chat.events = TimeoutError("x")
    assert (await linsight.ws_015_task_end_to_end(Ctx())).failed_step == "等待完成"


async def test_ws015_is_disabled_without_the_menu_and_fails_without_a_model(task, monkeypatch, ctx):
    monkeypatch.setattr(linsight, "has_task_menu", returns(False))
    assert status(await linsight.ws_015_task_end_to_end(ctx)) == "disabled"
    monkeypatch.setattr(c, "default_models", returns(("11", None)))
    assert (await linsight.ws_015_task_end_to_end(ctx)).failed_step == "深度研究默认模型"


async def test_ws016_stops_a_running_task(task, fake_chat, monkeypatch, ctx):
    fake_chat.events = [{"type": "queued"}, {"type": "run_started"}]
    task.version = _version(status="terminated")
    monkeypatch.setattr(linsight, "stop_run", returns({"status": "stopping"}))
    assert await linsight.ws_016_stop_task(ctx) is None

    monkeypatch.setattr(linsight, "stop_run", returns({"status": "idle"}))
    assert (await linsight.ws_016_stop_task(Ctx())).failed_step == "停止"
    fake_chat.events = TimeoutError("x")
    assert (await linsight.ws_016_stop_task(Ctx())).failed_step == "等待开始"


async def test_ws017_parses_an_uploaded_pdf(monkeypatch, ctx):
    seen = {}

    async def upload(bot, filename, data):
        seen["pdf"] = data[:4]
        return {"file_id": "f", "parsing_status": "completed"}

    monkeypatch.setattr(linsight, "upload_and_parse", upload)
    monkeypatch.setattr(linsight, "remove_upload", anone)
    assert await linsight.ws_017_task_file_parse(ctx) is None
    assert seen["pdf"] == b"%PDF" and ctx.kinds() == ["task_upload"]

    monkeypatch.setattr(linsight, "upload_and_parse", returns({"parsing_status": "failed", "error_message": "etl"}))
    assert (await linsight.ws_017_task_file_parse(ctx)).failed_step == "文件解析"


async def test_ws018_checks_each_skill_deliverable(monkeypatch, ctx):
    zip_bytes = io.BytesIO()
    import zipfile

    with zipfile.ZipFile(zip_bytes, "w") as z:
        z.writestr("a", "b")
    objects = {".docx": zip_bytes.getvalue(), ".pptx": zip_bytes.getvalue(), ".html": b"<html>"}
    monkeypatch.setattr(linsight, "skill_ids", returns({"bisheng-docx": 1, "bisheng-pptx": 2, "html-report": 3}))
    submitted = []

    async def run_task(ctx, text, **fields):
        ext = linsight.REPORT_SKILLS[
            next(
                n
                for n, i in [("bisheng-docx", 1), ("bisheng-pptx", 2), ("html-report", 3)]
                if i == fields["skill_ids"][0]
            )
        ]
        submitted.append(fields["skill_ids"])
        return "conv", _version(files=[{"file_name": f"r{ext}", "file_url": ext}])

    monkeypatch.setattr(linsight, "run_task", run_task)
    monkeypatch.setattr(linsight, "read_object", lambda key: returns(objects[key])())
    assert await linsight.ws_018_skill_reports(ctx) is None
    assert submitted == [[1], [2], [3]] and c.shared(ctx)["deck"] == objects[".pptx"]

    objects[".docx"] = b"not a zip"
    assert "bisheng-docx" in (await linsight.ws_018_skill_reports(Ctx())).reason
    monkeypatch.setattr(linsight, "skill_ids", returns({}))
    assert (await linsight.ws_018_skill_reports(Ctx())).failed_step == "技能列表"


async def test_ws019_exports_the_markdown_deliverable(monkeypatch, ctx):
    monkeypatch.setattr(linsight, "read_object", returns(b"# 5050"))
    monkeypatch.setattr(linsight, "md_to_pdf", returns(b"%PDF-1"))
    monkeypatch.setattr(linsight, "md_to_docx", returns(b"PK\x03"))
    assert (await linsight.ws_019_md_export(ctx)).failed_step == "准备"
    c.shared(ctx)["task"] = {"files": [{"file_name": "r.md", "file_url": "k"}]}
    assert await linsight.ws_019_md_export(ctx) is None

    monkeypatch.setattr(linsight, "md_to_pdf", raises(RuntimeError("no chromium")))
    outcome = await linsight.ws_019_md_export(ctx)
    assert outcome.failed_step == "导出 PDF" and "no chromium" in outcome.reason


async def test_ws020_converts_a_deck(monkeypatch, ctx):
    seen = []
    monkeypatch.setattr(linsight, "pptx_to_pdf", lambda data: returns(seen.append(data[:2]) or b"%PDF")())
    assert await linsight.ws_020_pptx_preview(ctx) is None
    assert seen == [b"PK"]

    monkeypatch.setattr(linsight, "pptx_to_pdf", returns(b""))
    assert status(await linsight.ws_020_pptx_preview(ctx)) == "fail"


async def test_ws027_uploads_lists_and_deletes_a_personal_skill(monkeypatch, ctx):
    import zipfile

    rows = {}

    async def upload(bot, filename, data):
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        rows[5] = SimpleNamespace(id=5, name=names[0].split("/")[0])
        return rows[5]

    monkeypatch.setattr(linsight, "upload_personal_skill", upload)
    monkeypatch.setattr(linsight, "personal_skills", lambda bot: returns(list(rows.values()))())
    monkeypatch.setattr(linsight, "delete_personal_skill", lambda bot, sid: returns(rows.pop(sid, None))())
    monkeypatch.setattr(c, "has_menu", returns(False))
    assert status(await linsight.ws_027_personal_skill(ctx)) == "disabled"
    assert not ctx.kinds() and not rows
    monkeypatch.setattr(c, "has_menu", returns(True))
    assert await linsight.ws_027_personal_skill(ctx) is None
    assert ctx.kinds() == ["personal_skill"] and not rows

    monkeypatch.setattr(linsight, "personal_skills", returns([]))
    assert (await linsight.ws_027_personal_skill(ctx)).failed_step == "技能中心"


def test_skill_name_uses_only_allowed_characters(ctx):
    import re

    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", linsight._skill_name(ctx))


# ---- memory --------------------------------------------------------------------------------


class FakeMemory:
    def __init__(self):
        self.items = {}
        self.index_state = "ok"
        self.cleared = 0
        self.indexed = 0
        self.index_ok_after = None

    async def add_manual(self, mctx, content):
        self.items["m1"] = content
        return SimpleNamespace(item_id="m1")

    async def list(self, mctx):
        return [SimpleNamespace(id=i) for i in self.items]

    async def get_items(self, mctx, ids):
        return [SimpleNamespace(id=i, index_state=self.index_state) for i in ids if i in self.items]

    async def index_items(self, mctx, items):
        self.indexed += 1
        if self.index_ok_after is not None and self.indexed >= self.index_ok_after:
            self.index_state = "ok"

    async def search(self, mctx, query):
        return [SimpleNamespace(item_id=i) for i, text in self.items.items() if query in text]

    async def clear(self, mctx):
        self.cleared += 1


@pytest.fixture
def mem(monkeypatch):
    fake = FakeMemory()
    monkeypatch.setattr(memory, "embedding_model_id", returns(3))
    monkeypatch.setattr(memory, "memory_ctx", lambda bot: SimpleNamespace(tenant_id=1))
    monkeypatch.setattr(memory, "memory_service", lambda: fake)
    monkeypatch.setattr(memory, "search_service", lambda: fake)
    monkeypatch.setattr(memory, "INDEX_RETRY_PAUSE", 0)
    return fake


async def test_ws008_writes_indexes_and_finds_a_memory(mem, ctx):
    assert await memory.ws_008_memory_write(ctx) is None
    await ctx.run_cleanups()
    assert mem.cleared == 1


async def test_ws008_indexes_a_pending_memory_again_as_reconcile_does(mem, ctx):
    # Fresh install: the first write also creates the ES index and Milvus collection and times out.
    mem.index_state = "pending"
    mem.index_ok_after = 2
    assert await memory.ws_008_memory_write(ctx) is None
    assert mem.indexed == 2


async def test_ws008_failures(mem, monkeypatch, ctx):
    mem.index_state = "pending"
    assert (await memory.ws_008_memory_write(ctx)).failed_step == "建索引"
    assert mem.indexed == memory.INDEX_RETRIES
    monkeypatch.setattr(memory, "embedding_model_id", returns(None))
    assert (await memory.ws_008_memory_write(ctx)).failed_step == "准备"


async def test_ws031_consolidates_the_quiet_conversation(mem, monkeypatch, ctx):
    from datetime import datetime, timedelta

    cursor = SimpleNamespace(state="pending")
    runs = []

    async def consolidate(tenant_id, user_id, now):
        runs.append(now)
        cursor.state = "idle"

    monkeypatch.setattr(
        memory, "memory_config", returns(SimpleNamespace(auto_consolidation_enabled=True, quiet_minutes=480))
    )
    monkeypatch.setattr(memory, "scan_mark_exists", returns(True))
    monkeypatch.setattr(memory, "cursor_of", lambda cid: returns(cursor)())
    monkeypatch.setattr(memory, "consolidate", consolidate)
    c.shared(ctx)["conversation_id"] = "conv1"
    assert await memory.ws_031_memory_consolidation(ctx) is None
    assert runs[0] > datetime.now() + timedelta(minutes=480)

    cursor.state = "pending"
    monkeypatch.setattr(memory, "consolidate", anone)
    assert (await memory.ws_031_memory_consolidation(ctx)).failed_step == "整理记忆"
    monkeypatch.setattr(memory, "cursor_of", returns(None))
    assert (await memory.ws_031_memory_consolidation(ctx)).failed_step == "登记"


async def test_ws031_fails_when_beat_never_scans(mem, monkeypatch, ctx):
    monkeypatch.setattr(memory, "SCAN_RETRY_SECONDS", 0)
    monkeypatch.setattr(
        memory, "memory_config", returns(SimpleNamespace(auto_consolidation_enabled=True, quiet_minutes=1))
    )
    monkeypatch.setattr(memory, "scan_mark_exists", returns(False))
    assert (await memory.ws_031_memory_consolidation(ctx)).failed_step == "定时扫描"


# ---- knowledge space and citations -------------------------------------------------------


async def test_ws026_imports_and_waits_for_parsing(fake_chat, monkeypatch, ctx):
    statuses = iter([1, 2])
    monkeypatch.setattr(knowledge, "ensure_space", returns(4))
    monkeypatch.setattr(knowledge, "import_conversation", lambda bot, cid, ids, space: returns(9)())
    monkeypatch.setattr(knowledge, "file_status", lambda fid: returns(next(statuses))())
    monkeypatch.setattr(knowledge.asyncio, "sleep", anone)
    c.shared(ctx)["conversation_id"] = "conv1"
    assert await knowledge.ws_026_import_to_space(ctx) is None
    assert c.shared(ctx)["space_ready"]

    monkeypatch.setattr(knowledge, "file_status", returns(3))
    assert (await knowledge.ws_026_import_to_space(ctx)).failed_step == "文件解析"


async def test_ws023_resolves_citations_of_a_space_answer(fake_chat, monkeypatch, ctx):
    asked = []
    monkeypatch.setattr(
        knowledge, "resolve_citations", lambda bot, ids: returns(asked.append(ids) or SimpleNamespace(items=[1]))()
    )
    fake_chat.events = [{"type": "text", "data": {"text": "简洁\ue200rag_1:0\ue202"}}]
    assert (await knowledge.ws_023_citations(ctx)).failed_step == "准备"
    c.shared(ctx).update(space_id=4, space_ready=True)
    assert await knowledge.ws_023_citations(ctx) is None
    assert fake_chat.sent[0][1]["use_knowledge_base"] == {"knowledge_space_ids": [4]}
    assert asked[0] == ["rag_1"] and asked[1][0].endswith("_missing")

    fake_chat.events = [{"type": "text", "data": {"text": "简洁"}}]
    assert (await knowledge.ws_023_citations(ctx)).failed_step == "引用角标"


# ---- channels ----------------------------------------------------------------------------


class FakeChannelService:
    def __init__(self):
        self.channels = {}
        self.added = []

    async def get_creation_permission_context(self, bot):
        return {}

    async def create_channel(self, req, bot):
        self.channels["ch1"] = req
        return SimpleNamespace(id="ch1")

    async def get_my_channels(self, query, bot):
        return [SimpleNamespace(id=i) for i in self.channels]

    async def dismiss_channel(self, channel_id, bot):
        self.channels.pop(channel_id, None)

    async def add_articles_to_knowledge_space(self, req, bot, request):
        self.added.append(req)
        return [SimpleNamespace(id=11)]


@pytest.fixture
def channels(monkeypatch):
    fake = FakeChannelService()

    @asynccontextmanager
    async def service():
        yield fake

    monkeypatch.setattr(channel, "channel_service", service)
    monkeypatch.setattr(c, "has_menu", returns(True))
    monkeypatch.setattr(channel, "referenced_source_ids", returns(["s1"]))
    monkeypatch.setattr(channel, "article_doc_ids", returns(["d1"]))
    return fake


async def test_ws021_creates_lists_and_dismisses_a_private_channel(channels, ctx):
    assert await channel.ws_021_create_channel(ctx) is None
    assert not channels.channels


async def test_ws021_prefers_a_subscribed_source_and_reports_missing_listing(channels, monkeypatch, ctx):
    async def hidden(query, bot):
        return []

    monkeypatch.setattr(channels, "get_my_channels", hidden)
    assert (await channel.ws_021_create_channel(ctx)).failed_step == "频道列表"
    assert channels.channels["ch1"].source_list == ["s1"]
    assert channels.channels["ch1"].visibility.value == "private"
    monkeypatch.setattr(c, "has_menu", returns(False))
    assert status(await channel.ws_021_create_channel(ctx)) == "disabled"


async def test_ws028_article_sync(channels, monkeypatch, ctx):
    monkeypatch.setattr(channel, "beat_alive", lambda: True)
    assert await channel.ws_028_article_sync(ctx) is None
    monkeypatch.setattr(channel, "article_doc_ids", returns([]))
    assert (await channel.ws_028_article_sync(ctx)).failed_step == "文章入库"
    monkeypatch.setattr(channel, "beat_alive", lambda: False)
    assert (await channel.ws_028_article_sync(ctx)).failed_step == "定时任务"
    monkeypatch.setattr(channel, "referenced_source_ids", returns([]))
    assert status(await channel.ws_028_article_sync(ctx)) == "disabled"


async def test_ws029_article_chat(channels, monkeypatch, ctx):
    monkeypatch.setattr(c, "default_models", returns(("11", "12")))
    monkeypatch.setattr(channel, "article_chat", anone)
    monkeypatch.setattr(channel, "clear_article_chat", anone)
    answer = SimpleNamespace(is_bot=True, message="概括")
    monkeypatch.setattr(channel, "article_chat_messages", returns([SimpleNamespace(is_bot=False, message="q"), answer]))
    assert await channel.ws_029_article_chat(ctx) is None
    answer.message = ""
    assert (await channel.ws_029_article_chat(ctx)).failed_step == "文章问答"


async def test_ws030_article_into_space(channels, monkeypatch, ctx):
    monkeypatch.setattr(channel, "ensure_space", returns(4))
    monkeypatch.setattr(channel, "file_status", returns(2))
    assert await channel.ws_030_article_to_space(ctx) is None
    assert channels.added[0].knowledge_id == 4 and channels.added[0].article_ids == ["d1"]
    monkeypatch.setattr(channel, "file_status", returns(6))
    assert (await channel.ws_030_article_to_space(ctx)).failed_step == "文件解析"


# ---- inbox and apps --------------------------------------------------------------------------


class FakeInbox:
    def __init__(self):
        self.unread = 0
        self.ids = []
        self.decrement = True

    async def get_unread_count(self, bot):
        return SimpleNamespace(total=self.unread)

    async def send_generic_notify(self, sender, receiver_user_ids, content_item_list):
        assert receiver_user_ids == [BOT.user_id] and content_item_list[0]["type"] == "text"
        self.unread += 1
        self.ids.append(1)
        return SimpleNamespace(id=1)

    async def get_message_list(self, bot, page, page_size):
        return SimpleNamespace(data=[SimpleNamespace(id=i) for i in self.ids])

    async def mark_as_read(self, ids, bot):
        if self.decrement:
            self.unread -= 1

    async def delete_message(self, message_id, bot):
        self.ids.remove(message_id)


async def test_ws022_inbox(monkeypatch, ctx):
    inbox = FakeInbox()

    @asynccontextmanager
    async def service():
        yield inbox

    monkeypatch.setattr(apps, "message_service", service)
    assert await apps.ws_022_inbox(ctx) is None
    assert inbox.ids == []
    inbox.decrement = False
    assert (await apps.ws_022_inbox(Ctx())).failed_step == "标为已读"


@pytest.fixture
def assistants(monkeypatch):
    state = SimpleNamespace(statuses=[], deleted=[], visible=True, answer="OK")
    monkeypatch.setattr(c, "default_models", returns(("11", "12")))
    monkeypatch.setattr(apps, "app_lists", anone)
    monkeypatch.setattr(apps, "create_assistant", returns("a1"))
    monkeypatch.setattr(apps, "set_assistant_status", lambda bot, aid, s: returns(state.statuses.append(s))())
    monkeypatch.setattr(apps, "delete_assistant", lambda bot, aid: returns(state.deleted.append(aid))())
    monkeypatch.setattr(apps, "visible_app_ids", lambda bot, kw: returns({"a1"} if state.visible else set())())
    monkeypatch.setattr(apps, "ask_assistant", lambda bot, aid, q: returns(state.answer)())
    return state


async def test_ws024_and_ws033_assistant_round_trip(assistants, ctx):
    assert await apps.ws_024_app_center(ctx) is None
    assert assistants.statuses == [apps.ASSISTANT_ONLINE]
    assert await apps.ws_033_app_chat(ctx) is None
    await ctx.run_cleanups()
    assert assistants.statuses[-1] == apps.ASSISTANT_OFFLINE and assistants.deleted == ["a1"]


async def test_ws024_assistant_name_differs_from_app013(assistants, monkeypatch, ctx):
    """Run 1: both used "<prefix>_assistant", so create_assistant raised AssistantNameRepeatError."""
    names = []
    monkeypatch.setattr(apps, "create_assistant", lambda bot, name, model: returns(names.append(name) or "a1")())
    assert await apps.ws_024_app_center(ctx) is None
    assert names[0].startswith(ctx.prefix) and names[0] != f"{ctx.prefix}_assistant"


async def test_ws024_and_ws033_failures(assistants, monkeypatch, ctx):
    assert (await apps.ws_033_app_chat(ctx)).failed_step == "准备"
    assistants.visible = False
    assert (await apps.ws_024_app_center(ctx)).failed_step == "应用广场"
    monkeypatch.setattr(apps, "set_assistant_status", raises(RuntimeError("model down")))
    assert (await apps.ws_024_app_center(ctx)).failed_step == "上线助手"
    c.shared(ctx)["assistant_id"] = "a1"
    assistants.answer = " "
    assert (await apps.ws_033_app_chat(ctx)).failed_step == "助手对话"


# ---- sweeper ------------------------------------------------------------------------------


async def test_sweeper_removes_bot_conversations_skills_and_memory(monkeypatch, mem):
    from bisheng.database.models.session import MessageSessionDao

    deleted, skills = [], []
    monkeypatch.setattr(ws, "_bot_payload", returns(BOT))
    monkeypatch.setattr(MessageSessionDao, "afilter_session", returns([SimpleNamespace(chat_id="old")]))
    monkeypatch.setattr(c, "delete_conversation", lambda bot, cid: returns(deleted.append(cid))())
    monkeypatch.setattr(
        linsight,
        "personal_skills",
        returns([SimpleNamespace(id=1, name="selfcheck-20261209000000ab01"), SimpleNamespace(id=2, name="mine")]),
    )
    monkeypatch.setattr(linsight, "delete_personal_skill", lambda bot, sid: returns(skills.append(sid))())
    assert await ws.sweep() == []
    assert deleted == ["old"] and skills == [1] and mem.cleared == 1

    monkeypatch.setattr(ws, "_bot_payload", returns(None))
    assert await ws.sweep() == []


# ---- F006 T203: the self-check send no longer injects auto-enabled tools ---------------------


async def test_send_message_forwards_the_bots_tools_unchanged(monkeypatch):
    from bisheng.workstation.domain.services import chat_service

    seen = []

    async def fake_stream(request, data, login_user, memory_register=None):
        seen.append(data)
        return SimpleNamespace(data={"conversation_id": "conv1", "disposition": "started"})

    monkeypatch.setattr(chat_service, "stream_chat_completion", fake_stream)
    body = await c.send_message(BOT, "hi", "1", tools=[])
    assert body["conversation_id"] == "conv1"
    assert seen[0].tools == []  # plan_run_tools adds the auto-enabled tools when the run starts (decision 5)


async def test_the_bots_workbench_run_pins_an_auto_enabled_tool(monkeypatch):
    """The bot sends no ``session_subject``, so its run takes the workbench channel (decision 5)."""
    from bisheng.linsight.domain.services import tool_assembly

    if not hasattr(tool_assembly, "plan_run_tools"):
        pytest.skip("plan_run_tools (S3 T303) is not merged yet")
    code = SimpleNamespace(id=61, tool_key="bisheng_code_interpreter", name="code", desc="", is_delete=0, is_preset=1)
    group = SimpleNamespace(id=6, name="code", description="", default_checked=0, auto_enabled=1, children=[code])
    monkeypatch.setattr(tool_assembly, "_visible_groups", returns([group]))
    monkeypatch.setattr(tool_assembly, "_opened_state", returns(({}, True)))
    monkeypatch.setattr(tool_assembly, "_legacy_auto_refs", returns((set(), set())))

    plan = await tool_assembly.plan_run_tools(BOT, channel="workbench", tool_payloads=[])

    assert [item.tool_id for item in plan.pinned] == [61]
