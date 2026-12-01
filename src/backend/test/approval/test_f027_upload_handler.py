"""F027: the upload-approval scenario handler's own contract.

The handler is the only place that knows a staged batch and an approval
instance are the same thing. Two properties are load-bearing and both fail
silently when wrong:

* **Approvers come from the space, not from the applicant.** Sources are
  ``knowledge_space_owner`` / ``knowledge_space_manager`` (plus the generic
  ones an administrator may configure later); resolving zero approvers must
  return an empty list so the gate parks the request in ``approver_empty``
  instead of inventing one.
* **Every terminal callback clears the staging.** A rejected, withdrawn or
  cancelled batch must release the bytes it holds — and must do so only once,
  so a replayed callback cannot delete a *different* batch that reused the id.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import (
    KnowledgeSpaceUploadScenarioHandler,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
INSTANCE = 9001
MANIFEST = [
    {
        "index": 0,
        "name": "a.md",
        "size": 3,
        "sha256": "a" * 64,
        "relative_path": "a.md",
        "staged_object": "approval-staging/101/1/0-aaaaaaaa-a.md",
        "state": UploadApprovalItemState.STAGED,
    },
    {
        "index": 1,
        "name": "b.md",
        "size": 4,
        "sha256": "b" * 64,
        "relative_path": "b.md",
        "staged_object": "approval-staging/101/1/1-bbbbbbbb-b.md",
        "state": UploadApprovalItemState.STAGED,
    },
]


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


class Harness:
    def __init__(self):
        self.deleted: list[tuple[int, int]] = []
        self.executed: list[tuple[int, dict]] = []
        self.roles: list[int] = []

    def build(self, session):
        async def delete_staging(*, tenant_id, request_id, manifest):
            self.deleted.append((tenant_id, request_id))
            return len(manifest or ())

        async def execute(instance_id, payload_snapshot):
            self.executed.append((instance_id, payload_snapshot))
            return {"status": "executed"}

        async def resolve_space_roles(space_id, req):
            self.roles.append(int(space_id))
            return [11], [12]

        @__import__("contextlib").asynccontextmanager
        async def session_factory():
            yield session

        return KnowledgeSpaceUploadScenarioHandler(
            session_factory=session_factory,
            repository=UploadApprovalRepository(),
            delete_staging=delete_staging,
            execute=execute,
            resolve_space_roles=resolve_space_roles,
        )


async def _seed(session, **overrides) -> KnowledgeUploadApproval:
    values = {
        "tenant_id": TENANT,
        "space_id": 20,
        "parent_id": None,
        "applicant_user_id": 7,
        "applicant_user_name": "viewer-a",
        "batch_key": "batch-1",
        "instance_id": INSTANCE,
        "status": UploadApprovalStatus.PENDING,
        "file_count": 2,
        "total_bytes": 7,
        "file_manifest": [dict(item) for item in MANIFEST],
    }
    values.update(overrides)
    row = KnowledgeUploadApproval(**values)
    session.add(row)
    await session.flush()
    return row


def _req(**payload):
    return SimpleNamespace(
        payload_snapshot={
            "tenant_id": TENANT,
            "space_id": 20,
            "space_name": "测试-本地",
            "parent_id": None,
            "parent_name": "",
            "file_count": 2,
            "total_bytes": 7,
            "files": [{"name": "a.md", "size": 3, "relative_path": "a.md"}],
            **payload,
        },
        business_resource_id="20",
        applicant_user_id=7,
        tenant_id=TENANT,
    )


class TestDetail:
    async def test_detail_carries_the_space_the_target_folder_and_the_file_list(self, session):
        handler = Harness().build(session)

        detail = await handler.build_detail(_req())

        assert detail["space_name"] == "测试-本地"
        assert detail["parent_name"] == ""
        assert detail["file_count"] == 2
        assert detail["total_bytes"] == 7
        assert detail["files"] == [{"name": "a.md", "size": 3, "relative_path": "a.md"}]
        assert detail["files_truncated"] is False

    async def test_detail_carries_the_batch_id_the_panel_acts_on(self, session):
        """The panel reads `detail_snapshot`, so `request_id` must be in it.

        Omitting it did not break rendering — it silently disabled the file
        preview link, because the panel had no batch to address.
        """
        handler = Harness().build(session)

        detail = await handler.build_detail(_req(request_id=42))

        assert detail["request_id"] == 42

    async def test_detail_truncates_a_huge_batch_but_still_reports_the_total(self, session):
        handler = Harness().build(session)
        files = [{"name": f"{index}.md", "size": 1, "relative_path": f"{index}.md"} for index in range(260)]

        detail = await handler.build_detail(_req(files=files, file_count=260))

        assert len(detail["files"]) == KnowledgeSpaceUploadScenarioHandler.DETAIL_FILE_LIMIT
        assert detail["files_truncated"] is True
        assert detail["file_count"] == 260

    async def test_title_names_the_space_and_the_batch_size(self, session):
        handler = Harness().build(session)

        title = await handler.build_title(_req())

        assert "测试-本地" in title
        assert "2" in title


class TestApprovers:
    async def test_owner_and_manager_are_unioned_and_deduplicated(self, session):
        harness = Harness()

        async def resolve_space_roles(space_id, req):
            harness.roles.append(int(space_id))
            return [11, 13], [12, 13]

        handler = KnowledgeSpaceUploadScenarioHandler(session_factory=None, resolve_space_roles=resolve_space_roles)

        approvers = await handler.resolve_approvers(
            {"sources": [{"type": "knowledge_space_owner"}, {"type": "knowledge_space_manager"}]},
            _req(),
        )

        assert approvers == [11, 13, 12]
        assert harness.roles == [20]

    async def test_no_sources_resolves_nobody_rather_than_everybody(self, session):
        handler = KnowledgeSpaceUploadScenarioHandler(session_factory=None, resolve_space_roles=None)

        assert await handler.resolve_approvers({"sources": []}, _req()) == []

    async def test_an_empty_owner_set_stays_empty(self, session):
        async def resolve_space_roles(space_id, req):
            return [], []

        handler = KnowledgeSpaceUploadScenarioHandler(session_factory=None, resolve_space_roles=resolve_space_roles)

        assert await handler.resolve_approvers({"sources": [{"type": "knowledge_space_owner"}]}, _req()) == []

    async def test_generic_sources_are_delegated_to_the_shared_resolver(self, session, monkeypatch):
        seen: list[list[dict]] = []

        async def resolve_from_sources(sources, req):
            seen.append(sources)
            return [31]

        monkeypatch.setattr(
            "bisheng.approval.domain.services.approver_resolver.resolve_approvers_from_sources",
            resolve_from_sources,
        )
        handler = KnowledgeSpaceUploadScenarioHandler(session_factory=None, resolve_space_roles=None)

        approvers = await handler.resolve_approvers({"sources": [{"type": "direct_user", "user_ids": [31]}]}, _req())

        assert approvers == [31]
        assert seen == [[{"type": "direct_user", "user_ids": [31]}]]


class TestApproved:
    async def test_approved_delegates_execution_and_never_touches_staging(self, session):
        harness = Harness()
        handler = harness.build(session)
        await _seed(session)

        result = await handler.on_approved(INSTANCE, _req().payload_snapshot)

        assert result == {"status": "executed"}
        assert harness.executed and harness.executed[0][0] == INSTANCE
        # Bytes are the executor's to delete once it has materialised them.
        assert harness.deleted == []


class TestTerminalCallbacks:
    @pytest.mark.parametrize(
        ("method", "expected"),
        [
            ("on_rejected", UploadApprovalStatus.REJECTED),
            ("on_withdrawn", UploadApprovalStatus.WITHDRAWN),
            ("on_cancelled", UploadApprovalStatus.CANCELLED),
        ],
    )
    async def test_terminal_callback_clears_staging_and_closes_the_row(self, session, method, expected):
        harness = Harness()
        handler = harness.build(session)
        row = await _seed(session)

        await getattr(handler, method)(INSTANCE, _req().payload_snapshot, "reason")

        reloaded = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=row.id)
        assert reloaded.status == expected
        assert harness.deleted == [(TENANT, row.id)]

    async def test_an_already_executed_batch_is_left_alone(self, session):
        harness = Harness()
        handler = harness.build(session)
        await _seed(session, status=UploadApprovalStatus.EXECUTED)

        await handler.on_cancelled(INSTANCE, _req().payload_snapshot, "reason")

        assert harness.deleted == []

    async def test_a_failed_batch_may_still_be_cancelled(self, session):
        """``execute_failed`` keeps its bytes for a retry until an admin cancels it."""
        harness = Harness()
        handler = harness.build(session)
        row = await _seed(session, status=UploadApprovalStatus.FAILED)

        await handler.on_cancelled(INSTANCE, _req().payload_snapshot, "give up")

        reloaded = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=row.id)
        assert reloaded.status == UploadApprovalStatus.CANCELLED
        assert harness.deleted == [(TENANT, row.id)]

    async def test_a_missing_row_is_logged_not_raised(self, session):
        harness = Harness()
        handler = harness.build(session)

        await handler.on_rejected(INSTANCE, _req().payload_snapshot, "reason")

        assert harness.deleted == []

    async def test_another_tenants_row_is_not_touched(self, session):
        harness = Harness()
        handler = harness.build(session)
        await _seed(session, tenant_id=TENANT + 1)

        await handler.on_rejected(INSTANCE, _req().payload_snapshot, "reason")

        assert harness.deleted == []

    async def test_withdrawing_twice_deletes_once(self, session):
        harness = Harness()
        handler = harness.build(session)
        row = await _seed(session)

        await handler.on_withdrawn(INSTANCE, _req().payload_snapshot, "x")
        await handler.on_withdrawn(INSTANCE, _req().payload_snapshot, "x")

        assert harness.deleted == [(TENANT, row.id)]
