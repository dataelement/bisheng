from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum
from test.knowledge.test_knowledge_space_service import (
    _load_service_class,
    _make_file,
    _make_login_user,
    _make_space,
)


@asynccontextmanager
async def _noop_db_session():
    """No-op async DB session for tests that don't verify doc/version rows."""
    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    yield session


@pytest.fixture
def service():
    return _load_service_class()(None, _make_login_user())


@pytest.mark.asyncio
@pytest.mark.parametrize("open_api_upload", [False, True])
async def test_department_space_upload_does_not_create_approval_request(service, open_api_upload):
    space = _make_space(auth_type=AuthTypeEnum.PUBLIC)
    added_file = _make_file(file_id=101, knowledge_id=1, file_name="doc.txt")
    added_file.file_size = 1

    with (
        patch.object(service, "preview_cache_key_for_split_rule", return_value="key", create=True),
        patch("bisheng.worker.knowledge.scheduler.enqueue_or_dispatch"),
        patch.object(
            service,
            "_require_action",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
            new_callable=AsyncMock,
            return_value=space,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceFileDao.get_user_total_file_size",
            new_callable=AsyncMock,
            return_value=0,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.QuotaService.get_knowledge_space_upload_limit_bytes",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.QuotaService.get_tenant_storage_remaining_bytes",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeService.process_one_file",
            return_value=added_file,
        ) as mock_process_one_file,
        patch.object(
            service,
            "_initialize_child_resource_permissions",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeFileDao.update",
            side_effect=lambda row: row,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.async_update_knowledge_update_time_by_id",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.get_async_db_session",
            new=_noop_db_session,
        ),
        patch(
            "bisheng.approval.domain.services.approval_service.ApprovalService.create_department_space_upload_request",
            new_callable=AsyncMock,
        ) as mock_create_request,
    ):
        result = await service.add_file(1, ["/tmp/doc.txt"], open_api_upload=open_api_upload)

    assert result[0].id == 101
    mock_process_one_file.assert_called_once()
    assert ("_open_api_upload" in mock_process_one_file.call_args.kwargs["split_rule"]) is open_api_upload
    mock_create_request.assert_not_called()
