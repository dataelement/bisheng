"""Mount shares exactly the selected providers; one failure does not skip the others.

F005 覆盖 AC: AC-16
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.database.models.tenant import TenantDao
from bisheng.llm.application import model_mount_sharing
from bisheng.tenant.domain.services.resource_share_service import ResourceShareService
from bisheng.tenant.domain.services.tenant_mount_service import TenantMountService


async def test_mount_fanout_continues_after_provider_failure(monkeypatch, caplog):
    operator = object()
    child = SimpleNamespace(root_dept_id=338, tenant_code="t338", tenant_name="Child")
    monkeypatch.setattr(
        TenantDao,
        "aget_by_id",
        AsyncMock(side_effect=lambda tid: SimpleNamespace(share_default_to_children=False) if tid == 1 else child),
    )
    monkeypatch.setattr(ResourceShareService, "distribute_to_child", AsyncMock())
    monkeypatch.setattr(TenantMountService, "_list_root_shared_resources", AsyncMock(return_value=[]))
    sharing = SimpleNamespace(ashare=AsyncMock(side_effect=[RuntimeError("original sharing failure"), None, None]))
    monkeypatch.setattr(model_mount_sharing, "get_model_mount_sharing_application", AsyncMock(return_value=sharing))
    with pytest.raises(RuntimeError, match="original sharing failure"):
        await TenantMountService._on_child_mounted(
            69, auto_distribute=True, operator=operator, shared_server_ids=[358, 12, 335, 12]
        )
    assert [call.kwargs["server_id"] for call in sharing.ashare.await_args_list] == [12, 335, 358]
    assert all(
        call.kwargs["identity"] is operator and call.kwargs["child_id"] == 69 for call in sharing.ashare.await_args_list
    )
    assert "original sharing failure" in caplog.text
    assert "not all arguments converted" not in caplog.text
    assert any(record.exc_info for record in caplog.records if "provider mount sharing" in record.getMessage())


@pytest.mark.parametrize(("auto_distribute", "selected"), [(False, [12]), (True, [])])
async def test_nothing_is_shared_without_a_selection_or_without_distribution(monkeypatch, auto_distribute, selected):
    distribute = AsyncMock()
    sharing = SimpleNamespace(ashare=AsyncMock())
    application = AsyncMock(return_value=sharing)
    monkeypatch.setattr(ResourceShareService, "distribute_to_child", distribute)
    monkeypatch.setattr(model_mount_sharing, "get_model_mount_sharing_application", application)
    monkeypatch.setattr(TenantMountService, "_list_root_shared_resources", AsyncMock(return_value=[]))
    result = await TenantMountService._on_child_mounted(
        69, auto_distribute=auto_distribute, operator=object(), shared_server_ids=selected
    )
    assert result == []
    assert distribute.await_count == int(auto_distribute)
    application.assert_not_called()
    sharing.ashare.assert_not_called()


async def test_a_provider_that_is_not_root_owned_is_rejected_before_any_write(monkeypatch):
    from bisheng.common.errcode.tenant_tree import TenantTreeMountConflictError
    from bisheng.llm.domain.models.llm_server import LLMDao

    monkeypatch.setattr(
        LLMDao,
        "aget_server_by_ids",
        AsyncMock(return_value=[SimpleNamespace(id=12, tenant_id=1), SimpleNamespace(id=13, tenant_id=69)]),
    )
    assert await TenantMountService._validate_shared_servers([12, 12]) == (12,)
    for bad in ([13], [12, 404], [0], ["12"]):
        with pytest.raises(TenantTreeMountConflictError):
            await TenantMountService._validate_shared_servers(bad)
