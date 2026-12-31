"""F006 end-to-end: usage modes of tools and skills, the user's switch, and the Open API.

Runs against a deployed backend (``E2E_API_BASE``) whose tenants finished the upgrade
migration (WS-038). Needs:
  E2E_ADMIN_PASSWORD              super admin password
  E2E_F006_USER / _PASSWORD       a dedicated non-admin user of the root tenant with use permission
                                  for the calculator group
  E2E_F006_OPEN_API_KEY           optional: an Open API key (服务账号密钥) with scopes chat:invoke and
                                  delegate, whose delegate scope includes that user. The requests act
                                  on behalf of the user. A personal access token is fixed to
                                  knowledge:read, so it cannot call these routes.
  E2E_F006_FORBIDDEN_SKILL        optional: an enterprise skill name the user has no use permission for
  E2E_F006_SPACE_ID               optional: a knowledge space the user can read (desktop retrieval)
  E2E_F006_LLM=1                  optional: also send real messages (slow, uses the model)
  E2E_F006_MODEL                  optional: the model id for E2E_F006_LLM (default: the first listed)
  E2E_F006_PLAN=1                 optional: the deployment includes S3's plan_run_tools (T303)

Only two settings change: the calculator group's usage mode in the root tenant and the
user's own switch for that group (F030). The fixture writes both back, also on failure;
the user's switch is restored to its last explicit value (an API cannot delete it).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime

import httpx
import pytest

from test.e2e.helpers.api import API_BASE, assert_resp_200, assert_resp_error
from test.e2e.helpers.auth import auth_headers, get_admin_token, get_user_token

pytestmark = pytest.mark.e2e

TENANT = 1
TOOL_KEY = "calculator"
KNOWLEDGE_KEY = "bisheng_knowledge_search"
V2 = API_BASE.removesuffix("/api/v1") + "/api/v2"
LLM = pytest.mark.skipif(os.environ.get("E2E_F006_LLM") != "1", reason="set E2E_F006_LLM=1 to send real messages")
PLAN = pytest.mark.skipif(
    os.environ.get("E2E_F006_PLAN") != "1",
    reason="needs plan_run_tools (S3 T303) on the deployment; set E2E_F006_PLAN=1",
)


def _model(config: dict) -> str:
    """E2E_F006_MODEL picks a working model; otherwise the first one the config lists."""
    return os.environ.get("E2E_F006_MODEL") or str((config.get("models") or [{}])[0].get("id"))


def _group_of(groups: list[dict], tool_key: str) -> dict | None:
    for group in groups or []:
        if any(child.get("tool_key") == tool_key for child in group.get("children") or []):
            return group
    return None


class Env:
    def __init__(self, client: httpx.AsyncClient, admin: dict, user: dict, user_id: int):
        self.client, self.admin, self.user, self.user_id = client, admin, user, user_id

    async def group(self) -> dict:
        rows = assert_resp_200(await self.client.get(f"{API_BASE}/tool", headers=self.admin, params={"is_preset": 1}))
        group = _group_of(rows.get("data", rows) if isinstance(rows, dict) else rows, TOOL_KEY)
        if group is None:
            pytest.skip(f"no preset group with {TOOL_KEY}")
        return group

    async def set_mode(self, mode: str, headers: dict | None = None) -> httpx.Response:
        group = await self.group()
        return await self.client.patch(
            f"{API_BASE}/tool/{group['id']}/usage-mode", headers=headers or self.admin, json={"usage_mode": mode}
        )

    async def row(self) -> dict | None:
        """The user's capability-center row of the calculator, or None when it is not listed."""
        caps = assert_resp_200(await self.client.get(f"{API_BASE}/dsh/capabilities", headers=self.user))
        assert caps["usage_modes_migrating"] is False, "run after the upgrade migration finished (WS-038)"
        return next(
            (row for row in caps["items"] if any(tool["tool_key"] == TOOL_KEY for tool in row.get("tools") or [])), None
        )

    async def switch(self, enabled: bool) -> None:
        row = await self.row()
        assert row is not None, "the calculator must be listed to switch it"
        resp = await self.client.put(
            f"{API_BASE}/dsh/capabilities/{row['resource_id']}/availability",
            headers=self.user,
            json={"enabled": enabled, "scope": "group"},
        )
        assert_resp_200(resp)

    async def in_composer(self) -> bool:
        config = assert_resp_200(await self.client.get(f"{API_BASE}/workstation/config", headers=self.user))
        return _group_of(config.get("tools"), TOOL_KEY) is not None


@pytest.fixture
async def env():
    name, password = os.environ.get("E2E_F006_USER"), os.environ.get("E2E_F006_USER_PASSWORD")
    if not name or not password:
        pytest.skip("E2E_F006_USER / E2E_F006_USER_PASSWORD (a non-admin root-tenant user) are required")
    async with httpx.AsyncClient(timeout=600, trust_env=False) as client:
        admin = auth_headers(await get_admin_token(client))
        assert_resp_200(await client.post(f"{API_BASE}/admin/tenant-scope", headers=admin, json={"tenant_id": TENANT}))
        admin["X-Management-Tenant"] = str(TENANT)
        user = auth_headers(await get_user_token(client, name, password))
        info = assert_resp_200(await client.get(f"{API_BASE}/user/info", headers=user))
        state = Env(client, admin, user, int(info["user_id"]))
        mode_before = (await state.group())["usage_mode"]
        row_before = await state.row()
        try:
            yield state
        finally:
            assert_resp_200(await state.set_mode(mode_before))
            # availability_explicit only says a record exists (design §618); its value is the
            # row's availability_enabled. A missing record cannot be restored through the API.
            if (row_before or {}).get("availability_explicit") and (await state.row()) is not None:
                await state.switch(row_before["availability_enabled"])


# -- admin settings (AC-01, AC-04) --------------------------------------------------------------


async def test_usage_mode_is_saved_and_read_back(env):
    for mode, flags in (("auto", (0, 1)), ("default", (1, 0)), ("optional", (0, 0))):
        saved = assert_resp_200(await env.set_mode(mode))
        assert (saved["usage_mode"], saved["default_checked"], saved["auto_enabled"]) == (mode, *flags)
        group = await env.group()
        assert (group["usage_mode"], group["usage_mode_editable"]) == (mode, True)


async def test_a_normal_user_cannot_change_a_usage_mode(env):
    before = (await env.group())["usage_mode"]
    assert_resp_error(await env.set_mode("auto", headers=env.user), 19801)
    assert (await env.group())["usage_mode"] == before


# -- user side: TC-CAP-036 / 037 / 041 / 043 / 044 -----------------------------------------------


async def test_tc036_ac16_an_optional_tool_starts_off(env):
    """Needs a user who never switched the calculator; otherwise the explicit state wins (AC-23)."""
    assert_resp_200(await env.set_mode("optional"))
    row = await env.row()
    if row["availability_explicit"]:
        pytest.skip("the user already switched the calculator; TC-036 needs a user who never did")
    assert row["availability_enabled"] is False and not await env.in_composer()


async def test_tc037_tc041_ac17_ac21_default_shows_on_until_the_user_switches(env):
    assert_resp_200(await env.set_mode("default"))
    row = await env.row()
    if not row["availability_explicit"]:
        assert row["availability_enabled"] is True and await env.in_composer()

    await env.switch(False)
    row = await env.row()
    # The next read already has the change: no reload or cache step in between (AC-21).
    assert (row["availability_enabled"], row["availability_explicit"]) == (False, True)
    assert not await env.in_composer()

    await env.switch(True)
    row = await env.row()
    assert (row["availability_enabled"], row["availability_explicit"]) == (True, True)
    assert await env.in_composer()


async def test_tc043_ac18_ac23_auto_hides_and_back_to_optional_keeps_the_switch(env):
    assert_resp_200(await env.set_mode("optional"))
    await env.switch(False)

    assert_resp_200(await env.set_mode("auto"))
    assert await env.row() is None and not await env.in_composer()

    assert_resp_200(await env.set_mode("optional"))
    row = await env.row()
    assert (row["availability_enabled"], row["availability_explicit"]) == (False, True)


async def test_tc044_ac24_default_keeps_an_explicit_off(env):
    assert_resp_200(await env.set_mode("optional"))
    await env.switch(False)
    assert_resp_200(await env.set_mode("default"))
    assert (await env.row())["availability_enabled"] is False

    await env.switch(True)
    assert_resp_200(await env.set_mode("optional"))
    assert (await env.row())["availability_enabled"] is True


async def test_ac49_the_capability_center_never_lists_knowledge_retrieval(env):
    caps = assert_resp_200(await env.client.get(f"{API_BASE}/dsh/capabilities", headers=env.user))
    assert all(tool["tool_key"] != KNOWLEDGE_KEY for row in caps["items"] for tool in row.get("tools") or [])


# -- desktop knowledge retrieval: TC-CAP-078 (AC-49) ---------------------------------------------


async def test_tc078_ac49_desktop_retrieval_needs_only_use_permission(env):
    space_id = os.environ.get("E2E_F006_SPACE_ID")
    if not space_id:
        pytest.skip("E2E_F006_SPACE_ID is required")
    resp = await env.client.post(
        f"{API_BASE}/knowledge/space/retrieve",
        headers=env.user,
        json={"query": "测试", "space_ids": [int(space_id)]},
    )
    assert isinstance(assert_resp_200(resp)["chunks"], list)


# -- Open API: TC-CAP-074 / 075 / 076 / 077 (AC-46 to AC-48) ------------------------------------


@pytest.fixture
def open_api(env):
    key = os.environ.get("E2E_F006_OPEN_API_KEY")
    if not key:
        pytest.skip("E2E_F006_OPEN_API_KEY (chat:invoke + delegate, delegating to E2E_F006_USER) is required")
    return {"Authorization": f"Bearer {key}", "X-On-Behalf-Of": str(env.user_id)}


async def test_tc077_ac48_open_api_lists_every_permitted_group_with_its_mode(env, open_api):
    assert_resp_200(await env.set_mode("optional"))
    await env.switch(False)
    for params in ({}, {"run_mode": "task"}):
        config = assert_resp_200(await env.client.get(f"{V2}/workstation/config", headers=open_api, params=params))
        groups = config["tools"]
        calculator = _group_of(groups, TOOL_KEY)
        assert calculator is not None and calculator["usage_mode"] == "optional"
        assert _group_of(groups, KNOWLEDGE_KEY) is None
        assert all(group.get("usage_mode") in ("optional", "default", "auto") for group in groups)


async def test_tc075_ac46_a_task_without_skill_permission_is_rejected(env, open_api):
    skill = os.environ.get("E2E_F006_FORBIDDEN_SKILL")
    if not skill:
        pytest.skip("E2E_F006_FORBIDDEN_SKILL is required")
    body = {"run_mode": "task", "execution": "async", "text": "e2e", "model": await _task_model(env, open_api)}
    resp = await env.client.post(
        f"{V2}/workstation/chat/completions", headers=open_api, json={**body, "skills": [skill]}
    )
    assert_resp_error(resp, 26067)


async def _task_model(env, open_api) -> str:
    config = assert_resp_200(
        await env.client.get(f"{V2}/workstation/config", headers=open_api, params={"run_mode": "task"})
    )
    models = config.get("models") or []
    if not models:
        pytest.skip("no task model configured")
    return str(models[0].get("id"))


async def _open_daily(env, open_api, tools: list[dict]) -> list[dict]:
    config = assert_resp_200(await env.client.get(f"{V2}/workstation/config", headers=open_api))
    body = {
        "model": _model(config),
        "clientTimestamp": datetime.now(UTC).isoformat(),
        "text": "用计算器算 123 乘以 456，只回答结果",  # noqa: RUF001
        "tools": tools,
    }
    events = []
    async with env.client.stream("POST", f"{V2}/workstation/chat/completions", headers=open_api, json=body) as resp:
        assert resp.status_code == 200, await resp.aread()
        async for line in resp.aiter_lines():
            if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                events.append(json.loads(line[5:]))
    return events


@LLM
async def test_tc074_ac46_open_api_ignores_the_users_switch(env, open_api):
    """TC-CAP-074 step 1. Step 2 (the same call after a relay) needs a forced relay; it stays a manual case."""
    assert_resp_200(await env.set_mode("optional"))
    await env.switch(False)
    group = _group_of(
        assert_resp_200(await env.client.get(f"{V2}/workstation/config", headers=open_api))["tools"], TOOL_KEY
    )
    child = next(c for c in group["children"] if c["tool_key"] == TOOL_KEY)

    events = await _open_daily(env, open_api, [{"id": child["id"], "tool_key": TOOL_KEY, "type": "tool"}])

    assert "56088" in json.dumps(events, ensure_ascii=False), "the switched-off calculator did not run"


@LLM
@PLAN
async def test_tc076_ac47_open_api_mounts_only_what_it_passed(env, open_api):
    """Auto-enabled tools are not added and there is no search_tools (plan_run_tools, channel=open_api)."""
    assert_resp_200(await env.set_mode("auto"))
    events = await _open_daily(env, open_api, [])
    names = {(e.get("data") or {}).get("name") for e in events if e.get("type") == "tool_call"}
    assert not names & {TOOL_KEY, "search_tools", "bisheng_code_interpreter"}


@LLM
@PLAN
async def test_ac34_workbench_adds_an_auto_enabled_tool_nobody_picked(env):
    """Decision 5: the entry no longer injects it; plan_run_tools pins it for the workbench channel."""
    assert_resp_200(await env.set_mode("auto"))
    config = assert_resp_200(await env.client.get(f"{API_BASE}/workstation/config", headers=env.user))
    body = {
        "model": _model(config),
        "clientTimestamp": datetime.now(UTC).isoformat(),
        "text": "用计算器算 123 乘以 456，只回答结果",  # noqa: RUF001
        "tools": [],
    }
    sent = assert_resp_200(
        await env.client.post(
            f"{API_BASE}/workstation/chat/completions", headers={**env.user, "X-BS-Run-Protocol": "2"}, json=body
        )
    )
    events = []
    async with env.client.stream(
        "GET", f"{API_BASE}/workstation/conversations/{sent['conversation_id']}/events", headers=env.user
    ) as resp:
        async for line in resp.aiter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    assert any(e.get("type") == "tool_call" and (e.get("data") or {}).get("name") == TOOL_KEY for e in events)
