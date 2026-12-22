"""F111: task-mode pptx preview service.

Covers AC-22 (cached preview reused), AC-23 (failure → 11025, nothing cached, retry
on next open), AC-24 (download-equivalent access + file ownership), AC-25 (both
share shapes), AC-27 (single flight) and AC-28 (the download endpoint keeps its
behaviour after the shared access check is extracted, and only signs keys of
that version). MinIO, Redis and
LibreOffice are faked; CI needs none of them.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import fitz
import pytest

from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.errcode.linsight import LinsightArtifactPreviewError
from bisheng.linsight.domain.services import artifact_preview_service as svc_mod
from bisheng.linsight.domain.services.artifact_preview_service import LinsightArtifactPreviewService

SVID = "ver-1"
OWNER = 7
FILE_KEY = f"linsight/final_result/{SVID}/abc123.pptx"
PREVIEW_KEY = f"linsight/preview/{SVID}/abc123.pdf"
LOCK = f"linsight:pptx_preview:{SVID}:abc123"
FAILED = f"linsight:pptx_preview_failed:{SVID}:abc123"


# --------------------------------------------------------------------------- #
# fakes
# --------------------------------------------------------------------------- #
class FakeMinio:
    bucket = "bisheng"

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.puts = []
        self.gets = []

    async def object_exists(self, bucket_name=None, object_name=None):
        return object_name in self.objects

    async def get_object(self, bucket_name=None, object_name=None):
        self.gets.append(object_name)
        return self.objects.get(object_name)

    async def put_object(self, *, bucket_name=None, object_name, file, content_type="application/octet-stream"):
        self.puts.append(object_name)
        self.objects[object_name] = file

    async def get_share_link(self, object_name, bucket=None, clear_host=True, expire_days=7):
        return f"/bisheng/{object_name}?sig=1"


class FakeRedisConn:
    def __init__(self):
        self.values = {}
        self.set_calls = []

    async def set(self, key, value, nx=False, ex=None):
        self.set_calls.append((key, nx, ex))
        if nx and key in self.values:
            return None
        self.values[key] = value
        return True

    async def get(self, key):
        return self.values.get(key)

    async def eval(self, script, numkeys, key, token):
        # compare-and-delete, as _RELEASE_LOCK_LUA does
        if self.values.get(key) == token:
            del self.values[key]
            return 1
        return 0


class FakeRedis:
    def __init__(self, held=False):
        self.async_connection = FakeRedisConn()
        if held:
            self.async_connection.values[LOCK] = "someone-else"

    async def acluster_nodes(self, key):
        return None


def _version(user_id=OWNER, session_id="sess-1", tenant_id=1):
    return SimpleNamespace(id=SVID, user_id=user_id, session_id=session_id, tenant_id=tenant_id)


def _user(user_id=OWNER, admin=False):
    return SimpleNamespace(user_id=user_id, is_admin=lambda: admin)


def _pdf_bytes(pages=2) -> bytes:
    doc = fitz.open()
    for _ in range(pages):
        doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture()
def env(monkeypatch):
    state = SimpleNamespace(
        minio=FakeMinio({FILE_KEY: b"PK-fake-pptx"}),
        redis=FakeRedis(),
        converted=[],
        convert_result="ok",
        pages=2,
        version=_version(),
    )

    async def fake_minio():
        return state.minio

    async def fake_redis():
        return state.redis

    async def fake_get_by_id(svid):
        return state.version if svid == SVID else None

    def fake_convert(input_path, output_dir=None, timeout=180):
        state.converted.append((os.path.basename(input_path), timeout))
        if state.convert_result is None:
            return None
        os.makedirs(output_dir, exist_ok=True)
        out = os.path.join(output_dir, os.path.splitext(os.path.basename(input_path))[0] + ".pdf")
        with open(out, "wb") as fh:
            fh.write(_pdf_bytes(state.pages) if state.pages else b"%PDF-1.4\n%%EOF\n")
        return out

    monkeypatch.setattr(svc_mod, "get_minio_storage", fake_minio)
    monkeypatch.setattr(svc_mod, "get_redis_client", fake_redis)
    monkeypatch.setattr(svc_mod.LinsightSessionVersionDao, "get_by_id", staticmethod(fake_get_by_id))
    monkeypatch.setattr(svc_mod, "convert_ppt_to_pdf", fake_convert)
    return state


# --------------------------------------------------------------------------- #
# access (AC-24 / AC-25 / AC-28)
# --------------------------------------------------------------------------- #
async def test_owner_and_admin_may_access(env):
    assert (await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(), None)).id == SVID
    assert (await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99, admin=True), None)).id == SVID


async def test_both_share_shapes_grant_access(env):
    by_session = SimpleNamespace(resource_id="sess-1", meta_data=None)
    by_version = SimpleNamespace(resource_id="other", meta_data={"versionId": SVID})
    for link in (by_session, by_version):
        version = await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99), link)
        assert version.id == SVID


async def test_stranger_is_rejected(env):
    with pytest.raises(UnAuthorizedError):
        await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99), None)
    wrong_link = SimpleNamespace(resource_id="other", meta_data={"versionId": "ver-2"})
    with pytest.raises(UnAuthorizedError):
        await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99), wrong_link)


async def test_admin_with_unrelated_share_token_is_limited_to_own_tenant(env, monkeypatch):
    # Any share token switches the tenant filter off for the lookup; an unrelated
    # token must not let an admin of another tenant read this version.
    unrelated = SimpleNamespace(resource_id="other", meta_data=None)
    monkeypatch.setattr(svc_mod, "get_current_tenant_id", lambda: 2)
    with pytest.raises(UnAuthorizedError):
        await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99, admin=True), unrelated)
    monkeypatch.setattr(svc_mod, "get_current_tenant_id", lambda: 1)
    version = await LinsightArtifactPreviewService.load_accessible_version(SVID, _user(99, admin=True), unrelated)
    assert version.id == SVID


async def test_missing_version_is_not_found(env):
    with pytest.raises(NotFoundError):
        await LinsightArtifactPreviewService.load_accessible_version("nope", _user(), None)


@pytest.mark.parametrize(
    "bad_key",
    [
        "linsight/final_result/ver-2/abc123.pptx",  # another version
        f"linsight/final_result/{SVID}/../ver-2/abc123.pptx",  # traversal
        f"linsight/final_result/{SVID}/abc123.docx",  # not a slide deck
        "knowledge/original/1.pptx",  # outside task results
    ],
)
async def test_foreign_or_odd_file_keys_are_rejected_without_converting(env, bad_key):
    with pytest.raises(UnAuthorizedError):
        await LinsightArtifactPreviewService.get_pptx_preview(env.version, bad_key)
    assert env.converted == [] and env.minio.puts == []


async def test_bucket_prefixed_key_is_accepted(env):
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, f"/bisheng/{FILE_KEY}")
    assert result["status"] == "ready"


# --------------------------------------------------------------------------- #
# cache, single flight, failure (AC-22 / AC-23 / AC-27)
# --------------------------------------------------------------------------- #
async def test_first_open_converts_caches_and_releases_lock(env):
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert result == {"status": "ready", "file_path": f"/bisheng/{PREVIEW_KEY}?sig=1"}
    assert env.minio.puts == [PREVIEW_KEY]
    assert env.converted and env.converted[0][1] == 120
    assert (LOCK, True, 180) in env.redis.async_connection.set_calls
    assert LOCK not in env.redis.async_connection.values


async def test_cached_preview_is_returned_without_converting(env):
    env.minio.objects[PREVIEW_KEY] = b"%PDF"
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert result["status"] == "ready"
    assert env.converted == [] and env.minio.gets == []


async def test_lock_held_elsewhere_reports_converting(env):
    env.redis = FakeRedis(held=True)
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert result == {"status": "converting"}
    assert env.converted == []
    assert env.redis.async_connection.values[LOCK] == "someone-else", "another request's lock is left alone"


async def test_lock_is_not_deleted_once_it_belongs_to_someone_else(env, monkeypatch):
    real_convert = svc_mod._convert

    async def convert_then_lose_lock(minio, key, log_tag):
        data = await real_convert(minio, key, log_tag)
        env.redis.async_connection.values[LOCK] = "next-owner"  # our TTL expired, another node took it
        return data

    monkeypatch.setattr(svc_mod, "_convert", convert_then_lose_lock)
    await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert env.redis.async_connection.values[LOCK] == "next-owner"


async def test_preview_finished_while_waiting_is_not_converted_again(env, monkeypatch):
    real_exists = env.minio.object_exists
    calls = []

    async def exists_appears_after_first_check(bucket_name=None, object_name=None):
        calls.append(object_name)
        if len(calls) == 2:  # the re-check after taking the lock
            env.minio.objects[PREVIEW_KEY] = b"%PDF"
        return await real_exists(object_name=object_name)

    monkeypatch.setattr(env.minio, "object_exists", exists_appears_after_first_check)
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert result["status"] == "ready"
    assert env.converted == [] and env.minio.puts == []


@pytest.mark.parametrize("mode", ["none", "zero_pages"])
async def test_failed_conversion_raises_11025_caches_nothing_and_retries_after_cooldown(env, mode):
    if mode == "none":
        env.convert_result = None
    else:
        env.pages = 0
    with pytest.raises(LinsightArtifactPreviewError):
        await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert env.minio.puts == []
    conn = env.redis.async_connection
    assert LOCK not in conn.values, "lock released after failure"
    assert (FAILED, False, svc_mod.FAILURE_TTL_SECONDS) in conn.set_calls

    # Within the cooldown a poll fails fast instead of converting again.
    env.convert_result, env.pages = "ok", 2
    with pytest.raises(LinsightArtifactPreviewError):
        await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert len(env.converted) == 1

    del conn.values[FAILED]  # cooldown expired
    result = await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert result["status"] == "ready" and len(env.converted) == 2


async def test_missing_source_object_is_a_preview_failure(env):
    env.minio.objects.pop(FILE_KEY)
    with pytest.raises(LinsightArtifactPreviewError):
        await LinsightArtifactPreviewService.get_pptx_preview(env.version, FILE_KEY)
    assert env.converted == []


# --------------------------------------------------------------------------- #
# the download endpoint after the refactor (AC-28)
# --------------------------------------------------------------------------- #
async def test_download_endpoint_still_signs_the_requested_key(env, monkeypatch):
    from bisheng.linsight.api.endpoints import linsight as endpoint

    monkeypatch.setattr(endpoint, "get_minio_storage", lambda: _awaitable(env.minio))
    resp = await endpoint.linsight_file_download(
        file_url=f"/bisheng/{FILE_KEY}", session_version_id=SVID, login_user=_user(), share_link=None
    )
    assert resp.data == {"file_path": f"/bisheng/{FILE_KEY}?sig=1"}
    with pytest.raises(UnAuthorizedError):
        await endpoint.linsight_file_download(
            file_url=FILE_KEY, session_version_id=SVID, login_user=_user(99), share_link=None
        )
    for own in (
        f"linsight/session_files/{SVID}/x.md",
        # uploads are ingested under the version id; their originals preview in place
        f"linsight/{SVID}/f1_original.png",
        "linsight/sess-1/upload.pdf",
    ):
        resp = await endpoint.linsight_file_download(
            file_url=own, session_version_id=SVID, login_user=_user(), share_link=None
        )
        assert resp.data == {"file_path": f"/bisheng/{own}?sig=1"}
    for foreign in (
        "linsight/final_result/ver-2/a.pptx",
        "knowledge/original/1.pdf",
        f"linsight/final_result/{SVID}/../x",
    ):
        with pytest.raises(UnAuthorizedError):
            await endpoint.linsight_file_download(
                file_url=foreign, session_version_id=SVID, login_user=_user(), share_link=None
            )


async def _awaitable(value):
    return value


@pytest.fixture
def exports(env, monkeypatch):
    from bisheng.linsight.api.endpoints import linsight
    from bisheng.linsight.domain.services import workbench_impl

    monkeypatch.setattr(linsight, "get_minio_storage", svc_mod.get_minio_storage)
    monkeypatch.setattr(workbench_impl, "get_minio_storage", svc_mod.get_minio_storage)
    return linsight


def _item(key):
    from bisheng.linsight.domain.schemas.linsight_schema import DownloadFilesSchema

    return DownloadFilesSchema(file_name="report.txt", file_url=key)


async def test_batch_rejects_mixed_owners_before_any_read(exports, env, monkeypatch):
    async def lookup(vid):
        return env.version if vid == SVID else SimpleNamespace(id=vid, session_id="other", user_id=99)

    monkeypatch.setattr(svc_mod.LinsightSessionVersionDao, "get_by_id", staticmethod(lookup))
    with pytest.raises(UnAuthorizedError):
        await exports.batch_download_files(
            "files", [_item(FILE_KEY), _item("linsight/final_result/other/report.txt")], _user(), None
        )
    assert env.minio.gets == []


@pytest.mark.parametrize("key", ["unrelated/report.txt", f"linsight/final_result/{SVID}/../other/report.txt"])
async def test_batch_rejects_out_of_scope_keys(exports, env, key):
    with pytest.raises(UnAuthorizedError):
        await exports.batch_download_files("files", [_item(key)], _user(), None)
    assert env.minio.gets == []


async def test_shared_batch_reads_exact_checked_key(exports, env):
    key = f"linsight/final_result/{SVID}/folder/bisheng/report.txt"
    env.minio.objects[key] = b"report"
    share = SimpleNamespace(resource_id=env.version.session_id, meta_data={})
    response = await exports.batch_download_files("files", [_item(f"/object/bisheng/{key}")], _user(99), share)
    assert response.media_type == "application/zip"
    assert env.minio.gets == [key]


@pytest.mark.parametrize("target", ["docx", "pdf"])
@pytest.mark.parametrize("explicit", [True, False])
async def test_conversion_requires_access_before_read(exports, env, target, explicit):
    with pytest.raises(UnAuthorizedError):
        await exports.download_md_to_pdf_or_docx(_item(FILE_KEY), target, SVID if explicit else None, _user(99), None)
    assert env.minio.gets == []


async def test_conversion_cannot_use_own_version_for_another_file(exports, env):
    with pytest.raises(UnAuthorizedError):
        await exports.download_md_to_pdf_or_docx(
            _item("linsight/final_result/other/report.md"), "pdf", SVID, _user(), None
        )
    assert env.minio.gets == []


async def test_batch_rechecks_each_key_but_loads_each_grant_once(exports, env, monkeypatch):
    from unittest.mock import AsyncMock

    lookup = AsyncMock(return_value=env.version)
    monkeypatch.setattr(svc_mod.LinsightSessionVersionDao, "get_by_id", lookup)
    items = [_item(FILE_KEY), _item(f"linsight/session_files/{SVID}/../other/report.txt")]
    with pytest.raises(UnAuthorizedError):
        await exports.batch_download_files("files", items, _user(), None)
    lookup.assert_awaited_once_with(SVID)
    assert env.minio.gets == []


@pytest.mark.parametrize("prefix", ["linsight/session_files", "linsight", "/bisheng/linsight/final_result"])
async def test_legacy_owner_export_without_version(env, prefix):
    version, key = await LinsightArtifactPreviewService.authorize_export(
        f"{prefix}/{SVID}/report.md", env.minio.bucket, _user(), None
    )
    assert version is env.version
    assert key == f"{prefix.removeprefix('/bisheng/')}/{SVID}/report.md"
