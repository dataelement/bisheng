from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.main import handle_http_exception
from bisheng.workstation.api.endpoints import procurement_center
from bisheng.workstation.domain.services import procurement_center_access


@pytest.mark.parametrize(
    ("configured", "member_ids", "department_status", "expected"),
    [
        ("12,34", [12], "active", True),
        ("12,34", [8, 34], "active", True),
        ("12,34", [56], "active", False),
        ("12,34", [12], "archived", False),
        ("", [12], "active", False),
        ("12,bad", [12], "active", False),
        ("12,12", [12], "active", False),
    ],
)
async def test_scope(monkeypatch, configured, member_ids, department_status, expected):
    monkeypatch.setenv("BISHENG_ZHGYL_PROCUREMENT_DEPARTMENT_IDS", configured)
    monkeypatch.setattr(
        procurement_center_access.UserDepartmentDao,
        "aget_user_departments",
        AsyncMock(return_value=[SimpleNamespace(department_id=identifier) for identifier in member_ids]),
    )
    lookup = AsyncMock(
        side_effect=lambda identifiers: [SimpleNamespace(status=department_status, is_deleted=0) for _ in identifiers],
    )
    monkeypatch.setattr(procurement_center_access.DepartmentDao, "aget_by_ids", lookup)
    assert await procurement_center_access.can_access_procurement_center(28) is expected


@pytest.mark.parametrize(("allowed", "status"), [(True, 204), (False, 403)])
def test_navigation_and_proxy_use_the_same_permission(monkeypatch, allowed, status):
    app = FastAPI()
    app.add_exception_handler(HTTPException, handle_http_exception)
    app.include_router(procurement_center.router)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: UserPayload.model_construct(user_id=28)
    monkeypatch.setattr(procurement_center, "can_access_procurement_center", AsyncMock(return_value=allowed))
    client = TestClient(app)
    access = client.get("/zhgyl/procurement-center/access")
    assert access.json()["data"] == {"allowed": allowed}
    assert access.headers["cache-control"] == "no-store"
    assert client.get("/zhgyl/procurement-center/authorize").status_code == status
