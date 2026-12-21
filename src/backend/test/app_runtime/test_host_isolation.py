"""Node-wide evidence is not a heartbeat. 覆盖 AC: AC-66, AC-67, AC-68, AC-69."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from test.app_runtime.test_runtime_delivery_repository import runtime_repo as runtime_repo


@pytest.fixture
async def host_env(runtime_repo, monkeypatch):
    from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport
    from bisheng.app_runtime.domain.repositories.host_isolation_repository import REQUIRED, HostIsolationRepository

    async with runtime_repo.transaction() as session:
        row = await session.get(RuntimeHostIsolationReport, "node-a")
        if row is not None:
            await session.delete(row)
    repository = HostIsolationRepository(runtime_repo._factory)
    identity = SimpleNamespace(node_id="node-a", roles=("host-isolation",))
    from bisheng.app_runtime.domain.services.runtime_protocol import content_digest
    from bisheng.common.services.config_service import settings

    descriptor = {"node_id": "node-a"}
    expected = {
        "engine_id": "engine-a",
        "network_id": "network-a",
        "config_digest": content_digest(descriptor),
        "descriptor": descriptor,
    }
    monkeypatch.setattr(settings.app_runtime, "runtime_host_isolation_nodes", {"node-a": expected})
    body = {
        **{key: value for key, value in expected.items() if key != "descriptor"},
        "rule_digest": "b" * 64,
        "revision": 1,
        "checked_at": datetime.now(UTC).isoformat(),
        "status": "valid",
        "checks": dict.fromkeys(REQUIRED, True),
    }
    return runtime_repo, repository, identity, expected, body


async def test_fresh_report_required_and_k8s_independent(host_env):
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict

    repo, proof, identity, expected, body = host_env
    node = SimpleNamespace(id="node-a", engine_id="engine-a", executor_kind="docker")
    async with repo.transaction() as session:
        with pytest.raises(RuntimeConflict, match="unavailable"):
            await proof.require(session, node, expected)
        assert await proof.require(session, SimpleNamespace(executor_kind="kubernetes"), None) is None
    await proof.accept(identity, body, expected)
    async with repo.transaction() as session:
        assert (await proof.require(session, node, expected)).revision == 1
        with pytest.raises(RuntimeConflict):
            await proof.require(session, node, {**expected, "config_digest": "c" * 64})


async def test_report_survives_second_precision_storage(host_env, monkeypatch):
    from bisheng.app_runtime.domain.repositories import host_isolation_repository
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict

    repo, proof, identity, expected, body = host_env
    node = SimpleNamespace(id="node-a", engine_id="engine-a", executor_kind="docker")
    second = datetime(2026, 12, 17, 4, 33, 13)
    now = second.replace(microsecond=892000)

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return now

    monkeypatch.setattr(host_isolation_repository, "datetime", Clock)
    body["checked_at"] = now.replace(tzinfo=UTC).isoformat()
    result = await proof.accept(identity, body, expected)
    now = second.replace(microsecond=957000)
    async with repo.transaction() as session:
        row = await proof.require(session, node, expected)
        assert row.checked_at == second
        assert row.valid_until == result["valid_until"] == second + timedelta(seconds=60)
        for boundary in (second - timedelta(microseconds=1), row.valid_until):
            now = boundary
            with pytest.raises(RuntimeConflict, match="unavailable"):
                await proof.require(session, node, expected)


async def test_replay_stale_and_false_canary_refused(host_env):
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict

    _, proof, identity, expected, body = host_env
    await proof.accept(identity, body, expected)
    with pytest.raises(RuntimeConflict, match="revision"):
        await proof.accept(identity, body, expected)
    body["revision"] = 2
    body["checks"] = {**body["checks"], "egress_allowed": False}
    with pytest.raises(RuntimeConflict, match="incomplete"):
        await proof.accept(identity, body, expected)
    body["checked_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with pytest.raises(RuntimeConflict, match="stale"):
        await proof.accept(identity, body, expected)


async def test_heartbeat_readiness_is_independent_of_legacy_host_proof(host_env):
    """Trusted runtime heartbeats do not require or refresh a legacy host report."""
    from bisheng.app_runtime.api.endpoints.runtime_delivery import Heartbeat
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeNode
    from bisheng.app_runtime.domain.services.runtime_operation_service import RuntimeOperationService

    repo, proof, identity, expected, body = host_env
    service = RuntimeOperationService(repo)
    heartbeat = Heartbeat(
        engine_id="engine-a",
        platform="linux/arm64",
        memory_budget_mb=1024,
        cpu_budget_millicores=2000,
        capabilities={"host_isolation_ready": False, "execution_trust_model": "trusted-code"},
    )
    manager = SimpleNamespace(node_id="node-a", roles=("manager",))
    await service.heartbeat(manager, heartbeat)
    assert (await repo.get(RuntimeNode, "node-a")).status == "ready"
    await proof.accept(identity, body, expected)
    await service.heartbeat(manager, heartbeat)
    assert (await repo.get(RuntimeNode, "node-a")).status == "ready"


async def test_old_manager_is_identified_without_reviving_proof_dependency(host_env):
    from bisheng.app_runtime.api.endpoints.runtime_delivery import Heartbeat
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeNode
    from bisheng.app_runtime.domain.services.runtime_operation_service import RuntimeOperationService

    repo, _, _, _, _ = host_env
    await RuntimeOperationService(repo).heartbeat(
        SimpleNamespace(node_id="node-a", roles=("manager",)),
        Heartbeat(engine_id="engine-a", platform="linux/arm64", memory_budget_mb=1024, cpu_budget_millicores=2000),
    )
    node = await repo.get(RuntimeNode, "node-a")
    assert node.status == "blocked"
    assert node.capabilities["blocked_reason"] == "runtime_image_upgrade_required"


@pytest.mark.parametrize("capabilities", [None, {}, {"host_isolation_ready": True}])
async def test_old_persisted_ready_node_cannot_admit_before_first_new_heartbeat(host_env, capabilities):
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeNode
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
    from test.app_runtime.test_runtime_delivery_repository import operation

    repo, _, _, _, _ = host_env
    node = await repo.get(RuntimeNode, "node-a")
    node.capabilities = capabilities
    await repo.save(node)
    op = await repo.create_operation(operation())
    with pytest.raises(RuntimeConflict, match="runtime_image_upgrade_required"):
        await repo.admit(op.id, memory_mb=128, cpu_millicores=100)


@pytest.mark.parametrize("report_state", ["missing", "expired", "failed"])
async def test_operations_and_existing_routes_ignore_legacy_report_state(host_env, report_state):
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeRoute
    from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport
    from bisheng.app_runtime.domain.services.runtime_operation_service import RuntimeOperationService
    from test.app_runtime.test_runtime_delivery_repository import operation

    repo, proof, identity, expected, body = host_env
    if report_state != "missing":
        await proof.accept(identity, body, expected)
        async with repo.transaction() as session:
            report = await session.get(RuntimeHostIsolationReport, "node-a")
            report.valid_until = datetime.utcnow() - timedelta(seconds=90)
            report.status = "failed" if report_state == "failed" else "valid"
            session.add(report)
    op = await repo.create_operation(operation())
    reservation = await repo.admit(op.id, memory_mb=128, cpu_millicores=100)
    assert reservation.operation_id == op.id
    await repo.save(
        RuntimeRoute(
            tenant_id=1,
            app_id="app-a",
            route_key="app:app-a",
            version_id="old-version",
            node_id="node-a",
            exec_ref="existing-container",
            generation=1,
            owner_epoch=1,
            status="serving",
            target={"host": "172.30.0.10", "port": 8080},
        )
    )
    route = await RuntimeOperationService(repo).route("app:app-a")
    assert route["decision"] == "allow"
    assert route["version_id"] == "old-version"


async def test_host_report_api_rejects_manager_role(host_env, monkeypatch):
    """覆盖 AC: AC-69. Separate HMAC identities reach the real report endpoint."""
    import secrets

    import httpx
    from fastapi import FastAPI

    from bisheng.app_runtime.api.endpoints import runtime_delivery
    from bisheng.app_runtime.api.endpoints.host_isolation import router
    from bisheng.app_runtime.domain.repositories.host_isolation_repository import HostIsolationRepository
    from bisheng.app_runtime.domain.services.runtime_protocol import canonical_json, signed_headers
    from bisheng.common.services.config_service import settings

    repo, _, _, _, body = host_env
    secret = secrets.token_hex(32)
    monkeypatch.setattr(settings.app_runtime, "enabled", True)
    monkeypatch.setattr(
        settings.app_runtime,
        "runtime_service_keys",
        {
            "manager": {"roles": ["manager"], "node_id": "node-a", "secret": secret},
            "host": {"roles": ["host-isolation"], "node_id": "node-a", "secret": secret},
        },
    )

    async def nonce(*args):
        return True

    monkeypatch.setattr(runtime_delivery, "consume_runtime_nonce", nonce)
    original = HostIsolationRepository.__init__
    monkeypatch.setattr(HostIsolationRepository, "__init__", lambda self: original(self, repo._factory))
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    raw = canonical_json(body)
    url = "/api/v1/internal/app-runtime/host-isolation-reports"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers = signed_headers("POST", url, raw, key_id="manager", secret=secret)
        headers["Content-Type"] = "application/json"
        denied = await client.post(url, content=raw, headers=headers)
        assert denied.status_code == 403
        headers = signed_headers("POST", url, raw, key_id="host", secret=secret)
        headers["Content-Type"] = "application/json"
        allowed = await client.post(url, content=raw, headers=headers)
        assert allowed.status_code == 200
        assert allowed.json()["node_id"] == "node-a"


@pytest.fixture
def dynamic_host_env(host_env):
    from bisheng.app_runtime.domain.services.runtime_protocol import content_digest

    repo, proof, identity, expected, body = host_env
    expected["descriptor"] = {
        "node_id": "node-a",
        "engine_id": "engine-a",
        "proxy_container": "egress",
        "canary_image": "image@sha256:" + "a" * 64,
        "host_targets": [["192.0.2.5", 22]],
        "ingress_containers": ["manager", "entry"],
        "networks": [
            {
                "name": "apps",
                "id": "network-a",
                "bridge": "br-apps",
                "subnet": "172.30.0.0/24",
                "gateway": "172.30.0.1",
                "proxy_ip": "172.30.0.2",
                "ingress": [
                    {"container": "manager", "ip": "172.30.0.3"},
                    {"container": "entry", "ip": "172.30.0.4"},
                ],
            }
        ],
    }
    expected["config_digest"] = content_digest(expected["descriptor"])
    descriptor = deepcopy(expected["descriptor"])
    network = descriptor["networks"][0]
    network["proxy_ip"] = "172.30.0.8"
    network["ingress"][0]["ip"], network["ingress"][1]["ip"] = "172.30.0.4", "172.30.0.3"
    body.update(descriptor=descriptor, config_digest=content_digest(descriptor))
    return repo, proof, identity, expected, body


async def test_changed_addresses_refresh_without_changing_registered_settings(dynamic_host_env):
    from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport
    from bisheng.app_runtime.domain.repositories.host_isolation_repository import HostIsolationRepository

    repo, proof, identity, expected, body = dynamic_host_env
    original = deepcopy(expected)
    await proof.accept(identity, body, expected)
    node = SimpleNamespace(id="node-a", engine_id="engine-a", executor_kind="docker")
    async with repo.transaction() as session:
        row = await HostIsolationRepository.require(session, node, expected)
        assert row.descriptor == body["descriptor"]
        assert row.config_digest == body["config_digest"] != expected["config_digest"]
    async with repo.transaction() as session:
        persisted = await session.get(RuntimeHostIsolationReport, "node-a")
        assert persisted.descriptor["networks"][0]["proxy_ip"] == "172.30.0.8"
    assert expected == original


@pytest.mark.parametrize(
    "change",
    [
        "engine",
        "network",
        "subnet",
        "gateway",
        "bridge",
        "container",
        "proxy",
        "duplicate",
        "outside",
        "missing",
        "extra",
        "digest",
    ],
)
async def test_address_refresh_does_not_relax_registered_identity_or_network(dynamic_host_env, change):
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
    from bisheng.app_runtime.domain.services.runtime_protocol import content_digest

    _, proof, identity, expected, body = dynamic_host_env
    descriptor = body["descriptor"]
    network = descriptor["networks"][0]
    if change == "engine":
        descriptor["engine_id"] = "another-engine"
    elif change == "network":
        network["id"] = "another-network"
    elif change == "subnet":
        network["subnet"] = "172.0.0.0/8"
    elif change == "gateway":
        network["gateway"] = "172.30.0.254"
    elif change == "bridge":
        network["bridge"] = "br-foreign"
    elif change == "container":
        network["ingress"][0]["container"] = "application"
    elif change == "proxy":
        network["ingress"][0]["ip"] = network["proxy_ip"]
    elif change == "duplicate":
        network["ingress"][0]["ip"] = network["ingress"][1]["ip"]
    elif change == "outside":
        network["proxy_ip"] = "192.0.2.7"
    elif change == "missing":
        network["ingress"].pop()
    elif change == "extra":
        network["unregistered"] = True
    body["config_digest"] = content_digest(descriptor) if change != "digest" else "f" * 64
    with pytest.raises(RuntimeConflict, match="binding_mismatch"):
        await proof.accept(identity, body, expected)


async def test_waiting_report_blocks_admission_and_next_verified_report_recovers(dynamic_host_env):
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
    from bisheng.app_runtime.domain.services.runtime_protocol import content_digest

    repo, proof, identity, expected, body = dynamic_host_env
    ready = deepcopy(body)
    body["status"], body["checks"] = "failed", {}
    body["descriptor"]["networks"][0]["proxy_ip"] = None
    body["descriptor"]["networks"][0]["ingress"] = []
    body["config_digest"] = content_digest(body["descriptor"])
    await proof.accept(identity, body, expected)
    node = SimpleNamespace(id="node-a", engine_id="engine-a", executor_kind="docker")
    async with repo.transaction() as session:
        with pytest.raises(RuntimeConflict, match="unavailable"):
            await proof.require(session, node, expected)
    ready["revision"] = 2
    await proof.accept(identity, ready, expected)
    async with repo.transaction() as session:
        assert (await proof.require(session, node, expected)).descriptor == ready["descriptor"]


async def test_signed_report_roundtrip_returns_current_addresses_to_manager(dynamic_host_env, monkeypatch):
    """AC-68/69: host POST → persisted report → manager GET keeps authentication and current topology."""
    import json
    import secrets

    import httpx
    from fastapi import FastAPI

    from bisheng.app_runtime.api.endpoints import runtime_delivery
    from bisheng.app_runtime.api.endpoints.host_isolation import router
    from bisheng.app_runtime.domain.repositories.host_isolation_repository import HostIsolationRepository
    from bisheng.app_runtime.domain.services import host_isolation_service
    from bisheng.app_runtime.domain.services.runtime_protocol import canonical_json, signed_headers
    from bisheng.common.services.config_service import settings

    repo, _, _, expected, body = dynamic_host_env
    keys = {role: secrets.token_hex(32) for role in ["manager", "host-isolation"]}
    monkeypatch.setattr(settings.app_runtime, "enabled", True)
    monkeypatch.setattr(
        settings.app_runtime,
        "runtime_service_keys",
        {role: {"roles": [role], "node_id": "node-a", "secret": secret} for role, secret in keys.items()},
    )
    used = set()

    async def nonce(key, _ttl):
        if key in used:
            return False
        used.add(key)
        return True

    monkeypatch.setattr(runtime_delivery, "consume_runtime_nonce", nonce)
    original = HostIsolationRepository.__init__
    monkeypatch.setattr(HostIsolationRepository, "__init__", lambda self: original(self, repo._factory))
    monkeypatch.setattr(host_isolation_service, "RuntimeDeliveryRepository", lambda: repo)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    path = "/api/v1/internal/app-runtime/host-isolation-reports"
    raw = canonical_json(body)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        manager = signed_headers("POST", path, raw, key_id="manager", secret=keys["manager"])
        manager["Content-Type"] = "application/json"
        assert (await client.post(path, content=raw, headers=manager)).status_code == 403
        host = signed_headers("POST", path, raw, key_id="host-isolation", secret=keys["host-isolation"])
        host["Content-Type"] = "application/json"
        assert (await client.post(path, content=raw, headers=host)).status_code == 200
        assert (await client.post(path, content=raw, headers=host)).status_code == 403
        path = "/api/v1/internal/app-runtime/v2/host-isolation"
        headers = signed_headers("GET", path, b"", key_id="manager", secret=keys["manager"])
        result = await client.get(path, headers=headers)
        assert result.status_code == 200
        current = result.json()
        assert current["descriptor"] == body["descriptor"] != expected["descriptor"]
        assert current["config_digest"] == body["config_digest"]
        assert "secret" not in json.dumps(current)
