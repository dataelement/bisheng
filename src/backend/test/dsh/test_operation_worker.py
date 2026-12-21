"""Subject grant recovery and retained operation repository coverage."""

from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session

from bisheng.core.context import tenant as context
from bisheng.dsh.domain.models.admin_operation import DshAdminOperation
from bisheng.dsh.domain.repositories.admin_operation import DshOperationRepository
from bisheng.worker.dsh.operations import register_operation_tasks
from test.dsh.test_policy_repository import NOW, sql_store  # noqa: F401


@pytest.fixture
def operation_scope(sql_store):  # noqa: F811
    @contextmanager
    def scope():
        with Session(sql_store) as session, session.begin():
            yield DshOperationRepository(session)

    return scope


def test_due_scan_excludes_retired_remote_intents(operation_scope):
    with operation_scope() as repository:
        for action in ("SYNC_PROFILE", "UPDATE_POLICY"):
            repository.session.add(
                DshAdminOperation(
                    operation_id=str(uuid4()),
                    tenant_id=2,
                    user_id=20,
                    actor_user_id=90,
                    action=action,
                    expected_policy_version=0,
                    payload_hash="x" * 64,
                    payload={},
                )
            )
        repository.session.flush()
        due = repository.due(now=NOW, limit=100)
        assert [row.action for row in due] == ["UPDATE_POLICY"]


async def test_scan_operations_recovers_subject_grants_in_each_tenant(monkeypatch):
    from bisheng.dsh import admin_runtime
    from bisheng.worker import _asyncio_utils

    observed = []

    async def recover(tenant_id):
        observed.append((tenant_id, context.get_current_tenant_id(), context.is_tenant_filter_bypassed()))

    async def tenant_ids():
        return [2, 3]

    monkeypatch.setattr(admin_runtime, "recover_subject_grants", recover)
    monkeypatch.setattr(_asyncio_utils, "run_async_task", lambda callback: callback())
    app = SimpleNamespace(task=lambda **_options: lambda function: function)
    before = context.get_current_tenant_id()
    await register_operation_tasks(app, tenant_ids)()

    assert observed == [(2, 2, False), (3, 3, False)]
    assert context.get_current_tenant_id() == before
