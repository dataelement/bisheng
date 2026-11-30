"""Runtime-audit GC must be able to finish on a deployment that never exported.

The worker sweeps terminal jobs every minute and deletes their artifact prefix from
`bisheng-apps`. That bucket only exists after the first export (`put` creates it),
so on a fresh or reset deployment the sweep met `NoSuchBucket` before it could mark
the job complete: the same 50 rows stayed GC candidates and every sweep logged a
traceback, forever. A missing bucket is proof that nothing is left to delete.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.app_governance.domain.services import runtime_audit_storage as storage_module


class FakeBucket:
    """A MinIO client surface limited to existence, listing and object removal."""

    def __init__(self, *, exists=True, objects=()):
        self.exists = exists
        self.remaining = list(objects)
        self.listed = 0
        self.removed = []

    def bucket_exists(self, bucket_name):
        return self.exists

    def list_objects(self, bucket_name, prefix="", recursive=False):
        self.listed += 1
        for name in list(self.remaining):
            if name.startswith(prefix):
                yield SimpleNamespace(object_name=name)


class FakeStorage:
    def __init__(self, bucket):
        self.minio_client_sync = bucket
        self.deleted = []

    async def check_bucket_exists(self, bucket_name):
        return self.minio_client_sync.bucket_exists(bucket_name)

    async def remove_object(self, bucket_name=None, object_name=None):
        self.deleted.append(object_name)
        self.minio_client_sync.remaining = [name for name in self.minio_client_sync.remaining if name != object_name]


def _install(monkeypatch, storage):
    monkeypatch.setattr(storage_module, "get_minio_storage", AsyncMock(return_value=storage))
    return storage


async def test_remove_prefix_is_a_no_op_when_the_bucket_never_existed(monkeypatch):
    bucket = FakeBucket(exists=False)
    storage = _install(monkeypatch, FakeStorage(bucket))

    await storage_module.RuntimeAuditStorage().remove_prefix("runtime-audit/1/job-1/")

    assert bucket.listed == 0, "listing a missing bucket is what raised NoSuchBucket"
    assert storage.deleted == []


async def test_remove_prefix_deletes_only_the_job_prefix(monkeypatch):
    bucket = FakeBucket(
        objects=[
            "runtime-audit/1/job-1/1-1/manifest.json",
            "runtime-audit/1/job-1/1-1/part-00000000.csv",
            "runtime-audit/1/job-2/1-1/manifest.json",
        ]
    )
    storage = _install(monkeypatch, FakeStorage(bucket))

    await storage_module.RuntimeAuditStorage().remove_prefix("runtime-audit/1/job-1/")

    assert sorted(storage.deleted) == [
        "runtime-audit/1/job-1/1-1/manifest.json",
        "runtime-audit/1/job-1/1-1/part-00000000.csv",
    ]
    assert bucket.remaining == ["runtime-audit/1/job-2/1-1/manifest.json"]


async def test_get_reports_a_miss_instead_of_raising_when_the_bucket_is_absent(monkeypatch):
    bucket = FakeBucket(exists=False)
    storage = _install(monkeypatch, FakeStorage(bucket))
    storage.get_object = AsyncMock(side_effect=AssertionError("must not read a missing bucket"))

    assert await storage_module.RuntimeAuditStorage().get("runtime-audit/1/job/manifest.json") is None
    storage.get_object.assert_not_awaited()


@pytest.fixture
def jobs(monkeypatch):
    """A repository whose GC sweep sees the given jobs, in order."""
    queued = []
    captured = {}

    class Repo:
        def __init__(self, *args, **kwargs):
            pass

        async def recoverable(self):
            return []

        async def gc_candidates(self):
            return list(queued)

        async def terminate(self, tenant_id, job_id, status):
            for job in queued:
                if job.id == job_id:
                    job.terminated = status

        async def mark_gc_complete(self, tenant_id, job_id):
            for job in queued:
                if job.id == job_id:
                    job.gc_done = True

        async def clear_snapshots(self):
            return None

    monkeypatch.setattr(
        "bisheng.app_governance.domain.repositories.runtime_audit_export_repository.RuntimeAuditExportRepository",
        Repo,
    )
    from bisheng.worker.runtime_audit import tasks

    monkeypatch.setattr(tasks, "run_async_task", lambda factory: captured.setdefault("factory", factory))
    return queued, captured


def _job(ident, *, lease_until=None, status="expired"):
    return SimpleNamespace(
        id=ident,
        tenant_id=1,
        status=status,
        lease_until=lease_until,
        terminated=None,
        gc_done=False,
    )


async def test_one_unreachable_job_does_not_starve_the_rest(monkeypatch, jobs):
    queued, captured = jobs
    bad, good = _job("bad"), _job("good")
    queued.extend([bad, good])
    remove = AsyncMock(side_effect=[RuntimeError("minio down"), None])
    monkeypatch.setattr(
        "bisheng.app_governance.domain.services.runtime_audit_storage.RuntimeAuditStorage.remove_prefix", remove
    )
    from bisheng.worker.runtime_audit import tasks

    tasks.runtime_audit_reconcile.run()
    await captured["factory"]()

    assert remove.await_count == 2, "the second job must still be attempted"
    # The failing row keeps no completion mark, so the next sweep retries it.
    assert (bad.gc_done, good.gc_done) == (False, True)
    # Both were fenced by the time the removal was attempted.
    assert (bad.terminated, good.terminated) == ("expired", "expired")


async def test_a_leased_job_is_skipped_until_its_lease_expires(monkeypatch, jobs):
    from datetime import datetime, timedelta

    queued, captured = jobs
    leased = _job("leased", lease_until=datetime.utcnow() + timedelta(minutes=5))
    queued.append(leased)
    remove = AsyncMock()
    monkeypatch.setattr(
        "bisheng.app_governance.domain.services.runtime_audit_storage.RuntimeAuditStorage.remove_prefix", remove
    )
    from bisheng.worker.runtime_audit import tasks

    tasks.runtime_audit_reconcile.run()
    await captured["factory"]()

    remove.assert_not_awaited()
    assert leased.terminated is None and leased.gc_done is False


async def test_async_bucket_check_is_not_recursive():
    """`check_bucket_exists` used to await itself, so every caller recursed forever."""
    from bisheng.core.storage.minio.minio_storage import MinioStorage

    storage = object.__new__(MinioStorage)
    storage.minio_client_sync = Mock()
    storage.minio_client_sync.bucket_exists.return_value = True

    assert await storage.check_bucket_exists("bisheng-apps") is True
    storage.minio_client_sync.bucket_exists.assert_called_once_with("bisheng-apps")
