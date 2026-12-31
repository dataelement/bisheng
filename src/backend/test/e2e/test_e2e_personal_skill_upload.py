"""Local ASGI regression: role edits take effect on the next request with the same token."""

from unittest.mock import AsyncMock, Mock

from httpx import ASGITransport, AsyncClient

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models.user_role import UserRole
from bisheng.role.api.endpoints.role_access import router as role_router
from bisheng.user.domain.services.auth import AuthJwt
from test.e2e.helpers.api import assert_resp_200, assert_resp_error
from test.e2e.helpers.auth import auth_headers
from test.fixtures.managed_tenant import managed_db as managed_db
from test.linsight.test_personal_skill_api import BASE, _md
from test.linsight.test_personal_skill_api import api as api
from test.role.test_effective_roles import policy_db as policy_db
from test.user.test_managed_tenant_policy import ordinary_policy as ordinary_policy


async def test_role_change_controls_upload_with_existing_session(ordinary_policy, api, monkeypatch):
    """AC-04, AC-05, AC-06, AC-08: save, revoke after validation, then regrant to the same user."""
    # Fresh per-test SQLite databases and an in-memory object store; no shared tenants or cleanup jobs.
    db = ordinary_policy
    with bypass_tenant_filter(), db.sync_sessions() as session:
        session.add(UserRole(user_id=78, tenant_id=1, role_id=1))
        session.commit()
    monkeypatch.setattr("bisheng.database.models.role.get_async_db_session", db.sessions)
    monkeypatch.setattr("bisheng.role.domain.repositories.role_definition_repository.get_async_db_session", db.sessions)
    monkeypatch.setattr("bisheng.role.domain.services.role_service.AuditLogService.record", Mock())
    monkeypatch.setattr("bisheng.user.domain.services.auth.record_authenticated_activity", AsyncMock())
    monkeypatch.setattr("test.linsight.test_personal_skill_api.TENANT", 2)
    app = api.anonymous.app  # No login override: run the real role resolver for both identities.
    app.include_router(role_router, prefix="/api/v1")
    # Test cookie authentication offline; no live platform session service.
    monkeypatch.setattr("bisheng.user.domain.services.auth.settings.platform_auth.reject_legacy_web_tokens", False)
    jwt = AuthJwt()
    admin = auth_headers(jwt.create_access_token({"user_id": 78, "user_name": "e2e-sku-admin", "tenant_id": 1}))
    member = auth_headers(jwt.create_access_token({"user_id": 77, "user_name": "e2e-sku-member", "tenant_id": 2}))
    menu = "/api/v1/roles/3/menu"
    upload = f"{BASE}/personal"
    parents = ["workstation", "home", "capabilities"]
    enabled = [*parents, "upload_personal_skill"]
    files = {"file": ("e2e-sku-demo.md", _md("e2e-sku-demo"), "text/markdown")}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for selection in (enabled, parents, enabled):
            assert_resp_200(await client.post(menu, headers=admin, json={"menu_ids": selection}))
            assert set(assert_resp_200(await client.get(menu, headers=admin))) == set(selection)
            if selection == parents:
                rejected = await client.post(upload, headers=member, files=files, data={"import_id": "e2e-sku-1"})
                assert_resp_error(rejected, 11054)
                assert assert_resp_200(await client.get(f"{upload}/usage", headers=member))["count"] == 0
            else:
                assert_resp_200(await client.post(f"{upload}/check", headers=member, files=files))
        saved = assert_resp_200(await client.post(upload, headers=member, files=files, data={"import_id": "e2e-sku-1"}))
        assert assert_resp_200(await client.get(f"{upload}/{saved['id']}", headers=member))["name"] == "e2e-sku-demo"
        assert_resp_200(await client.delete(f"{upload}/{saved['id']}", headers=member))
