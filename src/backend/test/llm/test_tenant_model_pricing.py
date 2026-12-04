"""F005 §2.5: a child tenant keeps its own copy of the price of each Root model shared with it.

覆盖 AC: AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30
"""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from bisheng.common.errcode.llm import ModelPricingConflictError
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core import database
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id
from bisheng.core.database import tenant_filter
from bisheng.llm.application import model_sharing_lifecycle as lifecycle
from bisheng.llm.domain.models.llm_server import LLMModel
from bisheng.llm.domain.models.model_tenant_pricing import ModelTenantPricing
from bisheng.llm.domain.pricing import service, tenant_pricing
from test.llm.test_child_model_snapshot import CHILD, ROOT, world  # noqa: F401

ROOT_PRICE = {
    "currency": "CNY",
    "input": "2",
    "cache_read": "0.5",
    "cache_write": None,
    "output": "8",
    "source": "MANUAL",
    "catalog_key": None,
    "catalog_version": None,
    "ref_key": None,
    "revision": 3,
}
CHILD_PRICE = {**ROOT_PRICE, "input": "5", "revision": 1}
OWN_PRICE = {**ROOT_PRICE, "input": "9", "revision": 1}


@pytest.fixture
async def priced(world, monkeypatch):  # noqa: F811
    """101 (shared, priced by Root), 201 (unshared, priced), 301 (the child's own model, priced)."""
    names = {"llm_model_tenant_pricing"}
    monkeypatch.setattr(tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | names)
    async with world["sessions"]() as session:
        await session.run_sync(lambda sync: ModelTenantPricing.__table__.create(sync.connection()))
        with bypass_tenant_filter():
            for model_id, price in ((101, ROOT_PRICE), (201, ROOT_PRICE), (301, OWN_PRICE)):
                await session.execute(
                    update(LLMModel).where(LLMModel.id == model_id).values(config={"pricing": price, "keep": 1})
                )
        await session.commit()
    monkeypatch.setattr(database, "get_async_db_session", world["sessions"])
    return world


async def copies(state):
    async with state["sessions"]() as session:
        with bypass_tenant_filter():
            rows = (await session.execute(select(ModelTenantPricing))).scalars().all()
    return {(row.tenant_id, row.model_id): row.pricing for row in rows}


async def root_price(state, model_id=101):
    async with state["sessions"]() as session:
        with bypass_tenant_filter():
            return (await session.execute(select(LLMModel.config).where(LLMModel.id == model_id))).scalar_one()


async def initialize(state, model_ids, child_ids=(CHILD,)):
    async with state["sessions"]() as session, session.begin():
        await tenant_pricing.ainitialize_shared_model_pricing(
            session, child_ids=list(child_ids), model_ids=list(model_ids), actor_user_id=7
        )


async def test_a_new_receiver_gets_roots_current_price_once(priced):
    """AC-24/25/28: copy on first receipt, never over an existing copy; unpriced and non-LLM models get none."""
    await initialize(priced, [101, 102])
    assert await copies(priced) == {(CHILD, 101): ROOT_PRICE}
    async with priced["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            await session.execute(update(ModelTenantPricing).values(pricing=CHILD_PRICE))
    await initialize(priced, [101])  # unshared, then shared again: the child's price stays
    assert await copies(priced) == {(CHILD, 101): CHILD_PRICE}
    async with priced["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            await session.execute(update(LLMModel).where(LLMModel.id == 201).values(config={}))
    await initialize(priced, [201])
    assert (CHILD, 201) not in await copies(priced)


async def test_every_new_receiver_path_initializes_visibility_and_price_together(monkeypatch):
    visibility, prices = AsyncMock(), AsyncMock()
    monkeypatch.setattr(lifecycle.shared_model_visibility, "initialize_shared_model_visibility", visibility)
    monkeypatch.setattr(lifecycle, "ainitialize_shared_model_pricing", prices)
    guard = lambda: None  # noqa: E731
    await lifecycle.initialize_shared_models(
        "session", child_ids=[CHILD], model_ids=[101], actor_user_id=7, plan_id="p", guard=guard
    )
    visibility.assert_awaited_once_with(
        "session", child_ids=[CHILD], model_ids=[101], actor_user_id=7, plan_id="p", guard=guard
    )
    prices.assert_awaited_once_with("session", child_ids=[CHILD], model_ids=[101], actor_user_id=7)


async def test_a_model_added_to_a_shared_provider_gives_each_receiver_a_copy(priced, monkeypatch):
    """AC-25: the shared initialization, not only its wrapper, writes the copy."""
    monkeypatch.setattr(lifecycle.shared_model_visibility, "initialize_shared_model_visibility", AsyncMock())
    async with priced["sessions"]() as session, session.begin():
        await lifecycle.initialize_shared_models(
            session, child_ids=[CHILD], model_ids=[101], actor_user_id=7, plan_id="p", guard=lambda: None
        )
    assert await copies(priced) == {(CHILD, 101): ROOT_PRICE}


async def test_each_tenant_reads_its_own_price_and_a_child_never_reads_roots(priced):
    """AC-27/29: Root and owners read the model row; a child reads its copy or nothing."""
    async with priced["sessions"]() as session:
        with bypass_tenant_filter():
            models = {row.id: row for row in (await session.execute(select(LLMModel))).scalars()}

    async def read_sync(model_id, tenant_id):
        async with priced["sessions"]() as session:
            return await session.run_sync(lambda sync: tenant_pricing.read_effective_pricing(sync, model_id, tenant_id))

    assert await tenant_pricing.aread_effective_pricings([models[101], models[301]], CHILD) == {
        101: None,
        301: OWN_PRICE,
    }
    assert await read_sync(101, CHILD) is None
    await initialize(priced, [101])
    async with priced["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            await session.execute(update(ModelTenantPricing).values(pricing=CHILD_PRICE))
    assert await tenant_pricing.aread_effective_pricing(models[101], CHILD) == CHILD_PRICE
    assert await read_sync(101, CHILD) == CHILD_PRICE
    assert await tenant_pricing.aread_effective_pricing(models[101], ROOT) == ROOT_PRICE
    assert await read_sync(101, ROOT) == ROOT_PRICE


@pytest.fixture
def child_admin(priced):
    token = current_tenant_id.set(CHILD)
    yield priced
    current_tenant_id.reset(token)


def resolve(incoming):
    return lambda server_type, name, stored: service.resolve_model_pricing(
        server_type, name, incoming=incoming, existing=stored
    )


EDIT = {"currency": "CNY", "input": "6", "cache_read": "0.5", "output": "8"}


async def test_a_child_edit_changes_only_its_copy(child_admin):
    """AC-26/27: the edit keeps revision checks, and Root's price does not move."""
    saved = await tenant_pricing.asave_tenant_model_pricing(101, resolve(EDIT), actor_user_id=7)
    assert (saved["input"], saved["revision"]) == ("6", 1)  # a missing copy is filled in (AC-29)
    with pytest.raises(ModelPricingConflictError):
        await tenant_pricing.asave_tenant_model_pricing(101, resolve({**EDIT, "revision": 5}), actor_user_id=7)
    again = await tenant_pricing.asave_tenant_model_pricing(
        101, resolve({**EDIT, "output": "10", "revision": 1}), actor_user_id=7
    )
    assert (again["output"], again["revision"]) == ("10", 2)
    assert await copies(child_admin) == {(CHILD, 101): again}
    assert await root_price(child_admin) == {"pricing": ROOT_PRICE, "keep": 1}


async def test_a_child_cannot_price_a_model_that_is_not_shared_with_it(child_admin):
    with pytest.raises(LLMModelNotAccessibleError):
        await tenant_pricing.asave_tenant_model_pricing(201, resolve(EDIT), actor_user_id=7)
    with pytest.raises(LLMModelNotAccessibleError):
        await tenant_pricing.asave_tenant_model_pricing(301, resolve(EDIT), actor_user_id=7)  # not a Root model
    token = current_tenant_id.set(ROOT)
    try:
        with pytest.raises(LLMModelNotAccessibleError):
            await tenant_pricing.asave_tenant_model_pricing(101, resolve(EDIT), actor_user_id=7)
    finally:
        current_tenant_id.reset(token)
    assert await copies(child_admin) == {}


async def test_the_upgrade_step_previews_then_copies_once_and_lists_roots_missing_prices(priced):
    """AC-30."""
    priced["shared"]["ids"] = [10, 20]
    async with priced["sessions"]() as session, session.begin():
        with bypass_tenant_filter():
            await session.execute(update(LLMModel).where(LLMModel.id == 201).values(config={}))
    preview = await tenant_pricing.abackfill_child_pricing(CHILD, actor_user_id=7, dry_run=True)
    assert preview == {"copied": [101], "root_price_missing": [201]}
    assert await copies(priced) == {}
    assert await tenant_pricing.abackfill_child_pricing(CHILD, actor_user_id=7, dry_run=False) == preview
    assert await copies(priced) == {(CHILD, 101): ROOT_PRICE}
    again = await tenant_pricing.abackfill_child_pricing(CHILD, actor_user_id=7, dry_run=False)
    assert again == {"copied": [], "root_price_missing": [201]}
