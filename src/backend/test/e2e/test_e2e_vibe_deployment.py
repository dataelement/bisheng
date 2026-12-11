"""F003 internal HTTP/SQL integration; no running cluster or host tools required.

Reuses the existing signed runtime client and isolated native SQLite fixtures.
This covers the control API boundary, not actual Docker builds or browser QA.
"""

import pytest

from test.app_runtime.test_runtime_delivery_api import runtime_api as runtime_api
from test.app_runtime.test_runtime_delivery_repository import runtime_repo as runtime_repo

pytestmark = pytest.mark.e2e


async def test_ac01_ac02_signed_runtime_without_host_proofs(runtime_api, runtime_repo):
    """AC-01/02/03: heartbeat and existing routing work without a report; roles remain enforced."""
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeRoute
    from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport

    assert await runtime_repo.get(RuntimeHostIsolationReport, "node-a") is None
    heartbeat = {
        "engine_id": "engine-a",
        "platform": "linux/arm64",
        "memory_budget_mb": 1024,
        "cpu_budget_millicores": 2000,
        "capabilities": {"execution_trust_model": "trusted-code"},
    }
    response = await runtime_api("POST", "/nodes/heartbeat", json=heartbeat)
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    plan = await runtime_api("GET", "/nodes/plan")
    assert plan.status_code == 200
    assert plan.json()["node"]["status"] == "ready"
    candidate = await runtime_api.create(
        {
            "idempotency_key": "e2e-vds-prepare",
            "app_id": "e2e-vds-app",
            "kind": "prepare",
            "node_id": "node-a",
            "generation": 1,
            "owner_epoch": 1,
        }
    )
    operation = await runtime_api("GET", f"/operations/{candidate['operation_id']}")
    assert operation.status_code == 200
    await runtime_repo.save(
        RuntimeRoute(
            tenant_id=1,
            app_id="e2e-vds-app",
            route_key="app:e2e-vds-app",
            version_id="approved-old",
            node_id="node-a",
            exec_ref="existing",
            generation=1,
            owner_epoch=1,
            status="serving",
            target={"host": "172.30.0.10", "port": 8080},
        )
    )
    allowed = await runtime_api("GET", "/routes/apps/e2e-vds-app", role="entry")
    assert allowed.status_code == 200
    assert allowed.json()["decision"] == "allow"
    assert allowed.json()["version_id"] == "approved-old"
    denied = await runtime_api("GET", "/routes/apps/e2e-vds-app", role="manager")
    assert denied.status_code == 403
    assert await runtime_repo.get(RuntimeHostIsolationReport, "node-a") is None
