"""A first publish refused after its draft was created leaves no draft behind.

``accept()`` creates the draft before the checks that need its id (capability
references, the structure gate, storing the packages, the admission gate). A
refusal there used to keep the draft: it holds the declared slug, the refusal
carries no ``app_id``, and the draft is not in any catalog — so the owner's
corrected re-send was refused with 16103 "应用标识已被占用" by their own
invisible draft. The draft this very call created is now withdrawn, under the
admission lock and only while nothing refers to it, and the refusal still
reaches the publisher unchanged.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from .conftest import ROOT_TENANT_ID

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _runtime_layer_on(app_runtime_settings, monkeypatch):
    from bisheng.app_publish.domain.services import publish_pipeline_service
    from bisheng.app_runtime.application import runtime_authorization
    from bisheng.core.context.tenant import set_current_tenant_id

    set_current_tenant_id(ROOT_TENANT_ID)
    app_runtime_settings(enabled=True)

    async def _same(principal):
        return principal

    async def _none(*_args, **_kwargs):
        return None

    async def _actor(_principal):
        return "owner-actor"

    async def _captured(*_args, **_kwargs):
        return {}

    # Credential, tenancy, identity and runtime-authorization lookups are covered elsewhere;
    # here they would only need live rows.
    monkeypatch.setattr(publish_pipeline_service, "revalidate_service_account", _same)
    monkeypatch.setattr(publish_pipeline_service, "require_owner_tenant", _none)
    monkeypatch.setattr(publish_pipeline_service, "enqueue_pipeline", _none)
    monkeypatch.setattr(publish_pipeline_service, "resolve_app_actor", _actor)
    monkeypatch.setattr(runtime_authorization, "capture_user_authorization", _captured)


@pytest.fixture()
def admission(monkeypatch):
    """The admission lock without a live database; ``in_use`` / ``fail_commit`` program it."""
    from bisheng.app_publish.domain.services import publish_pipeline_service

    state = SimpleNamespace(inserted=[], removed=[], in_use=False, fail_commit=False)

    class _Admission:
        @staticmethod
        @asynccontextmanager
        async def locked(app_id):
            async def _insert(deployment):
                state.inserted.append(deployment)

            async def _unused():
                return not state.in_use

            async def _remove():
                state.removed.append(app_id)
                return True

            yield SimpleNamespace(
                exists=True, current_version_id=None, insert=_insert, unused_draft=_unused, remove_app=_remove
            )
            if state.fail_commit and state.inserted:
                raise RuntimeError("commit outcome unknown")

    monkeypatch.setattr(publish_pipeline_service, "AdmissionRepository", _Admission)
    return state


@pytest.fixture()
def grant(monkeypatch):
    """``AppProvisionService.withdraw_owner_grant``: records calls; ``ok`` programs the answer."""
    from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService

    state = SimpleNamespace(calls=[], ok=True)

    async def _withdraw(app_id, actor):
        state.calls.append((app_id, actor))
        return state.ok

    monkeypatch.setattr(AppProvisionService, "withdraw_owner_grant", _withdraw)
    return state


@pytest.fixture()
def second_gate_refuses(monkeypatch):
    """The submission gate runs twice; the second time is inside the admission lock, after the packages were stored."""
    from bisheng.app_publish.domain.services import publish_approval_service
    from bisheng.common.errcode.app_factory import AppStateConflictError

    refusal = AppStateConflictError(msg="already submitted")
    asked: list[str] = []

    async def _gate(app_id):
        asked.append(app_id)
        if len(asked) == 2:
            raise refusal

    monkeypatch.setattr(publish_approval_service, "assert_submittable", _gate)
    return refusal


async def _accept(package: Path, principal, **kwargs):
    from bisheng.app_publish.domain.services.publish_pipeline_service import PublishPipelineService

    return await PublishPipelineService.accept(package_path=package, principal=principal, **kwargs)


async def test_refusal_after_the_draft_withdraws_it_and_keeps_the_refusal(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    audit_sink,
    admission,
    grant,
    second_gate_refuses,
):
    from bisheng.app_publish.domain.services import package_service
    from bisheng.common.errcode.app_factory import AppStateConflictError

    fake_f054_services.responses["create_draft"] = "draft-refused"
    with pytest.raises(AppStateConflictError) as raised:
        await _accept(tarball_factory(), service_account_principal())

    assert raised.value is second_gate_refuses, "the publisher sees the original refusal, not a cleanup error"
    assert admission.inserted == []
    assert grant.calls == [("draft-refused", "owner-actor")], "withdrawn as the actor that created it"
    assert admission.removed == ["draft-refused"], "the row goes, which frees the declared slug"
    assert [c for c in fake_minio.calls if c[0] == "put_object"], "the attempt did store its package first"
    assert fake_minio.list_object_names(package_service.APPS_BUCKET) == [], "its stored packages are removed too"


async def test_a_draft_another_publish_already_uses_is_kept(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    audit_sink,
    admission,
    grant,
    second_gate_refuses,
):
    from bisheng.common.errcode.app_factory import AppStateConflictError

    # Between the draft and this refusal, an iteration addressed the new id and was admitted.
    admission.in_use = True
    fake_f054_services.responses["create_draft"] = "draft-shared"
    with pytest.raises(AppStateConflictError):
        await _accept(tarball_factory(), service_account_principal())
    assert grant.calls == [] and admission.removed == []


async def test_an_uncertain_owner_rollback_keeps_the_row(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    audit_sink,
    admission,
    grant,
    second_gate_refuses,
):
    from bisheng.common.errcode.app_factory import AppStateConflictError

    grant.ok = False
    fake_f054_services.responses["create_draft"] = "draft-fenced"
    with pytest.raises(AppStateConflictError):
        await _accept(tarball_factory(), service_account_principal())
    assert len(grant.calls) == 1
    assert admission.removed == [], "kept fenced for recovery, as a failed creation does"


async def test_an_admitted_first_publish_is_never_withdrawn(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    fake_publish_approval,
    audit_sink,
    admission,
    grant,
    monkeypatch,
):
    from bisheng.app_publish.domain.services import publish_pipeline_service

    async def _audit_fails(*_args, **_kwargs):
        raise RuntimeError("audit store down")

    # A failure after the deployment row exists must not delete the application it references.
    monkeypatch.setattr(publish_pipeline_service, "write_release_audit", _audit_fails)
    fake_f054_services.responses["create_draft"] = "draft-admitted"
    with pytest.raises(RuntimeError):
        await _accept(tarball_factory(), service_account_principal())
    assert len(admission.inserted) == 1
    assert grant.calls == [] and admission.removed == []


async def test_a_commit_with_an_unknown_outcome_counts_as_admitted(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    fake_publish_approval,
    audit_sink,
    admission,
    grant,
):
    admission.fail_commit = True
    fake_f054_services.responses["create_draft"] = "draft-commit-unknown"
    with pytest.raises(RuntimeError, match="commit outcome unknown"):
        await _accept(tarball_factory(), service_account_principal())
    assert grant.calls == [] and admission.removed == []


async def test_an_iteration_of_an_existing_application_is_never_withdrawn(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    audit_sink,
    admission,
    grant,
    second_gate_refuses,
    monkeypatch,
):
    from bisheng.app_publish.domain.services.publish_pipeline_service import PublishPipelineService
    from bisheng.common.errcode.app_factory import AppStateConflictError

    async def _authorized(cls, app_id, principal, *, tenant_id):
        return SimpleNamespace(id=app_id, owner_user_id=principal.resource_owner_user_id, kind="app")

    monkeypatch.setattr(PublishPipelineService, "_assert_authorized", classmethod(_authorized))
    with pytest.raises(AppStateConflictError):
        await _accept(tarball_factory(), service_account_principal(), app_id="existing-app")
    assert grant.calls == [] and admission.removed == []
    assert not any(name == "create_draft" for name, _ in fake_f054_services.calls)


async def test_unused_draft_reads_the_locked_row_and_its_deployments(publish_db, app_factory, deployment_factory):
    """The real admission check: only a bare draft that no deployment refers to may be removed."""
    from bisheng.app_publish.domain.repositories.admission import AdmissionRepository
    from bisheng.database.models.app import AppDao

    bare, _ = await app_factory(state="draft", with_version=False)
    used, _ = await app_factory(state="draft", with_version=False)
    await deployment_factory(app_id=used.id)
    versioned, _ = await app_factory(state="draft", with_version=True)
    online, _ = await app_factory(state="online", with_version=True)

    for row, expected in ((bare, True), (used, False), (versioned, False), (online, False)):
        async with AdmissionRepository.locked(row.id) as admission:
            assert await admission.unused_draft() is expected, row.slug

    async with AdmissionRepository.locked(bare.id) as admission:
        assert await admission.remove_app() is True
    async with publish_db() as session:
        assert await AppDao.aget(session, bare.id) is None
        assert await AppDao.aget(session, used.id) is not None


async def test_withdraw_owner_grant_reports_an_uncertain_rollback(monkeypatch):
    from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService

    async def _ok(app_id, actor):
        return None

    async def _fails(app_id, actor):
        raise RuntimeError("projection store down")

    monkeypatch.setattr(AppProvisionService, "_rollback_owner", staticmethod(_ok))
    assert await AppProvisionService.withdraw_owner_grant("draft-1", "owner-actor") is True
    monkeypatch.setattr(AppProvisionService, "_rollback_owner", staticmethod(_fails))
    assert await AppProvisionService.withdraw_owner_grant("draft-1", "owner-actor") is False


@pytest.mark.parametrize("check_base_version", [False, True])
async def test_admission_refuses_a_draft_withdrawn_after_authorization(
    publish_db,
    app_factory,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    audit_sink,
    grant,
    monkeypatch,
    check_base_version,
):
    from unittest.mock import AsyncMock

    from bisheng.app_publish.domain.models.app_deployment import AppDeploymentDao
    from bisheng.app_publish.domain.services import package_service, publish_pipeline_service
    from bisheng.common.errcode.app_factory import AppStateConflictError
    from bisheng.database.models.app import AppDao

    app, _ = await app_factory(state="draft", with_version=False)
    pipeline = publish_pipeline_service.PublishPipelineService
    monkeypatch.setattr(pipeline, "_assert_authorized", AsyncMock(return_value=app))
    enqueue = AsyncMock()
    monkeypatch.setattr(publish_pipeline_service, "enqueue_pipeline", enqueue)
    store_package = package_service.store_package

    async def store_then_withdraw(*args, **kwargs):
        key = await store_package(*args, **kwargs)
        # The first request compensates while this request is between authorization and admission.
        await pipeline._withdraw_draft(app.id, "owner-actor", [])
        async with publish_db() as session:
            assert await AppDao.aget(session, app.id) is None
        return key

    monkeypatch.setattr(package_service, "store_package", store_then_withdraw)
    with pytest.raises(AppStateConflictError):
        await _accept(
            tarball_factory(),
            service_account_principal(),
            app_id=app.id,
            check_base_version=check_base_version,
        )
    async with publish_db() as session:
        assert await AppDeploymentDao.alist_by_app(session, app.id) == []
    enqueue.assert_not_awaited()
