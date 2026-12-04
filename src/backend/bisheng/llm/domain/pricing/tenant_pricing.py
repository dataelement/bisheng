"""F005: child tenants keep their own copy of the price of a Root model shared with them.

* ``ainitialize_shared_model_pricing`` copies Root's price when a child first
  receives a Root model (design decision 11). It only fills missing copies.
* ``effective_pricing`` / ``aread_effective_pricing`` pick the price a tenant
  uses: a model's own row for its owner, the tenant's copy for a Root model, and
  never Root's price for a child (decision 12).
* ``asave_tenant_model_pricing`` is a child administrator's edit of its copy
  (decision 13).
"""

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from bisheng.common.errcode.llm import ModelPricingConflictError, ModelPricingInvalidError
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.llm.domain.const import LLMModelType
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer
from bisheng.llm.domain.models.model_tenant_pricing import ModelTenantPricing
from bisheng.llm.domain.pricing.schemas import ModelPricing


def _valid(value) -> dict | None:
    try:
        return ModelPricing.model_validate(value).model_dump() if value is not None else None
    except ValidationError:
        return None


def _own_pricing(model) -> dict | None:
    config = model.config if isinstance(model.config, dict) else {}
    pricing = config.get("pricing")
    return pricing if isinstance(pricing, dict) else None


def _reads_copy(model, tenant_id) -> bool:
    owner = getattr(model, "tenant_id", None)
    return tenant_id is not None and owner == ROOT_TENANT_ID and tenant_id != ROOT_TENANT_ID


async def ainitialize_shared_model_pricing(session, *, child_ids, model_ids, actor_user_id):
    """Copy Root's current price to each child that has no copy yet, in the caller's transaction."""
    if not child_ids or not model_ids:
        return
    with session.no_autoflush, bypass_tenant_filter():
        rows = (
            await session.execute(
                select(LLMModel.id, LLMModel.config).where(
                    col(LLMModel.id).in_(sorted(set(model_ids))),
                    LLMModel.tenant_id == ROOT_TENANT_ID,
                    LLMModel.model_type == LLMModelType.LLM.value,
                )
            )
        ).all()
    prices = {model_id: _valid((config or {}).get("pricing")) for model_id, config in rows}
    prices = {model_id: price for model_id, price in prices.items() if price is not None}
    if not prices:
        return
    for child_id in sorted(set(child_ids)):
        with session.no_autoflush, bypass_tenant_filter():
            existing = set(
                (
                    await session.execute(
                        select(ModelTenantPricing.model_id).where(
                            ModelTenantPricing.tenant_id == child_id,
                            col(ModelTenantPricing.model_id).in_(sorted(prices)),
                        )
                    )
                ).scalars()
            )
            for model_id in sorted(set(prices) - existing):
                session.add(
                    ModelTenantPricing(
                        tenant_id=child_id, model_id=model_id, pricing=prices[model_id], updated_by=actor_user_id
                    )
                )
            await session.flush()


def read_effective_pricing(session, model_id: int, tenant_id: int | None) -> dict | None:
    """Sync read of the price ``tenant_id`` uses for a model it was already authorized for."""
    with bypass_tenant_filter():
        model = session.exec(select(LLMModel).where(LLMModel.id == model_id)).first()
        if model is None:
            return None
        if not _reads_copy(model, tenant_id):
            return _own_pricing(model)
        return session.exec(
            select(ModelTenantPricing.pricing).where(
                ModelTenantPricing.tenant_id == tenant_id, ModelTenantPricing.model_id == model_id
            )
        ).first()


async def aread_price_copies(tenant_id: int, model_ids) -> dict[int, dict]:
    """A tenant's stored copies of Root model prices, keyed by model id."""
    from bisheng.core.database import get_async_db_session

    async with get_async_db_session() as session:
        with bypass_tenant_filter():
            rows = (
                await session.exec(
                    select(ModelTenantPricing.model_id, ModelTenantPricing.pricing).where(
                        ModelTenantPricing.tenant_id == tenant_id,
                        col(ModelTenantPricing.model_id).in_(sorted(set(model_ids))),
                    )
                )
            ).all()
    return dict(rows)


async def aread_effective_pricings(models, tenant_id: int | None = None) -> dict[int, dict | None]:
    """Prices the current (or given) tenant uses, keyed by model id; copies are read in one query."""
    tenant_id = get_current_tenant_id() if tenant_id is None else tenant_id
    result = {model.id: _own_pricing(model) for model in models if not _reads_copy(model, tenant_id)}
    shared = sorted({model.id for model in models if _reads_copy(model, tenant_id)})
    if shared:
        copies = await aread_price_copies(tenant_id, shared)
        result.update({model_id: copies.get(model_id) for model_id in shared})
    return result


async def aread_effective_pricing(model, tenant_id: int | None = None) -> dict | None:
    return (await aread_effective_pricings([model], tenant_id))[model.id]


async def asave_tenant_model_pricing(model_id: int, resolve, *, actor_user_id: int) -> dict:
    """Store the current child tenant's copy of a Root model's price.

    ``resolve(server_type, model_name, stored)`` is the same price decision the
    owner's write path uses, so revision checks and the source rule do not change.
    """
    from bisheng.core.database import get_async_db_session
    from bisheng.llm.domain.models.llm_server import LLMDao

    tenant_id = get_current_tenant_id()
    if tenant_id is None or tenant_id == ROOT_TENANT_ID:
        raise LLMModelNotAccessibleError()
    async with get_async_db_session() as session:
        with bypass_tenant_filter():
            row = (
                await session.exec(
                    select(LLMModel.model_name, LLMModel.model_type, LLMModel.server_id, LLMServer.type)
                    .join(LLMServer, LLMServer.id == LLMModel.server_id)
                    .where(LLMModel.id == model_id, LLMModel.tenant_id == ROOT_TENANT_ID)
                )
            ).first()
        if row is None:
            raise LLMModelNotAccessibleError()
        model_name, model_type, server_id, server_type = row
        if model_type != LLMModelType.LLM.value:
            raise ModelPricingInvalidError()
        if server_id not in set(await LLMDao.aget_shared_server_ids_for_leaf(tenant_id, raise_on_error=True)):
            raise LLMModelNotAccessibleError()
        query = select(ModelTenantPricing).where(
            ModelTenantPricing.tenant_id == tenant_id, ModelTenantPricing.model_id == model_id
        )
        with bypass_tenant_filter():
            # Lock only an existing copy. Locking a missing key takes a gap lock in
            # MySQL, and two first edits would then deadlock instead of one of them
            # hitting the unique key below.
            copy = (await session.exec(query)).first()
            if copy is not None:
                copy = (
                    await session.exec(query.with_for_update().execution_options(populate_existing=True))
                ).first()
        pricing = resolve(server_type, model_name, copy.pricing if copy else None)
        if copy is not None and pricing == copy.pricing:
            return pricing
        if copy is None:
            copy = ModelTenantPricing(tenant_id=tenant_id, model_id=model_id, pricing=pricing, updated_by=actor_user_id)
        else:
            copy.pricing, copy.updated_by = pricing, actor_user_id
        session.add(copy)
        try:
            await session.commit()
        except IntegrityError as error:
            # Two first edits of a missing copy: the later one must re-read.
            raise ModelPricingConflictError() from error
        return pricing


async def abackfill_child_pricing(child_id: int, *, actor_user_id: int, dry_run: bool) -> dict:
    """Upgrade step (AC-30): copy Root's price for each shared Root model the child has no copy of.

    Returns the model ids copied and those left without a price because Root has none.
    """
    from bisheng.core.database import get_async_db_session
    from bisheng.llm.domain.models.llm_server import LLMDao

    server_ids = sorted(await LLMDao.aget_shared_server_ids_for_leaf(child_id, raise_on_error=True))
    if not server_ids:
        return {"copied": [], "root_price_missing": []}
    async with get_async_db_session() as session:
        with bypass_tenant_filter():
            rows = (
                await session.exec(
                    select(LLMModel.id, LLMModel.config).where(
                        col(LLMModel.server_id).in_(server_ids),
                        LLMModel.tenant_id == ROOT_TENANT_ID,
                        LLMModel.model_type == LLMModelType.LLM.value,
                    )
                )
            ).all()
            existing = set(
                (
                    await session.exec(
                        select(ModelTenantPricing.model_id).where(ModelTenantPricing.tenant_id == child_id)
                    )
                ).all()
            )
        missing = sorted(model_id for model_id, _ in rows if model_id not in existing)
        priced = {model_id for model_id, config in rows if _valid((config or {}).get("pricing")) is not None}
        copied = [model_id for model_id in missing if model_id in priced]
        if copied and not dry_run:
            await ainitialize_shared_model_pricing(
                session, child_ids=[child_id], model_ids=copied, actor_user_id=actor_user_id
            )
            await session.commit()
    return {"copied": copied, "root_price_missing": [model_id for model_id in missing if model_id not in priced]}
