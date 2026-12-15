# ruff: noqa: F811
"""Browser liveness, crash recovery and retryable private cleanup (AC-43,45..47,66)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from bisheng.common.errcode.assistant import AssistantWorkspaceUnavailableError
from test.assistant.test_workspace_service import service  # noqa: F401


async def test_debug_cleanup_uses_browser_liveness_not_run_renewal(service, runtime_context):
    workspace, now = service
    context = replace(
        runtime_context, source_channel="assistant_debug", chat_id=None, context_id="window", debug_owner_id=7
    )
    run = await workspace.begin(context)
    backend = await workspace.backend(run)
    backend.write("output/file.txt", "temporary")
    await workspace.publish(run, backend, release=False)
    now[0] += timedelta(seconds=70)
    # A healthy backend run does not extend the browser's 120-second lifetime.
    await workspace.renew(run)
    now[0] += timedelta(seconds=51)
    result = await workspace.maintain_tenant()
    assert result["closed"] == 1 and not workspace.store.objects
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await workspace.files(run.workspace_id)


async def test_abandoned_ephemeral_and_unsent_context_are_reaped(service, runtime_context):
    workspace, now = service
    ephemeral = await workspace.begin(replace(runtime_context, source_channel="assistant_openapi_ws", chat_id=None))
    pending = await workspace.prepare_context(replace(runtime_context, chat_id=None, context_id="pending"))
    now[0] += timedelta(seconds=91)
    result = await workspace.maintain_tenant()
    assert result["closed"] == 1
    now[0] += timedelta(minutes=30)
    result = await workspace.maintain_tenant()
    assert result["closed"] == 1
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await workspace.files(ephemeral.workspace_id)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await workspace.files(pending.id)


async def test_failed_delete_retains_retry_and_tombstone_rescans_late_put(service, runtime_context):
    workspace, _ = service
    run = await workspace.begin(runtime_context)
    backend = await workspace.backend(run)
    backend.write("output/a.txt", "one")
    await workspace.publish(run, backend)
    await workspace.close(run.workspace_id)
    original = workspace.store.delete
    workspace.store.delete = lambda key: (_ for _ in ()).throw(OSError("storage down"))
    result = await workspace.maintain_tenant()
    assert result["failures"] == 1 and workspace.store.objects
    workspace.store.delete = original
    await workspace.maintain_tenant()
    assert not workspace.store.objects
    workspace.store.put(f"assistant-workspace/101/{run.workspace_id}/runs/late/hash/output/a.txt", b"late")
    await workspace.maintain_tenant()
    assert not workspace.store.objects  # durable tombstone remains discoverable


async def test_open_workspace_keeps_current_bytes_but_removes_obsolete_versions(service, runtime_context):
    workspace, _ = service
    first = await workspace.begin(runtime_context)
    b1 = await workspace.backend(first)
    b1.write("output/a.txt", "one")
    old = (await workspace.publish(first, b1))[0]
    old_key = old.object_key
    second = await workspace.begin(runtime_context)
    b2 = await workspace.backend(second)
    b2.write("output/a.txt", "two")
    current = (await workspace.publish(second, b2))[0]
    await workspace.maintain_tenant()
    assert old_key not in workspace.store.objects
    assert workspace.store.get(current.object_key) == b"two"


async def test_cleanup_cannot_cross_tenant(service, runtime_context):
    from bisheng.core.context.tenant import tenant_execution_scope

    workspace, _ = service
    run = await workspace.begin(runtime_context)
    backend = await workspace.backend(run)
    backend.write("output/a.txt", "keep")
    await workspace.publish(run, backend)
    with tenant_execution_scope(202):
        assert (await workspace.maintain_tenant())["removed"] == 0
    assert workspace.store.objects
