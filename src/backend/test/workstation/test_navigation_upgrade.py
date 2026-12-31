from contextlib import asynccontextmanager

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.user_menu_access import UserMenuAccess
from bisheng.common.models.config import Config
from bisheng.database.models.role_access import RoleAccess
from bisheng.database.models.tenant import Tenant
from scripts import backfill_navigation_menus as migration


@pytest.fixture
async def database(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for table in (Tenant, RoleAccess, UserMenuAccess, Config):
            await conn.run_sync(table.__table__.create)

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(migration, "get_async_db_session", session)
    async with session() as db:
        for tenant in (1, 2):
            db.add(Tenant(id=tenant, tenant_code=str(tenant), tenant_name=str(tenant)))
            for key in ["home", "workstation", "upload_personal_skill_off"]:
                db.add(RoleAccess(type=99, tenant_id=tenant, role_id=tenant + 11, third_id=key))
            for key in ("home", "apps"):
                db.add(
                    UserMenuAccess(
                        status="active", tenant_id=tenant, user_id=100, menu_key=key, grant_source="approval_instance"
                    )
                )
        db.add(
            UserMenuAccess(
                tenant_id=1, user_id=101, menu_key="home", status="revoked", grant_source="approval_instance"
            )
        )
        db.add(RoleAccess(type=99, tenant_id=1, role_id=13, third_id="home"))
        await db.commit()
    yield session
    await engine.dispose()


async def test_preview_apply_and_revoke_one_without_affecting_other_sources(database):
    preview = await migration.migrate(1)
    assert preview["role_grants"] == 2 and preview["personal_grants"] == 2
    async with database() as db:
        assert not (await db.exec(select(Config))).all()
    assert (await migration.migrate(1, apply=True))["status"] == "applied"
    assert (await migration.migrate(2))["role_grants"] == 2
    assert (await migration.revoke(1, 100, "square", 31))["status"] == "would_revoke"
    async with database() as db:
        db.add(
            UserMenuAccess(
                status="active", tenant_id=1, user_id=100, menu_key="square", grant_source="approval_instance"
            )
        )
        await db.commit()
    assert (await migration.revoke(1, 100, "square", 31, apply=True))["status"] == "revoked"
    assert (await migration.migrate(1, apply=True))["status"] == "already_completed"
    assert (await migration.revoke(1, 100, "square", 31, apply=True))["status"] == "no_active_grant"
    async with database() as db:
        rows = (await db.exec(select(UserMenuAccess).where(UserMenuAccess.tenant_id == 1))).all()
        active = {(r.menu_key, r.grant_source) for r in rows if r.status == "active"}
        assert active == {
            ("home", "approval_instance"),
            ("apps", "approval_instance"),
            ("capabilities", migration.SOURCE),
            ("square", "approval_instance"),
        }
        assert all(r.user_id != 101 for r in rows if r.grant_source == migration.SOURCE)
        assert not (await db.exec(select(RoleAccess).where(RoleAccess.third_id == "upload_personal_skill"))).all()


async def test_failed_transaction_can_retry(database, monkeypatch):
    with monkeypatch.context() as m:

        async def fail(_):
            raise RuntimeError("commit failed")

        m.setattr(AsyncSession, "commit", fail)
        with pytest.raises(RuntimeError):
            await migration.migrate(1, apply=True)
    assert (await migration.migrate(1, apply=True))["personal_grants"] == 2


def test_upgrade_upload_default_requires_role_home_and_workbench():
    assert migration.additions({"workstation", "home"}, role=True) == {
        "capabilities",
        "square",
        "upload_personal_skill",
    }
    assert migration.additions({"home"}, role=True) == set()
    assert migration.additions({"home"}, role=False) == {"capabilities", "square"}
    assert migration.additions({"apps", "frontend"}, role=True) == {"square"}
    assert migration.additions({"workstation", "capabilities", "square"}, role=True) == set()


def test_alpha4_external_and_navigation_schema_replay():
    """An upgrade and a create_all-first install must land on the same chain."""
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from bisheng.core.database.alembic.versions import v3_2_0_alpha4_f003_navigation as navigation
    from bisheng.core.database.alembic.versions import v3_2_0_beta2_f016_external_app as external

    assert navigation.down_revision == external.revision
    with sa.create_engine("sqlite://").begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.execute(sa.text("CREATE TABLE app (kind VARCHAR(32))"))
        for _ in range(2):
            external.upgrade()
            navigation.upgrade()
        schema = sa.inspect(conn)
        assert schema.get_pk_constraint("tenant_navigation")["constrained_columns"] == ["tenant_id"]
        assert schema.get_pk_constraint("external_app_link")["constrained_columns"] == ["app_id"]
        conn.execute(sa.text("INSERT INTO app (kind) VALUES ('external')"))
        with pytest.raises(RuntimeError, match="Back up"):
            external.downgrade()
        assert sa.inspect(conn).has_table("external_app_link")
