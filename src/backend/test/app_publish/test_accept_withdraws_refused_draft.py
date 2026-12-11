"""A first publish refused after its draft was created leaves no draft behind.

``accept()`` creates the draft before the checks that need its id (capability
references, the structure gate, storing the packages, the admission gate). A
refusal there used to keep the draft: it holds the declared slug, the refusal
carries no ``app_id``, and the draft is not in any catalog — so the owner's
corrected re-send was refused with 16103 "应用标识已被占用" by their own
invisible draft. The draft this very call created is now withdrawn, and the
refusal still reaches the publisher unchanged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from .conftest import ROOT_TENANT_ID

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _runtime_layer_on(app_runtime_settings, monkeypatch):
    from bisheng.app_publish.domain.services import publish_pipeline_service
    from bisheng.core.context.tenant import set_current_tenant_id

    set_current_tenant_id(ROOT_TENANT_ID)
    app_runtime_settings(enabled=True)

    async def _same(principal):
        return principal

    async def _no_tenant_check(*_args, **_kwargs):
        return None

    async def _no_queue(_deployment_id):
        return None

    # The credential and tenancy re-checks are covered elsewhere; here they would only need a live database.
    monkeypatch.setattr(publish_pipeline_service, "revalidate_service_account", _same)
    monkeypatch.setattr(publish_pipeline_service, "require_owner_tenant", _no_tenant_check)
    monkeypatch.setattr(publish_pipeline_service, "enqueue_pipeline", _no_queue)

    async def _actor(_principal):
        return "owner-actor"

    monkeypatch.setattr(publish_pipeline_service, "resolve_app_actor", _actor)

    from bisheng.app_runtime.application import runtime_authorization

    async def _captured(*_args, **_kwargs):
        return {}

    # Captures the submitter's runtime authorization from live rows; not what these tests are about.
    monkeypatch.setattr(runtime_authorization, "capture_user_authorization", _captured)


@pytest.fixture(autouse=True)
def admitted_rows(monkeypatch):
    """The admission lock without a live database: records what was inserted."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from bisheng.app_publish.domain.services import publish_pipeline_service

    rows: list[object] = []

    class _Admission:
        @staticmethod
        @asynccontextmanager
        async def locked(app_id):
            async def _insert(deployment):
                rows.append(deployment)

            yield SimpleNamespace(exists=True, current_version_id=None, insert=_insert)

    monkeypatch.setattr(publish_pipeline_service, "AdmissionRepository", _Admission)
    return rows


@pytest.fixture()
def withdrawn(monkeypatch):
    from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService

    calls: list[tuple[str, object]] = []

    async def _discard(app_id, actor):
        calls.append((app_id, actor))

    monkeypatch.setattr(AppProvisionService, "discard_draft", _discard, raising=False)
    return calls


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
    fake_publish_approval,
    audit_sink,
    withdrawn,
    admitted_rows,
    monkeypatch,
):
    from bisheng.app_publish.domain.services import publish_approval_service
    from bisheng.common.errcode.app_factory import AppStateConflictError

    fake_f054_services.responses["create_draft"] = "draft-refused"
    refusal = AppStateConflictError(msg="already submitted")
    asked: list[str] = []

    async def _second_gate_refuses(app_id):
        # The gate runs twice; the second time is inside the admission lock, after the packages were stored.
        asked.append(app_id)
        if len(asked) == 2:
            raise refusal

    monkeypatch.setattr(publish_approval_service, "assert_submittable", _second_gate_refuses)

    with pytest.raises(AppStateConflictError) as raised:
        await _accept(tarball_factory(), service_account_principal())

    assert raised.value is refusal, "the publisher sees the original refusal, not a cleanup error"
    assert admitted_rows == []
    assert [app_id for app_id, _actor in withdrawn] == ["draft-refused"]
    assert withdrawn[0][1] == "owner-actor", "the draft is withdrawn as the actor that created it"
    from bisheng.app_publish.domain.services import package_service

    stored = [c for c in fake_minio.calls if c[0] == "put_object"]
    assert stored, "the attempt did store its package before the refusal"
    assert fake_minio.list_object_names(package_service.APPS_BUCKET) == [], "its stored packages are removed too"


async def test_cleanup_failure_never_replaces_the_refusal(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    fake_publish_approval,
    audit_sink,
    monkeypatch,
):
    from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService
    from bisheng.common.errcode.app_factory import AppStateConflictError

    async def _rollback_fails(_app_id, _actor):
        raise RuntimeError("projection store down")

    removed: list[str] = []

    async def _remove(app_id):
        removed.append(app_id)

    monkeypatch.setattr(AppProvisionService, "_rollback_owner", staticmethod(_rollback_fails))
    monkeypatch.setattr(AppProvisionService, "_remove_orphan", staticmethod(_remove))
    fake_f054_services.responses["create_draft"] = "draft-kept"
    fake_publish_approval.responses["assert_submittable"] = AppStateConflictError(msg="already submitted")

    with pytest.raises(AppStateConflictError):
        await _accept(tarball_factory(), service_account_principal())
    assert removed == [], "an uncertain owner rollback keeps the row fenced, as a failed creation does"


async def test_an_admitted_first_publish_is_never_withdrawn(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    fake_publish_approval,
    audit_sink,
    withdrawn,
    admitted_rows,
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
    assert len(admitted_rows) == 1
    assert withdrawn == []


async def test_an_iteration_of_an_existing_application_is_never_withdrawn(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    service_account_principal,
    fake_f054_services,
    fake_publish_approval,
    audit_sink,
    withdrawn,
    monkeypatch,
):
    from types import SimpleNamespace

    from bisheng.app_publish.domain.services.publish_pipeline_service import PublishPipelineService
    from bisheng.common.errcode.app_factory import AppStateConflictError

    async def _authorized(cls, app_id, principal, *, tenant_id):
        return SimpleNamespace(id=app_id, owner_user_id=principal.resource_owner_user_id, kind="app")

    monkeypatch.setattr(PublishPipelineService, "_assert_authorized", classmethod(_authorized))
    fake_publish_approval.responses["assert_submittable"] = AppStateConflictError(msg="already submitted")

    with pytest.raises(AppStateConflictError):
        await _accept(tarball_factory(), service_account_principal(), app_id="existing-app")
    assert withdrawn == []
    assert not any(name == "create_draft" for name, _ in fake_f054_services.calls)


async def test_discard_draft_inverts_the_owner_grant_then_frees_the_slug(monkeypatch):
    from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService

    steps: list[tuple[str, str]] = []

    async def _rollback(app_id, actor):
        steps.append(("rollback_owner", app_id))

    async def _remove(app_id):
        steps.append(("remove_row", app_id))

    monkeypatch.setattr(AppProvisionService, "_rollback_owner", staticmethod(_rollback))
    monkeypatch.setattr(AppProvisionService, "_remove_orphan", staticmethod(_remove))

    await AppProvisionService.discard_draft("draft-1", "owner-actor")
    assert steps == [("rollback_owner", "draft-1"), ("remove_row", "draft-1")]
