"""Tenant creation initializes public markets and snapshots Root's exchange rate."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_admin_scope_tenant_id,
    get_current_tenant_id,
    management_tenant_scope,
    tenant_execution_scope,
)
from bisheng.database.models.department import Department
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.dsh.domain.models.credit_setting import DshCreditSetting
from bisheng.dsh.domain.models.unified_policy import UnifiedPolicyAudit
from bisheng.dsh.domain.repositories.credit_setting import DshCreditSettingRepository
from bisheng.dsh.domain.schemas.pricing import CreditSettingInput, CreditSettingState
from bisheng.dsh_market.domain.models import MarketInstallPolicy
from bisheng.tenant.application import tenant_creation


@pytest.fixture
async def creation_db(monkeypatch):
    from bisheng.core.database import tenant_filter

    tenant_filter.register_tenant_filter_events()
    monkeypatch.setattr(
        tenant_filter,
        "_tenant_aware_tables",
        tenant_filter._tenant_aware_tables
        | {"dsh_credit_setting", "dsh_unified_policy_audit", "dsh_market_install_policy"},
    )
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        for model in (Tenant, Department, UserTenant, DshCreditSetting, UnifiedPolicyAudit, MarketInstallPolicy):
            await connection.run_sync(model.__table__.create)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    with tenant_execution_scope(1):
        async with sessions() as session, session.begin():
            session.add(Tenant(id=1, tenant_code="root", tenant_name="Root"))
            session.add(Department(id=10, dept_id="mount", name="Mount", tenant_id=1, path="/10/"))
        monkeypatch.setattr(tenant_creation, "get_async_db_session", sessions)
        monkeypatch.setattr(tenant_creation, "_get_dept_id_prefix", lambda: "TEST")
        yield sessions
    await engine.dispose()


@pytest.mark.parametrize("mounted", [False, True])
async def test_new_tenant_markets_start_enabled_even_when_root_disabled_both(creation_db, mounted):
    async with creation_db() as session, session.begin():
        session.add(
            MarketInstallPolicy(tenant_id=1, allow_third_party_plugins=False, allow_third_party_workbenches=False)
        )

    tenant = Tenant(tenant_code="child", tenant_name="Child", parent_tenant_id=1)
    with management_tenant_scope(55):
        if mounted:
            tenant = await tenant_creation.create_mounted_tenant_with_coverage(
                tenant=tenant, department_id=10, department_tenant_id=1
            )
        else:
            tenant = await tenant_creation.create_tenant_with_coverage(tenant=tenant, admin_user_ids=())
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 55

    async with creation_db() as session:
        root = await session.get(MarketInstallPolicy, 1)
        assert not root.allow_third_party_plugins and not root.allow_third_party_workbenches
        with tenant_execution_scope(tenant.id):
            child = (await session.exec(select(MarketInstallPolicy))).one()
            assert child.tenant_id == tenant.id
            assert child.allow_third_party_plugins and child.allow_third_party_workbenches


@pytest.mark.parametrize("mounted", [False, True])
@pytest.mark.parametrize("root_saved", [False, True])
async def test_both_creation_paths_snapshot_rate_only_and_keep_independent_edits(creation_db, mounted, root_saved):
    if root_saved:
        async with creation_db() as session, session.begin():
            session.add(
                DshCreditSetting(
                    tenant_id=1,
                    currency="USD",
                    credit_value_micro=5_000,
                    usd_cny_rate_micro=6_721_000,
                    base_model_id=999,
                    version=3,
                    updated_by=7,
                )
            )
    tenant = Tenant(tenant_code="child", tenant_name="Child", create_user=7)
    with management_tenant_scope(55):
        if mounted:
            tenant = await tenant_creation.create_mounted_tenant_with_coverage(
                tenant=tenant, department_id=10, department_tenant_id=1
            )
        else:
            tenant = await tenant_creation.create_tenant_with_coverage(tenant=tenant, admin_user_ids=(7,))
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 55
    with tenant_execution_scope(tenant.id):
        async with creation_db() as session, session.begin():
            row = (await session.exec(select(DshCreditSetting).where(DshCreditSetting.tenant_id == tenant.id))).one()
            assert row.usd_cny_rate_micro == (6_721_000 if root_saved else 6_720_000)
            assert (row.currency, row.credit_value_micro, row.base_model_id, row.version) == ("CNY", 10_000, None, 0)
            assert row.updated_by == 7
            saved = await session.run_sync(
                lambda sync: DshCreditSettingRepository(sync).save(
                    8, CreditSettingInput(version=0, currency="CNY", credit_value="0.01", usd_cny_rate="6.8")
                )
            )
            assert saved["version"] == 1 and saved["usd_cny_rate"] == "6.8"

    with bypass_tenant_filter():
        async with creation_db() as session, session.begin():
            root = (await session.exec(select(DshCreditSetting).where(DshCreditSetting.tenant_id == 1))).first()
            if root is not None:
                root.usd_cny_rate_micro = 7_000_000
                session.add(root)
            await DshCreditSettingRepository.ainitialize_tenant_exchange_rate(
                session, tenant_id=tenant.id, actor_user_id=9
            )
            child = (await session.exec(select(DshCreditSetting).where(DshCreditSetting.tenant_id == tenant.id))).one()
            assert child.usd_cny_rate_micro == 6_800_000
            assert child.updated_by == 8


@pytest.mark.parametrize("mounted", [False, True])
async def test_exchange_rate_initialization_rolls_back_with_tenant_creation(creation_db, monkeypatch, mounted):
    original = DshCreditSettingRepository.ainitialize_tenant_exchange_rate

    async def fail_after_initialization(session, **kwargs):
        await original(session, **kwargs)
        raise RuntimeError("initialization failed")

    monkeypatch.setattr(DshCreditSettingRepository, "ainitialize_tenant_exchange_rate", fail_after_initialization)
    with management_tenant_scope(55):
        with pytest.raises(RuntimeError, match="initialization failed"):
            tenant = Tenant(tenant_code="failed", tenant_name="Failed")
            if mounted:
                await tenant_creation.create_mounted_tenant_with_coverage(
                    tenant=tenant, department_id=10, department_tenant_id=1
                )
            else:
                await tenant_creation.create_tenant_with_coverage(tenant=tenant, admin_user_ids=())
        assert get_current_tenant_id() == get_admin_scope_tenant_id() == 55
    with bypass_tenant_filter():
        async with creation_db() as session:
            assert (await session.exec(select(Tenant).where(Tenant.tenant_code == "failed"))).first() is None
            assert not (await session.exec(select(DshCreditSetting))).all()
            assert not (await session.exec(select(MarketInstallPolicy))).all()
            department = await session.get(Department, 10)
            assert not department.is_tenant_root and department.mounted_tenant_id is None


@pytest.mark.parametrize("root_saved", [False, True])
async def test_sso_mount_uses_transactional_exchange_rate_initialization(creation_db, monkeypatch, root_saved):
    from bisheng.sso_sync.domain.schemas.payloads import TenantMappingItem
    from bisheng.sso_sync.domain.services import tenant_mapping_handler as sso

    async with creation_db() as session, session.begin():
        department = await session.get(Department, 10)
        if root_saved:
            session.add(
                DshCreditSetting(
                    tenant_id=1,
                    currency="CNY",
                    credit_value_micro=10_000,
                    usd_cny_rate_micro=6_721_000,
                    updated_by=7,
                )
            )
    monkeypatch.setattr(sso.DepartmentDao, "aget_by_source_external_id", AsyncMock(return_value=department))
    monkeypatch.setattr(sso.DepartmentDao, "aget_ancestors_with_mount", AsyncMock(return_value=None))
    monkeypatch.setattr(sso.AuditLogDao, "ainsert_v2", AsyncMock())
    await sso.TenantMappingHandler.process(
        [TenantMappingItem(dept_external_id="mount", tenant_code="sso-child", tenant_name="SSO Child")]
    )
    with bypass_tenant_filter():
        async with creation_db() as session:
            child = (await session.exec(select(Tenant).where(Tenant.tenant_code == "sso-child"))).one()
            department = await session.get(Department, 10)
            assert child.root_dept_id == department.id and department.mounted_tenant_id == child.id
            with tenant_execution_scope(child.id):
                setting = (await session.exec(select(DshCreditSetting))).one()
                policy = (await session.exec(select(MarketInstallPolicy))).one()
                assert policy.allow_third_party_plugins and policy.allow_third_party_workbenches
            assert setting.usd_cny_rate_micro == (6_721_000 if root_saved else 6_720_000)
            assert setting.version == 0 and setting.updated_by == 0


def test_root_without_saved_settings_retains_the_static_default():
    assert CreditSettingState().usd_cny_rate_micro == 6_720_000
