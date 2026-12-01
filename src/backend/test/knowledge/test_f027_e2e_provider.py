"""F027: the same chain against an external (WeKnora) space.

The difference that matters: at application time **no byte leaves bisheng** —
the provider is untouched until the approval lands. The staged objects are the
only copy, and the execution replays them through the provider port exactly once
per file (a retry must not send a file twice; the request key is what makes that
true on the provider side).

The provider port is faked. A real WeKnora run needs an environment, which is
recorded in ``tasks.md``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_instance import ApprovalInstanceStatus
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
    {"index": 1, "name": "b.md", "size": 4, "sha256": "b" * 64, "relative_path": "docs/b.md"},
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
        return self.can_upload if action == "upload_file" else self.visible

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
    async def request_or_pass(self, req):
        return SimpleNamespace(decision="pending", instance_id=INSTANCE, task_ids=[], exception_type=None)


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
    from bisheng.knowledge.application import upload_approval_execution as exe

    staging = FakeStaging()
    sent: list[dict] = []
    provider_calls: list[dict] = []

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
        AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-WeKnora", type=3, tenant_id=TENANT)),
    )
    monkeypatch.setattr(
        "bisheng.approval.domain.repositories.approval_instance_repository.ApprovalInstanceRepository.get_instance",
        AsyncMock(
            return_value=SimpleNamespace(
                id=INSTANCE, status=ApprovalInstanceStatus.APPROVED, business_name="测试-WeKnora"
            )
        ),
    )
    monkeypatch.setattr(exe.upload_approval_staging, "delete_batch", staging.delete_batch)
    monkeypatch.setattr(exe.upload_approval_staging, "open_item", staging.open_item)
    monkeypatch.setattr(exe, "_session", _session_factory(session))
    monkeypatch.setattr("bisheng.core.database.get_async_db_session", _session_factory(session))

    class FakeProviderUpload(FakeSpace):
        async def acreate_provider_file(
            self,
            *,
            knowledge,
            parent_id,
            request_key,
            file_name,
            byte_count,
            checksum,
            chunks,
            port,
            user_limit,
            tenant_limit,
        ):
            body = b""
            async for chunk in chunks:
                body += chunk
            provider_calls.append(
                {
                    "request_key": request_key,
                    "name": file_name,
                    "parent_id": parent_id,
                    "bytes": body,
                    "checksum": checksum,
                }
            )
            return SimpleNamespace(file_id=900 + len(provider_calls))

        def upload_application_factory(self):
            return self

    provider = FakeProviderUpload()

    async def admission(service, space_id):
        return SimpleNamespace(
            port=SimpleNamespace(context=SimpleNamespace(operation="upload"), send=None),
            user_limit=None,
            tenant_limit=None,
        )

    async def tree(service, row, items):
        return {"docs": 4242}

    monkeypatch.setattr(exe, "_provider_admission", admission)
    monkeypatch.setattr(exe, "_prepare_provider_tree", tree)
    monkeypatch.setattr(exe, "_build_service", lambda applicant, evidence: provider)

    holder = SimpleNamespace(
        session=session,
        staging=staging,
        sent=sent,
        provider=provider,
        provider_calls=provider_calls,
        exe=exe,
    )

    holder.application = lambda: UploadApprovalSubmitApplication(
        space=FakeSpace(),
        session_factory=_session_factory(session),
        repository=UploadApprovalRepository(),
        staging=staging,
        scenario_repository=FakeScenarioRepository(),
        gate=FakeGate(),
        department_space_lookup=_no_department_space,
        space_lookup=AsyncMock(return_value=SimpleNamespace(id=SPACE, name="测试-WeKnora", type=3, tenant_id=TENANT)),
    )
    return holder


async def _apply_and_submit(chain) -> int:
    app = chain.application()
    created = await app.create_request(space_id=SPACE, parent_id=None, batch_key="batch-provider-1", items=ITEMS)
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
    await app.submit(request_id=created["request_id"])
    return created["request_id"]


class TestProviderChain:
    async def test_no_provider_call_before_the_approval(self, chain):
        await _apply_and_submit(chain)

        assert chain.provider_calls == []
        assert len(chain.staging.objects) == 2

    async def test_approval_replays_the_staged_bytes_once(self, chain):
        request_id = await _apply_and_submit(chain)

        result = await chain.exe.execute_approved_upload(
            instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
        )

        assert result["status"] == "executed"
        assert [call["name"] for call in chain.provider_calls] == ["a.md", "b.md"]
        assert [call["bytes"] for call in chain.provider_calls] == [b"\x00\x00\x00", b"\x00\x00\x00\x00"]
        assert chain.provider_calls[0]["checksum"] == "a" * 64
        # Request keys are stable per (batch, item), so a retry resolves the
        # provider's own operation instead of uploading again.
        assert chain.provider_calls[0]["request_key"] == f"f027:{request_id}:0"
        assert chain.provider_calls[1]["request_key"] == f"f027:{request_id}:1"
        # The directory in the relative path was prepared on the provider side.
        assert chain.provider_calls[1]["parent_id"] == 4242
        assert chain.staging.objects == {}
        assert len(chain.sent) == 1

    async def test_a_retry_only_replays_the_missing_file(self, chain, monkeypatch):
        request_id = await _apply_and_submit(chain)

        original = chain.provider.acreate_provider_file
        seen: list[str] = []

        async def flaky(**kwargs):
            if kwargs["file_name"] == "b.md" and "b.md" not in seen:
                seen.append("b.md")
                raise RuntimeError("provider timeout")
            return await original(**kwargs)

        chain.provider.acreate_provider_file = flaky
        with pytest.raises(RuntimeError, match="provider timeout"):
            await chain.exe.execute_approved_upload(
                instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
            )

        chain.provider_calls.clear()
        result = await chain.exe.execute_approved_upload(
            instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
        )

        assert result["status"] == "executed"
        assert [call["name"] for call in chain.provider_calls] == ["b.md"]
        row = await UploadApprovalRepository().afind_by_id(chain.session, tenant_id=TENANT, request_id=request_id)
        assert row.status == UploadApprovalStatus.EXECUTED

    async def test_an_unusable_binding_fails_without_sending_anything(self, chain, monkeypatch):
        request_id = await _apply_and_submit(chain)

        async def unusable(service, space_id):
            raise chain.exe.UploadApprovalEvidenceMismatch("external upload unusable")

        monkeypatch.setattr(chain.exe, "_provider_admission", unusable)

        with pytest.raises(chain.exe.UploadApprovalEvidenceMismatch):
            await chain.exe.execute_approved_upload(
                instance_id=INSTANCE, payload_snapshot={"tenant_id": TENANT, "space_id": SPACE}
            )

        assert chain.provider_calls == []
        row = await UploadApprovalRepository().afind_by_id(chain.session, tenant_id=TENANT, request_id=request_id)
        assert row.status == UploadApprovalStatus.FAILED
        # Bytes are kept for the administrator's retry.
        assert len(chain.staging.objects) == 2
