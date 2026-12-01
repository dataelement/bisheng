"""F027: the submit-time quota pre-check must actually run.

This file exists because of a real defect it would have caught: the batch
pre-check was stubbed out by every application test, so its own imports were
never executed and a wrong module path (`...domain.services.knowledge_space_quota`)
survived until a user pressed "申请上传" and got a 500.

So these tests call the **real** `_precheck_upload_quota` and fake only its
collaborators. Two properties matter:

* it refuses a batch that cannot possibly fit (per-user and per-tenant), before
  any byte is staged;
* it stays advisory — an unknown quota (``None``) must not block the request,
  because the authoritative check still runs during registration.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.knowledge_space import SpaceFileSizeLimitError
from bisheng.knowledge.application import upload_approval_submit as submit_mod

USER_ID = 7
TENANT = 101
GB = 1024**3


def _space(tenant_id=TENANT):
    return SimpleNamespace(tenant_id=tenant_id)


def _user():
    return SimpleNamespace(user_id=USER_ID, user_name="viewer-a", tenant_id=TENANT)


def _fakes(monkeypatch, *, role_limit=None, user_used=0, tenant_remaining=None, tenant_used=0):
    """Install the quota collaborators under the names the module imports."""
    from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao
    from bisheng.role.domain.services.quota_service import QuotaService

    async def upload_limit(login_user):
        return role_limit

    async def user_total(user_id):
        assert user_id == USER_ID
        return user_used

    async def remaining(tenant_id):
        return tenant_remaining

    async def used(tenant_id):
        return tenant_used

    monkeypatch.setattr(QuotaService, "get_knowledge_space_upload_limit_bytes", upload_limit)
    monkeypatch.setattr(QuotaService, "get_tenant_storage_remaining_bytes", remaining)
    monkeypatch.setattr(QuotaService, "get_tenant_storage_used_bytes", used)
    monkeypatch.setattr(SpaceFileDao, "get_user_total_file_size", user_total)


async def test_an_unlimited_user_and_tenant_are_never_blocked(monkeypatch):
    """The default deployment has no caps; the pre-check must be a no-op."""
    _fakes(monkeypatch)

    await submit_mod._precheck_upload_quota(space=_space(), user=_user(), total_bytes=10 * GB)


async def test_a_batch_over_the_user_limit_is_refused(monkeypatch):
    _fakes(monkeypatch, role_limit=1 * GB, user_used=int(0.9 * GB))

    with pytest.raises(SpaceFileSizeLimitError):
        await submit_mod._precheck_upload_quota(space=_space(), user=_user(), total_bytes=int(0.2 * GB))


async def test_a_batch_that_exactly_fills_the_user_limit_is_allowed(monkeypatch):
    """Boundary: `used + total == limit` still fits."""
    _fakes(monkeypatch, role_limit=1 * GB, user_used=GB - 100)

    await submit_mod._precheck_upload_quota(space=_space(), user=_user(), total_bytes=100)


async def test_a_batch_over_the_remaining_tenant_storage_is_refused(monkeypatch):
    _fakes(monkeypatch, tenant_remaining=1000, tenant_used=5 * GB)

    # The refusal is the tenant-cap error the space upload path already raises;
    # its exact class is `_make_storage_quota_error`'s business, not this test's.
    with pytest.raises(Exception) as raised:
        await submit_mod._precheck_upload_quota(space=_space(), user=_user(), total_bytes=1001)

    assert type(raised.value).__name__ != "ModuleNotFoundError"
    assert "quota" in type(raised.value).__name__.lower() or "Limit" in type(raised.value).__name__


async def test_the_target_tenants_budget_is_used_not_the_callers(monkeypatch):
    """A member of another tenant writing into this space counts against *it*."""
    seen: list[int] = []
    from bisheng.role.domain.services.quota_service import QuotaService

    _fakes(monkeypatch)

    async def remaining(tenant_id):
        seen.append(tenant_id)
        return None

    monkeypatch.setattr(QuotaService, "get_tenant_storage_remaining_bytes", remaining)
    user = SimpleNamespace(user_id=USER_ID, user_name="viewer-a", tenant_id=999)

    await submit_mod._precheck_upload_quota(space=_space(tenant_id=TENANT), user=user, total_bytes=1)

    assert seen == [TENANT]


def test_the_module_imports_resolve():
    """Regression guard for the defect: every collaborator path must exist."""
    import importlib

    for path in (
        "bisheng.role.domain.services.quota_service",
        "bisheng.knowledge.domain.models.knowledge_space_file",
        "bisheng.common.errcode.knowledge_space",
    ):
        assert importlib.import_module(path) is not None
