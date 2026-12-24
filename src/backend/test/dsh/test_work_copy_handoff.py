"""The source ends at registration. A retry must never create another target."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from bisheng.dsh.domain.schemas.work_files import Copy
from bisheng.dsh.domain.services.work_files import clean_tenant
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus
from test.dsh.test_work_files import chunks, copy_space, create, env, upload  # noqa: F401


@pytest.mark.parametrize("change", ["remove", "replace"])
@pytest.mark.parametrize("before", [True, False])
async def test_source_change_at_registration(env, change, before):  # noqa: F811
    first = await create(env.files)
    file_id, version = first["file_id"], first["version_id"]
    request = Copy(request_id="copy", version_id=version, space_id=42)
    space = copy_space()
    check = space._upload_execution_guard = AsyncMock()
    dispatch = AsyncMock()

    async def mutate():
        if change == "remove":
            await env.files.remove(file_id, version, "remove")
        else:
            reservation = await env.files.reserve(upload(b"edit", "update", version))
            await env.files.content(reservation["task_id"], chunks(b"edit"))

    async def stage(**kwargs):
        await space._upload_execution_guard()
        if before:
            await mutate()
        async with env.files.repo.sessions() as session, session.begin():
            row = KnowledgeFile(id=82, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")
            session.add(row)
            await space._upload_registration_hook(session, row.id)
        if not before:
            await mutate()
        await space._upload_execution_guard()
        await dispatch(row.id)
        await space._upload_execution_guard()
        return [row]

    space.add_file.side_effect = stage
    if before:
        with pytest.raises(HTTPException):
            await env.files.copy(file_id, request, space)
        dispatch.assert_not_awaited()
        async with env.files.repo.transaction() as rows:
            assert await rows.db.get(KnowledgeFile, 82) is None
    else:
        result = await env.files.copy(file_id, request, space)
        dispatch.assert_awaited_once_with(82)
        assert check.await_count == 4
        assert space._require_action.await_count == 5
        assert result["file_id"] == 82 and result["status"] == "committed"
        env.now += 86401
        await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
        assert await env.files.task(result["task_id"]) == result
    assert space._upload_execution_guard is check


@pytest.mark.parametrize("case", ["broker", "lost_ack", "processing", "deadline"])
async def test_ready_copy_failure_uses_space_retry_without_second_registration(env, case):  # noqa: F811
    first = await create(env.files)
    request = Copy(request_id="add", version_id=first["version_id"], space_id=42)
    space = copy_space()

    async def stage(**kwargs):
        async with env.files.repo.sessions() as session, session.begin():
            row = KnowledgeFile(id=82, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")
            session.add(row)
            await space._upload_registration_hook(session, row.id)
        await space._upload_ready_hook(row.id)
        if case == "lost_ack":
            space.upload_dispatched = True
        elif case == "processing":
            async with env.files.repo.transaction() as rows:
                (await rows.db.get(KnowledgeFile, 82)).status = KnowledgeFileStatus.PROCESSING.value
        elif case == "deadline":
            env.now += 86401
            await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
        raise TimeoutError

    space.add_file.side_effect = stage
    with pytest.raises(TimeoutError):
        await env.files.copy(first["file_id"], request, space)
    result = await env.files.task(env.files.operation("add"))
    expected = {
        "broker": KnowledgeFileStatus.FAILED,
        "lost_ack": KnowledgeFileStatus.WAITING,
        "processing": KnowledgeFileStatus.PROCESSING,
        "deadline": KnowledgeFileStatus.TIMEOUT,
    }[case]
    assert result["status"] == "committed"
    assert result["processing_status"] == expected.value and result["file_id"] == 82
    assert await env.files.copy(first["file_id"], request, space) == result
    space.add_file.assert_awaited_once()
    async with env.files.repo.transaction() as rows:
        assert (await rows.db.get(KnowledgeFile, 82)).status == expected.value
