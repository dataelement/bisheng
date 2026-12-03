"""F016 model price storage inside ``llm_model.config["pricing"]``."""

from collections.abc import Callable

from sqlmodel import Session, select, update

from bisheng.common.errcode.llm import ModelPricingInvalidError
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core.database import get_async_db_session
from bisheng.llm.domain.const import LLMModelType
from bisheng.llm.domain.models.llm_server import LLMModel, LLMServer

# (provider type, model name, stored price) -> price to store; raises on a stale revision.
PriceResolver = Callable[[str, str, dict | None], dict]


class ModelPricingRepository:
    def __init__(self, session: Session):
        self.session = session

    def read(self, model_id: int, tenant_id: int | None = None) -> dict | None:
        """Price ``tenant_id`` uses for a model the caller has ALREADY authorized.

        Reads the rows directly, never the 60s in-process LLM_CACHE, so a price saved in
        another process applies to the next call (design decision 15). A child reads its
        own copy of a Root model's price, never Root's (F005 decision 12). Tenant filtering
        is bypassed only to read Root-shared models; it never authorizes access.
        """
        from bisheng.llm.domain.pricing.tenant_pricing import read_effective_pricing

        return read_effective_pricing(self.session, model_id, tenant_id)


async def asave_model_pricing(model_id: int, resolve: PriceResolver) -> dict:
    """Store one LLM model's price under the provider lock every model writer takes (F118).

    ``resolve`` runs after the lock, so the revision it compares is the one being replaced
    and two administrators saving at once cannot both win (design decision 17).
    """
    from bisheng.llm.domain.repositories.model_provider_write_guard import alock_idle_model, check_idle_model_write

    async with get_async_db_session() as session:
        await session.begin()
        tenant, server_id, transaction = await alock_idle_model(session, model_id)
        owned = (LLMModel.id == model_id, LLMModel.tenant_id == tenant, LLMModel.server_id == server_id)
        row = (
            await session.exec(select(LLMModel.model_name, LLMModel.model_type, LLMModel.config).where(*owned))
        ).first()
        if row is None:
            raise LLMModelNotAccessibleError()
        model_name, model_type, config = row
        if model_type != LLMModelType.LLM.value:
            raise ModelPricingInvalidError()
        server_type = (await session.exec(select(LLMServer.type).where(LLMServer.id == server_id))).one()
        config = dict(config or {})
        pricing = resolve(server_type, model_name, config.get("pricing"))
        if pricing != config.get("pricing"):
            await session.exec(update(LLMModel).where(*owned).values(config={**config, "pricing": pricing}))
        check_idle_model_write(session, tenant, transaction)
        await session.commit()
        return pricing
