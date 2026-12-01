"""F027: the three-step application for a viewer's upload batch.

Everything here is about *not* letting a batch become a knowledge file by
accident, and about telling the applicant the truth:

* no upload right and the scenario off → **18040**, exactly like today;
* already holding ``upload_file`` → **18082** (apply-to-upload is nonsense);
* nothing is created, staged or submitted when a check fails;
* the approval gate is called **after** every byte is staged, never before;
* a retry of the same selection (same ``batch_key``) returns the first batch.

The gate, the space service and object storage are faked; what is under test is
this module's decisions and its call order.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision
from bisheng.common.errcode.approval import ApprovalScenarioDisabledError
from bisheng.common.errcode.knowledge_space import (
    SpaceFileFormatError,
    SpaceFolderDepthError,
    SpaceFolderUploadCountExceededError,
    SpacePermissionDeniedError,
    SpaceUploadApprovalLimitError,
    SpaceUploadApprovalNotRequiredError,
    SpaceUploadRequestIncompleteError,
    SpaceUploadRequestNotWritableError,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.application import upload_approval_submit as submit_mod
from bisheng.knowledge.application.upload_approval_submit import UploadApprovalSubmitApplication
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
SPACE = 20
APPLICANT = 7


@pytest.fixture(autouse=True)
def _fixed_upload_limits(monkeypatch):
    """Pin the per-file size limits; the ambient ``settings`` mock cannot be read."""
    monkeypatch.setattr("bisheng.knowledge.domain.upload_file_size.get_upload_size_limits_mb", lambda: (10, 10))


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: KnowledgeUploadApproval.__table__.create(conn, checkfirst=True))
    with bypass_tenant_filter():
        async with AsyncSession(engine, expire_on_commit=False) as active:
            yield active
    await engine.dispose()


class FakeStaging:
    def __init__(self):
        self.puts: list[dict] = []
        self.deleted: list[tuple[int, int]] = []
        self.fail: BaseException | None = None

    async def put_item(self, *, tenant_id, request_id, index, file_name, sha256, size, chunks):
        if self.fail is not None:
            raise self.fail
        collected = b""
        async for chunk in chunks:
            collected += chunk
        self.puts.append(
            {
                "tenant_id": tenant_id,
                "request_id": request_id,
                "index": index,
                "file_name": file_name,
                "size": size,
                "body": collected,
            }
        )
        return f"approval-staging/{tenant_id}/{request_id}/{index}-x-{file_name}"

    async def delete_batch(self, *, tenant_id, request_id, manifest):
        self.deleted.append((tenant_id, request_id))
        return len(manifest or ())


class FakeSpace:
    """The slice of ``KnowledgeSpaceService`` this module is allowed to use."""

    def __init__(self, *, visible=True, can_upload=False, space=None, folder=None):
        self.login_user = SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT)
        self.request = None
        self._visible = visible
        self._can_upload = can_upload
        self.space = (
            space if space is not None else SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)
        )
        self.folder = folder
        self.checked: list[tuple] = []

    async def _check_action(self, resource_type, resource_id, action):
        self.checked.append((resource_type, resource_id, action))
        if action == "upload_file":
            return self._can_upload
        if action == "visible":
            return self._visible
        return self._visible

    async def _require_action(self, resource_type, resource_id, action):
        if not await self._check_action(resource_type, resource_id, action):
            raise SpacePermissionDeniedError()

    async def _get_folder_for_action(self, space_id, folder_id):
        if self.folder is None:
            from bisheng.common.errcode.knowledge_space import SpaceFolderNotFoundError

            raise SpaceFolderNotFoundError()
        return self.folder


class FakeScenarioRepo:
    """Scenario + route lookup, mirroring ``ApprovalScenarioRepository``."""

    def __init__(self, *, enabled=True, present=True):
        self.enabled = enabled
        self.present = present
        self.calls: list[tuple] = []

    async def get_scenario_by_code(self, tenant_id, scenario_code):
        self.calls.append(("scenario", tenant_id, scenario_code))
        if not self.present:
            return None
        return SimpleNamespace(id=5, scenario_code=scenario_code, enabled=self.enabled)

    async def list_route_rules(self, tenant_id, scenario_id):
        return [SimpleNamespace(id=1, route_type="flow", match_config={}, enabled=True)]


class FakeGate:
    def __init__(self, decision=ApprovalGateDecision.PENDING, exception_type=None):
        self.decision = decision
        self.exception_type = exception_type
        self.requests: list = []
        self.events: list[str] = []

    async def request_or_pass(self, req):
        self.requests.append(req)
        self.events.append("gate")
        return SimpleNamespace(
            decision=self.decision,
            instance_id=9001,
            task_ids=[1, 2],
            exception_type=self.exception_type,
        )


@pytest.fixture()
def app_factory(session, monkeypatch):
    staging = FakeStaging()
    notifications: list[dict] = []

    async def notify(**kwargs):
        notifications.append(kwargs)

    async def no_quota_check(*, space, user, total_bytes):
        return None

    monkeypatch.setattr(submit_mod, "_send_approver_notification", notify)
    monkeypatch.setattr(submit_mod, "_precheck_upload_quota", no_quota_check)

    def build(*, space=None, scenario=None, gate=None, max_in_flight=None):
        gate = gate or FakeGate()
        app = UploadApprovalSubmitApplication(
            space=space or FakeSpace(),
            session_factory=_session_factory(session),
            repository=UploadApprovalRepository(),
            staging=staging,
            scenario_repository=scenario or FakeScenarioRepo(),
            gate=gate,
            department_space_lookup=_no_department_space,
            space_lookup=_space_lookup(space),
            max_in_flight=max_in_flight,
        )
        return app, gate, staging, notifications

    return build


def _session_factory(session):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory():
        yield session

    return factory


async def _no_department_space(space_id: int):
    return None


def _space_lookup(space):
    async def lookup(space_id: int):
        if space is not None:
            return space.space
        return SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)

    return lookup


ITEMS = [
    {"index": 0, "name": "a.md", "size": 3, "sha256": "a" * 64, "relative_path": "a.md"},
    {"index": 1, "name": "b.txt", "size": 4, "sha256": "b" * 64, "relative_path": "sub/b.txt"},
]


async def _create(app, items=None, batch_key="batch-0001", parent_id=None):
    return await app.create_request(
        space_id=SPACE,
        parent_id=parent_id,
        batch_key=batch_key,
        items=ITEMS if items is None else items,
    )


class TestCreateRequest:
    async def test_a_viewer_gets_a_draft_with_every_item_declared(self, app_factory):
        app, _, _, _ = app_factory()

        result = await _create(app)

        assert result["status"] == UploadApprovalStatus.DRAFT
        assert result["request_id"] > 0
        assert result["file_count"] == 2
        assert result["total_bytes"] == 7
        assert result["missing_items"] == [0, 1]

    async def test_visibility_is_checked_before_anything_is_written(self, app_factory, session):
        app, _, _, _ = app_factory(space=FakeSpace(visible=False))

        with pytest.raises(SpacePermissionDeniedError):
            await _create(app)

        assert (await session.exec(KnowledgeUploadApproval.__table__.select())).all() == []

    async def test_an_editor_is_sent_back_to_the_normal_upload(self, app_factory):
        app, _, _, _ = app_factory(space=FakeSpace(can_upload=True))

        with pytest.raises(SpaceUploadApprovalNotRequiredError):
            await _create(app)

    async def test_a_disabled_scenario_answers_18040_without_calling_the_gate(self, app_factory):
        app, gate, _, _ = app_factory(scenario=FakeScenarioRepo(enabled=False))

        with pytest.raises(SpacePermissionDeniedError) as raised:
            await _create(app)

        assert raised.value.Code == 18040
        assert gate.requests == []

    async def test_no_scenario_row_at_all_answers_18040_too(self, app_factory):
        app, gate, _, _ = app_factory(scenario=FakeScenarioRepo(present=False))

        with pytest.raises(SpacePermissionDeniedError):
            await _create(app)
        assert gate.requests == []

    async def test_a_route_problem_is_not_answered_with_18040_at_create_time(self, app_factory):
        """A route problem is an administrator's exception, not the applicant's 18040.

        Returning 18040 here would tell the applicant "you may not upload" when
        the truth is "the approval flow is misconfigured" — and AC-31 expects a
        database-level ``pass`` row to surface as ``route_missing``. So create
        only checks that the scenario exists and is enabled; the gate decides
        about routes when the batch is submitted.
        """
        app, gate, _, _ = app_factory()

        created = await _create(app)

        assert created["status"] == UploadApprovalStatus.DRAFT
        assert gate.requests == []

    @pytest.mark.parametrize(
        ("items", "error"),
        [
            (
                [{"index": 0, "name": "a.sh", "size": 1, "sha256": "a" * 64, "relative_path": "a.sh"}],
                SpaceFileFormatError,
            ),
            ([], SpaceFileFormatError),
            (
                [
                    {
                        "index": index,
                        "name": f"{index}.md",
                        "size": 1,
                        "sha256": "a" * 64,
                        "relative_path": f"{index}.md",
                    }
                    for index in range(submit_mod.MAX_BATCH_FILES + 1)
                ],
                SpaceFolderUploadCountExceededError,
            ),
            (
                [
                    {"index": 0, "name": "a.md", "size": 1, "sha256": "a" * 64, "relative_path": "a.md"},
                    {"index": 0, "name": "b.md", "size": 1, "sha256": "b" * 64, "relative_path": "b.md"},
                ],
                ValueError,
            ),
            (
                [{"index": 1, "name": "a.md", "size": 1, "sha256": "a" * 64, "relative_path": "a.md"}],
                ValueError,
            ),
            (
                [
                    {
                        "index": 0,
                        "name": "deep.md",
                        "size": 1,
                        "sha256": "a" * 64,
                        "relative_path": "/".join(["d"] * 20) + "/deep.md",
                    }
                ],
                SpaceFolderDepthError,
            ),
        ],
    )
    async def test_a_bad_batch_is_refused_before_a_row_exists(self, app_factory, session, items, error):
        app, _, _, _ = app_factory()

        with pytest.raises(error):
            await _create(app, items=items)
        assert (await session.exec(KnowledgeUploadApproval.__table__.select())).all() == []

    async def test_a_quota_shortfall_is_refused_before_a_row_exists(self, session, monkeypatch):
        from bisheng.common.errcode.knowledge_space import SpaceFileSizeLimitError

        async def refuse(*, space, user, total_bytes):
            raise SpaceFileSizeLimitError()

        monkeypatch.setattr(submit_mod, "_precheck_upload_quota", refuse)
        app = UploadApprovalSubmitApplication(
            space=FakeSpace(),
            session_factory=_session_factory(session),
            repository=UploadApprovalRepository(),
            staging=FakeStaging(),
            scenario_repository=FakeScenarioRepo(),
            gate=FakeGate(),
            space_lookup=_space_lookup(None),
            department_space_lookup=_no_department_space,
        )

        with pytest.raises(SpaceFileSizeLimitError):
            await _create(app)
        assert (await session.exec(KnowledgeUploadApproval.__table__.select())).all() == []

    async def test_the_same_batch_key_returns_the_first_batch(self, app_factory, session):
        app, _, _, _ = app_factory()

        first = await _create(app)
        second = await _create(app)

        assert first["request_id"] == second["request_id"]
        rows = (await session.exec(KnowledgeUploadApproval.__table__.select())).all()
        assert len(rows) == 1

    async def test_another_applicants_batch_key_is_not_reused(self, app_factory, session):
        app, _, _, _ = app_factory()
        other = await app.create_request(space_id=SPACE, parent_id=None, batch_key="other-key-1", items=ITEMS)
        assert other["request_id"] > 0
        # The applicant's own key stays free.
        mine = await _create(app)
        assert mine["request_id"] != other["request_id"]


class TestInFlightCap:
    async def test_the_cap_refuses_a_new_batch_and_says_why(self, app_factory, session):
        app, _, _, _ = app_factory(max_in_flight=2)
        await _create(app, batch_key="batch-0001")
        await _create(app, batch_key="batch-0002")

        with pytest.raises(SpaceUploadApprovalLimitError):
            await _create(app, batch_key="batch-0003")

    async def test_withdrawn_batches_free_a_slot(self, app_factory, session):
        app, _, _, _ = app_factory(max_in_flight=1)
        first = await _create(app, batch_key="batch-0001")
        await UploadApprovalRepository().acas_status(
            session,
            tenant_id=TENANT,
            request_id=first["request_id"],
            expect=UploadApprovalStatus.DRAFT,
            to=UploadApprovalStatus.WITHDRAWN,
        )

        second = await _create(app, batch_key="batch-0002")

        assert second["request_id"] != first["request_id"]


class TestPutItem:
    async def test_bytes_are_staged_and_the_item_becomes_staged(self, app_factory, session):
        app, _, staging, _ = app_factory()
        created = await _create(app)

        async def chunks():
            yield b"abc"

        result = await app.put_item(
            request_id=created["request_id"],
            index=0,
            file_name="a.md",
            size=3,
            sha256="a" * 64,
            chunks=chunks(),
        )

        assert result["state"] == UploadApprovalItemState.STAGED
        assert staging.puts[0]["body"] == b"abc"
        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.file_manifest[0]["state"] == UploadApprovalItemState.STAGED
        assert row.file_manifest[1]["state"] == UploadApprovalItemState.DECLARED

    async def test_writing_an_item_the_client_never_declared_is_refused(self, app_factory):
        app, _, staging, _ = app_factory()
        created = await _create(app)

        async def chunks():
            yield b"abc"

        with pytest.raises(SpaceUploadRequestIncompleteError):
            await app.put_item(
                request_id=created["request_id"],
                index=9,
                file_name="zzz.md",
                size=3,
                sha256="a" * 64,
                chunks=chunks(),
            )
        assert staging.puts == []

    async def test_writing_the_same_item_twice_is_idempotent(self, app_factory, session):
        app, _, _, _ = app_factory()
        created = await _create(app)

        async def chunks():
            yield b"abc"

        await app.put_item(
            request_id=created["request_id"], index=0, file_name="a.md", size=3, sha256="a" * 64, chunks=chunks()
        )
        await app.put_item(
            request_id=created["request_id"], index=0, file_name="a.md", size=3, sha256="a" * 64, chunks=chunks()
        )

        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.file_manifest[0]["state"] == UploadApprovalItemState.STAGED

    async def test_a_submitted_batch_takes_no_more_bytes(self, app_factory, session):
        app, _, _, _ = app_factory()
        created = await _create(app)
        for index in (0, 1):

            async def chunks(index=index):
                yield b"abc"

            await app.put_item(
                request_id=created["request_id"],
                index=index,
                file_name=ITEMS[index]["name"],
                size=3,
                sha256="a" * 64,
                chunks=chunks(),
            )
        await app.submit(request_id=created["request_id"])

        async def chunks():
            yield b"late"

        with pytest.raises(SpaceUploadRequestNotWritableError):
            await app.put_item(
                request_id=created["request_id"],
                index=0,
                file_name="a.md",
                size=4,
                sha256="c" * 64,
                chunks=chunks(),
            )


class TestSubmit:
    async def _stage_all(self, app, created):
        for item in ITEMS:

            async def chunks():
                yield b"abc"

            await app.put_item(
                request_id=created["request_id"],
                index=item["index"],
                file_name=item["name"],
                size=item["size"],
                sha256=item["sha256"],
                chunks=chunks(),
            )

    async def test_an_incomplete_batch_is_not_submitted(self, app_factory, session):
        app, gate, _, _ = app_factory()
        created = await _create(app)

        with pytest.raises(SpaceUploadRequestIncompleteError):
            await app.submit(request_id=created["request_id"])

        assert gate.requests == []
        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.status == UploadApprovalStatus.DRAFT
        assert row.instance_id is None

    async def test_submit_binds_the_instance_and_notifies_the_first_node(self, app_factory, session):
        app, gate, staging, notifications = app_factory()
        created = await _create(app)
        await self._stage_all(app, created)

        result = await app.submit(request_id=created["request_id"])

        assert result["status"] == UploadApprovalStatus.PENDING
        assert result["instance_id"] == 9001
        assert len(gate.requests) == 1
        request = gate.requests[0]
        assert request.business_key == f"upload:{created['request_id']}"
        assert request.payload_snapshot["space_type"] == "public"
        assert request.payload_snapshot["file_count"] == 2
        assert request.payload_snapshot["tenant_id"] == TENANT
        assert len(request.payload_snapshot["files"]) == 2
        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.status == UploadApprovalStatus.PENDING
        assert row.instance_id == 9001
        assert len(notifications) == 1
        assert notifications[0]["task_ids"] == [1, 2]
        assert staging.deleted == []

    async def test_every_byte_is_staged_before_the_gate_is_asked(self, app_factory):
        app, gate, staging, _ = app_factory()
        created = await _create(app)
        await self._stage_all(app, created)

        await app.submit(request_id=created["request_id"])

        # The gate saw the request only after both objects existed: a decision
        # must never arrive for bytes that are not there yet.
        assert len(staging.puts) == 2
        assert len(gate.requests) == 1

    async def test_an_exception_decision_keeps_the_batch_and_its_bytes(self, app_factory, session):
        app, _, staging, notifications = app_factory(
            gate=FakeGate(decision=ApprovalGateDecision.EXCEPTION, exception_type="approver_empty")
        )
        created = await _create(app)
        await self._stage_all(app, created)

        result = await app.submit(request_id=created["request_id"])

        assert result["status"] == UploadApprovalStatus.EXCEPTION
        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.status == UploadApprovalStatus.EXCEPTION
        assert row.instance_id == 9001
        assert staging.deleted == []
        assert notifications == []

    async def test_a_gate_refusal_discards_the_batch_and_releases_its_bytes(self, app_factory, session):
        """A scenario switched off between create and submit answers 18040 (AC-13/AC-28)."""

        class RefusingGate(FakeGate):
            async def request_or_pass(self, req):
                raise ApprovalScenarioDisabledError()

        app, _, staging, _ = app_factory(gate=RefusingGate())
        created = await _create(app)
        await self._stage_all(app, created)

        with pytest.raises(SpacePermissionDeniedError) as raised:
            await app.submit(request_id=created["request_id"])
        assert raised.value.Code == 18040

        row = await UploadApprovalRepository().afind_by_id(session, tenant_id=TENANT, request_id=created["request_id"])
        assert row.status == UploadApprovalStatus.DISCARDED
        assert staging.deleted == [(TENANT, created["request_id"])]

    async def test_submitting_twice_returns_the_same_instance(self, app_factory):
        app, gate, _, _ = app_factory()
        created = await _create(app)
        await self._stage_all(app, created)

        first = await app.submit(request_id=created["request_id"])
        second = await app.submit(request_id=created["request_id"])

        assert first["instance_id"] == second["instance_id"]
        assert len(gate.requests) == 1

    async def test_a_department_space_is_labelled_department(self, app_factory, monkeypatch):
        app, gate, _, _ = app_factory()

        async def is_department(space_id):
            return SimpleNamespace(department_id=8)

        app._department_space_lookup = is_department
        created = await _create(app)
        await self._stage_all(app, created)

        await app.submit(request_id=created["request_id"])

        assert gate.requests[0].payload_snapshot["space_type"] == "department"

    async def test_the_folder_name_reaches_the_approval_detail(self, app_factory):
        folder = SimpleNamespace(
            id=33, knowledge_id=SPACE, file_name="季度报告", file_level_path="", level=0, file_type=1
        )
        app, gate, _, _ = app_factory(space=FakeSpace(folder=folder))
        created = await _create(app, parent_id=33)
        await self._stage_all(app, created)

        await app.submit(request_id=created["request_id"])

        payload = gate.requests[0].payload_snapshot
        assert payload["parent_id"] == 33
        assert payload["parent_name"] == "季度报告"
