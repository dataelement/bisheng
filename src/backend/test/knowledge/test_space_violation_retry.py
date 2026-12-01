from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFileStatus
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


def _file(file_id: int, status: int, *, file_type: str = FileType.FILE.value, path: str = ""):
    return SimpleNamespace(
        id=file_id,
        knowledge_id=10,
        status=status,
        file_type=file_type,
        file_level_path=path,
    )


def _space_service():
    service = object.__new__(KnowledgeSpaceService)
    service.login_user = SimpleNamespace(user_id=1, user_name="admin", is_global_super=False)
    service._require_read_permission = AsyncMock()
    service._ensure_space_async_task_tenant_consistency = Mock()
    service._require_document_content_manager = AsyncMock(return_value=object())
    service._require_resource_permission = AsyncMock()
    service.process_retry_files = AsyncMock(return_value=([], set()))
    service.update_folder_update_time = AsyncMock()
    service.normalize_file_category_code = lambda value: value
    service.normalize_business_domain_code = lambda value: value
    return service


@pytest.mark.asyncio
async def test_space_batch_retry_excludes_violation_files(monkeypatch):
    service = _space_service()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=10)),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.aget_file_by_ids",
        AsyncMock(
            return_value=[
                _file(1, KnowledgeFileStatus.FAILED.value),
                _file(2, KnowledgeFileStatus.VIOLATION.value),
                _file(3, KnowledgeFileStatus.TIMEOUT.value),
            ]
        ),
    )
    update_status = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.aupdate_file_status",
        update_status,
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_pdf_artifact_service.request_pdf_artifact_generation",
        AsyncMock(),
    )
    dispatch = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_parse_dispatch_service.dispatch_knowledge_parse_task",
        dispatch,
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceContentStat.enqueue_file_stat_async",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.async_update_knowledge_update_time_by_id",
        AsyncMock(),
    )

    await service.batch_retry_failed_files(10, [1, 2, 3])

    update_status.assert_awaited_once()
    assert update_status.await_args.args[0] == [1, 3]
    assert [call.kwargs["file_id"] for call in dispatch.await_args_list] == [1, 3]


@pytest.mark.asyncio
async def test_space_folder_retry_skips_violation_children(monkeypatch):
    service = _space_service()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=10)),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.aget_file_by_ids",
        AsyncMock(
            return_value=[
                _file(4, KnowledgeFileStatus.SUCCESS.value, file_type=FileType.DIR.value, path="/4"),
            ]
        ),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.SpaceFileDao.get_children_by_prefix",
        AsyncMock(
            return_value=[
                _file(5, KnowledgeFileStatus.FAILED.value),
                _file(6, KnowledgeFileStatus.VIOLATION.value),
            ]
        ),
    )
    update_status = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.aupdate_file_status",
        update_status,
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_pdf_artifact_service.request_pdf_artifact_generation",
        AsyncMock(),
    )
    dispatch = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_parse_dispatch_service.dispatch_knowledge_parse_task",
        dispatch,
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceContentStat.enqueue_file_stat_async",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.async_update_knowledge_update_time_by_id",
        AsyncMock(),
    )

    await service.batch_retry_failed_files(10, [4])

    assert update_status.await_args.args[0] == [5]
    assert [call.kwargs["file_id"] for call in dispatch.await_args_list] == [5]


@pytest.mark.asyncio
async def test_retry_space_files_filters_violation_before_processing(monkeypatch):
    service = _space_service()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=10, type=KnowledgeTypeEnum.SPACE.value)),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.aget_file_by_ids",
        AsyncMock(
            return_value=[
                _file(1, KnowledgeFileStatus.FAILED.value),
                _file(2, KnowledgeFileStatus.VIOLATION.value),
            ]
        ),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeService.apply_manual_upload_tags",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceContentStat.enqueue_file_stat_async",
        AsyncMock(),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.async_update_knowledge_update_time_by_id",
        AsyncMock(),
    )

    await service.retry_space_files(
        10,
        {
            "file_objs": [
                {"id": 1, "split_rule": "{}", "file_level_path": "/1"},
                {"id": 2, "split_rule": "{}", "file_level_path": "/2"},
            ],
            "file_category_code": None,
            "file_subcategory_code": None,
            "business_domain_code": None,
        },
    )

    processed = service.process_retry_files.await_args.args[0]
    assert [file.id for file in processed] == [1]
    service._require_document_content_manager.assert_awaited_once()
    assert service._require_document_content_manager.await_args.args[0].id == 1


@pytest.mark.asyncio
async def test_general_knowledge_retry_filters_violation_only_for_spaces(monkeypatch):
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_service.KnowledgeFileDao.aget_file_by_ids",
        AsyncMock(
            return_value=[
                _file(1, KnowledgeFileStatus.FAILED.value),
                _file(2, KnowledgeFileStatus.VIOLATION.value),
            ]
        ),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_service.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=10, user_id=1, type=KnowledgeTypeEnum.SPACE.value)),
    )
    monkeypatch.setattr(KnowledgeService.permission_service, "ensure_knowledge_write_async", AsyncMock())
    monkeypatch.setattr(KnowledgeService, "process_retry_files", AsyncMock(return_value=([], set())))
    monkeypatch.setattr(KnowledgeService, "apply_manual_upload_tags", AsyncMock())
    monkeypatch.setattr(KnowledgeService, "upload_knowledge_file_hook", Mock())
    monkeypatch.setattr(KnowledgeService, "update_folder_update_time", AsyncMock())

    await KnowledgeService.retry_files(
        request=SimpleNamespace(),
        login_user=SimpleNamespace(user_id=1),
        req_data={"file_objs": [{"id": 1, "split_rule": "{}"}, {"id": 2, "split_rule": "{}"}]},
    )

    processed = KnowledgeService.process_retry_files.await_args.args[0]
    assert [file.id for file in processed] == [1]


@pytest.mark.asyncio
async def test_general_knowledge_retry_does_not_change_normal_library(monkeypatch):
    files = [
        _file(1, KnowledgeFileStatus.FAILED.value),
        _file(2, KnowledgeFileStatus.VIOLATION.value),
    ]
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_service.KnowledgeFileDao.aget_file_by_ids",
        AsyncMock(return_value=files),
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_service.KnowledgeDao.aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=10, user_id=1, type=0)),
    )
    monkeypatch.setattr(KnowledgeService.permission_service, "ensure_knowledge_write_async", AsyncMock())
    monkeypatch.setattr(KnowledgeService, "process_retry_files", AsyncMock(return_value=([], set())))
    monkeypatch.setattr(KnowledgeService, "apply_manual_upload_tags", AsyncMock())
    monkeypatch.setattr(KnowledgeService, "upload_knowledge_file_hook", Mock())
    monkeypatch.setattr(KnowledgeService, "update_folder_update_time", AsyncMock())

    await KnowledgeService.retry_files(
        request=SimpleNamespace(),
        login_user=SimpleNamespace(user_id=1),
        req_data={"file_objs": [{"id": 1, "split_rule": "{}"}, {"id": 2, "split_rule": "{}"}]},
    )

    processed = KnowledgeService.process_retry_files.await_args.args[0]
    assert [file.id for file in processed] == [1, 2]
