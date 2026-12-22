"""Exercise the traffic-control routes with real shared-directory storage."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from bisheng.common.dependencies.user_deps import AuthJwt, UserPayload
from bisheng.common.errcode.department import DepartmentPermissionDeniedError
from bisheng.common.request_scope import admitted_request_scope
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.department.api.endpoints import department_limit as limits
from test.department.test_management_directory_scope import directory_db as directory_db
from test.department.test_management_directory_scope import selected as selected
from test.fixtures.managed_tenant import managed_db as managed_db
from test.role.test_effective_roles import policy_db as policy_db


@pytest.fixture
async def client(directory_db, selected, monkeypatch):
    app = FastAPI()
    app.include_router(limits.router)
    app.dependency_overrides[AuthJwt] = lambda: object()
    actor = UserPayload(user_id=191, user_role=[], tenant_id=1, is_global_super=True)
    monkeypatch.setattr(UserPayload, "get_login_user", AsyncMock(return_value=actor))
    token = selected(2)
    try:
        with tenant_execution_scope(2):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                yield http, actor
    finally:
        admitted_request_scope.reset(token)


async def test_limit_admin_roundtrip_and_denied_changes(client):
    http, actor = client
    body = {"department_id": 30, "dept_limit": 20}
    assert (await http.post("/save", json=body)).json()["status_code"] == 200
    assert (await http.get("/detail/30")).json()["data"]["dept_limit"] == 20
    assert (await http.get("/resources?departmentId=30")).json()["data"]["total"] == 0

    actor.is_global_super = False
    assert (await http.get("/resources")).status_code == 403
    assert (await http.get("/detail/30")).status_code == 403
    assert (await http.get("/resources?departmentId=30")).status_code == 403
    assert (await http.post("/save", json={**body, "dept_limit": 0})).status_code == 403

    actor.is_global_super = True
    for target in (40, 10):
        with pytest.raises(DepartmentPermissionDeniedError):
            await http.get(f"/detail/{target}")
        with pytest.raises(DepartmentPermissionDeniedError):
            await http.get(f"/resources?departmentId={target}")
        with pytest.raises(DepartmentPermissionDeniedError):
            await http.post("/save", json={"department_id": target, "dept_limit": 0})

    assert (await http.get("/detail/30")).json()["data"]["dept_limit"] == 20
    await http.post("/save", json={**body, "dept_limit": 0})
    assert (await http.get("/detail/30")).json()["data"]["dept_limit"] == 0


async def test_missing_management_scope_fails_closed(client):
    http, _ = client
    token = admitted_request_scope.set(None)
    try:
        with pytest.raises(DepartmentPermissionDeniedError):
            await http.post("/save", json={"department_id": 30, "dept_limit": 1})
    finally:
        admitted_request_scope.reset(token)
