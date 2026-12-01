"""F027: the whole chain, in one process — apply → approve → execute.

What this covers that the per-step suites cannot:

* the batch created by the *application* code is the batch the *executor* finds
  (the two are joined by ``instance_id``, and a mismatch would strand every
  approved batch);
* a rejection after submission releases the staged bytes through the same row;
* a ``pass`` route that reached the table by hand is refused for this scenario
  (AC-31) — the test drives the real ``ApprovalGate``, not a stub.

Middlewares are faked: MinIO, the upload pipeline and OpenFGA. The real
MySQL/MinIO/OpenFGA run still needs an environment (T028 / CI), and that is
recorded in ``tasks.md`` rather than pretended here.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_instance import ApprovalInstanceStatus
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision
from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.knowledge.application import upload_approval_submit as submit_mod
from bisheng.knowledge.application.upload_approval_submit import UploadApprovalSubmitApplication
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

TENANT = 101
SPACE = 20
APPLICANT = 7
INSTANCE = 9001

ITEMS = [
    {"index": 0, "name": "a.md", "size": 3, "sha256": "a" * 64, "relative_path": "a.md"},
    {"index": 1, "name": "b.md", "size": 4, "sha256": "b" * 64, "relative_path": "sub/b.md"},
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


class FakeStaging:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.deleted: list[tuple[int, int]] = []

    async def put_item(self, *, tenant_id, request_id, index, file_name, sha256, size, chunks):
        body = b""
        async for chunk in chunks:
            body += chunk
        key = f"approval-staging/{tenant_id}/{request_id}/{index}-x-{file_name}"
        self.objects[key] = body
        return key

    async def open_item(self, row):
        return self.objects[row["staged_object"]]

    async def download_to_path(self, row, path):
        with open(path, "wb") as handle:
            handle.write(self.objects[row["staged_object"]])

    async def delete_batch(self, *, tenant_id, request_id, manifest):
        for row in manifest or ():
            self.objects.pop(row.get("staged_object") or "", None)
        self.deleted.append((tenant_id, request_id))
        return len(manifest or ())


class FakeSpace:
    def __init__(self, *, can_upload=False, visible=True):
        self.login_user = SimpleNamespace(user_id=APPLICANT, user_name="viewer-a", tenant_id=TENANT)
        self.request = None
        self.can_upload = can_upload
        self.visible = visible

    async def _check_action(self, resource_type, resource_id, action):
        if action == "upload_file":
            return self.can_upload
        return self.visible

    async def _require_action(self, resource_type, resource_id, action):
        if not await self._check_action(resource_type, resource_id, action):
            raise SpacePermissionDeniedError()

    async def _get_folder_for_action(self, space_id, folder_id):
        return SimpleNamespace(
            id=folder_id, knowledge_id=space_id, file_level_path="", level=0, file_name=f"f{folder_id}"
        )


class FakeScenarioRepository:
    async def get_scenario_by_code(self, tenant_id, scenario_code):
        return SimpleNamespace(id=5, scenario_code=scenario_code, enabled=True)

    async def list_route_rules(self, tenant_id, scenario_id):
        return [SimpleNamespace(id=1, route_type="flow", match_config={}, enabled=True)]


class FakeGate:
    def __init__(self, decision=ApprovalGateDecision.PENDING):
        self.decision = decision
        self.requests: list = []

    async def request_or_pass(self, req):
        self.requests.append(req)
        return SimpleNamespace(decision=self.decision, instance_id=INSTANCE, task_ids=[], exception_type=None)


def _session_factory(session):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory():
        yield session

    return factory


async def _no_department_space(space_id):
    return None


@pytest.fixture()
def chain(session, monkeypatch):
    """Wire the application and the executor to one session and one fake bucket."""
    from bisheng.knowledge.application import upload_approval_execution as exe

    staging = FakeStaging()
    sent: list[dict] = []

    class FakeMessageService:
        async def send_generic_notify(self, **kwargs):
            sent.append(kwargs)

    async def get_message_service(session_arg):
        return FakeMessageService()

    monkeypatch.setattr("bisheng.message.api.dependencies.get_message_service", get_message_service)

    async def quota(*, space, user, total_bytes):
        return None

    monkeypatch.setattr(submit_mod, "_precheck_upload_quota", quota)
    monkeypatch.setattr("bisheng.knowledge.domain.upload_file_size.get_upload_size_limits_mb", lambda: (10, 10))
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)),
    )
    monkeypatch.setattr(
        "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.get_instance",
        AsyncMock(
            return_value=SimpleNamespace(id=INSTANCE, status=ApprovalInstanceStatus.APPROVED, business_name="测试-本地")
        ),
    )
    # The executor reaches the bucket through two different helpers; both are the
    # same fake so bytes written by the application are readable at execution.
    monkeypatch.setattr(exe.upload_approval_staging, "download_to_path", staging.download_to_path)
    monkeypatch.setattr(exe.upload_approval_staging, "delete_batch", staging.delete_batch)
    monkeypatch.setattr(exe.upload_approval_staging, "open_item", staging.open_item)
    monkeypatch.setattr(exe, "_session", _session_factory(session))
    monkeypatch.setattr("bisheng.core.database.get_async_db_session", _session_factory(session))

    async def native_only(service, space_id):
        return None

    monkeypatch.setattr(exe, "_provider_admission", native_only)

    class FakeUploadService(FakeSpace):
        def __init__(self):
            super().__init__()
            self.added: list[dict] = []

        async def add_file(self, *, knowledge_id, file_path, parent_id, audit, _approved_upload):
            name = file_path[0].rsplit("_", 1)[-1]
            self.added.append({"name": name, "parent_id": parent_id, "audit": audit})
            return [SimpleNamespace(id=700 + len(self.added))]

        def upload_application_factory(self):
            return self

        async def acreate_folder(self, *, knowledge, parent_id, folder_name):
            return SimpleNamespace(id=800, file_level_path="", level=0)

    executor = FakeUploadService()
    monkeypatch.setattr(exe, "_build_service", lambda applicant, evidence: executor)
    monkeypatch.setattr(
        "bisheng.knowledge.domain.models.knowledge_space_file.SpaceFileDao.aget_folder_by_name",
        AsyncMock(return_value=None),
    )

    holder = SimpleNamespace(session=session, staging=staging, sent=sent, executor=executor, exe=exe, gate=FakeGate())

    def application():
        return UploadApprovalSubmitApplication(
            space=FakeSpace(),
            session_factory=_session_factory(session),
            repository=UploadApprovalRepository(),
            staging=staging,
            scenario_repository=FakeScenarioRepository(),
            gate=holder.gate,
            department_space_lookup=_no_department_space,
            space_lookup=AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)),
        )

    holder.application = application
    return holder


async def _apply_and_submit(chain) -> int:
    app = chain.application()
    created = await app.create_request(space_id=SPACE, parent_id=None, batch_key="batch-chain-1", items=ITEMS)
    for item in ITEMS:

        async def chunks(body=bytes(item["size"])):
            yield body

        await app.put_item(
            request_id=created["request_id"],
            index=item["index"],
            file_name=item["name"],
            size=item["size"],
            sha256=item["sha256"],
            chunks=chunks(),
        )
    submitted = await app.submit(request_id=created["request_id"])
    assert submitted["status"] == UploadApprovalStatus.PENDING
    return created["request_id"]


class TestNativeChain:
    async def test_apply_then_approve_then_execute_lands_the_files(self, chain):
        request_id = await _apply_and_submit(chain)
        # Nothing entered the space at application time.
        assert chain.executor.added == []
        assert len(chain.staging.objects) == 2

        result = await chain.exe.execute_approved_upload(
            instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
        )

        assert result["status"] == "executed"
        assert [call["name"] for call in chain.executor.added] == ["a.md", "b.md"]
        # The folder in the relative path was created, and the file went inside it.
        assert chain.executor.added[1]["parent_id"] == 800
        # Bytes released only after the files exist.
        assert chain.staging.objects == {}
        reloaded = await UploadApprovalRepository().afind_by_id(chain.session, tenant_id=TENANT, request_id=request_id)
        assert reloaded.status == UploadApprovalStatus.EXECUTED
        assert [item["state"] for item in reloaded.file_manifest] == ["done", "done"]
        # AC-16
        assert len(chain.sent) == 1
        assert chain.sent[0]["action_code"] == "knowledge_space_upload_ingested"

    async def test_execution_asks_the_pipeline_to_audit_each_file(self, chain):
        """AC-30: the six events are audited; the upload itself is one of them."""
        await _apply_and_submit(chain)

        await chain.exe.execute_approved_upload(
            instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
        )

        assert all(call["audit"] is True for call in chain.executor.added)

    async def test_a_rejection_after_submission_releases_the_bytes(self, chain):
        from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import (
            KnowledgeSpaceUploadScenarioHandler,
        )

        request_id = await _apply_and_submit(chain)
        row = await UploadApprovalRepository().afind_by_id(chain.session, tenant_id=TENANT, request_id=request_id)
        handler = KnowledgeSpaceUploadScenarioHandler(
            session_factory=_session_factory(chain.session),
            delete_staging=chain.staging.delete_batch,
        )

        await handler.on_rejected(INSTANCE, {"tenant_id": TENANT, "request_id": request_id}, "材料不合适")

        reloaded = await UploadApprovalRepository().afind_by_id(chain.session, tenant_id=TENANT, request_id=request_id)
        assert reloaded.status == UploadApprovalStatus.REJECTED
        assert chain.staging.objects == {}
        assert chain.executor.added == []
        _ = row

    async def test_a_second_execution_does_not_duplicate_the_files(self, chain):
        await _apply_and_submit(chain)
        payload = {"tenant_id": TENANT, "space_id": SPACE}

        await chain.exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=payload)
        assert len(chain.executor.added) == 2

        second = await chain.exe.execute_approved_upload(instance_id=INSTANCE, payload_snapshot=payload)

        assert second["already_executed"] is True
        assert len(chain.executor.added) == 2

    async def test_an_editor_never_reaches_the_application(self, chain, monkeypatch):
        app = UploadApprovalSubmitApplication(
            space=FakeSpace(can_upload=True),
            session_factory=_session_factory(chain.session),
            repository=UploadApprovalRepository(),
            staging=chain.staging,
            scenario_repository=FakeScenarioRepository(),
            gate=chain.gate,
            department_space_lookup=_no_department_space,
            space_lookup=AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-本地", type=3, tenant_id=TENANT)),
        )

        from bisheng.common.errcode.knowledge_space import SpaceUploadApprovalNotRequiredError

        with pytest.raises(SpaceUploadApprovalNotRequiredError):
            await app.create_request(space_id=SPACE, parent_id=None, batch_key="batch-chain-2", items=ITEMS)


class TestPassRouteRefusal:
    async def test_a_hand_written_pass_route_parks_the_batch_in_exception(self):
        """AC-31: the gate refuses to honour a pass row on this mandatory scenario."""
        from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateRequest
        from bisheng.approval.domain.services.approval_gate import ApprovalGate
        from bisheng.approval.domain.services.approval_registry import ApprovalRegistry

        handler = SimpleNamespace(
            build_detail=AsyncMock(return_value={}),
            build_title=AsyncMock(return_value="上传申请"),
            resolve_approvers=AsyncMock(return_value=[7]),
        )
        registry = ApprovalRegistry.with_default_presets()
        registry.get_handler = AsyncMock(return_value=handler)

        scenario_repository = SimpleNamespace(
            get_scenario_by_code=AsyncMock(
                return_value=SimpleNamespace(id=5, scenario_name="知识空间上传审批", enabled=True)
            ),
            list_route_rules=AsyncMock(
                return_value=[SimpleNamespace(id=1, route_type="pass", match_config={}, enabled=True)]
            ),
        )
        instance_repository = SimpleNamespace(
            find_duplicate_active_instance=AsyncMock(return_value=None),
            create_instance=AsyncMock(return_value=SimpleNamespace(id=INSTANCE, business_name="测试-本地")),
            create_exception=AsyncMock(return_value=SimpleNamespace(id=2)),
            create_outbox=AsyncMock(),
            create_task=AsyncMock(),
        )
        gate = ApprovalGate(
            registry=registry,
            scenario_repository=scenario_repository,
            instance_repository=instance_repository,
        )
        gate.route_matcher = AsyncMock(return_value=SimpleNamespace(id=1, route_type="pass", flow_definition_id=None))
        gate._notify_admins_of_exception = AsyncMock()
        import bisheng.approval.domain.services.approval_gate as gate_module

        original = gate_module.AuditLogDao.ainsert_v2
        gate_module.AuditLogDao.ainsert_v2 = AsyncMock()
        try:
            result = await gate.request_or_pass(
                ApprovalGateRequest(
                    tenant_id=TENANT,
                    scenario_code="knowledge_space_upload_request",
                    business_key="upload:1",
                    business_resource_type="knowledge_space",
                    business_resource_id=str(SPACE),
                    business_name="测试-本地",
                    applicant_user_id=APPLICANT,
                    applicant_user_name="viewer-a",
                    payload_snapshot={"space_id": SPACE, "space_type": "public"},
                )
            )
        finally:
            gate_module.AuditLogDao.ainsert_v2 = original

        assert result.decision == ApprovalGateDecision.EXCEPTION
        created = instance_repository.create_instance.await_args.args[0]
        assert created.status == ApprovalInstanceStatus.EXCEPTION
        instance_repository.create_outbox.assert_not_awaited()
