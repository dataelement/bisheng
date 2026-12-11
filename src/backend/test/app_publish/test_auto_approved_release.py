"""F004: an auto-approved release starts only after its version record is committed.

The gate's ``pass`` branch is told not to dispatch (``defer_dispatch``);
``record_version`` dispatches the outbox once the version row and
``deployment.approval_instance_id`` exist, because the release execution
(``qualify_approved_release``) reads both.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


@pytest.fixture
def inserted(monkeypatch):
    """Stand in for the INSERT: its source-authorization fixtures are out of scope here."""
    from types import SimpleNamespace

    from bisheng.app_publish.domain.services.version_service import VersionService

    async def _insert(cls, deployment, *, image_ref=None):
        return SimpleNamespace(id=deployment.version_id, version_no=1)

    monkeypatch.setattr(VersionService, "_insert_version", classmethod(_insert))


class _PassApproval:
    def __init__(self, *, dispatch_raises: Exception | None = None, on_dispatch=None):
        self.dispatched: list[int] = []
        self.cancelled: list[int] = []
        self.dispatch_raises = dispatch_raises
        self.on_dispatch = on_dispatch

    async def submit(self, deployment, **_):
        from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateResult

        return ApprovalGateResult(
            decision=ApprovalGateDecision.PASS, instance_id=601, outbox_id=602, route_name="管理员免审"
        )

    async def cancel(self, instance_id: int, *, reason: str = "") -> None:
        self.cancelled.append(instance_id)

    def dispatch(self, outbox_id: int) -> None:
        if self.on_dispatch is not None:
            self.on_dispatch()
        self.dispatched.append(outbox_id)
        if self.dispatch_raises is not None:
            raise self.dispatch_raises


async def test_dispatch_happens_after_the_version_and_instance_are_committed(
    publish_db, app_factory, deployment_factory, audit_sink, inserted
):
    """``version_created`` is audited only after the phase-2 commit, so it must precede the dispatch."""
    from bisheng.app_publish.domain.models.app_deployment import AppDeploymentDao
    from bisheng.app_publish.domain.services.version_service import VersionService

    app_row, _ = await app_factory(with_version=False)
    deployment = await deployment_factory(app_id=app_row.id, version_id="ver-auto")
    audited_before_dispatch = []
    approval = _PassApproval(on_dispatch=lambda: audited_before_dispatch.extend(c["action"] for c in audit_sink))

    await VersionService.record_version(deployment, approval=approval)

    assert approval.dispatched == [602]
    assert "app.release.version_created" in audited_before_dispatch
    async with publish_db() as session:
        stored = await AppDeploymentDao.aget(session, deployment.id)
    assert (stored.version_id, stored.approval_instance_id) == ("ver-auto", 601)


async def test_auto_approval_is_audited_instead_of_approval_created(
    publish_db, app_factory, deployment_factory, audit_sink, inserted
):
    from bisheng.app_publish.domain.services.version_service import VersionService

    app_row, _ = await app_factory(with_version=False)
    deployment = await deployment_factory(app_id=app_row.id, version_id="ver-audit")

    await VersionService.record_version(deployment, approval=_PassApproval())

    actions = [call["action"] for call in audit_sink]
    assert "app.release.auto_approved" in actions
    assert "app.release.approval_created" not in actions
    auto = next(call for call in audit_sink if call["action"] == "app.release.auto_approved")
    assert auto["metadata"]["approval_instance_id"] == 601
    assert auto["metadata"]["route_name"] == "管理员免审"


async def test_a_failed_dispatch_keeps_the_version(publish_db, app_factory, deployment_factory, audit_sink, inserted):
    from bisheng.app_publish.domain.services.version_service import VersionService

    app_row, _ = await app_factory(with_version=False)
    deployment = await deployment_factory(app_id=app_row.id, version_id="ver-keep")
    approval = _PassApproval(dispatch_raises=RuntimeError("broker down"))

    version = await VersionService.record_version(deployment, approval=approval)

    assert version.id == "ver-keep"
    assert approval.cancelled == []


async def test_a_failed_version_insert_cancels_and_never_dispatches(
    publish_db, app_factory, deployment_factory, audit_sink, monkeypatch
):
    from bisheng.app_publish.domain.services.version_service import VersionService

    app_row, _ = await app_factory(with_version=False)
    deployment = await deployment_factory(app_id=app_row.id, version_id="ver-fail")
    approval = _PassApproval()

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("insert blew up")

    monkeypatch.setattr(VersionService, "_insert_version", classmethod(_boom))

    with pytest.raises(RuntimeError):
        await VersionService.record_version(deployment, approval=approval)

    assert approval.cancelled == [601]
    assert approval.dispatched == []
