"""The "space deleted" notice is frozen at confirmation and sent once at the business cutover."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bisheng.knowledge.application import knowledge_deletion
from bisheng.knowledge.application.knowledge_deletion import KnowledgeDeletionApplication
from bisheng.knowledge.domain.models.knowledge_space_delete_job import DELETE_STEPS
from bisheng.knowledge.domain.services.knowledge_space_service import SPACE_DELETED_MESSAGE, KnowledgeSpaceService

_SERVICE = "bisheng.knowledge.domain.services.knowledge_space_service"
_NOTICE = {"sender": 11, "receiver_user_ids": [21, 51], "content_item_list": [], "action_code": SPACE_DELETED_MESSAGE}


def _purge_app(notify):
    app = KnowledgeDeletionApplication(session_factory=MagicMock(), reference_service=object(), notify=notify)

    @asynccontextmanager
    async def session():
        yield None

    app._session = session
    app.execution = SimpleNamespace(apeek_plan=AsyncMock(), validate_job=lambda job, plan: None)

    async def finalize(job):
        job.business_phase = "finalized"

    app._finalize = AsyncMock(side_effect=finalize)
    return app


def _job(phase, manifest_extra=None):
    manifest = {"cancel_processing": False, "projection_targets": [], "execution": {"actor_reference": {}}}
    manifest.update(manifest_extra or {})
    return SimpleNamespace(
        id="job-1",
        tenant_id=7,
        space_id=3,
        applicant_user_id=11,
        business_phase=phase,
        completed_steps=list(DELETE_STEPS),
        manifest=manifest,
    )


async def _purge(app, job):
    with patch.object(knowledge_deletion, "processing_actor_subject"):
        return await app._purge_quiescent(job, repository=SimpleNamespace(advance=AsyncMock()), purge_step=AsyncMock())


@pytest.mark.asyncio
async def test_worker_sends_frozen_notice_once_at_cutover():
    notify = AsyncMock()
    app = _purge_app(notify)

    assert await _purge(app, _job("prepared", {"notice": _NOTICE})) is True
    notify.assert_awaited_once_with(_NOTICE)

    # A retried or re-dispatched job is already finalized: no second notice.
    notify.reset_mock()
    await _purge(app, _job("finalized", {"notice": _NOTICE}))
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_worker_skips_jobs_without_notice():
    notify = AsyncMock()
    await _purge(_purge_app(notify), _job("prepared"))
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_notice_failure_never_fails_the_deletion():
    with patch.object(knowledge_deletion, "get_async_db_session", side_effect=RuntimeError("db down")):
        await knowledge_deletion.send_completion_notice(dict(_NOTICE))


@pytest.mark.parametrize("state", ["succeeded", "running"])
@pytest.mark.asyncio
async def test_confirm_passes_recipients_resolved_before_grant_removal(state):
    service = KnowledgeSpaceService(
        request=MagicMock(), login_user=SimpleNamespace(user_id=11, user_name="alice", tenant_id=7)
    )
    service.message_service = SimpleNamespace(send_generic_notify=AsyncMock())
    service._authorized_space_user_ids = AsyncMock(return_value={51, 21})
    application = SimpleNamespace(
        acompletion_details=AsyncMock(side_effect=[("knowledge_space_delete", None), (None, {})]),
        aconfirm=AsyncMock(return_value={"job_id": "job-1", "state": state, "accepted": state != "succeeded"}),
    )
    service.deletion_application_factory = lambda: application
    members = [SimpleNamespace(user_id=21), SimpleNamespace(user_id=31)]
    with (
        patch(f"{_SERVICE}.KnowledgeDao.aquery_by_id", AsyncMock(return_value=SimpleNamespace(name="Specs"))),
        patch(f"{_SERVICE}.SpaceChannelMemberDao.async_get_members_by_space", AsyncMock(return_value=members)),
        patch(f"{_SERVICE}.KnowledgeAuditTelemetryService") as audit,
    ):
        audit.audit_delete_knowledge_space = AsyncMock()
        await service.confirm_deletion(3, SimpleNamespace())

    notice = application.aconfirm.await_args.kwargs["notice"]
    assert notice["sender"] == 11
    assert notice["receiver_user_ids"] == [21, 31, 51]
    assert notice["action_code"] == SPACE_DELETED_MESSAGE
    assert any(item.get("content") == "@alice" for item in notice["content_item_list"])
    # Sync and async completion both notify from the job, never from the request.
    service.message_service.send_generic_notify.assert_not_awaited()
