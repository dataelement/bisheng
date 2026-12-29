"""Cross-folder upload replacement must finish parent projection before ingestion."""

import runpy
from contextlib import nullcontext
from copy import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from bisheng.core.storage.minio import minio_manager
from bisheng.knowledge.domain.services import knowledge_space_service as space
from bisheng.worker.knowledge import file_worker


@pytest.fixture
def replacement(monkeypatch, configured_upload_type_source):
    service = space.KnowledgeSpaceService(None, SimpleNamespace(user_id=7, user_name="editor"))
    source = SimpleNamespace(
        id=42,
        knowledge_id=137,
        file_level_path="/8/9",
        level=2,
        file_name="a.txt",
        object_name="original/42.txt",
        split_rule="{}",
        update_time=1,
        file_type=space.FileType.FILE.value,
    )
    current = copy(source)
    session = SimpleNamespace(get=AsyncMock(return_value=current), commit=AsyncMock())
    storage = SimpleNamespace(copy_object=AsyncMock(), bucket="files", tmp_bucket="tmp")
    adapter = SimpleNamespace(project_approved_move=AsyncMock())
    enqueue = Mock()
    monkeypatch.setattr(space, "get_async_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(minio_manager, "get_minio_storage", AsyncMock(return_value=storage))
    monkeypatch.setattr(file_worker.retry_knowledge_file_celery, "delay", enqueue)
    monkeypatch.setattr(
        space.KnowledgeDao,
        "aquery_by_id",
        AsyncMock(
            return_value=SimpleNamespace(
                type=space.KnowledgeTypeEnum.SPACE.value,
            )
        ),
    )
    monkeypatch.setattr(space.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[source]))
    for name in (
        "_require_read_permission",
        "_require_resource_action",
        "authorize_upload_stage",
        "update_folder_update_time",
        "_permission_actor",
    ):
        monkeypatch.setattr(service, name, AsyncMock())
    monkeypatch.setattr(service, "_ensure_space_async_task_tenant_consistency", Mock())
    monkeypatch.setattr(service, "_resource_adapter", AsyncMock(return_value=adapter))
    monkeypatch.setattr(
        service,
        "_get_folder_for_action",
        AsyncMock(
            return_value=SimpleNamespace(
                id=11,
                file_level_path="/10",
            )
        ),
    )
    monkeypatch.setattr(space.KnowledgeDao, "async_update_knowledge_update_time_by_id", AsyncMock())
    # The global test bootstrap substitutes a placeholder base class.
    utils = runpy.run_path(str(Path(space.__file__).with_name("knowledge_utils.py")))["KnowledgeUtils"]
    monkeypatch.setattr(utils, "preview_cache_key_for_split_rule", Mock(return_value="preview"))
    monkeypatch.setattr(service, "prepare_retry_file", utils.prepare_retry_file, raising=False)
    order = Mock()
    order.attach_mock(adapter.project_approved_move, "project")
    order.attach_mock(storage.copy_object, "copy")
    order.attach_mock(session.commit, "commit")
    order.attach_mock(enqueue, "enqueue")
    payload = {"id": 42, "file_level_path": "", "object_name": "tmp/new.txt", "split_rule": "{}"}
    return SimpleNamespace(
        service=service,
        current=current,
        session=session,
        adapter=adapter,
        order=order,
        payload=payload,
        request={"file_objs": [payload]},
    )


@pytest.mark.parametrize(
    ("path", "parent", "depth"), [("", ("knowledge_space", "137"), 0), ("/10/11", ("folder", "11"), 2)]
)
async def test_replace_switches_parent_before_enqueue(replacement, path, parent, depth):
    case = replacement
    case.payload["file_level_path"] = path
    await case.service.retry_space_files(137, case.request)
    assert [entry[0] for entry in case.order.mock_calls] == ["project", "copy", "commit", "enqueue"]
    args = case.adapter.project_approved_move.await_args.kwargs
    assert args["old_parent"] == ("folder", "9")
    assert args["new_parent"] == parent
    assert args["new_ancestors"] == tuple(filter(None, path.split("/")))
    assert case.current.file_level_path == path and case.current.level == depth
    assert case.order.mock_calls[-1] == call.enqueue(42, "preview", None)


async def test_projection_failure_preserves_original_without_parsing(replacement):
    case = replacement
    case.adapter.project_approved_move.side_effect = [RuntimeError("permission"), None]
    with pytest.raises(RuntimeError, match="permission"):
        await case.service.retry_space_files(137, case.request)
    assert case.current.file_level_path == "/8/9" and case.current.object_name == "original/42.txt"
    assert [entry[0] for entry in case.order.mock_calls] == ["project", "project"]
    assert case.adapter.project_approved_move.await_args.kwargs["revert"] is True


async def test_commit_failure_reverses_projection(replacement):
    case = replacement
    case.session.commit.side_effect = RuntimeError("database")
    with pytest.raises(RuntimeError, match="database"):
        await case.service.retry_space_files(137, case.request)
    assert [entry[0] for entry in case.order.mock_calls] == ["project", "copy", "commit", "project"]
    assert case.adapter.project_approved_move.await_args.kwargs["revert"] is True


async def test_concurrent_move_blocks_stale_replacement(replacement):
    case = replacement
    case.current.file_level_path = "/12"
    with pytest.raises(space.SpaceFileChangeConflictError):
        await case.service.retry_space_files(137, case.request)
    assert not case.order.mock_calls


async def test_same_folder_uses_existing_retry(replacement, monkeypatch):
    case = replacement
    case.payload["file_level_path"] = "/8/9"
    retry = AsyncMock(return_value=([], {"/8/9"}))
    monkeypatch.setattr(case.service, "process_retry_files", retry)
    await case.service.retry_space_files(137, case.request)
    retry.assert_awaited_once()
    assert not case.order.mock_calls


async def test_cross_folder_pdf_replacement_recounts_pages_and_keeps_upload_origin(replacement):
    case = replacement
    case.payload.update(
        object_name="tmp/new.pdf", remark='{"new_name":"new.pdf"}',
        split_rule='{"knowledge_id":137,"_open_api_upload":true}',
    )
    await case.service.retry_space_files(137, case.request)
    assert case.current.split_rule == case.payload["split_rule"]
    assert case.order.mock_calls[-1] == call.enqueue(42, "preview", None, recount_pdf_pages=True)
