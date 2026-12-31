"""Commit failures against a temporary SQL catalog and a simulated MinIO client."""

import asyncio
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest
from minio.error import S3Error
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.models.config import Config
from bisheng.dsh.domain.repositories import settings
from bisheng.dsh.domain.services import updates
from bisheng.dsh.infrastructure import update_storage
from test.dsh.test_update_archive import bundle as bundle


@pytest.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/catalog.db")
    async with engine.begin() as connection:
        await connection.run_sync(Config.__table__.create)
    monkeypatch.setattr(settings, "get_async_db_session", lambda: AsyncSession(engine))
    monkeypatch.setenv("BISHENG_UPDATE_EDITION", "sample")
    storage = Mock()
    client = storage.minio_client_sync
    client.get_bucket_policy.side_effect = S3Error(None, "NoSuchBucketPolicy", "", "", "", "")
    monkeypatch.setattr(update_storage, "get_minio_storage_sync", lambda: storage)
    try:
        yield engine, client
    finally:
        await engine.dispose()


async def upload(service, bundle, tenant=7):
    file = bundle()
    return await service.upload(tenant, file, "bundle.zip", file.getbuffer().nbytes, "notes")


async def test_cancel_waits_for_background_upload_before_cleanup(store, bundle):
    _, client = store
    service = updates.UpdateService()
    started, resume = Event(), Event()
    stored = set()

    def put(bucket, key, path):
        started.set()
        assert resume.wait(5) and Path(path).is_file()
        stored.add(key)

    client.fput_object.side_effect = put
    client.remove_object.side_effect = lambda bucket, key: stored.remove(key)
    request = asyncio.create_task(upload(service, bundle))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        for _ in range(2):
            request.cancel()
            await asyncio.sleep(0)
            assert not request.done()
        client.remove_object.assert_not_called()
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert client.fput_object.call_count == client.remove_object.call_count == 3
    assert not stored and not (await service.read(7)).releases


async def test_database_rejects_write_then_upload_retries(store, bundle):
    engine, client = store
    service = updates.UpdateService()
    await upload(service, bundle, tenant=8)
    async with engine.begin() as connection:
        await connection.exec_driver_sql(
            "CREATE TRIGGER reject_update BEFORE UPDATE ON config BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )
    client.fput_object.reset_mock()
    with pytest.raises(IntegrityError, match="disk full"):
        await upload(service, bundle)
    keys = {call.args[1] for call in client.fput_object.call_args_list}
    assert keys and all(key.startswith("7/sample/") for key in keys)
    assert {call.args[1] for call in client.remove_object.call_args_list} == keys
    assert not (await service.read(7)).releases
    assert len((await service.read(8)).releases) == 1
    async with engine.begin() as connection:
        await connection.exec_driver_sql("DROP TRIGGER reject_update")
    draft = await upload(service, bundle)
    assert (await service.read(7)).releases[0].id == draft["id"]
    assert all(draft["id"] not in key for key in keys)


@pytest.mark.parametrize("failure", [ConnectionError, asyncio.CancelledError])
async def test_commit_reply_lost_keeps_draft_and_rejects_duplicate(store, bundle, monkeypatch, failure):
    _, client = store
    service = updates.UpdateService()
    commit = AsyncSession.commit

    async def lose_reply(session):
        await commit(session)
        raise failure

    monkeypatch.setattr(AsyncSession, "commit", lose_reply)
    with pytest.raises(failure):
        await upload(service, bundle)
    (draft,) = (await service.read(7)).releases
    assert {service.prefix(draft) + name for name in draft.files} == {
        c.args[1] for c in client.fput_object.call_args_list
    }
    with pytest.raises(updates.DshOperationConflictError):
        await upload(service, bundle)
    client.remove_object.assert_not_called()


async def test_uncertain_commit_and_unavailable_catalog_preserve_original_error(store, bundle, monkeypatch):
    _, client = store
    service = updates.UpdateService()
    monkeypatch.setattr(AsyncSession, "commit", AsyncMock(side_effect=ConnectionError("commit failed")))
    monkeypatch.setattr(settings.DshSettingsRepository, "read", AsyncMock(side_effect=[None, OSError("offline")]))
    log = Mock()
    monkeypatch.setattr(updates, "logger", log)
    with pytest.raises(ConnectionError, match="commit failed"):
        await upload(service, bundle)
    client.remove_object.assert_not_called()
    assert log.exception.call_args.args[1].startswith("7/sample/")


@pytest.mark.parametrize("persistent", [False, True])
async def test_racing_upload_only_retries_failed_cleanup_key(store, bundle, monkeypatch, persistent):
    _, client = store
    service = updates.UpdateService()
    winner = await upload(service, bundle)
    monkeypatch.setattr(service, "read", AsyncMock(return_value=updates.Catalog()))
    client.fput_object.reset_mock()
    client.remove_object.side_effect = [OSError(), OSError() if persistent else None, None, None]
    log = Mock()
    monkeypatch.setattr(update_storage, "logger", log)
    with pytest.raises(updates.DshOperationConflictError):
        await upload(service, bundle)
    keys = [c.args[1] for c in client.fput_object.call_args_list]
    assert all(winner["id"] not in key for key in keys)
    assert [c.args[1] for c in client.remove_object.call_args_list] == [keys[0], *keys]
    assert log.exception.called is persistent
