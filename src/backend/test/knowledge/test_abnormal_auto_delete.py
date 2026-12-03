import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile
from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
    KnowledgeFileRepositoryImpl,
)
from bisheng.knowledge.domain.services.abnormal_auto_delete_service import (
    AbnormalAutoDeleteService,
    auto_delete_category,
)


def _remark(code: int, reason: str | None = None) -> str:
    data = {"reason": reason} if reason else {}
    return json.dumps({"status_code": code, "data": data})


def _file(
    file_id: int,
    status: int,
    remark: str,
    *,
    exempt: bool = False,
    age_hours: int = 30,
    reference_document_id: int | None = None,
    entry_type: str | None = None,
):
    return SimpleNamespace(
        id=file_id,
        status=status,
        remark=remark,
        abnormal_auto_delete_exempt=exempt,
        update_time=datetime(2026, 12, 3, 12, 0) - timedelta(hours=age_hours),
        reference_document_id=reference_document_id,
        entry_type=entry_type,
    )


@pytest.mark.parametrize(
    ("status", "remark", "expected"),
    [
        (3, _remark(10958, "encrypted"), "encrypted"),
        (3, _remark(10958, "damaged"), "damaged"),
        (3, _remark(10913), "damaged"),
        (3, _remark(10914), "unsupported"),
        (3, json.dumps({"status_code": 10953, "data": {"exception": "stale membership generation 2 < 3"}}), "stale"),
        (7, json.dumps({"reason": "sensitive_check", "hits": [{"word": "x"}]}), "violation"),
        (3, _remark(10953), None),
        (3, _remark(10958, "unknown"), None),
        (6, _remark(10915), None),
        (7, json.dumps({"reason": "other"}), None),
        (2, _remark(10958, "encrypted"), None),
        (3, "not-json", None),
    ],
)
def test_auto_delete_category(status, remark, expected):
    assert auto_delete_category(status, remark) == expected


class _Repo:
    def __init__(self, candidates, locked, *, versioned_ids=()):
        self.candidates = candidates
        self.locked = locked
        self.versioned_ids = set(versioned_ids)
        self.session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
        self.cutoff = None
        self.limit = None
        self.claimed_ids: set[int] = set()
        self.deleted_ids: set[int] = set()

    async def list_auto_delete_candidates(self, *, cutoff, limit):
        self.cutoff = cutoff
        self.limit = limit
        return self.candidates

    async def lock_abnormal_source_file(self, file_id):
        return self.locked.get(file_id)

    async def has_document_version(self, file_id):
        return file_id in self.versioned_ids

    async def claim_auto_delete(self, file_id, *, now, stale_before, cutoff):
        if file_id in self.deleted_ids or file_id in self.claimed_ids:
            return False
        self.claimed_ids.add(file_id)
        return True

    async def release_auto_delete_claim(self, file_id):
        self.claimed_ids.discard(file_id)


class _Space:
    def __init__(self, failing_ids=(), repo=None):
        self.failing_ids = set(failing_ids)
        self.repo = repo
        self.deleted = []

    async def delete_file(self, file_id, *, skip_space_permission, require_statuses):
        assert skip_space_permission is True
        assert require_statuses == {3, 7}
        if file_id in self.failing_ids:
            raise RuntimeError("protected by distribution")
        self.deleted.append(file_id)
        if self.repo is not None:
            self.repo.deleted_ids.add(file_id)


@pytest.mark.asyncio
async def test_service_deletes_only_eligible_candidates(monkeypatch):
    now = datetime(2026, 12, 3, 12, 0)
    candidates = [
        _file(1, 3, _remark(10958, "encrypted")),
        _file(2, 3, _remark(10953)),
        _file(3, 3, _remark(10958, "encrypted"), exempt=True),
        _file(4, 7, json.dumps({"reason": "sensitive_check"})),
        _file(5, 3, json.dumps({"status_code": 10953, "data": {"exception": "stale membership generation 2 < 3"}})),
        _file(6, 3, _remark(10958, "damaged")),
        _file(7, 3, _remark(10958, "encrypted")),
        _file(8, 3, _remark(10958, "encrypted"), age_hours=23),
        _file(9, 3, _remark(10958, "encrypted"), reference_document_id=99),
        _file(10, 3, _remark(10958, "encrypted"), entry_type="manager"),
        _file(11, 3, _remark(10958, "encrypted")),
    ]
    locked = {item.id: item for item in candidates}
    repo = _Repo(candidates, locked, versioned_ids={11})
    space = _Space(failing_ids={6})
    audit = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.abnormal_auto_delete_service.AuditLogDao.ainsert_v2",
        audit,
    )

    service = AbnormalAutoDeleteService(
        tenant_id=1,
        file_repository=repo,
        now=now,
        limit=50,
        space_service_factory=lambda tenant_id: space,
    )
    result = await service.run()

    assert repo.cutoff == now - timedelta(hours=24)
    assert repo.limit == 50
    assert space.deleted == [1, 4, 5, 7]
    assert result == {"scanned": 11, "deleted": 4, "skipped": 6, "failed": 1}
    audited_ids = sorted(int(call.kwargs["target_id"]) for call in audit.await_args_list)
    assert audited_ids == [1, 4, 5, 6, 7]
    results = {int(call.kwargs["target_id"]): call.kwargs["metadata"]["result"] for call in audit.await_args_list}
    assert results[6] == "delete_failed"
    assert results[7] == "deleted_to_recycle"


@pytest.mark.asyncio
async def test_service_skips_candidate_that_became_exempt_or_too_young(monkeypatch):
    now = datetime(2026, 12, 3, 12, 0)
    candidate = _file(1, 3, _remark(10958, "encrypted"))
    locked = _file(1, 3, _remark(10958, "encrypted"), exempt=True)
    repo = _Repo([candidate], {1: locked})
    space = _Space()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.abnormal_auto_delete_service.AuditLogDao.ainsert_v2",
        AsyncMock(),
    )

    service = AbnormalAutoDeleteService(
        tenant_id=1,
        file_repository=repo,
        now=now,
        space_service_factory=lambda tenant_id: space,
    )
    result = await service.run()

    assert result["skipped"] == 1
    assert space.deleted == []


@pytest.mark.asyncio
async def test_concurrent_services_delete_a_file_once(monkeypatch):
    now = datetime(2026, 12, 3, 12, 0)
    candidate = _file(99, 3, _remark(10958, "encrypted"))
    repo = _Repo([candidate], {99: candidate})
    space = _Space(repo=repo)
    audit = AsyncMock()
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.abnormal_auto_delete_service.AuditLogDao.ainsert_v2",
        audit,
    )

    def make_service():
        return AbnormalAutoDeleteService(
            tenant_id=1,
            file_repository=repo,
            now=now,
            space_service_factory=lambda tenant_id: space,
        )

    await asyncio.gather(make_service().run(), make_service().run())

    assert space.deleted == [99]
    assert audit.await_count == 1


@pytest.mark.asyncio
async def test_repository_claim_is_atomic(async_db_session):
    now = datetime(2026, 12, 3, 12, 0)
    async_db_session.add(
        KnowledgeFile(
            id=500,
            tenant_id=1,
            knowledge_id=10,
            file_name="a.pdf",
            file_type=FileType.FILE.value,
            status=3,
            update_time=now - timedelta(hours=25),
        )
    )
    await async_db_session.commit()
    repo = KnowledgeFileRepositoryImpl(async_db_session)

    kwargs = {"now": now, "stale_before": now - timedelta(minutes=15), "cutoff": now - timedelta(hours=24)}
    assert await repo.claim_auto_delete(500, **kwargs) is True
    assert await repo.claim_auto_delete(500, **kwargs) is False
    await repo.release_auto_delete_claim(500)
    assert await repo.claim_auto_delete(500, **kwargs) is True
