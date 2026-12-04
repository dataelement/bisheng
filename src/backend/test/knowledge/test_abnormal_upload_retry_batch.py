import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.knowledge_space import (
    KnowledgeFileStaleMembershipRetryForbiddenError,
    KnowledgeFileTerminalRetryForbiddenError,
    KnowledgeFileViolationRetryForbiddenError,
)
from bisheng.knowledge.domain.services.abnormal_upload_service import AbnormalUploadService


class _File:
    def __init__(self, file_id: int, status: int = 3, remark: str | None = None):
        self.id = file_id
        self.status = status
        if remark is not None:
            self.remark = remark
        else:
            self.remark = '{"reason":"sensitive_check","hits":[{"word":"违规词"}]}' if status == 7 else "failed"
        self.updater_id = None
        self.updater_name = None
        self.tenant_id = 1
        self.knowledge_id = 8


class _Repo:
    def __init__(self):
        self.session = SimpleNamespace(commit=AsyncMock())
        self.listed = None
        self.violation_ids: set[int] = set()
        self.remarks: dict[int, str] = {}

    async def lock_abnormal_source_file(self, file_id: int):
        if file_id == 9:
            return None
        status = 7 if file_id in self.violation_ids else 3
        return _File(file_id, status=status, remark=self.remarks.get(file_id))

    async def list_abnormal_source_uploads(self, **kwargs):
        self.listed = kwargs
        return [{"file_id": 1, "company_name": "首钢"}], 1


@pytest.mark.asyncio
async def test_retry_batch_counts_missing_files_and_keeps_dispatched_ones(monkeypatch):
    dispatched: list[int] = []

    async def _dispatch(**kwargs):
        dispatched.append(int(kwargs["file_id"]))

    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.abnormal_upload_service.AuditLogDao.ainsert_v2",
        AsyncMock(),
    )
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=_Repo(),
        space_service=SimpleNamespace(),
        dispatcher=_dispatch,
    )

    result = await service.retry_batch([4, 9])

    assert result == {"retried": 1, "failed": 1}
    assert dispatched == [4]


@pytest.mark.asyncio
async def test_retry_rejects_violation_without_dispatch_or_state_change(monkeypatch):
    dispatched: list[int] = []

    async def _dispatch(**kwargs):
        dispatched.append(int(kwargs["file_id"]))

    repo = _Repo()
    repo.violation_ids = {7}
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
        dispatcher=_dispatch,
    )

    with pytest.raises(KnowledgeFileViolationRetryForbiddenError):
        await service.retry(7)

    assert dispatched == []
    repo.session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_retry_batch_skips_violation_and_keeps_other_failures(monkeypatch):
    dispatched: list[int] = []

    async def _dispatch(**kwargs):
        dispatched.append(int(kwargs["file_id"]))

    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.abnormal_upload_service.AuditLogDao.ainsert_v2",
        AsyncMock(),
    )
    repo = _Repo()
    repo.violation_ids = {7}
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
        dispatcher=_dispatch,
    )

    result = await service.retry_batch([4, 7, 9])

    assert result == {"retried": 1, "failed": 2}
    assert dispatched == [4]


@pytest.mark.asyncio
async def test_retry_rejects_stale_membership_without_dispatch(monkeypatch):
    dispatched: list[int] = []

    async def _dispatch(**kwargs):
        dispatched.append(int(kwargs["file_id"]))

    repo = _Repo()
    repo.remarks[5] = (
        '{"status_code":10953,"data":{"exception":'
        '"[routing_version_mismatch] stale membership generation 2 < current 3"}}'
    )
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
        dispatcher=_dispatch,
    )

    with pytest.raises(KnowledgeFileStaleMembershipRetryForbiddenError):
        await service.retry(5)

    assert dispatched == []
    repo.session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_retry_rejects_encrypted_file_without_dispatch():
    dispatched: list[int] = []

    async def _dispatch(**kwargs):
        dispatched.append(int(kwargs["file_id"]))

    repo = _Repo()
    repo.remarks[6] = json.dumps({"status_code": 10958, "data": {"reason": "encrypted"}})
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
        dispatcher=_dispatch,
    )

    with pytest.raises(KnowledgeFileTerminalRetryForbiddenError):
        await service.retry(6)

    assert dispatched == []
    repo.session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_list_uploads_adds_failure_display():
    repo = _Repo()

    async def _list(**kwargs):
        repo.listed = kwargs
        return [
            {
                "file_id": 1,
                "status": 3,
                "remark": json.dumps({"status_code": 10953, "data": {"exception": "MinerU returned invalid response"}}),
                "auto_delete_exempt": False,
            }
        ], 1

    repo.list_abnormal_source_uploads = _list
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
    )

    result = await service.list_uploads(page=1, page_size=20)
    item = result["data"][0]
    assert item["failure_reason"] == "解析服务报错。"
    assert item["error_message"] == "MinerU returned invalid response"
    assert item["retryable"] is True


@pytest.mark.asyncio
async def test_list_uploads_passes_org_name_filters():
    repo = _Repo()
    service = AbnormalUploadService(
        login_user=SimpleNamespace(
            user_id=3,
            user_name="运营",
            tenant_id=1,
            role_names=["平台管理员"],
            is_global_super=False,
        ),
        file_repository=repo,
        space_service=SimpleNamespace(),
    )

    await service.list_uploads(
        page=1,
        page_size=20,
        uploader_company="首钢",
        uploader_department="设备部",
        uploader_office="点检科",
    )

    assert repo.listed["uploader_company"] == "首钢"
    assert repo.listed["uploader_department"] == "设备部"
    assert repo.listed["uploader_office"] == "点检科"
