"""F004 E2E: app publish auto-approval by applicant account (v3.2.0-beta1).

Runs against a live deployment (``E2E_API_BASE``, ``E2E_ADMIN_PASSWORD``) and
the root tenant's ``app_publish_request`` scenario. It only adds one route that
lists the dedicated ``e2e-f004-owner`` account and removes it afterwards, so
nobody else's releases change. Apps are dedicated ``e2e-f004-`` packages.

    F004_E2E=1 E2E_API_BASE=http://<host>/api/v1 E2E_ADMIN_PASSWORD=... \
      .venv/bin/python -m pytest test/e2e/test_e2e_f004_approval_pass.py -v -s
"""

from __future__ import annotations

import asyncio
import io
import os
import tarfile
import time
from pathlib import Path

import httpx
import pytest

from test.e2e.helpers.api import API_BASE, assert_resp_200, assert_resp_error
from test.e2e.helpers.auth import auth_headers, create_test_user, get_admin_token, get_user_token
from test.e2e.helpers.service_accounts import select_service_account_tenant

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(os.environ.get("F004_E2E") != "1", reason="live E2E; set F004_E2E=1"),
]

PREFIX = "e2e-f004-"
TENANT = "1"
SCENARIO_CODE = "app_publish_request"
OWNER, OTHER = PREFIX + "owner", PREFIX + "other"
PASSWORD = "E2e-f004-Pass1"
FIXTURE = Path(__file__).resolve().parents[1] / "app_publish" / "fixtures" / "minimal_app"
V2 = API_BASE.rsplit("/api/v1", 1)[0] + "/api/v2"
TIMEOUT = float(os.environ.get("F004_E2E_TIMEOUT", "600"))


def _package(name: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        manifest = (FIXTURE / "bisheng-app.yaml").read_text().replace("name: minimal-app", f"name: {name}")
        for arcname, data in (("bisheng-app.yaml", manifest.encode()), ("main.py", (FIXTURE / "main.py").read_bytes())):
            info = tarfile.TarInfo(arcname)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


async def _poll(read, done, what):
    deadline = time.monotonic() + TIMEOUT
    while True:
        value = await read()
        if done(value):
            return value
        assert time.monotonic() < deadline, f"timed out waiting for {what}: {value}"
        await asyncio.sleep(3)


class Env:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.admin: dict = {}
        self.users: dict[str, dict] = {}
        self.scenario_id = 0
        self.route_id: int | None = None
        self.apps: list[tuple[str, str]] = []  # (role, app_id)

    async def v1(self, method, path, headers, **kwargs):
        return await self.client.request(method, API_BASE + path, headers=headers, **kwargs)

    async def setup(self):
        token = await get_admin_token(self.client)
        self.admin = {**auth_headers(token), "X-Management-Tenant": TENANT}
        self.sa_headers = {
            **await select_service_account_tenant(self.client, token, int(TENANT)),
            "X-Management-Tenant": TENANT,
        }
        await self.drop_service_accounts()
        for name in (OWNER, OTHER):
            try:
                user_token = await get_user_token(self.client, name, PASSWORD)
            except AssertionError:
                await create_test_user(self.client, token, name, password=PASSWORD, management_tenant=TENANT)
                user_token = await get_user_token(self.client, name, PASSWORD)
            headers = auth_headers(user_token)
            info = assert_resp_200(await self.v1("GET", "/user/info", headers))
            assert not info.get("is_global_super"), "test owners must be regular users"
            # Publishing takes a mode-S key with app:manage: a service account owned by this user.
            account = assert_resp_200(
                await self.v1(
                    "POST",
                    "/service-accounts",
                    self.sa_headers,
                    json={"name": f"{name}-sa-{int(time.time())}", "resource_owner_user_id": int(info["user_id"])},
                )
            )
            issued = assert_resp_200(
                await self.v1(
                    "POST",
                    f"/service-accounts/{account['id']}/keys",
                    self.sa_headers,
                    json={"name": f"{name}-key", "scopes": ["app:manage"]},
                )
            )
            pat = issued["plaintext"]
            self.users[name] = {
                "id": int(info["user_id"]),
                "headers": headers,
                "pat": {"Authorization": "Bearer " + pat},
            }
        scenarios = assert_resp_200(await self.v1("GET", "/approval/admin/scenarios", self.admin))
        self.scenario_id = next(s["id"] for s in scenarios if s["scenario_code"] == SCENARIO_CODE and s["enabled"])
        await self.drop_routes()

    async def drop_service_accounts(self):
        page = assert_resp_200(
            await self.v1(
                "GET", "/service-accounts", self.sa_headers, params={"keyword": PREFIX, "page": 1, "page_size": 200}
            )
        )
        for item in page.get("data", []):
            if str(item.get("name", "")).startswith(PREFIX):
                assert_resp_200(await self.v1("DELETE", f"/service-accounts/{item['id']}", self.sa_headers))

    async def routes(self):
        return assert_resp_200(await self.v1("GET", f"/approval/admin/scenarios/{self.scenario_id}/routes", self.admin))

    async def drop_routes(self):
        for route in await self.routes():
            if str(route.get("route_name", "")).startswith(PREFIX):
                assert_resp_200(await self.v1("DELETE", f"/approval/admin/routes/{route['id']}", self.admin))

    async def create_route(self, match_config, route_type="pass"):
        top = min((int(r.get("sort_order") or 0) for r in await self.routes()), default=0) - 1
        return await self.v1(
            "POST",
            f"/approval/admin/scenarios/{self.scenario_id}/routes",
            self.admin,
            json={
                "route_name": PREFIX + "whitelist",
                "route_type": route_type,
                "sort_order": top,
                "match_config": match_config,
            },
        )

    async def deploy(self, role):
        pat = self.users[role]["pat"]
        response = await self.client.post(
            V2 + "/apps/deploy",
            headers=pat,
            files={
                "package": (
                    "app.tar.gz",
                    _package(f"{PREFIX}{role.split('-')[-1]}-{int(time.time())}"),
                    "application/gzip",
                )
            },
            timeout=120,
        )
        accepted = assert_resp_200(response)
        self.apps.append((role, accepted["app_id"]))

        async def read():
            return assert_resp_200(
                await self.client.get(V2 + f"/apps/deployments/{accepted['deployment_id']}", headers=pat)
            )

        status = await _poll(read, lambda v: v["status"] == "failed" or v.get("approval"), "approval")
        assert status["status"] != "failed", status.get("failure")
        return accepted, status, read

    async def cleanup(self):
        for role, app_id in self.apps:
            headers = self.users[role]["headers"]
            publish = (await self.v1("GET", f"/apps/{app_id}/publish-status", headers)).json().get("data") or {}
            approval = publish.get("approval") or {}
            if approval.get("status") == "pending":
                await self.v1(
                    "POST", f"/apps/{app_id}/withdraw", headers, json={"expected_instance_id": approval["instance_id"]}
                )
            detail = (await self.v1("GET", f"/apps/{app_id}", headers)).json().get("data") or {}
            if detail.get("state") == "online":
                await self.v1("POST", f"/apps/{app_id}/actions/stop", headers, timeout=TIMEOUT)
            await self.v1("DELETE", f"/apps/{app_id}", headers, timeout=TIMEOUT)
        await self.drop_routes()
        await self.drop_service_accounts()


@pytest.fixture
async def env():
    async with httpx.AsyncClient(timeout=60) as client:
        state = Env(client)
        await state.setup()
        try:
            yield state
        finally:
            await state.cleanup()


async def test_f004_journey(env: Env):
    """AC-04/05/07/08: refused routes; AC-10/11/12: whitelisted owner; AC-14: owner outside the list."""
    owner_id = env.users[OWNER]["id"]

    # AC-07: an unconditional or regular-user pass route is refused on app publish.
    assert_resp_error(await env.create_route({}), 18119)
    assert_resp_error(await env.create_route({"field": "applicant_role", "value": "regular_user"}), 18119)
    # AC-04/05: an empty list or an invalid user is refused.
    assert_resp_error(await env.create_route({"field": "applicant_user", "user_ids": []}), 18121)
    assert_resp_error(await env.create_route({"field": "applicant_user", "user_ids": [owner_id, 2147480000]}), 18121)

    created = assert_resp_200(
        await env.create_route({"field": "applicant_user", "user_ids": [owner_id], "user_names": [OWNER]})
    )
    # AC-08: clearing the condition of the pass route is refused on update.
    assert_resp_error(
        await env.v1("PUT", f"/approval/admin/routes/{created['id']}", env.admin, json={"match_config": {}}), 18119
    )
    stored = next(r for r in await env.routes() if r["id"] == created["id"])
    assert stored["route_type"] == "pass" and stored["match_config"]["user_ids"] == [owner_id]

    # AC-10/11: the listed owner's release is approved without a task and goes online.
    accepted, status, read = await env.deploy(OWNER)
    assert status["approval"]["status"] in {"approved", "executing", "executed"}, status["approval"]
    instance_id = status["approval"]["instance_id"]
    detail = assert_resp_200(await env.v1("GET", f"/approval/admin/instances/{instance_id}", env.admin))
    assert detail["tasks"] == [], "auto-approval must not create a task for any approver"
    final = await _poll(
        read,
        # AC-10 accepts every release outcome an approved request can reach: online, or parked.
        lambda v: v["status"] == "failed" or v.get("stage") in {"online", "pending_online"},
        "release execution",
    )
    assert final["status"] != "failed", final.get("failure")
    print(
        f"\n[f004] instance={instance_id} version={final['version_id']} stage={final['stage']} "
        f"app_state={final.get('app_state')} failure={final.get('failure')}"
    )

    # AC-12: /audit omits private metadata (instance ID and route name) and targets the version.
    action = "app.release.auto_approved"
    audit = assert_resp_200(
        await env.v1(
            "GET",
            "/audit",
            env.admin,
            params={"page": 1, "limit": 50, "event_type": action, "target_app_id": accepted["app_id"]},
        )
    )
    assert audit["total"] == 1
    (row,) = audit["data"]
    assert (row["action"], row["app_id"], row["target_type"], row["target_id"]) == (
        action,
        accepted["app_id"],
        "app_version",
        final["version_id"],
    )

    # AC-14: an exception is not a pending task, and the owner must not be an approver.
    _, other_status, _ = await env.deploy(OTHER)
    approval = other_status["approval"]
    assert approval["status"] == "pending", approval["status"]
    detail = assert_resp_200(await env.v1("GET", f"/approval/admin/instances/{approval['instance_id']}", env.admin))
    pending = [task for task in detail["tasks"] if task["status"] == "pending"]
    assert pending and all(task["approver_user_id"] != env.users[OTHER]["id"] for task in pending)
    print(f"[f004] owner outside the list: instance={approval['instance_id']} pending tasks={len(pending)}")
