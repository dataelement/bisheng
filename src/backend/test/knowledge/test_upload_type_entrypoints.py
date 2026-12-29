"""Exercise real registration entrypoints with side-effect sentinels."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError
from bisheng.knowledge.domain.services import knowledge_service as kb
from bisheng.knowledge.domain.services import knowledge_space_service as spaces


class ReachedSideEffect(Exception):
    pass


def forbid_side_effect(*args, **kwargs):
    raise ReachedSideEffect("Registration proceeded beyond the expected type gate")


@pytest.fixture
def configured_types(monkeypatch):
    from bisheng.knowledge.domain.services import upload_type_policy

    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", lambda: ("txt", "pdf"))


def test_formal_file_registration_rejects_before_duplicate_or_object_write(monkeypatch, configured_types):
    monkeypatch.setattr(kb, "file_download", Mock(return_value=("/unused/a.exe", "a.exe")))
    monkeypatch.setattr(kb.os.path, "getsize", Mock(return_value=10))
    monkeypatch.setattr(kb.KnowledgeService, "get_upload_file_original_name", Mock(return_value="a.exe"))
    duplicate = Mock(side_effect=forbid_side_effect)
    monkeypatch.setattr(kb.KnowledgeFileDao, "get_file_by_condition", duplicate)
    with pytest.raises(KnowledgeFileNotSupportedError):
        kb.KnowledgeService.process_one_file(
            SimpleNamespace(user_id=1),
            SimpleNamespace(id=5, type=0),
            SimpleNamespace(file_path="a.exe", excel_rule=None),
            {},
        )
    duplicate.assert_not_called()


async def test_gui_space_add_file_rejects_before_process_or_task(monkeypatch, configured_types):
    service = spaces.KnowledgeSpaceService(request=Mock(), login_user=SimpleNamespace(user_id=1, tenant_id=1))
    service._require_recycle_open_space = AsyncMock()
    service._require_action = AsyncMock()
    service._ensure_space_async_task_tenant_consistency = Mock()
    monkeypatch.setattr(spaces.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=5, type=3)))
    monkeypatch.setattr(
        spaces.QuotaService, "get_knowledge_space_upload_limit_bytes", AsyncMock(side_effect=forbid_side_effect)
    )
    monkeypatch.setattr(kb.KnowledgeService, "get_upload_file_original_name", Mock(return_value="a.exe"))
    process = Mock(side_effect=forbid_side_effect)
    monkeypatch.setattr(kb.KnowledgeService, "process_one_file", process)
    with pytest.raises(KnowledgeFileNotSupportedError):
        await service.add_file(5, ["/tmp/a.exe"])
    process.assert_not_called()
    service._require_action.assert_awaited_once_with("knowledge_space", 5, "upload_file")


async def test_folder_upload_rejects_before_creating_directory(monkeypatch, configured_types):
    service = spaces.KnowledgeSpaceService(request=Mock(), login_user=SimpleNamespace(user_id=1, tenant_id=1))
    service._require_action = AsyncMock()
    service._ensure_space_async_task_tenant_consistency = Mock()
    monkeypatch.setattr(spaces.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=5, type=3)))
    monkeypatch.setattr(spaces.SpaceFileDao, "count_folder_by_name", AsyncMock(side_effect=forbid_side_effect))
    monkeypatch.setattr(kb.KnowledgeService, "get_upload_file_original_name", Mock(return_value="a.exe"))
    create = AsyncMock(side_effect=forbid_side_effect)
    monkeypatch.setattr(spaces.KnowledgeFileDao, "aadd_file", create)
    with pytest.raises(KnowledgeFileNotSupportedError):
        await service.upload_folder_items(
            5, [SimpleNamespace(relative_path="root/a.exe", file_path="/tmp/a.exe", size=10)]
        )
    create.assert_not_awaited()


async def test_space_permission_failure_precedes_type_policy(monkeypatch):
    from fastapi import HTTPException

    from bisheng.knowledge.domain.services import upload_type_policy

    service = spaces.KnowledgeSpaceService(request=Mock(), login_user=SimpleNamespace(user_id=1, tenant_id=1))
    service._require_recycle_open_space = AsyncMock()
    service._require_action = AsyncMock(side_effect=HTTPException(403))
    rules = Mock(side_effect=forbid_side_effect)
    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", rules)
    with pytest.raises(HTTPException) as error:
        await service.add_file(5, ["/tmp/a.exe"])
    assert error.value.status_code == 403
    rules.assert_not_called()


@pytest.mark.parametrize("name,blocked", [("a.exe", True), ("a.pdf", False)])
async def test_approval_formalization_checks_current_rules_before_creating_graph(
    monkeypatch, configured_types, name, blocked
):
    from bisheng.knowledge.domain.models.knowledge_space_file_change_request import KnowledgeSpaceFileChangeAction
    from bisheng.knowledge.domain.models.knowledge_space_upload_stage import KnowledgeSpaceUploadStageState

    request = SimpleNamespace(
        action=KnowledgeSpaceFileChangeAction.UPLOAD,
        upload_stage_id=1,
        tenant_id=1,
        space_id=5,
        applicant_user_id=1,
        file_name=name,
        file_size=10,
        content_hash="fixture",
    )
    stage = SimpleNamespace(
        id=1,
        tenant_id=1,
        space_id=5,
        uploader_user_id=1,
        file_name=name,
        file_size=10,
        content_hash="fixture",
        state=KnowledgeSpaceUploadStageState.ATTACHED,
    )
    repository = SimpleNamespace(find_duplicate_file=AsyncMock(side_effect=forbid_side_effect))
    with pytest.raises(KnowledgeFileNotSupportedError if blocked else ReachedSideEffect):
        await spaces.KnowledgeSpaceService.add_file_in_uow(
            session=SimpleNamespace(in_transaction=lambda: True),
            request=request,
            stage=stage,
            mutation_repository=repository,
        )
    if blocked:
        repository.find_duplicate_file.assert_not_awaited()
    else:
        repository.find_duplicate_file.assert_awaited_once()


async def test_gui_targeted_staging_rejects_before_storage(monkeypatch, configured_types):
    import inspect
    from io import BytesIO

    from fastapi import UploadFile

    from bisheng.knowledge.api.endpoints import knowledge as endpoint

    monkeypatch.setattr(endpoint.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=5, type=3)))
    monkeypatch.setattr(endpoint, "validate_knowledge_upload_file_size", Mock())
    original_name = AsyncMock(side_effect=forbid_side_effect)
    monkeypatch.setattr(endpoint.KnowledgeService, "save_upload_file_original_name", original_name)
    owner = SimpleNamespace(_require_read_permission=AsyncMock())
    file = UploadFile(file=BytesIO(b"fixture"), filename="payload.exe", size=7)
    with pytest.raises(KnowledgeFileNotSupportedError):
        await inspect.unwrap(endpoint.upload_knowledge_file)(
            request=Mock(),
            login_user=SimpleNamespace(user_id=1),
            knowledge_id=5,
            file=file,
            space_service=owner,
            stage_service=Mock(),
        )
    original_name.assert_not_awaited()
    owner._require_read_permission.assert_awaited_once_with(5)


@pytest.mark.parametrize("resource_type", [0, 1])
async def test_library_async_registration_rejects_before_quota_or_rows(monkeypatch, configured_types, resource_type):
    row = SimpleNamespace(id=5, type=resource_type, user_id=1)
    monkeypatch.setattr(kb.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=row))
    permission = AsyncMock()
    monkeypatch.setattr(kb.KnowledgeService.permission_service, "ensure_knowledge_write_async", permission)
    monkeypatch.setattr(kb.KnowledgeService, "ensure_knowledge_upload_tenant_consistency", Mock())
    monkeypatch.setattr(kb.KnowledgeService, "get_upload_file_original_name", Mock(return_value="a.exe"))
    counter = AsyncMock(side_effect=forbid_side_effect)
    monkeypatch.setattr(kb.KnowledgeFileDao, "aget_user_upload_total_file_size", counter)
    with pytest.raises(KnowledgeFileNotSupportedError):
        await kb.KnowledgeService.asave_knowledge_file(
            SimpleNamespace(user_id=1), SimpleNamespace(knowledge_id=5, file_list=[SimpleNamespace(file_path="a.exe")])
        )
    permission.assert_awaited_once()
    counter.assert_not_awaited()


def test_library_sync_registration_rejects_before_quota_or_rows(monkeypatch, configured_types):
    monkeypatch.setattr(kb.KnowledgeDao, "query_by_id", Mock(return_value=SimpleNamespace(id=5, type=0, user_id=1)))
    permission = Mock()
    monkeypatch.setattr(kb.KnowledgeService.permission_service, "ensure_knowledge_write_sync", permission)
    monkeypatch.setattr(kb.KnowledgeService, "ensure_knowledge_upload_tenant_consistency", Mock())
    monkeypatch.setattr(kb.KnowledgeService, "get_upload_file_original_name", Mock(return_value="a.exe"))
    counter = Mock(side_effect=forbid_side_effect)
    monkeypatch.setattr(kb.KnowledgeFileDao, "get_user_upload_total_file_size", counter)
    with pytest.raises(KnowledgeFileNotSupportedError):
        kb.KnowledgeService.save_knowledge_file(
            SimpleNamespace(user_id=1), SimpleNamespace(knowledge_id=5, file_list=[SimpleNamespace(file_path="a.exe")])
        )
    permission.assert_called_once()
    counter.assert_not_called()


@pytest.mark.parametrize("resource_type", [0, 3])
async def test_real_replacement_services_recheck_types_before_retry(monkeypatch, configured_types, resource_type):
    user = SimpleNamespace(user_id=1, tenant_id=1)
    row = SimpleNamespace(id=5, type=resource_type, user_id=1)
    file = SimpleNamespace(id=7, knowledge_id=5, file_name="a.pdf", file_level_path="")
    monkeypatch.setattr(kb.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=row))
    monkeypatch.setattr(kb.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[file]))
    monkeypatch.setattr(kb.KnowledgeService.permission_service, "ensure_knowledge_write_async", AsyncMock())
    monkeypatch.setattr(kb.KnowledgeService, "ensure_knowledge_upload_tenant_consistency", Mock())
    payload = {"file_objs": [{"id": 7, "object_name": "tmp/replacement.exe", "remark": '{"new_name":"a.exe"}'}]}
    if resource_type == 0:
        with pytest.raises(KnowledgeFileNotSupportedError):
            await kb.KnowledgeService.retry_files(Mock(), user, payload)
    else:
        owner = spaces.KnowledgeSpaceService(request=Mock(), login_user=user)
        owner._require_read_permission = AsyncMock()
        owner._ensure_space_async_task_tenant_consistency = Mock()
        owner._require_resource_action = AsyncMock()
        with pytest.raises(KnowledgeFileNotSupportedError):
            await owner.retry_space_files(5, payload)
        owner._require_resource_action.assert_awaited_once()


def test_replacement_helper_does_not_restrict_reparse_of_old_formal_content(monkeypatch):
    from bisheng.knowledge.domain.services import upload_type_policy

    rules = Mock(side_effect=forbid_side_effect)
    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", rules)
    kb.KnowledgeService.validate_replacement_file_types(
        [SimpleNamespace(id=7, file_name="old.mp4")], {7: {"object_name": "formal/old.mp4"}}
    )
    rules.assert_not_called()
