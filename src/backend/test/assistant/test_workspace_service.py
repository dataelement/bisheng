"""Durable files and fencing contracts (AC-31, AC-34, AC-41..47, AC-66)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.common.errcode.assistant import AssistantWorkspaceBusyError, AssistantWorkspaceUnavailableError
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.session import MessageSession


class MemoryObjects:
    def __init__(self):
        self.objects = {}

    def put(self, key, data):
        self.objects[key] = bytes(data)

    def get(self, key):
        return self.objects.get(key)

    def delete(self, key):
        self.objects.pop(key, None)

    def keys(self, prefix):
        return [key for key in self.objects if key.startswith(prefix)]


@pytest.fixture
def service(runtime_db):
    now = [datetime(2026, 12, 11, 0, 0)]
    svc = WorkspaceService(
        sessions=runtime_db.sessions,
        sync_sessions=runtime_db.sync_sessions,
        store=MemoryObjects(),
        clock=lambda: now[0],
    )
    return svc, now


async def test_empty_workspace_is_metadata_only(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    assert not svc.store.objects
    await svc.finish(run)


async def test_client_context_selector_cannot_create_an_unissued_workspace(service, runtime_context):
    svc, _ = service
    selected = replace(runtime_context, context_id="a" * 32, require_existing_context=True)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.begin(selected)
    assert svc.store.objects == {}


async def test_attachment_metadata_uses_owned_files_and_discards_caller_urls(service, runtime_context):
    from bisheng.assistant.domain.services.attachment_service import AttachmentService
    from bisheng.common.errcode.assistant import AssistantAttachmentInvalidError

    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    AttachmentService(backend).add_bytes("original.txt", b"private original")
    file = (await svc.publish(run, backend))[0]
    resolved = await svc.input_metadata(
        runtime_context, [{"file_id": file.id, "file_name": "forged", "file_url": "http://other/private"}]
    )
    assert resolved[0]["file_name"] == "original.txt"
    assert resolved[0]["file_url"] == f"/api/v1/assistant/runtime/files/{file.id}"
    with pytest.raises(AssistantAttachmentInvalidError):
        await svc.input_metadata(runtime_context, [{"file_id": "unknown"}])
    backend.cleanup()


async def test_private_files_become_committed_and_restore_without_cache(service, runtime_context):
    svc, _ = service
    first = await svc.begin(runtime_context)
    backend = await svc.backend(first)
    backend.write("/output/result.txt", "version one")
    assert "version one" in backend.read("/output/result.txt").file_data["content"]
    before = await svc.files(first.workspace_id, batch_key="default")
    assert before == []
    published = await svc.publish(first, backend)
    assert len(published) == 1
    backend.cleanup()
    second = await svc.begin(runtime_context)
    restored = await svc.backend(second)
    assert "version one" in restored.read("/output/result.txt").file_data["content"]
    await svc.finish(second)
    restored.cleanup()


async def test_same_path_keeps_file_id_but_changes_immutable_object(service, runtime_context):
    svc, _ = service
    first = await svc.begin(runtime_context)
    b1 = await svc.backend(first)
    b1.write("output/report.txt", "one")
    old = (await svc.publish(first, b1))[0]
    first_object = old.object_key
    second = await svc.begin(runtime_context)
    b2 = await svc.backend(second)
    b2.write("output/report.txt", "two")
    new = (await svc.publish(second, b2))[0]
    assert old.id == new.id and first_object != new.object_key
    assert svc.store.get(first_object) == b"one"
    assert svc.store.get(new.object_key) == b"two"
    b1.cleanup()
    b2.cleanup()


async def test_only_one_writer_and_expired_writer_cannot_publish(service, runtime_context):
    svc, now = service
    old = await svc.begin(runtime_context)
    b1 = await svc.backend(old)
    b1.write("output/late.txt", "old")
    with pytest.raises(AssistantWorkspaceBusyError):
        await svc.begin(runtime_context)
    now[0] += timedelta(seconds=91)
    current = await svc.begin(runtime_context)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.publish(old, b1)
    assert await svc.files(current.workspace_id, batch_key="default") == []
    await svc.finish(current)
    b1.cleanup()


async def test_close_rejects_late_write_publish_and_reopen(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.write("output/file.txt", "before close")
    await svc.close(run.workspace_id)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        backend.put_file("output/file.txt", b"late")
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.publish(run, backend)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.begin(runtime_context)
    backend.cleanup()


async def test_ephemeral_calls_never_inherit_files(service, runtime_context):
    svc, _ = service
    context = replace(runtime_context, source_channel="assistant_openapi_ws")
    one = await svc.begin(context)
    backend = await svc.backend(one)
    backend.write("output/a.txt", "first round")
    await svc.publish(one, backend)
    two = await svc.begin(context)
    assert one.workspace_id != two.workspace_id
    assert await svc.files(two.workspace_id, batch_key="default") == []
    await svc.finish(two)
    backend.cleanup()


async def test_batch_views_do_not_include_other_batch_outputs(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context, batch_key="batch-a")
    a = await svc.backend(run)
    a.write("output/same.txt", "A")
    await svc.publish(run, a, release=False)
    run_b = replace(run, batch_key="batch-b")
    b = await svc.backend(run_b)
    assert b.read("output/same.txt").error
    b.write("output/same.txt", "B")
    await svc.publish(run_b, b)
    assert (await svc.files(run.workspace_id, batch_key="batch-a"))[0].content_hash != (
        await svc.files(run.workspace_id, batch_key="batch-b")
    )[0].content_hash
    a.cleanup()
    b.cleanup()


async def test_input_is_readonly_and_not_reclassified_by_model(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.put_file("uploads/id/original.txt", b"original", role="input", trusted=True)
    assert backend.write("uploads/id/original.txt", "mutated").error
    assert "original" in backend.read("uploads/id/original.txt").file_data["content"]
    assert backend.write("../other/file", "escape").error
    await svc.finish(run)
    backend.cleanup()


async def test_other_tenant_cannot_read_or_publish_workspace(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.write("output/private.txt", "private")
    with tenant_execution_scope(202):
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await svc.files(run.workspace_id)
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await svc.publish(run, backend)
    await svc.finish(run)
    backend.cleanup()


async def test_parent_deleted_before_publication_refuses_files(service, runtime_context, runtime_db):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.write("output/late.txt", "not delivered")
    async with runtime_db.sessions() as session, session.begin():
        parent = (await session.execute(select(MessageSession).where(MessageSession.chat_id == "chat-a"))).scalar_one()
        parent.is_delete = True
        session.add(parent)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.publish(run, backend)
    assert await svc.files(run.workspace_id) == []
    await svc.finish(run)
    backend.cleanup()


async def test_run_renewal_cannot_extend_lost_debug_window(service, runtime_context):
    svc, now = service
    context = replace(runtime_context, source_channel="assistant_debug", context_id="window-a", debug_owner_id=7)
    run = await svc.begin(context)
    now[0] += timedelta(seconds=80)
    await svc.renew(run)
    now[0] += timedelta(seconds=41)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await svc.renew(run)
    await svc.close(run.workspace_id)


async def test_format_warning_survives_publication(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.write("output/bad.pdf", "This is plain text, not a PDF")
    assert backend.writes["output/bad.pdf"].warning == "format_mismatch"
    published = await svc.publish(run, backend)
    assert published[0].warning == "format_mismatch"
    backend.cleanup()


async def test_skill_secrets_cannot_escape_through_id_paths_or_grep(service, runtime_context):
    svc, _ = service
    run = await svc.begin(runtime_context)
    backend = await svc.backend(run)
    backend.skill_files = {"skills/by-id/12/demo/secrets/db.txt": b"private-password-value"}
    backend.skill_aliases = {"skills/demo": "skills/by-id/12/demo"}
    assert backend.read("skills/by-id/12/demo/secrets/db.txt").error
    assert backend.read("skills/demo/secrets/db.txt").error
    assert "private-password-value" not in repr(backend.grep("private-password-value"))
    assert backend.download_files(["skills/by-id/12/demo/secrets/db.txt"])[0].error
    await svc.finish(run)
    backend.cleanup()
