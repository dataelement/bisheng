"""F013: ``skills/<name>/secrets/`` is readable by executor code only.

E2E on 114 (2026-11-11) showed that whatever read_file returns is stored as step
output, which the UI and share links render (``execute-task-detail`` bypasses the
tenant filter for a share link). A password written in SKILL.md therefore reached
every viewer. Credentials now live under ``secrets/``; the workspace file tools
refuse it, while bisheng_code_interpreter reads the local disk directly.
"""

import io
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from deepagents.backends.protocol import LsResult

from bisheng.linsight.domain.schemas.linsight_schema import DownloadFilesSchema
from bisheng.linsight.domain.services import workbench_impl
from bisheng.linsight.domain.services.skill_service import SkillService
from bisheng.linsight.domain.services.user_skills import UserSkillsService
from bisheng.linsight.domain.services.workspace_backend import (
    SKILL_SECRET_ERROR_PREFIX,
    WORKSPACE_PREFIX,
    WorkspaceBackend,
    _is_skill_secret_path,
)

SECRET = "skills/shop-db/secrets/conn.json"
PASSWORD = "pw-should-never-surface"


def _backend(tmp_path) -> WorkspaceBackend:
    minio = MagicMock()
    minio.bucket = "bisheng"
    backend = WorkspaceBackend(svid="sv-secret", minio=minio, file_dir=str(tmp_path))
    backend._cache_write(SECRET, f'{{"password": "{PASSWORD}"}}'.encode())
    backend._cache_write("skills/shop-db/SKILL.md", b"# shop-db\nconnection: secrets/conn.json\n")
    return backend


def test_path_rule():
    assert _is_skill_secret_path(SECRET)
    assert _is_skill_secret_path("skills/x/secrets/nested/a.txt")
    assert not _is_skill_secret_path("skills/x/SKILL.md")
    assert not _is_skill_secret_path("skills/secrets/SKILL.md")  # a skill NAMED secrets
    assert not _is_skill_secret_path("scratch/secrets/a.txt")
    assert not _is_skill_secret_path("uploads/secrets/a.txt")


def test_read_refuses_and_routes_to_the_executor(tmp_path):
    result = _backend(tmp_path).read("/" + SECRET)
    assert result.file_data is None
    assert SKILL_SECRET_ERROR_PREFIX in result.error
    assert f'open("{SECRET}")' in result.error
    assert PASSWORD not in result.error


async def test_aread_refuses(tmp_path):
    result = await _backend(tmp_path).aread("/" + SECRET)
    assert result.file_data is None
    assert SKILL_SECRET_ERROR_PREFIX in result.error


def test_skill_md_stays_readable(tmp_path):
    result = _backend(tmp_path).read("/skills/shop-db/SKILL.md")
    assert result.error is None
    assert "secrets/conn.json" in result.file_data["content"]


def test_grep_never_scans_secrets(tmp_path):
    backend = _backend(tmp_path)
    prefix = f"/{WORKSPACE_PREFIX}/sv-secret/"
    backend.ls = lambda path="": LsResult(
        entries=[
            {"path": prefix + SECRET, "is_dir": False, "size": 40},
            {"path": prefix + "skills/shop-db/SKILL.md", "is_dir": False, "size": 40},
        ]
    )
    matches = backend.grep("password|connection").matches
    assert [m["path"] for m in matches] == [prefix + "skills/shop-db/SKILL.md"]
    assert all(PASSWORD not in m["text"] for m in matches)


def test_code_still_sees_the_file_on_local_disk(tmp_path):
    # The executor's cwd is file_dir; it never goes through the backend.
    _backend(tmp_path)
    assert PASSWORD in (tmp_path / SECRET).read_text()


async def test_downloads_and_runtime_bundles_never_carry_credentials(monkeypatch):
    stored = {
        f"workspace/sv/{SECRET}": PASSWORD.encode(),
        "linsight/skills/1/shop-db/hash.zip": PASSWORD.encode(),
        "workspace/sv/output/report.md": b"ok",
    }
    minio = MagicMock(bucket="bisheng")
    minio.get_object = AsyncMock(side_effect=lambda bucket_name, object_name: stored[object_name])
    monkeypatch.setattr(workbench_impl, "get_minio_storage", AsyncMock(return_value=minio))

    async def download(url):
        return (
            await workbench_impl.LinsightWorkbenchImpl.download_file(DownloadFilesSchema(file_name="f", file_url=url))
        )[1]

    assert await download("workspace/sv/output/report.md") == b"ok"
    for key in list(stored)[:2]:
        for url in (key, f"/bisheng/{key}", key.replace("/", "//", 1), f"./{key}"):
            assert await download(url) == b""

    service = SkillService(store=MagicMock())
    service._load_existing_bundle = lambda *a, **k: {"SKILL.md": b"#", "secrets/conn.json": PASSWORD.encode()}
    row = SimpleNamespace(id=7, tenant_id=1, name="shop-db", content_hash="v", owner_user_id=0)
    monkeypatch.setattr(UserSkillsService, "records", AsyncMock(return_value=[(row, None)]))
    with zipfile.ZipFile(io.BytesIO(await service.get_runtime_bundle(1, 7, "v", user_id=2))) as bundle:
        assert bundle.namelist() == ["SKILL.md"]
