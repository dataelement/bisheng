"""F010: the hover endpoint and batched cards must agree across a real Catalog publication.

覆盖 AC: AC-02, AC-03, AC-05, AC-06, AC-09
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from bisheng.api.services.workflow import WorkFlowService
from bisheng.app_runtime.domain.services.f048_app_permission import AppPermissionRecord, F048AppPermissionAdapter
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.services.config_service import settings
from bisheng.permission.api.endpoints import decision
from bisheng.permission.application import business_authorization, relation_api
from bisheng.permission.application.resource_authorization import (
    PermissionDecisionApplication,
    ResourceAuthorizationRegistry,
)
from test.permission.test_f048_catalog_runtime import session_factory as session_factory
from test.permission.test_hosted_app_share_upgrade import _grants
from test.permission.test_hosted_app_share_upgrade import legacy as legacy
from test.permission.test_knowledge_edit_scope_upgrade import apply, decisions
from test.permission.test_knowledge_edit_scope_upgrade import request_tenant as request_tenant


async def test_card_and_permission_endpoint_follow_the_published_scope(legacy, monkeypatch):
    """AC-03: the same user and existing grants change only after publication."""
    await _grants(legacy, ("viewer", "editor", "manager", "owner"))
    user = UserPayload(user_id=7, user_name="member", user_role=[], tenant_id=101)
    monkeypatch.setattr(settings.app_runtime, "enabled", True)
    monkeypatch.setattr(relation_api, "is_tenant_admin", AsyncMock(return_value=False))

    async def batch(checks, consistency=None):
        return [await legacy.fga.check(**check, consistency=consistency) for check in checks]

    async def load_record(resource_id):
        return AppPermissionRecord(
            tenant_id=102 if resource_id == "foreign" else 101,
            resource_id=resource_id,
            owner_user_id=100,
            state="online",
            permission_version=1,
            context_version="v1",
        )

    # Bind both production paths to one SQL Catalog, resource adapter and model evaluator.
    legacy.fga.batch_check = batch
    runtime = decisions(legacy)
    registry = ResourceAuthorizationRegistry()
    adapter = F048AppPermissionAdapter(loader=SimpleNamespace(load_permission_record=load_record), permission=runtime)
    registry.register("app", adapter)
    monkeypatch.setattr(business_authorization, "get_f048_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(business_authorization, "get_f048_resource_registry", AsyncMock(return_value=registry))
    api = FastAPI()
    api.include_router(decision.router, prefix="/api/v1/permissions")
    api.dependency_overrides[UserPayload.get_login_user] = lambda: user
    api.dependency_overrides[decision.get_permission_decision_api] = lambda: PermissionDecisionApplication(
        resources=registry, permission=runtime
    )
    rows = [
        {"id": ident, "flow_type": 35, "slug": f"e2e-f010-{ident}", "app_state": "online"}
        for ident in ("1", "2", "3", "4", "foreign")
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api), base_url="http://asgi", trust_env=False
    ) as client:
        for upgraded in (False, True):
            if upgraded:
                await apply(legacy)
            await WorkFlowService.aenrich_apps_can_share(user, rows, hosted_only=True)
            for row in rows:
                allowed = upgraded and row["id"] in ("3", "4")
                assert row["can_share"] is allowed
                response = await client.post(
                    "/api/v1/permissions/check",
                    json={"resource_type": "app", "resource_id": row["id"], "action": "share"},
                )
                body = response.json()
                assert response.status_code == 200 and {"status_code", "status_message", "data"} <= body.keys()
                if row["id"] == "foreign":
                    assert body["status_code"] == 25022
                elif not upgraded:
                    assert body["status_code"] == 25001
                else:
                    assert body["status_code"] == 200 and body["data"]["allowed"] is allowed
