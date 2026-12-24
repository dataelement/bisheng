"""Local API E2E: real HTTP/SQL/business logic, synthetic identities and supplier.

Dedicated in-memory database is destroyed on fixture exit (setup and teardown isolation).
This does not substitute for deployed MySQL/DM8 or real authentication acceptance.
"""

from sqlmodel import SQLModel

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.tenant import Tenant
from bisheng.dsh.api.endpoints.model_audit_policy import get_policy_reader, router
from test.dsh.model_audit_fixtures import audit_session
from test.dsh.test_model_audit_feedback import PATH as FEEDBACK_PATH
from test.dsh.test_model_audit_feedback import UPDATE as FEEDBACK
from test.dsh.test_model_audit_feedback import install as install_feedback
from test.dsh.test_model_audit_flow import ADMIN, BASE, LOCAL_ADMIN, USER, call, fixture
from test.dsh.test_model_audit_title import PATH as TITLE_PATH
from test.dsh.test_model_audit_title import install as install_title
from test.e2e.helpers.api import assert_resp_200


def seed_department_audit_topology(engine):
    SQLModel.metadata.create_all(engine, tables=[Department.__table__, Tenant.__table__])
    with audit_session(engine) as session, bypass_tenant_filter():
        session.add_all(
            [
                Tenant(id=1, tenant_code="e2e-dma-root", tenant_name="e2e-dma-root", root_dept_id=10),
                Tenant(id=2, tenant_code="e2e-dma-child", tenant_name="e2e-dma-child", root_dept_id=20),
                Tenant(id=3, tenant_code="e2e-dma-other", tenant_name="e2e-dma-other", root_dept_id=50),
                Department(id=10, dept_id="e2e-dma-root", name="e2e-dma-root", tenant_id=1, path="/10/"),
                Department(
                    id=20,
                    dept_id="e2e-dma-mount",
                    name="e2e-dma-child",
                    tenant_id=1,
                    path="/10/20/",
                    parent_id=10,
                    is_tenant_root=1,
                    mounted_tenant_id=2,
                ),
                Department(
                    id=30,
                    dept_id="e2e-dma-finance",
                    name="e2e-dma-finance",
                    tenant_id=1,
                    path="/10/20/30/",
                    parent_id=20,
                ),
                Department(
                    id=31,
                    dept_id="e2e-dma-accounting",
                    name="e2e-dma-accounting",
                    tenant_id=1,
                    path="/10/20/30/31/",
                    parent_id=30,
                ),
                Department(
                    id=32,
                    dept_id="e2e-dma-salary",
                    name="e2e-dma-salary",
                    tenant_id=1,
                    path="/10/20/30/32/",
                    parent_id=30,
                ),
                Department(
                    id=40,
                    dept_id="e2e-dma-research",
                    name="e2e-dma-research",
                    tenant_id=1,
                    path="/10/20/40/",
                    parent_id=20,
                ),
                Department(
                    id=50,
                    dept_id="e2e-dma-other-mount",
                    name="e2e-dma-other",
                    tenant_id=1,
                    path="/10/50/",
                    parent_id=10,
                    is_tenant_root=1,
                    mounted_tenant_id=3,
                ),
                UserDepartment(id=1, user_id=20, department_id=31, is_primary=1),
                UserDepartment(id=2, user_id=20, department_id=40, is_primary=0),
            ]
        )
        session.commit()


async def test_department_collection_and_auxiliary_writes_follow_real_primary_topology():
    """AC-02/03/05/07/08/09/10/11/14/16/17: full policy-to-collection path."""
    async with fixture() as (harness, client, _objects):
        seed_department_audit_topology(harness.engine)
        install_title(harness)
        install_feedback(harness)
        harness.app.include_router(router, prefix="/api/v1")
        harness.app.dependency_overrides[get_policy_reader] = lambda: harness.read_mode
        page = assert_resp_200(await client.get(BASE + "/settings/departments", headers=ADMIN))
        assert [row["department_id"] for row in page["items"]] == [30, 40]
        saved = assert_resp_200(
            await client.put(
                BASE + "/settings/2",
                headers=ADMIN,
                json={
                    "operation_id": "e2e-dma-finance",
                    "expected_version": 1,
                    "department_changes": [
                        {"department_id": 30, "mode": "METADATA"},
                        {"department_id": 32, "mode": "OFF"},
                    ],
                },
            )
        )
        assert saved["version"] == 2
        policy = await client.get("/api/v1/dsh/model-audit/policy", headers=USER)
        assert policy.json() == {"effective_mode": "METADATA"}
        response = await call(client, audit_context={"conversation_id": "e2e-dma-main"})
        assert response.status_code == 200
        await harness.drain()
        detail = assert_resp_200(
            await client.get(BASE + "/requests/" + response.headers["x-request-id"], headers=ADMIN)
        )
        assert detail["effective_mode"] == "METADATA" and detail["content_status"] == "NOT_CAPTURED"
        title = {"conversation_id": "e2e-dma-main", "title": "e2e-dma-title", "title_event_seq": 1}
        assert (await client.post(TITLE_PATH, headers=USER, json=title)).json()["status"] == "UPDATED"
        assert_resp_200(
            await client.put(
                BASE + "/settings/2",
                headers=ADMIN,
                json={
                    "operation_id": "e2e-dma-off",
                    "expected_version": 2,
                    "department_changes": [{"department_id": 31, "mode": "OFF"}],
                },
            )
        )
        assert (await client.get("/api/v1/dsh/model-audit/policy", headers=USER)).json() == {"effective_mode": "OFF"}
        assert (await client.post(TITLE_PATH, headers=USER, json={**title, "title_event_seq": 2})).json()[
            "status"
        ] == "DISABLED"
        assert (
            await client.post(FEEDBACK_PATH, headers=USER, json={**FEEDBACK, "conversation_id": "e2e-dma-main"})
        ).json()["status"] == "DISABLED"
        bad = await client.put(
            BASE + "/settings/2",
            headers=ADMIN,
            json={
                "operation_id": "e2e-dma-cross-tenant",
                "expected_version": 3,
                "department_changes": [{"department_id": 30, "mode": "OFF"}, {"department_id": 50, "mode": "OFF"}],
            },
        )
        assert bad.json()["status_code"] == 26131
        unchanged = assert_resp_200(await client.get(BASE + "/settings", headers=ADMIN))
        assert unchanged["version"] == 3
        denied = await client.put(
            BASE + "/settings/2",
            headers=LOCAL_ADMIN,
            json={
                "operation_id": "e2e-dma-denied",
                "expected_version": 3,
                "mode": "OFF",
            },
        )
        assert denied.json()["status_code"] == 19000
        unauthorized = await client.get(BASE + "/settings/departments", headers=USER)
        assert unauthorized.status_code == 403
