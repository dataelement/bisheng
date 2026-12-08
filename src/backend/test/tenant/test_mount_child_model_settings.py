"""F005: a retried mount finishes the shares and the settings copy without overwriting.

覆盖 AC: AC-16, AC-17, AC-19
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.tenant_tree import TenantTreeMountConflictError
from bisheng.llm.application import child_model_snapshot, model_mount_sharing
from bisheng.llm.application.model_mount_sharing import ModelMountSharingApplication
from bisheng.llm.domain.models.llm_server import LLMDao
from bisheng.tenant.domain.services import tenant_mount_service
from bisheng.tenant.domain.services.tenant_mount_service import TenantMountService

CHILD = SimpleNamespace(id=69, root_dept_id=7, tenant_code="t7", tenant_name="Child")


@pytest.fixture
def retry(monkeypatch):
    operator = MagicMock(spec=UserPayload)
    dept = SimpleNamespace(id=7, parent_id=1, is_tenant_root=1, mounted_tenant_id=69, path="/1/7/")
    state = {"progressed": False, "missing": []}
    application = SimpleNamespace(aresume=AsyncMock(side_effect=lambda **kw: (CHILD, state["progressed"])))
    snapshot = AsyncMock(return_value=[])
    monkeypatch.setattr(tenant_mount_service, "_require_super", AsyncMock())
    monkeypatch.setattr(tenant_mount_service.DepartmentDao, "aget_by_id", AsyncMock(return_value=dept))
    monkeypatch.setattr(TenantMountService, "_validate_shared_servers", AsyncMock(side_effect=lambda ids: tuple(ids)))
    monkeypatch.setattr(model_mount_sharing, "get_model_mount_sharing_application", AsyncMock(return_value=application))
    monkeypatch.setattr(child_model_snapshot, "amissing_model_keys", AsyncMock(side_effect=lambda _: state["missing"]))
    monkeypatch.setattr(child_model_snapshot, "asnapshot_child_model_defaults", snapshot)

    async def mount():
        return await TenantMountService.mount_child(
            dept_id=7, tenant_code=None, tenant_name="Child", operator=operator, shared_server_ids=[12]
        )

    return SimpleNamespace(state=state, application=application, snapshot=snapshot, mount=mount, operator=operator)


async def test_a_retry_resends_the_selection_and_copies_only_missing_keys(retry):
    retry.state["missing"] = ["workflow_llm"]
    assert await retry.mount() is CHILD
    assert retry.application.aresume.await_args.kwargs["shared_server_ids"] == (12,)
    retry.snapshot.assert_awaited_once_with(69, login_user=retry.operator)


async def test_a_retry_that_only_finished_shares_succeeds(retry):
    retry.state["progressed"] = True
    assert await retry.mount() is CHILD
    retry.snapshot.assert_not_called()


async def test_a_completed_mount_is_still_a_conflict(retry):
    with pytest.raises(TenantTreeMountConflictError):
        await retry.mount()
    retry.snapshot.assert_not_called()


async def test_resume_finishes_pending_plans_then_shares_the_selected_rest(monkeypatch):
    sharing = ModelMountSharingApplication(SimpleNamespace())
    monkeypatch.setattr(sharing, "_facts", AsyncMock(return_value=(None, CHILD, (30,))))
    monkeypatch.setattr(sharing, "ashare", AsyncMock())
    monkeypatch.setattr(LLMDao, "aget_shared_server_ids_for_leaf", AsyncMock(return_value=[12, 30]))
    child, progressed = await sharing.aresume(identity=object(), shared_server_ids=(14, 12, 13), child_id=69)
    assert child is CHILD and progressed is True
    assert [call.kwargs["server_id"] for call in sharing.ashare.await_args_list] == [30, 13, 14]


async def test_resume_with_nothing_left_reports_no_progress(monkeypatch):
    sharing = ModelMountSharingApplication(SimpleNamespace())
    monkeypatch.setattr(sharing, "_facts", AsyncMock(return_value=(None, CHILD, ())))
    monkeypatch.setattr(sharing, "ashare", AsyncMock())
    monkeypatch.setattr(LLMDao, "aget_shared_server_ids_for_leaf", AsyncMock(return_value=[12]))
    assert await sharing.aresume(identity=object(), shared_server_ids=(12,), child_id=69) == (CHILD, False)
    sharing.ashare.assert_not_called()
