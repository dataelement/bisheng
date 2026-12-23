from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.permission import PermissionInvalidResourceError, PermissionPublishNotReadyError
from bisheng.data_source.domain.services.permission import DataSourcePermissionAdapter, DataSourcePermissionRecord

RID = "a" * 32


def _adapter(tenant_id=1):
    # What F048 answers for a resource that has never been authorized.
    runtime = SimpleNamespace(
        get_permission_version=AsyncMock(side_effect=PermissionPublishNotReadyError()), authorize_created=AsyncMock()
    )
    load = AsyncMock(return_value=DataSourcePermissionRecord(RID, tenant_id, 7, "t"))
    return DataSourcePermissionAdapter(runtime, load), runtime


async def test_a_new_data_source_gets_its_owner_before_it_has_a_permission_version():
    adapter, runtime = _adapter()
    await adapter.authorize_created(resource_id=RID, actor=SimpleNamespace(user_id=7, current_tenant_id=1))
    call = runtime.authorize_created.await_args.kwargs
    assert (call["target"].resource_id, call["target"].resource_version, call["owner_user_id"]) == (RID, 0, 7)


async def test_another_tenants_data_source_cannot_be_authorized():
    adapter, runtime = _adapter(tenant_id=2)
    with pytest.raises(PermissionInvalidResourceError):
        await adapter.authorize_created(resource_id=RID, actor=SimpleNamespace(user_id=7, current_tenant_id=1))
    runtime.authorize_created.assert_not_awaited()
