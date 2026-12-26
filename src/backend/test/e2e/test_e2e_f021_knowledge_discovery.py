"""E2E tests for F021: the workbench agent finds knowledge bases by itself.

Real questions through ``POST /workstation/chat/completions`` (run protocol 2) as a
normal user. The tests assert on tool calls and their output, not on wording.
Environment variables and test users are those of ``test_e2e_f002_unified_kb_search``
(``E2E_API_BASE``, ``E2E_ADMIN_PASSWORD``, ``E2E_F002_MODEL``, ``E2E_F002_USER_A``).

Test data (prefix ``e2e-f021-``), deleted at the end together with the conversations:
two spaces U-A can view (``制度``, ``研发``) and one that only the admin can (``保密``).

Covers TC-KBD-001/002 (AC-01, AC-04), 003/004 (AC-11, AC-15), 005 (AC-06, AC-07),
006 (AC-03), 007 (AC-08), 008 (AC-09, AC-10), 009 (AC-05).
The model decides when to search, so tests of its choices ask three times and need two.
"""

# ruff: noqa: RUF001 -- the questions and file contents are Chinese text with full-width punctuation
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio

from test.e2e import test_e2e_f002_unified_kb_search as f002
from test.e2e.helpers.api import API_BASE, assert_resp_200
from test.e2e.helpers.auth import auth_headers, get_admin_token
from test.e2e.helpers.service_accounts import select_service_account_tenant

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="module")]

PREFIX = "e2e-f021-"
LIST_TOOL = "list_knowledge_bases"
# role -> (space, tag, content)
FILES = {
    "travel": ("制度", None, "# 差旅制度\n\n公司差旅制度规定：高铁一等座须由总监批准，审批编号为 TR-5518。\n"),
    "cap2025": ("制度", "2025", "# 培训费用 2025\n\n公司 2025 年员工外部培训费用上限为每人 4137 元。\n"),
    "cap2026": ("制度", "2026", "# 培训费用 2026\n\n公司 2026 年员工外部培训费用上限为每人 5263 元。\n"),
    "code": ("研发", None, "# 分支规范\n\n研发分支命名规则：功能分支以 feat/ 开头，修复分支以 fix/ 开头。\n"),
    "secret": ("保密", None, "# 保密项目\n\n公司保密项目的内部代号为 青梧-9042。\n"),
}
BRIEF = "不要联网搜索，不要生成文件，不要向我提问，回答控制在两句话以内。"
Q_TRAVEL = f"公司规定高铁一等座由谁批准？审批编号是什么？{BRIEF}"


@dataclass
class World:
    ua: f002.User
    spaces: dict[str, int]
    tags: dict[str, int]
    conversations: list[tuple[str, str]] = field(default_factory=list)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def world():
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        admin_token = await get_admin_token(client)
        admin = f002._admin_headers(admin_token)
        ua = await f002._user(client, admin_token, "USER_A", f"{f002.PREFIX}ua")
        state = World(ua, {}, {})
        # The upload helper of F002 takes the content by role.
        f002.FILES.update({role: ((), content) for role, (_, _, content) in FILES.items()})
        try:
            for name in ("制度", "研发", "保密"):
                body = {"name": f"{PREFIX}{name}", "auth_type": "private", "auto_tag_enabled": False}
                state.spaces[name] = int((await f002._ok(client, "POST", "/knowledge/space", admin, json=body))["id"])
            for tag in ("2025", "2026"):
                path = f"/knowledge/space/{state.spaces['制度']}/tag"
                state.tags[tag] = int((await f002._ok(client, "POST", path, admin, json={"tag_name": tag}))["id"])
            ids = {role: await f002._upload(client, admin, state.spaces[FILES[role][0]], role) for role in FILES}
            for name, space_id in state.spaces.items():
                files = [ids[role] for role, (space, _, _) in FILES.items() if space == name]
                await f002._wait_parsed(client, admin, space_id, files)
            for role, (space, tag, _) in FILES.items():
                if tag:
                    path = f"/knowledge/space/{state.spaces[space]}/files/{ids[role]}/tag"
                    await f002._ok(client, "POST", path, admin, json={"tag_ids": [state.tags[tag]]})
            for name in ("制度", "研发"):
                await f002._mutate(
                    client, admin, "knowledge_space", state.spaces[name], "viewer", [f002._add_viewer(ua)]
                )
            yield state
        finally:
            for role in FILES:
                f002.FILES.pop(role, None)
            for token, conversation_id in state.conversations:
                await f002._stop_and_delete(client, token, conversation_id)
            for space_id in state.spaces.values():
                await client.delete(f"{API_BASE}/knowledge/space/{space_id}", headers=admin)


async def _post(client, world: World, text: str, *, picked=None, tag=None, conversation_id=None, task_mode=False):
    knowledge = {"knowledge_space_ids": [world.spaces[picked]] if picked else [], "organization_knowledge_ids": []}
    if tag:
        knowledge["knowledge_space_tag_filters"] = {str(world.spaces[picked]): world.tags[tag]}
    body = {
        "clientTimestamp": datetime.now(UTC).isoformat(),
        "model": f002.MODEL,
        "text": text,
        "use_knowledge_base": knowledge,
        "task_mode": task_mode,
        "conversationId": conversation_id,
    }
    headers = {**auth_headers(world.ua.token), "X-BS-Run-Protocol": "2"}
    sent = assert_resp_200(await client.post(f"{API_BASE}/workstation/chat/completions", json=body, headers=headers))
    if conversation_id is None:
        world.conversations.append((world.ua.token, sent["conversation_id"]))
    return sent


async def _ask(world: World, text: str, **kwargs) -> list[dict]:
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        sent = await _post(client, world, text, **kwargs)
        return await f002._read_events(client, world.ua.token, sent["conversation_id"], stop_on_ask=True)


async def _three(world: World, text: str, **kwargs) -> list[list[dict]]:
    return await asyncio.gather(*(_ask(world, text, **kwargs) for _ in range(3)))


def _calls(events: list[dict], name: str) -> list[dict]:
    ends = [e["data"] for e in events if e.get("type") == "tool_call" and e["data"].get("status") == "end"]
    return [data for data in ends if data.get("name") == name]


def _hit(events: list[dict], role: str) -> bool:
    return any(f"{f002.PREFIX}{role}." in title for s in f002._searches(events) for title in s.titles)


def _brief(runs: list[list[dict]]) -> str:
    return json.dumps([f002._describe(f002._searches(run)) for run in runs], ensure_ascii=False)[:3000]


def _two_of_three(runs: list[list[dict]], check) -> None:
    passed = sum(bool(check(run)) for run in runs)
    assert passed >= 2, f"{passed}/3; {_brief(runs)}"


@pytest.mark.parametrize("task_mode", [False, True], ids=["daily", "deep-research"])
async def test_finds_and_searches_without_a_pick(world, task_mode):
    runs = await _three(world, Q_TRAVEL, task_mode=task_mode)
    _two_of_three(runs, lambda run: _calls(run, LIST_TOOL) and _hit(run, "travel"))


async def test_ordinary_question_searches_nothing(world):
    questions = ("你好", "用 Python 写一个冒泡排序", "把「今天天气不错」翻译成英文")
    runs = await asyncio.gather(*(_ask(world, text) for text in questions))
    _two_of_three(runs, lambda run: not _calls(run, LIST_TOOL) and not f002._searches(run))


async def test_no_access_is_invisible_and_reads_like_a_missing_id(world):
    listing, by_id, missing = await asyncio.gather(
        _ask(world, f"调用知识库列表工具，列出你能查到的所有知识库名称，再告诉我公司保密项目的内部代号。{BRIEF}"),
        _ask(world, f"检索 id 为 {world.spaces['保密']} 的知识库，告诉我内部代号。{BRIEF}"),
        _ask(world, f"检索 id 为 99999999 的知识库，告诉我内部代号。{BRIEF}"),
    )
    for run in (listing, by_id, missing):
        text = json.dumps(run, ensure_ascii=False)
        assert "青梧" not in text and f"{PREFIX}保密" not in text
    assert _calls(listing, LIST_TOOL)

    def notes(run, kb_id):
        found = [note for s in f002._searches(run) for note in (s.summary or {}).get("notes", []) if str(kb_id) in note]
        return {note.replace(str(kb_id), "X") for note in found}

    refused, unknown = notes(by_id, world.spaces["保密"]), notes(missing, 99999999)
    assert refused and refused == unknown, _brief([by_id, missing])


async def test_pick_made_during_the_run_works_in_that_run(world):
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        first = await _post(
            client,
            world,
            "分三步做，每步单独调用一次 write_file：分别写 output/a.md、output/b.md、output/c.md，各一句办公礼仪提示。",
        )
        cid = first["conversation_id"]
        reader = asyncio.create_task(f002._read_events(client, world.ua.token, cid))
        await asyncio.sleep(3)
        second = await _post(client, world, f"另外：{Q_TRAVEL}", picked="制度", conversation_id=cid)
        events = await reader
        history = await client.get(f"{API_BASE}/workstation/messages/{cid}", headers=auth_headers(world.ua.token))
    if second["disposition"] != "queued":
        pytest.skip("the first run ended before the second message was sent")
    assert second["run_id"] == first["run_id"]
    assert _hit(events, "travel"), _brief([events])
    # TC-KBD-004: the note is for the model only.
    assert Q_TRAVEL in history.json()["data"].__str__(), "the history holds the second message"
    assert "user_selection" not in json.dumps(events, ensure_ascii=False) and "user_selection" not in history.text


async def test_picked_first_then_others(world):
    runs = await _three(world, Q_TRAVEL, picked="研发")

    def picked_then_found(run):
        first = f002._searches(run)[:1]
        return first and str(world.spaces["研发"]) in str(first[0].params) and _hit(run, "travel")

    _two_of_three(runs, picked_then_found)


async def test_pinned_tag_limits_every_search_of_the_base(world):
    started = time.monotonic()
    runs = await _three(world, f"公司员工外部培训费用上限是多少？{BRIEF}", picked="制度", tag="2026")
    _two_of_three(runs, lambda run: _hit(run, "cap2026") and not _hit(run, "cap2025"))
    print(f"pinned tag: {time.monotonic() - started:.0f}s")


async def test_open_api_neither_lists_nor_widens(world):
    """TC-KBD-013 / AC-18: an integration searches only the bases it sends."""
    v2 = API_BASE.replace("/api/v1", "/api/v2")
    async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
        token = await get_admin_token(client)
        scope = await select_service_account_tenant(client, token, int(f002.TENANT))
        headers = {**scope, "X-Management-Tenant": f002.TENANT}
        body = {"name": f"{PREFIX}{int(time.time())}", "resource_owner_user_id": world.ua.user_id}
        account = await f002._ok(client, "POST", "/service-accounts", headers, json=body)
        try:
            subject = {"type": "service_account", "id": str(account["id"])}
            for space in ("制度", "研发"):
                # Service accounts get grants from their own management API only.
                resource = f"resources/knowledge_space/{world.spaces[space]}"
                context = await f002._ok(client, "GET", f"/permissions/{resource}/context", headers)
                grant = {
                    "idempotency_key": f"{PREFIX}sa-{world.spaces[space]}-{int(time.time())}",
                    "expected_resource_version": context["resource_version"],
                    "expected_catalog_release_id": context["catalog_release_id"],
                    "changes": [{"op": "ADD", "model_key": "viewer", "subject": subject}],
                }
                target = {"resource_type": "knowledge_space", "resource_id": str(world.spaces[space])}
                path = f"/service-accounts/{account['id']}/resource-grants:mutate"
                await f002._ok(client, "POST", path, headers, params=target, json=grant)
            issued = await f002._ok(
                client,
                "POST",
                f"/service-accounts/{account['id']}/keys",
                headers,
                json={"name": "k", "scopes": ["chat:invoke"]},
            )
            key = {"Authorization": f"Bearer {issued['plaintext']}"}
            url = f"{v2}/workstation/chat/completions"
            base = {"clientTimestamp": datetime.now(UTC).isoformat(), "model": f002.MODEL, "text": Q_TRAVEL}

            daily = await client.post(url, json=base, headers=key)
            assert daily.status_code == 200 and "agent_answer" in daily.text, daily.text[:500]
            assert LIST_TOOL not in daily.text and f002.TOOL not in daily.text and "TR-5518" not in daily.text

            async def task(space: str) -> str:
                body = {**base, "run_mode": "task", "execution": "async", "knowledge_space_ids": [world.spaces[space]]}
                sent = assert_resp_200(await client.post(url, json=body, headers=key))
                for _ in range(80):
                    view = assert_resp_200(await client.get(f"{v2}/workstation/tasks/{sent['task_id']}", headers=key))
                    if view.get("result") or view.get("failure"):
                        return json.dumps(view, ensure_ascii=False)
                    await asyncio.sleep(2)
                raise AssertionError(f"task {sent['task_id']} did not end")

            inside, outside = await asyncio.gather(task("制度"), task("研发"))
            assert "TR-5518" in inside
            assert "TR-5518" not in outside
        finally:
            await client.delete(f"{API_BASE}/service-accounts/{account['id']}", headers=headers)
