"""End-user runtime transport shares Chat's tenant-enabled authorization rule."""

import io
import zipfile

import pytest

from test.linsight.test_skill_api import BASE, _md_bytes, _zip_bytes

pytest_plugins = ("test.linsight.test_skill_api",)


def test_auto_enabled_skill_is_identified_and_loadable_only_in_runtime(client, migrated_switches):
    client.post(BASE, files={"file": ("demo.md", _md_bytes(), "text/markdown")})
    mode_url = f"{BASE}/demo-skill/usage-mode"
    assert client.patch(mode_url, json={"usage_mode": "auto"}).json()["status_code"] == 200
    assert client.get(BASE + "/selectable").json()["data"] == []
    (row,) = client.get(BASE + "/runtime/catalog").json()["data"]
    assert row["auto_enabled"] is True
    bundle = client.get(f"{BASE}/runtime/{row['id']}/bundle", params={"version": row["content_hash"]})
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert archive.read("SKILL.md") == _md_bytes()

    assert client.patch(mode_url, json={"usage_mode": "default"}).json()["status_code"] == 200
    (updated,) = client.get(BASE + "/runtime/catalog").json()["data"]
    assert updated["auto_enabled"] is False and updated["default_checked"] is True
    assert [skill["id"] for skill in client.get(BASE + "/selectable").json()["data"]] == [row["id"]]
    migrated_switches[row["id"]] = False
    assert client.get(BASE + "/runtime/catalog").json()["data"] == []


def test_runtime_revocation_hides_catalog_and_blocks_direct_bundle(client, runtime_permission_scope):
    client.post(BASE, files={"file": ("demo.md", _md_bytes(), "text/markdown")})
    row = client.get(BASE + "/runtime/catalog").json()["data"][0]
    runtime_permission_scope["enabled"] = False
    assert client.get(BASE + "/selectable").json()["data"] == []
    assert client.get(BASE + "/runtime/catalog").json()["data"] == []
    response = client.get(f"{BASE}/runtime/{row['id']}/bundle", params={"version": row["content_hash"]})
    assert response.json()["status_code"] != 200
    assert response.headers["content-type"] == "application/json"


def test_runtime_bundle_preserves_assets_and_rechecks_enabled(client):
    files = {"SKILL.md": _md_bytes(), "scripts/run.py": b"print('ok')", "templates/demo.bin": bytes(range(256))}
    created = client.post(BASE, files={"file": ("demo.zip", _zip_bytes(files), "application/zip")}).json()
    assert created["status_code"] == 200
    rows = client.get(BASE + "/runtime/catalog").json()["data"]
    row = rows[0]
    response = client.get(f"{BASE}/runtime/{row['id']}/bundle", params={"version": row["content_hash"]})
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == files
    from test.linsight.test_skill_service import FakeSkillDao

    FakeSkillDao.rows[row["name"]].enabled = False
    assert client.get(BASE + "/runtime/catalog").json()["data"] == []
    assert (
        client.get(f"{BASE}/runtime/{row['id']}/bundle", params={"version": row["content_hash"]}).json()["status_code"]
        != 200
    )


def test_runtime_rejects_foreign_tenant_unknown_and_old_revision(client):
    client.post(BASE, files={"file": ("demo.md", _md_bytes(), "text/markdown")})
    row = client.get(BASE + "/runtime/catalog").json()["data"][0]
    url = f"{BASE}/runtime/{row['id']}/bundle"
    assert client.get(url, params={"version": "0" * 64}).json()["status_code"] != 200
    assert (
        client.get(f"{BASE}/runtime/9999/bundle", params={"version": row["content_hash"]}).json()["status_code"] != 200
    )
    from test.linsight.test_skill_service import FakeSkillDao

    FakeSkillDao.rows[row["name"]].tenant_id = 2
    assert client.get(url, params={"version": row["content_hash"]}).json()["status_code"] != 200


def test_runtime_requires_login(client):
    from fastapi import HTTPException

    from bisheng.common.dependencies.user_deps import UserPayload

    async def logged_out():
        raise HTTPException(status_code=401)

    client.app.dependency_overrides[UserPayload.get_login_user] = logged_out
    assert client.get(BASE + "/runtime/catalog").status_code == 401
    assert client.get(BASE + "/runtime/1/bundle", params={"version": "0" * 64}).status_code == 401


def test_runtime_catalog_tells_personal_uploads_from_tenant_skills(client):
    from bisheng.linsight.domain.models.linsight_skill import LinsightSkill
    from test.linsight.test_skill_service import FakeSkillDao

    client.post(BASE, files={"file": ("demo.md", _md_bytes(), "text/markdown")})
    tenant = next(iter(FakeSkillDao.rows.values()))
    # The signed-in end user (MockEndUser.user_id) uploaded this one for themselves.
    personal = LinsightSkill(**{**tenant.model_dump(), "id": tenant.id + 1, "name": "my-notes", "owner_user_id": 99})
    personal.display_name = "My notes"  # Same-label personal skills shadow the tenant skill.
    FakeSkillDao.rows[personal.name] = personal
    rows = {row["name"]: row["source"] for row in client.get(BASE + "/runtime/catalog").json()["data"]}
    assert rows == {tenant.name: "platform", "my-notes": "personal"}


@pytest.mark.parametrize(
    ("source", "owner_user_id", "provider"),
    [("manual", 0, "platform"), ("builtin", 0, "platform"), ("manual", 7, "personal"), ("personal", 0, "personal")],
)
def test_skill_provider_matches_the_dsh_skill_list_rule(source, owner_user_id, provider):
    from bisheng.linsight.domain.models.linsight_skill import LinsightSkill
    from bisheng.linsight.domain.schemas.skill_schema import skill_provider

    assert (
        skill_provider(
            LinsightSkill(
                name="demo", object_path="x", content_hash="a" * 64, source=source, owner_user_id=owner_user_id
            )
        )
        == provider
    )
