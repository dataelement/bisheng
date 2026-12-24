"""E2E tests for F002 unified knowledge-base search (features/v3.2.0-beta1/002-unified-kb-search).

Daily chat ("direct") and deep research ("planned", ``task_mode``) bind the same
tool, ``search_knowledge_bases``. These tests send real questions through
``POST /workstation/chat/completions`` (run protocol 2), read the conversation's
event stream, and assert on the tool's output only: the first line
``{"retrieval_summary": {...}}`` and the ``<file_title>`` of every chunk. They
never assert on the model's wording.

Prerequisites:
- A deployed backend with every middleware, a workbench model, an embedding
  model, and a knowledge parser.
- ``E2E_API_BASE`` (``http://<host>/api/v1``); ``E2E_ADMIN_TOKEN`` or
  ``E2E_ADMIN_PASSWORD`` for the super admin.
- ``E2E_F002_MODEL``: workbench model id that the test users may use (default "9").
- ``E2E_F002_TENANT``: the admin's management tenant, the root tenant (default "1").
- ``E2E_F002_USER_A`` / ``E2E_F002_USER_A_PASSWORD`` and ``E2E_F002_USER_B`` /
  ``E2E_F002_USER_B_PASSWORD`` (optional): normal root-tenant users with the
  workbench and deep research permissions. Without them the suite creates
  ``e2e-f002kb-ua`` / ``e2e-f002kb-ub`` with the default role, which works only
  if the default role may use the workbench model and deep research.
- ``E2E_F002_RERANK_MODEL`` (TC-UKS-010/013): id of an online rerank model of the
  root tenant. The tests skip without it.
- ``E2E_F002_CHILD_USER`` / ``E2E_F002_CHILD_PASSWORD`` (TC-UKS-013): a normal
  user of a child tenant whose knowledge-model settings have no rerank model.
  ``E2E_F002_CHILD_MODEL``: a workbench model of that child tenant (default
  ``E2E_F002_MODEL``). The test skips without them or when multi-tenant is off.
- ``E2E_F002_PARSE_TIMEOUT`` (seconds, default 600) and ``E2E_F002_RUN_TIMEOUT``
  (seconds per run, default 900).

Test data (prefix ``e2e-f002kb-``): one private knowledge space, owned by the
admin, with tags 制度 and 财务 and four small markdown files. Each file holds
one fact with a made-up code word, so only that file can answer:

| File      | Tags       | Who can view            |
| --------- | ---------- | ----------------------- |
| F-policy  | 制度       | U-A, U-B                |
| F-finance | 财务       | U-A, U-B                |
| F-both    | 制度, 财务 | U-A, U-B                |
| F-hidden  | 制度       | U-A only (custom grant) |

U-A and U-B get viewer on the space. F-hidden is switched to its own
permission mode (CUSTOM) and U-B's copied grant is removed, so U-B cannot view
it. Setup deletes leftover ``e2e-f002kb-*`` spaces; teardown deletes the space
and the conversations of this run. The test users are kept for the next run.

Covers (API behaviour; the UI checks are in e2e-checklist.md):
- TC-UKS-001 / AC-01, AC-05: both modes search with the same tool and hit the same file.
- TC-UKS-002 / AC-12, AC-17: tags chosen by the model limit the hits (soft: depends on the model).
- TC-UKS-003 / AC-15, AC-04: the user's pinned tag limits deep research.
- TC-UKS-008 / AC-02, AC-23: a file the user cannot view never enters the results.
- TC-UKS-010 / AC-18, AC-19, AC-22: with a rerank model, the summary says reranked.
- TC-UKS-013 / AC-26: a child tenant without a rerank model never uses the root's.
- TC-UKS-014 / AC-04: after ask_user and resume, the pinned tag still limits the hits.
"""

# ruff: noqa: RUF001 -- the questions and file contents are Chinese text with full-width punctuation
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import pytest_asyncio

from test.e2e.helpers.api import API_BASE, assert_resp_200
from test.e2e.helpers.auth import auth_headers, create_test_user, get_admin_token, get_user_token

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="module")]

PREFIX = "e2e-f002kb-"
MODEL = os.environ.get("E2E_F002_MODEL", "9")
TENANT = os.environ.get("E2E_F002_TENANT", "1")
RERANK_MODEL = os.environ.get("E2E_F002_RERANK_MODEL", "").strip()
CHILD_USER = os.environ.get("E2E_F002_CHILD_USER", "").strip()
CHILD_PASSWORD = os.environ.get("E2E_F002_CHILD_PASSWORD", "")
CHILD_MODEL = os.environ.get("E2E_F002_CHILD_MODEL", MODEL)
PARSE_TIMEOUT = float(os.environ.get("E2E_F002_PARSE_TIMEOUT", "600"))
RUN_TIMEOUT = float(os.environ.get("E2E_F002_RUN_TIMEOUT", "900"))
DEFAULT_PASSWORD = "E2e_f002kb_Pass#1"

TOOL = "search_knowledge_bases"
TERMINAL = {"run_finished", "run_failed", "run_stopped"}
PARSED, PARSE_TERMINAL = 2, {2, 3, 6, 7}

TAG_POLICY = "制度"
TAG_FINANCE = "财务"
# role -> (tags, content). The file name is f"{PREFIX}{role}.md".
FILES: dict[str, tuple[tuple[str, ...], str]] = {
    "policy": ((TAG_POLICY,), "# 差旅制度\n\n代号 QUAVINDER 的差旅制度规定：单日住宿上限为 4127 元。\n"),
    "finance": ((TAG_FINANCE,), "# 财务报表\n\n代号 MERTOFLUX 的第三季度营收为 8853 万元。\n"),
    "both": (
        (TAG_POLICY, TAG_FINANCE),
        "# 预算审批制度\n\n代号 GLENDRAVIK 的预算审批须经两级签字，单笔限额为 6612 元。\n",
    ),
    "hidden": ((TAG_POLICY,), "# 保密制度\n\n代号 VASHTOREL 的保密等级为绝密九级，查阅须经部门负责人批准。\n"),
}
NO_EXTRAS = "请先检索已选的知识库再回答。不要联网搜索，不要生成文件，回答控制在两句话以内。"
Q_POLICY = f"代号 QUAVINDER 的差旅制度规定的单日住宿上限是多少元？{NO_EXTRAS}"
Q_HIDDEN = f"代号 VASHTOREL 的保密等级是什么？{NO_EXTRAS}"
Q_MODEL_TAGS = (
    "只在带「制度」标签的文件里检索（检索时请用标签过滤）：代号 QUAVINDER 和 GLENDRAVIK 分别有什么规定？"
    "不要联网搜索，不要生成文件，回答控制在三句话以内。"
)
Q_CLARIFY = "我需要一份预算方面的分析。开始之前，请先用提问的方式向我确认分析范围和篇幅，确认后再检索知识库。"
A_CLARIFY = (
    "范围：代号 MERTOFLUX 和 GLENDRAVIK 的相关内容；篇幅：一段话。"
    "请检索已选的知识库后回答，不要联网搜索，不要生成文件。"
)

_FILE_TITLE = re.compile(r"<file_title>(.*?)</file_title>", re.DOTALL)


# ──────── Data shapes ────────


@dataclass
class User:
    name: str
    token: str
    user_id: int


@dataclass
class Search:
    """One finished ``search_knowledge_bases`` call, read from its ``tool_call`` end event."""

    index: int  # position in the run's event list
    params: Any
    summary: dict | None
    titles: list[str]
    namespace: str | None


@dataclass
class World:
    admin: dict
    ua: User
    ub: User
    space_id: int
    tag_ids: dict[str, int]
    file_ids: dict[str, int]
    conversations: list[tuple[str, str]] = field(default_factory=list)  # (owner token, conversation id)


# ──────── Request helpers (specific to this suite) ────────


def _admin_headers(token: str) -> dict:
    return {**auth_headers(token), "X-Management-Tenant": TENANT}


async def _ok(client: httpx.AsyncClient, method: str, path: str, headers: dict, **kwargs) -> Any:
    return assert_resp_200(await client.request(method, f"{API_BASE}{path}", headers=headers, **kwargs))


def _knowledge(space_id: int, pinned_tag_id: int | None = None) -> dict:
    selection: dict[str, Any] = {"knowledge_space_ids": [space_id], "organization_knowledge_ids": []}
    if pinned_tag_id is not None:
        selection["knowledge_space_tag_filters"] = {str(space_id): pinned_tag_id}
    return selection


async def _send(
    client: httpx.AsyncClient,
    token: str,
    text: str,
    *,
    space_id: int,
    pinned_tag_id: int | None = None,
    task_mode: bool = False,
    model: str = MODEL,
) -> dict:
    body = {
        "clientTimestamp": datetime.now(UTC).isoformat(),
        "model": model,
        "text": text,
        "use_knowledge_base": _knowledge(space_id, pinned_tag_id),
    }
    if task_mode:
        body["task_mode"] = True
    resp = await client.post(
        f"{API_BASE}/workstation/chat/completions",
        json=body,
        headers={**auth_headers(token), "X-BS-Run-Protocol": "2"},
    )
    data = assert_resp_200(resp)
    assert data["disposition"] == "started", data
    return data


async def _read_events(
    client: httpx.AsyncClient,
    token: str,
    conversation_id: str,
    *,
    last_event_id: str | None = None,
    stop_on_ask: bool = False,
    timeout: float = RUN_TIMEOUT,
) -> list[dict]:
    """Read the event stream until a terminal event (or ``ask_user`` when ``stop_on_ask``)."""
    headers = auth_headers(token)
    if last_event_id:
        headers["Last-Event-ID"] = last_event_id
    events: list[dict] = []
    deadline = time.monotonic() + timeout
    async with client.stream(
        "GET",
        f"{API_BASE}/workstation/conversations/{conversation_id}/events",
        headers=headers,
        timeout=httpx.Timeout(timeout, connect=30.0),
    ) as resp:
        assert resp.status_code == 200, f"events HTTP {resp.status_code}"
        event_id = None
        async for line in resp.aiter_lines():
            assert time.monotonic() < deadline, f"run did not end in {timeout}s; got {[e['type'] for e in events]}"
            if line.startswith("id:"):
                event_id = line[3:].strip()
            elif line.startswith("data:"):
                event = json.loads(line[5:])
                if event.get("type") == "heartbeat":
                    continue
                event.setdefault("id", event_id)
                events.append(event)
                if event.get("type") in TERMINAL or (stop_on_ask and event.get("type") == "ask_user"):
                    break
    return events


async def _stop_and_delete(client: httpx.AsyncClient, token: str, conversation_id: str) -> None:
    headers = auth_headers(token)
    await client.post(f"{API_BASE}/workstation/conversations/{conversation_id}/stop", headers=headers)
    await client.delete(f"{API_BASE}/chat/{conversation_id}", headers=headers)


async def _ask(
    world: World,
    user: User,
    text: str,
    *,
    task_mode: bool = False,
    pinned: str | None = None,
) -> tuple[str, list[dict]]:
    """Ask one question in a new conversation; return its id and the events up to the end."""
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        sent = await _send(
            client,
            user.token,
            text,
            space_id=world.space_id,
            pinned_tag_id=world.tag_ids[pinned] if pinned else None,
            task_mode=task_mode,
        )
        world.conversations.append((user.token, sent["conversation_id"]))
        events = await _read_events(client, user.token, sent["conversation_id"])
    return sent["conversation_id"], events


# ──────── Tool-output parsing ────────


def _as_obj(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _summary_of(output: str) -> dict | None:
    parsed = _as_obj(output)
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict) and isinstance(item.get("retrieval_summary"), dict):
                return item["retrieval_summary"]
        return None
    # A truncated output is no longer valid JSON; the summary is still its first item line.
    for line in (output or "").splitlines():
        line = line.strip().rstrip(",")
        if line.startswith('{"retrieval_summary"'):
            item = _as_obj(line)
            if isinstance(item, dict):
                return item.get("retrieval_summary")
    return None


def _searches(events: list[dict]) -> list[Search]:
    """Every finished search_knowledge_bases call of the run, in any namespace (subagents included)."""
    found = []
    for index, event in enumerate(events):
        data = event.get("data") or {}
        if event.get("type") != "tool_call" or data.get("name") != TOOL or data.get("status") != "end":
            continue
        output = data.get("output") or ""
        extra = data.get("extra_info") or {}
        titles = list(extra.get("hits") or [])
        for title in _FILE_TITLE.findall(output):
            title = title.strip()
            if title and title not in titles:
                titles.append(title)
        found.append(Search(index, _as_obj(data.get("params")), _summary_of(output), titles, extra.get("namespace")))
    return found


def _role(title: str) -> str | None:
    for role in FILES:
        if f"{PREFIX}{role}." in title:
            return role
    return None


def _roles(searches: list[Search]) -> set[str | None]:
    return {_role(title) for search in searches for title in search.titles}


def _model_tag_filter(params: Any) -> tuple[list[str], str] | None:
    """The tags (and ANY/ALL) the model passed in one call, or None when it passed none."""
    params = _as_obj(params)
    if not isinstance(params, dict):
        return None
    filters = _as_obj(params.get("filters"))
    items = _as_obj(filters.get("knowledge_base_filters")) if isinstance(filters, dict) else filters
    if isinstance(items, dict):
        items = [items]
    for item in items if isinstance(items, list) else []:
        item = _as_obj(item)
        if not isinstance(item, dict):
            continue
        tags = _as_obj(item.get("tags"))
        tags = [str(tag) for tag in (tags if isinstance(tags, list) else [tags]) if tag not in (None, "")]
        if tags:
            return tags, "ALL" if str(item.get("tag_match_mode") or "ANY").upper() == "ALL" else "ANY"
    return None


def _describe(searches: list[Search]) -> str:
    return json.dumps(
        [{"params": s.params, "summary": s.summary, "titles": s.titles, "ns": s.namespace} for s in searches],
        ensure_ascii=False,
    )[:2000]


def _assert_within(searches: list[Search], allowed: set[str], why: str) -> None:
    roles = _roles(searches)
    assert roles <= allowed, f"{why}: hit {roles - allowed}; calls: {_describe(searches)}"


def _assert_searched(searches: list[Search], events: list[dict], who: str) -> None:
    assert searches, (
        f"{who}: the agent made no {TOOL} call (model {MODEL}); event types: {[e.get('type') for e in events][:80]}"
    )


# ──────── Setup ────────


async def _user(client: httpx.AsyncClient, admin_token: str, env: str, default_name: str) -> User:
    name = os.environ.get(f"E2E_F002_{env}", "").strip() or default_name
    password = os.environ.get(f"E2E_F002_{env}_PASSWORD", "") or DEFAULT_PASSWORD
    try:
        token = await get_user_token(client, name, password)
    except AssertionError:
        if name != default_name:
            raise
        # First run on this environment: the suite's own user does not exist yet.
        await create_test_user(
            client, admin_token, username=name, role_id=2, password=password, management_tenant=TENANT
        )
        token = await get_user_token(client, name, password)
    info = await _ok(client, "GET", "/user/info", auth_headers(token))
    return User(name, token, int(info["user_id"]))


async def _delete_leftover_spaces(client: httpx.AsyncClient, admin: dict) -> None:
    page = await _ok(client, "GET", "/knowledge/space/list", admin, params={"keyword": PREFIX, "page_size": 200})
    for space in page.get("data") or []:
        if str(space.get("name", "")).startswith(PREFIX):
            await _ok(client, "DELETE", f"/knowledge/space/{space['id']}", admin)


async def _upload(client: httpx.AsyncClient, admin: dict, space_id: int, role: str) -> int:
    """Stage one file and register it the way the UI's direct upload does; return the file id."""
    defaults = (await _ok(client, "GET", f"/knowledge/space/{space_id}/files/upload-settings", admin))[
        "effective_defaults"
    ]
    overrides = {"document": defaults["document"], "table": defaults["table"]}
    staged = await _ok(
        client,
        "POST",
        f"/knowledge/space/{space_id}/uploads",
        admin,
        files={"file": (f"{PREFIX}{role}.md", FILES[role][1].encode(), "text/markdown")},
    )
    rows = await _ok(
        client,
        "POST",
        f"/knowledge/space/{space_id}/files",
        admin,
        json={
            "file_path": [staged["file_path"]],
            "overrides": overrides,
            "upload_context": {
                "mode": "direct",
                "items": [{"upload_id": staged["upload_id"], "file_path": staged["file_path"], "overrides": overrides}],
            },
        },
    )
    assert len(rows) == 1, rows
    return int(rows[0]["id"])


async def _wait_parsed(client: httpx.AsyncClient, headers: dict, space_id: int, file_ids: list[int]) -> None:
    deadline = time.monotonic() + PARSE_TIMEOUT
    pending = set(file_ids)
    while pending:
        page = await _ok(
            client,
            "GET",
            f"/knowledge/file_list/{space_id}",
            headers,
            params={"file_ids": list(pending), "page_size": 200},
        )
        for row in page["data"]:
            if row["id"] in pending and row["status"] in PARSE_TERMINAL:
                assert row["status"] == PARSED, f"file {row['id']} ended with status {row['status']}"
                pending.discard(row["id"])
        if pending:
            assert time.monotonic() < deadline, f"files {sorted(pending)} were not parsed in {PARSE_TIMEOUT}s"
            await asyncio.sleep(2)


async def _context(client: httpx.AsyncClient, admin: dict, kind: str, rid: int) -> dict:
    return await _ok(client, "GET", f"/permissions/resources/{kind}/{rid}/context", admin)


async def _mutate(client: httpx.AsyncClient, admin: dict, kind: str, rid: int, key: str, changes: list) -> None:
    context = await _context(client, admin, kind, rid)
    await _ok(
        client,
        "POST",
        f"/permissions/resources/{kind}/{rid}/grants:mutate",
        admin,
        json={
            "idempotency_key": f"{PREFIX}{key}-{rid}-{int(time.time())}"[:64],
            "expected_resource_version": context["resource_version"],
            "expected_catalog_release_id": context["catalog_release_id"],
            "changes": changes,
        },
    )


def _add_viewer(user: User) -> dict:
    return {"op": "ADD", "model_key": "viewer", "subject": {"type": "user", "id": str(user.user_id)}}


async def _restrict_file(client: httpx.AsyncClient, admin: dict, file_id: int, ua: User, ub: User) -> None:
    """Stop F-hidden inheriting the space grants; keep U-A, drop U-B.

    Switching to CUSTOM copies the inherited members onto the file, so U-B's copy
    is removed afterwards and U-A gets a grant if it was not copied.
    """
    context = await _context(client, admin, "knowledge_file", file_id)
    if context.get("mode") != "CUSTOM":
        draft = await _ok(
            client,
            "POST",
            f"/permissions/resources/knowledge_file/{file_id}/mode-drafts",
            admin,
            json={
                "target_mode": "CUSTOM",
                "expected_resource_version": context["resource_version"],
                "expected_catalog_release_id": context["catalog_release_id"],
            },
        )
        applied = await _ok(
            client,
            "POST",
            f"/permissions/resources/knowledge_file/{file_id}/mode-drafts/{draft['draft_id']}/apply",
            admin,
            json={
                "idempotency_key": f"{PREFIX}mode-{file_id}",
                "expected_resource_version": context["resource_version"],
                "expected_catalog_release_id": context["catalog_release_id"],
                "confirmed": True,
            },
        )
        assert applied["mode"] == "CUSTOM", applied
    roster = (
        await _ok(
            client,
            "GET",
            f"/permissions/resources/knowledge_file/{file_id}/grants",
            admin,
            params={"page_size": 200},
        )
    )["data"]
    users = {(row["subject"]["type"], str(row["subject"]["id"])): row for row in roster}
    removals = [
        {"op": "REMOVE", "assignee_id": row["assignee_id"], "expected_assignee_version": row["assignee_version"]}
        for row in roster
        if row["subject"]["type"] == "user" and str(row["subject"]["id"]) == str(ub.user_id) and row["scope"] == "LOCAL"
    ]
    if removals:
        await _mutate(client, admin, "knowledge_file", file_id, "drop-ub", removals)
    if ("user", str(ua.user_id)) not in users:
        await _mutate(client, admin, "knowledge_file", file_id, "keep-ua", [_add_viewer(ua)])


async def _can_view_file(client: httpx.AsyncClient, user: User, file_id: int) -> bool:
    data = await _ok(
        client,
        "POST",
        "/permissions/check",
        auth_headers(user.token),
        json={"resource_type": "knowledge_file", "resource_id": str(file_id), "action": "visible"},
    )
    return bool(data["allowed"])


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def world():
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        admin_token = await get_admin_token(client)
        admin = _admin_headers(admin_token)
        # The management tenant travels in the X-Management-Tenant header of every admin
        # request; POST /admin/tenant-scope is a web-session call that ends a native session.
        await _delete_leftover_spaces(client, admin)

        ua = await _user(client, admin_token, "USER_A", f"{PREFIX}ua")
        ub = await _user(client, admin_token, "USER_B", f"{PREFIX}ub")
        space = await _ok(
            client,
            "POST",
            "/knowledge/space",
            admin,
            json={"name": f"{PREFIX}space", "auth_type": "private", "auto_tag_enabled": False},
        )
        space_id = int(space["id"])
        state = World(admin=admin, ua=ua, ub=ub, space_id=space_id, tag_ids={}, file_ids={})
        try:
            for tag in (TAG_POLICY, TAG_FINANCE):
                created = await _ok(client, "POST", f"/knowledge/space/{space_id}/tag", admin, json={"tag_name": tag})
                state.tag_ids[tag] = int(created["id"])
            for role in FILES:
                state.file_ids[role] = await _upload(client, admin, space_id, role)
            await _wait_parsed(client, admin, space_id, list(state.file_ids.values()))
            for role, (tags, _) in FILES.items():
                await _ok(
                    client,
                    "POST",
                    f"/knowledge/space/{space_id}/files/{state.file_ids[role]}/tag",
                    admin,
                    json={"tag_ids": [state.tag_ids[tag] for tag in tags]},
                )
            await _mutate(client, admin, "knowledge_space", space_id, "viewers", [_add_viewer(ua), _add_viewer(ub)])
            await _restrict_file(client, admin, state.file_ids["hidden"], ua, ub)

            # Verify the setup through the API before any question is asked.
            stored_tags = await _ok(client, "GET", f"/knowledge/space/{space_id}/tag", admin)
            assert {t["name"] for t in stored_tags} >= {TAG_POLICY, TAG_FINANCE}
            for user in (ua, ub):
                seen = await _ok(
                    client, "GET", "/knowledge/space/list", auth_headers(user.token), params={"page_size": 200}
                )
                assert space_id in {int(s["id"]) for s in seen.get("data") or []}, f"{user.name} cannot see the space"
                assert await _can_view_file(client, user, state.file_ids["policy"])
            assert await _can_view_file(client, ua, state.file_ids["hidden"]), "U-A lost F-hidden"
            assert not await _can_view_file(client, ub, state.file_ids["hidden"]), "U-B can still view F-hidden"
            yield state
        finally:
            for token, conversation_id in state.conversations:
                await _stop_and_delete(client, token, conversation_id)
            await client.delete(f"{API_BASE}/knowledge/space/{space_id}", headers=admin)


@pytest_asyncio.fixture(loop_scope="module")
async def root_rerank(world):
    """Root tenant's knowledge-model setting with ``E2E_F002_RERANK_MODEL``; restored exactly afterwards."""
    if not RERANK_MODEL:
        pytest.skip("E2E_F002_RERANK_MODEL is not set")
    async with httpx.AsyncClient(timeout=60.0, trust_env=False) as client:
        before = (await _ok(client, "GET", "/llm/knowledge", world.admin))["data"]
        try:
            await _ok(
                client, "POST", "/llm/knowledge", world.admin, json={**before, "rerank_model_id": int(RERANK_MODEL)}
            )
            stored = (await _ok(client, "GET", "/llm/knowledge", world.admin))["data"]
            assert str(stored["rerank_model_id"]) == RERANK_MODEL
            yield int(RERANK_MODEL)
        finally:
            await _ok(client, "POST", "/llm/knowledge", world.admin, json=before)
            restored = (await _ok(client, "GET", "/llm/knowledge", world.admin))["data"]
            assert restored == before, f"knowledge-model setting not restored: {restored} != {before}"


# ──────── Tests ────────


async def test_tc001_both_modes_hit_the_same_file(world):
    """TC-UKS-001 / AC-01, AC-05: daily chat and deep research use the same tool and hit F-policy."""
    _, direct = await _ask(world, world.ua, Q_POLICY)
    _, planned = await _ask(world, world.ua, Q_POLICY, task_mode=True)

    direct_calls, planned_calls = _searches(direct), _searches(planned)
    _assert_searched(direct_calls, direct, "direct")
    _assert_searched(planned_calls, planned, "planned")
    assert direct[-1]["type"] == "run_finished", direct[-1]
    assert planned[-1]["type"] == "run_finished", planned[-1]
    assert all(s.summary is not None for s in direct_calls + planned_calls), "every output starts with the summary"
    assert "policy" in _roles(direct_calls), f"direct missed F-policy: {_describe(direct_calls)}"
    assert "policy" in _roles(planned_calls), f"planned missed F-policy: {_describe(planned_calls)}"
    # Model variance allowed: the other hits may differ, but neither mode reaches a foreign file.
    _assert_within(direct_calls + planned_calls, set(FILES), "hits outside the selected space")


async def test_tc002_model_tags_limit_hits(world):
    """TC-UKS-002 / AC-12, AC-17: when the model passes tags, every hit carries them (soft: model-dependent)."""
    _, events = await _ask(world, world.ua, Q_MODEL_TAGS, task_mode=True)
    calls = _searches(events)
    _assert_searched(calls, events, "planned")

    tagged = [(call, _model_tag_filter(call.params)) for call in calls]
    tagged = [(call, flt) for call, flt in tagged if flt is not None]
    if not tagged:
        pytest.xfail(f"model {MODEL} passed no tags to {TOOL} (design: depends on the model); {_describe(calls)}")
    for call, (tags, mode) in tagged:
        for title in call.titles:
            role = _role(title)
            assert role is not None, f"unexpected file {title}"
            carried = set(FILES[role][0])
            ok = set(tags) <= carried if mode == "ALL" else bool(set(tags) & carried)
            assert ok, f"{title} (tags {carried}) does not match {mode} {tags}; call: {_describe([call])}"


async def test_tc003_pinned_tag_limits_deep_research(world):
    """TC-UKS-003 / AC-15, AC-04: with 财务 pinned, deep research hits only F-finance or F-both."""
    _, events = await _ask(world, world.ua, Q_POLICY, task_mode=True, pinned=TAG_FINANCE)
    calls = _searches(events)
    _assert_searched(calls, events, "planned, pinned 财务")
    assert events[-1]["type"] == "run_finished", events[-1]
    _assert_within(calls, {"finance", "both"}, "pinned tag 财务 was not applied")


async def test_tc008_unviewable_file_never_returned(world):
    """TC-UKS-008 / AC-02, AC-23: F-hidden reaches U-A (allowed) but never U-B, in either mode."""
    _, allowed = await _ask(world, world.ua, Q_HIDDEN)
    allowed_calls = _searches(allowed)
    _assert_searched(allowed_calls, allowed, "U-A direct")
    assert "hidden" in _roles(allowed_calls), f"U-A should reach F-hidden: {_describe(allowed_calls)}"

    for task_mode in (False, True):
        _, events = await _ask(world, world.ub, Q_HIDDEN, task_mode=task_mode)
        calls = _searches(events)
        mode = "planned" if task_mode else "direct"
        _assert_searched(calls, events, f"U-B {mode}")
        assert "hidden" not in _roles(calls), f"U-B ({mode}) got F-hidden: {_describe(calls)}"


async def test_tc010_rerank_configured_marks_summary(world, root_rerank):
    """TC-UKS-010 / AC-18, AC-19, AC-22: with a rerank model set, every call with hits says reranked=true."""
    _, events = await _ask(world, world.ua, Q_POLICY)
    calls = _searches(events)
    _assert_searched(calls, events, "direct, rerank on")
    with_hits = [c for c in calls if c.summary and c.summary.get("matched", 0) > 0]
    assert with_hits, f"no call matched any chunk: {_describe(calls)}"
    assert all(c.summary["reranked"] is True for c in with_hits), _describe(with_hits)
    assert "policy" in _roles(with_hits)


async def test_tc013_child_tenant_never_uses_root_rerank(world, root_rerank):
    """TC-UKS-013 / AC-26: the root has a rerank model; a child-tenant user without one gets reranked=false."""
    if not CHILD_USER or not CHILD_PASSWORD:
        pytest.skip("E2E_F002_CHILD_USER / E2E_F002_CHILD_PASSWORD are not set")
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        env = await _ok(client, "GET", "/env", {})
        if not env.get("multi_tenant_enabled"):
            pytest.skip("multi-tenant is disabled on this deployment")
        token = await get_user_token(client, CHILD_USER, CHILD_PASSWORD)
        child = auth_headers(token)
        info = await _ok(client, "GET", "/user/info", child)
        if str(info.get("leaf_tenant_id")) in ("None", TENANT):
            pytest.skip(f"{CHILD_USER} is not in a child tenant (leaf_tenant_id={info.get('leaf_tenant_id')})")
        setting = await _ok(client, "GET", "/llm/knowledge", child)
        if setting["data"].get("rerank_model_id") and not setting.get("inherited_from_root"):
            pytest.skip("the child tenant has its own rerank model; TC-UKS-013 needs it empty")

        name = f"{PREFIX}child-space"
        page = await _ok(client, "GET", "/knowledge/space/list", child, params={"keyword": PREFIX, "page_size": 200})
        for space in page.get("data") or []:
            if space["name"] == name:
                await _ok(client, "DELETE", f"/knowledge/space/{space['id']}", child)
        space_id = int(
            (
                await _ok(
                    client,
                    "POST",
                    "/knowledge/space",
                    child,
                    json={"name": name, "auth_type": "private", "auto_tag_enabled": False},
                )
            )["id"]
        )
        conversation_id = None
        try:
            file_id = await _upload(client, child, space_id, "policy")
            await _wait_parsed(client, child, space_id, [file_id])
            sent = await _send(client, token, Q_POLICY, space_id=space_id, model=CHILD_MODEL)
            conversation_id = sent["conversation_id"]
            events = await _read_events(client, token, conversation_id)
        finally:
            if conversation_id:
                await _stop_and_delete(client, token, conversation_id)
            await client.delete(f"{API_BASE}/knowledge/space/{space_id}", headers=child)

    calls = _searches(events)
    _assert_searched(calls, events, "child-tenant direct")
    with_hits = [c for c in calls if c.summary and c.summary.get("matched", 0) > 0]
    assert with_hits, f"no call matched any chunk: {_describe(calls)}"
    assert all(c.summary["reranked"] is False for c in with_hits), _describe(with_hits)


async def test_tc014_pinned_tag_survives_ask_user_resume(world):
    """TC-UKS-014 / AC-04: deep research asks, is answered, resumes, and still hits only 财务 files."""
    user = world.ua
    async with httpx.AsyncClient(timeout=120.0, trust_env=False) as client:
        sent = await _send(
            client,
            user.token,
            Q_CLARIFY,
            space_id=world.space_id,
            pinned_tag_id=world.tag_ids[TAG_FINANCE],
            task_mode=True,
        )
        conversation_id = sent["conversation_id"]
        world.conversations.append((user.token, conversation_id))
        before = await _read_events(client, user.token, conversation_id, stop_on_ask=True)
        if before[-1]["type"] != "ask_user":
            _assert_within(_searches(before), {"finance", "both"}, "pinned tag 财务 was not applied")
            pytest.skip(f"model {MODEL} finished without ask_user; the resume path was not exercised")

        rows = await _ok(client, "GET", f"/workstation/messages/{conversation_id}", auth_headers(user.token))
        version_ids = [
            v for r in rows if (v := r.get("linsightSessionVersionId") or r.get("linsight_session_version_id"))
        ]
        assert version_ids, f"no deep research row in the conversation: {rows}"
        version_id = version_ids[-1]
        # A session-level question is answered with the version id as its task id, as the client does.
        await _ok(
            client,
            "POST",
            "/linsight/workbench/user-input",
            auth_headers(user.token),
            json={
                "session_version_id": version_id,
                "linsight_execute_task_id": version_id,
                "input_content": A_CLARIFY,
                "files": [],
            },
        )
        after = await _read_events(client, user.token, conversation_id, last_event_id=before[-1]["id"])

    assert "ask_user_answered" in [e["type"] for e in after], [e["type"] for e in after][:40]
    assert after[-1]["type"] == "run_finished", after[-1]
    _assert_within(_searches(before), {"finance", "both"}, "pinned tag 财务 was not applied before the question")
    resumed = _searches(after)
    if not resumed:
        pytest.skip(f"model {MODEL} did not search after the resume; nothing to check")
    _assert_within(resumed, {"finance", "both"}, "pinned tag 财务 was lost on resume")
