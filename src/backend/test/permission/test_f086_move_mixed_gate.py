"""Keep MIXED fail-closed semantics in the generic department ledger.

OpenFGA HTTP is replaced by a strict all-or-nothing in-memory transport.
This demonstrates possible code paths, not the customer's actual history.
"""

from contextlib import asynccontextmanager

import pytest

from bisheng.common.errcode.permission import PermissionProjectionFailedError
from bisheng.core.openfga.client import FGAClient
from bisheng.core.openfga.exceptions import FGAClientError
from bisheng.department.domain.services.department_projection_recovery import validate_original_target
from bisheng.permission.application.sql_runtime import FGAProjectionAdapter
from bisheng.permission.domain.services.department_change_handler import (
    DepartmentProjectionContext,
    F048DepartmentChangeHandler,
)
from bisheng.permission.domain.services.projection_service import ProjectionService
from test.permission.test_f048_projection_service import (
    FakeProjectionRepository,
    FakeRecentMarker,
    FakeScopeGuard,
)


@pytest.mark.parametrize(
    "initial_state", ["healthy", "old_edges_absent", "one_old_edge_absent", "one_new_edge_present"]
)
async def test_move_and_original_recovery_under_transactional_transport(monkeypatch, initial_state):
    context = DepartmentProjectionContext(
        tenant_id=7,
        department_id=7119,
        expected_version=16,
        store_id="investigation-store",
        model_id="investigation-model",
        operator_id=0,
        idempotency_key=f"investigation-{initial_state}",
    )
    plan = F048DepartmentChangeHandler(projection=None).build_moved_plan(
        context=context,
        old_parent_id=100,
        new_parent_id=198,
    )
    old = {d.key for d in plan.deltas if d.action == "DELETE"}
    new = {d.key for d in plan.deltas if d.action == "WRITE"}
    members = {("user:33", "member", "department:7119")}
    present = set(old | members)
    if initial_state == "old_edges_absent":
        present -= old
    elif initial_state == "one_old_edge_absent":
        present.remove(sorted(old)[0])
    elif initial_state == "one_new_edge_present":
        present.add(sorted(new)[0])
    before = set(present)
    requests = []
    client = FGAClient(api_url="http://unused.invalid", store_id=context.store_id, model_id=context.model_id)

    async def post(path, body):
        requests.append(body)
        writes = {(d["user"], d["relation"], d["object"]) for d in body.get("writes", {}).get("tuple_keys", [])}
        deletes = {(d["user"], d["relation"], d["object"]) for d in body.get("deletes", {}).get("tuple_keys", [])}
        if deletes - present:
            raise FGAClientError("cannot delete a tuple which does not exist")
        if writes & present:
            raise FGAClientError("cannot write a tuple which already exists")
        present.difference_update(deletes)
        present.update(writes)
        return {}

    async def read_tuples(*, user, relation, object, consistency):
        key = (user, relation, object)
        return [{"user": user, "relation": relation, "object": object}] if key in present else []

    monkeypatch.setattr(client, "_post", post)
    monkeypatch.setattr(client, "read_tuples", read_tuples)
    repo = FakeProjectionRepository()

    @asynccontextmanager
    async def bind_session(session):
        yield

    monkeypatch.setattr(repo, "bind_session", bind_session, raising=False)
    ledger = ProjectionService(
        repository=repo,
        marker=FakeRecentMarker(),
        scope_guard=FakeScopeGuard(),
        fga=FGAProjectionAdapter(client),
    )

    async def guard():
        return None

    async def verify_owner(p, operation):
        validate_original_target(p, frozenset(present), frozenset(new | members))
        return frozenset(present)

    async with ledger.department_uow(None, guard=guard):
        if initial_state == "healthy":
            outcome = await ledger.execute(plan)
            assert outcome.status == "FINALIZED"
            assert present == new | members
            assert len(requests) == 1
            return

        with pytest.raises(PermissionProjectionFailedError, match="projection commit state is MIXED"):
            await ledger.execute(plan)
        assert present == before  # The rejected HTTP request applied NOTHING.
        assert len(requests) == 1
        assert len(requests[0]["writes"]["tuple_keys"]) == 2
        assert len(requests[0]["deletes"]["tuple_keys"]) == 2
        assert repo.operation.status == "FAILED_CLOSED"
        assert "MIXED" in repo.operation.error_message

        outcome = await ledger.recover_department_operation(1, verify_owner=verify_owner)
        assert outcome.status == "FINALIZED"
        assert outcome.target_version == 17
        assert present == new | members
        assert len(requests) == 2
        if initial_state == "old_edges_absent":
            assert "deletes" not in requests[-1]
            assert len(requests[-1]["writes"]["tuple_keys"]) == 2
