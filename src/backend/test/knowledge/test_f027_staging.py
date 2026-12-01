"""F027: staging bytes are verified before they can ever be replayed.

The fake bucket below is a plain dict so the tests observe exact object keys,
what survives a rejected upload, and that a batch delete is idempotent.
"""

import hashlib

import pytest

from bisheng.knowledge.application import upload_approval_staging as staging


class FakeResponse:
    def __init__(self, data: bytes):
        self._data = data
        self._offset = 0
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._data) - self._offset
        block = self._data[self._offset : self._offset + size]
        self._offset += len(block)
        return block

    def close(self) -> None:
        self.closed = True

    def release_conn(self) -> None:
        return None


class FakeStorage:
    bucket = "knowledge"

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.removed: list[str] = []
        self.fail_on_put = False
        self.holds_update = False

    def put_object_sync(self, *, bucket_name, object_name, file, content_type="", length=None, **kwargs):
        if self.fail_on_put:
            raise RuntimeError("bucket unavailable")
        payload = file.read()
        if length is not None and len(payload) != length:
            raise AssertionError(f"length mismatch: declared {length}, streamed {len(payload)}")
        self.objects[object_name] = payload

    def get_object_sync(self, bucket_name=None, object_name=None):
        if object_name not in self.objects:
            raise FileNotFoundError(object_name)
        return self.objects[object_name]

    def download_object_sync(self, bucket_name=None, object_name=None):
        if object_name not in self.objects:
            raise FileNotFoundError(object_name)
        return FakeResponse(self.objects[object_name])

    def remove_object_sync(self, bucket_name=None, object_name=None):
        self.removed.append(object_name)
        self.objects.pop(object_name, None)


@pytest.fixture()
def storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(staging, "_storage", lambda: fake)
    return fake


async def _chunks(*blocks: bytes):
    for block in blocks:
        yield block


async def test_object_key_keeps_the_name_readable_but_harmless():
    key = staging.object_key(
        tenant_id=7,
        request_id=12,
        index=3,
        file_name="财务/报告 2026(v1).docx",
        sha256="0123456789abcdef",
    )
    assert key == "approval-staging/7/12/3-01234567-财务_报告_2026_v1_.docx"
    # Every key stays under this batch's prefix: no traversal, no sibling batch.
    assert key.startswith(staging.batch_prefix(tenant_id=7, request_id=12))
    assert ".." not in key and "//" not in key


async def test_object_key_truncates_long_names_and_keeps_the_extension():
    key = staging.object_key(tenant_id=1, request_id=1, index=0, file_name="a" * 200 + ".docx", sha256="deadbeef")
    tail = key.rsplit("-", 1)[-1]
    assert tail.endswith(".docx")
    assert len(tail) <= staging._SAFE_NAME_MAX


async def test_put_item_stores_the_verified_bytes(storage):
    payload = "hello 毕昇".encode()
    key = await staging.put_item(
        tenant_id=7,
        request_id=12,
        index=0,
        file_name="a.md",
        sha256=hashlib.sha256(payload).hexdigest(),
        size=len(payload),
        chunks=_chunks(payload[:4], payload[4:]),
    )
    assert storage.objects[key] == payload


async def test_put_item_rejects_a_short_body_without_leaving_an_object(storage):
    with pytest.raises(staging.StagedItemMismatch):
        await staging.put_item(
            tenant_id=7,
            request_id=12,
            index=0,
            file_name="a.md",
            sha256=hashlib.sha256(b"abc").hexdigest(),
            size=10,
            chunks=_chunks(b"abc"),
        )
    assert storage.objects == {}


async def test_put_item_rejects_a_digest_mismatch(storage):
    payload = b"actual bytes"
    with pytest.raises(staging.StagedItemMismatch):
        await staging.put_item(
            tenant_id=7,
            request_id=12,
            index=0,
            file_name="a.md",
            sha256=hashlib.sha256(b"other bytes").hexdigest(),
            size=len(payload),
            chunks=_chunks(payload),
        )
    assert storage.objects == {}


async def test_put_item_removes_a_partial_object_when_storage_fails(storage):
    storage.fail_on_put = True
    with pytest.raises(RuntimeError, match="bucket unavailable"):
        await staging.put_item(
            tenant_id=7,
            request_id=12,
            index=0,
            file_name="a.md",
            sha256=hashlib.sha256(b"abc").hexdigest(),
            size=3,
            chunks=_chunks(b"abc"),
        )
    digest = hashlib.sha256(b"abc").hexdigest()[:8]
    assert storage.removed == [f"approval-staging/7/12/0-{digest}-a.md"]


async def test_open_item_returns_bytes_and_reports_a_missing_object(storage):
    storage.objects["approval-staging/7/12/0-x-a.md"] = b"kept"
    assert await staging.open_item({"staged_object": "approval-staging/7/12/0-x-a.md"}) == b"kept"
    with pytest.raises(staging.StagedItemMissing):
        await staging.open_item({"staged_object": "approval-staging/7/12/9-x-gone.md"})
    with pytest.raises(staging.StagedItemMissing):
        await staging.open_item({})


async def test_download_to_path_materialises_the_object(storage, tmp_path):
    storage.objects["approval-staging/7/12/0-x-a.md"] = b"body"
    target = tmp_path / "item.bin"
    await staging.download_to_path({"staged_object": "approval-staging/7/12/0-x-a.md"}, str(target))
    assert target.read_bytes() == b"body"

    with pytest.raises(staging.StagedItemMissing):
        await staging.download_to_path({"staged_object": "approval-staging/7/12/9-x-gone.md"}, str(target))


async def test_delete_batch_is_idempotent_and_skips_keyless_rows(storage):
    storage.objects["approval-staging/7/12/0-x-a.md"] = b"a"
    manifest = [{"index": 0, "staged_object": "approval-staging/7/12/0-x-a.md"}, {"index": 1}]

    assert await staging.delete_batch(tenant_id=7, request_id=12, manifest=manifest) == 1
    assert storage.objects == {}
    # Second pass over the same manifest must not raise.
    assert await staging.delete_batch(tenant_id=7, request_id=12, manifest=manifest) == 1
