"""Ordinary knowledge downloads with real temp files and ZIPs, isolated object storage."""

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest

from bisheng.knowledge.domain.services import knowledge_service as service


@pytest.fixture
def batch(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    user = SimpleNamespace(user_id=9)
    kb = SimpleNamespace(id=7, name="研发 资料", type=service.KnowledgeTypeEnum.NORMAL.value)
    files = [
        SimpleNamespace(id=1, knowledge_id=7, file_name="报告 1.pdf", object_name="obj/1"),
        SimpleNamespace(id=2, knowledge_id=7, file_name="notes.txt", object_name="obj/2"),
    ]
    monkeypatch.setattr(service.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=kb))
    monkeypatch.setattr(service.KnowledgeFileDao, "select_list", lambda ids: [f for f in files if f.id in ids])
    check = AsyncMock(return_value={"1": {"download"}, "2": {"download"}})
    monkeypatch.setattr(service, "batch_check_business_actions", check)
    audit = Mock()
    monkeypatch.setattr(service.KnowledgeService, "_audit_download", audit)
    responses = {"obj/1": Mock(), "obj/2": Mock()}
    responses["obj/1"].stream.return_value = [b"long", b"er"]
    responses["obj/2"].stream.return_value = [b"B"]
    storage = SimpleNamespace(
        tmp_bucket="temporary",
        download_object_sync=Mock(side_effect=lambda object_name: responses[object_name]),
        get_share_link=AsyncMock(return_value="signed-zip"),
        get_share_link_sync=Mock(return_value="signed-original"),
    )

    async def upload(key, path, content_type):
        assert content_type == "application/zip"
        assert path.parent.parent == tmp_path
        assert re.fullmatch(r"[0-9a-f]{32}\.zip", path.name)
        assert set(path.parent.iterdir()) == {path, path.parent / "source"}
        storage.key = key
        with ZipFile(path) as archive:
            assert archive.testzip() is None
            assert len(archive.namelist()) == len(set(archive.namelist()))
            storage.entries = {name: archive.read(name) for name in archive.namelist()}

    storage.put_object_tmp = AsyncMock(side_effect=upload)
    monkeypatch.setattr(service, "get_minio_storage_sync", lambda: storage)

    async def run(ids=None, **kwargs):
        return await service.KnowledgeService.batch_download_files(
            user, kb.id, [1, 2] if ids is None else ids, **kwargs
        )

    return SimpleNamespace(
        run=run,
        kb=kb,
        files=files,
        storage=storage,
        check=check,
        audit=audit,
        user=user,
        responses=responses,
        root=tmp_path,
    )


async def test_normal_download_keeps_names_contents_link_and_audit(batch):
    assert await batch.run() == "signed-zip"
    store = batch.storage
    assert re.fullmatch(r"download/[0-9a-f]{32}/研发 资料\d{8}_\d{4}\.zip", store.key)
    assert store.entries == {"报告 1.pdf": b"longer", "notes.txt": b"B"}
    store.get_share_link.assert_awaited_once_with(store.key, bucket="temporary", clear_host=True, expire_days=7)
    batch.audit.assert_called_once_with(batch.user, batch.kb, 2)
    for response in batch.responses.values():
        response.close.assert_called_once()
        response.release_conn.assert_called_once()
    assert not list(batch.root.iterdir())


@pytest.mark.parametrize("name", ["组/项目", r"组\项目", "目录:报表", "a\x00b", "..", ".", ""])
async def test_names_only_affect_single_display_components(batch, name):
    batch.kb.name = name
    batch.files[0].file_name = name
    await batch.run()
    prefix, folder, display = batch.storage.key.split("/")
    assert prefix == "download" and folder and display.endswith(".zip")
    for label in [display, *batch.storage.entries]:
        assert label not in ("", ".", "..")
        assert not any(ch in label for ch in "/\\:\x00")
    assert list(batch.storage.entries.values()) == [b"longer", b"B"]
    assert not list(batch.root.iterdir())


async def test_absolute_display_names_cannot_write_outside_private_directory(batch):
    original = batch.root / "original.txt"
    original.write_bytes(b"keep")
    batch.files[0].file_name = str(original)
    batch.kb.name = str(batch.root / "archive")
    await batch.run()
    assert list(batch.root.iterdir()) == [original]
    assert original.read_bytes() == b"keep"
    assert list(batch.storage.entries.values()) == [b"longer", b"B"]


async def test_collisions_after_normalization_keep_both_files(batch):
    batch.files[0].file_name = "a/b.txt"
    batch.files[1].file_name = "a_b.txt"
    await batch.run()
    assert batch.storage.entries == {"a_b.txt": b"longer", "a_b (2).txt": b"B"}


async def test_interrupted_stream_does_not_pack_partial_content(batch):
    def broken(size):
        yield b"partial"
        raise OSError("interrupted")

    batch.responses["obj/1"].stream.side_effect = broken
    await batch.run()
    assert batch.storage.entries == {"notes.txt": b"B"}
    batch.responses["obj/1"].release_conn.assert_called_once()
    assert not list(batch.root.iterdir())


async def test_failed_upload_cleans_up_without_issuing_link(batch):
    batch.storage.put_object_tmp.side_effect = OSError("unavailable")
    with pytest.raises(OSError):
        await batch.run()
    batch.storage.get_share_link.assert_not_awaited()
    batch.audit.assert_not_called()
    assert not list(batch.root.iterdir())


async def test_foreign_file_filtered_before_single_original_shortcut(batch):
    batch.files[1].knowledge_id = 8
    assert await batch.run() == "signed-original"
    assert batch.check.await_args.kwargs["resource_ids"] == [1]
    batch.storage.get_share_link_sync.assert_called_once_with("obj/1")
    batch.storage.download_object_sync.assert_not_called()
    batch.storage.put_object_tmp.assert_not_awaited()


async def test_preview_permission_is_not_download_permission(batch):
    batch.check.return_value["2"] = {"visible"}
    with pytest.raises(service.UnAuthorizedError):
        await batch.run()
    batch.storage.download_object_sync.assert_not_called()
    batch.storage.put_object_tmp.assert_not_awaited()
    batch.audit.assert_not_called()


async def test_space_still_delegates_to_existing_exporter(batch):
    batch.kb.type = service.KnowledgeTypeEnum.SPACE.value
    app = SimpleNamespace(aordinary=AsyncMock(return_value={"items": [], "url": "space-url"}))
    assert await batch.run(batch_application=app) == "space-url"
    app.aordinary.assert_awaited_once()
    batch.storage.download_object_sync.assert_not_called()


@pytest.mark.parametrize("ids", [[], [999]])
async def test_no_valid_files_does_not_touch_storage(batch, ids):
    with pytest.raises(service.NotFoundError):
        await batch.run(ids)
    batch.storage.download_object_sync.assert_not_called()
    batch.storage.put_object_tmp.assert_not_awaited()


async def test_failed_fetch_does_not_reuse_previous_response(batch):
    first = batch.responses["obj/1"]
    batch.storage.download_object_sync.side_effect = [first, OSError("unavailable")]
    await batch.run()
    assert batch.storage.entries == {"报告 1.pdf": b"longer"}
    first.close.assert_called_once()
    first.release_conn.assert_called_once()


async def test_duplicate_name_skips_existing_numbered_entry(batch):
    batch.files[0].file_name = "notes (2).txt"
    batch.files.append(SimpleNamespace(id=3, knowledge_id=7, file_name="notes.txt", object_name="obj/1"))
    batch.check.return_value["3"] = {"download"}
    await batch.run([1, 2, 3])
    assert batch.storage.entries == {"notes (2).txt": b"longer", "notes.txt": b"B", "notes (3).txt": b"longer"}
