"""HTTP/SQL integration for AC-07, AC-08, AC-14, AC-16, AC-20."""

from bisheng.dsh.api.endpoints.model_audit_policy import get_policy_reader, router
from test.dsh.test_department_model_audit import directory as directory
from test.dsh.test_model_audit_flow import ADMIN, BASE, LOCAL_ADMIN, USER, call, fixture


async def test_department_save_policy_and_server_collection(directory):
    """AC-07/08/10/14/16: ordinary caller cannot configure; own policy matches actual collection."""
    async with fixture() as (harness, client, objects):
        harness.app.include_router(router, prefix="/api/v1")
        harness.app.dependency_overrides[get_policy_reader] = lambda: harness.read_mode
        body = {
            "operation_id": "dept-off",
            "expected_version": 1,
            "department_changes": [{"department_id": 43, "mode": "OFF"}],
        }
        denied = await client.put(BASE + "/settings/2", headers=LOCAL_ADMIN, json=body)
        assert denied.status_code != 200 or denied.json()["status_code"] != 200
        saved = await client.put(BASE + "/settings/2", headers=ADMIN, json=body)
        assert saved.json()["data"]["version"] == 2
        page = await client.get(BASE + "/settings/departments", headers=ADMIN)
        assert page.json()["status_code"] == 200
        assert page.json()["data"]["items"][0]["department_id"] == 42
        policy = await client.get("/api/v1/dsh/model-audit/policy", headers=USER)
        assert policy.json() == {"effective_mode": "OFF"}
        assert policy.headers["cache-control"] == "no-store"
        assert (await client.get("/api/v1/dsh/model-audit/policy")).status_code == 401
        response = await call(client)
        assert response.status_code == 200
        await harness.drain()
        from bisheng.dsh.domain.repositories.model_audit_queries import DshModelAuditQueryRepository

        with harness.scope(DshModelAuditQueryRepository) as repository:
            from sqlmodel import select

            from bisheng.dsh.domain.models.model_audit_request import DshModelAuditRequest

            assert (
                repository.session.exec(
                    select(DshModelAuditRequest).where(
                        DshModelAuditRequest.request_id == response.headers["x-request-id"]
                    )
                ).first()
                is None
            )
        assert objects.data == {}


async def test_policy_read_failure_is_error(directory):
    """AC-20: cannot pretend OFF when desktop policy query is unavailable."""
    async with fixture() as (harness, client, _objects):
        harness.app.include_router(router, prefix="/api/v1")

        async def unavailable(user_id):
            raise RuntimeError("synthetic-private-database-error")

        harness.app.dependency_overrides[get_policy_reader] = lambda: unavailable
        response = await client.get("/api/v1/dsh/model-audit/policy", headers=USER)
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "private" not in response.text
