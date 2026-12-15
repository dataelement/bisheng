"""An unusable configured model must not block switching an assistant to a healthy one."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.llm.api.router import router
from bisheng.llm.application import model_default_read
from bisheng.llm.domain.models.llm_server import LLMDao, LLMModel, LLMServer
from bisheng.llm.domain.models.tenant_system_model_config import TenantSystemModelConfig
from bisheng.llm.domain.schemas import AssistantLLMConfig
from bisheng.llm.domain.services.llm import LLMService
from test.knowledge_unification import test_model_default_native_target as native
from test.knowledge_unification.test_llm_default_read import model_owner_tenant as model_owner_tenant
from test.knowledge_unification.test_llm_default_read import reads as reads


@pytest.fixture
def candidates(reads, monkeypatch):
    monkeypatch.setattr(model_default_read, "_runtime", reads.facade)

    async def models(ids):
        async with AsyncSession(reads.async_engine) as session:
            with bypass_tenant_filter():
                return list((await session.execute(select(LLMModel).where(LLMModel.id.in_(ids)))).scalars())

    with Session(reads.engine) as session:
        with bypass_tenant_filter():
            servers = list(session.scalars(select(LLMServer).where(LLMServer.id.in_([1, 2]))))
    monkeypatch.setattr(LLMDao, "aget_model_by_ids", models)
    monkeypatch.setattr(LLMService, "acollect_visible_servers", AsyncMock(return_value=servers))

    async def catalog(user_id):
        assert user_id == 7
        async with AsyncSession(reads.async_engine) as session:
            with bypass_tenant_filter():
                rows = (
                    (
                        await session.execute(
                            select(LLMModel)
                            .where(LLMModel.id.in_([11, 22]), LLMModel.online.is_(True), LLMModel.model_type == "llm")
                            .order_by(LLMModel.id)
                        )
                    )
                    .scalars()
                    .all()
                )
        return [
            SimpleNamespace(id=str(row.id), provider_id=str(row.server_id), displayName=row.model_name) for row in rows
        ]

    monkeypatch.setattr("bisheng.dsh.domain.services.model_catalog.visible_workbench_models", catalog)
    return reads


@pytest.mark.parametrize("invalid_slot", ["default", "other", "auto"])
@pytest.mark.parametrize("invalid_state", ["offline", "type_mismatch"])
async def test_assistant_picker_keeps_valid_models_and_strict_execution_rejects_invalid_slot(
    candidates, invalid_slot, invalid_state
):
    payload = {
        "llm_list": [{"model_id": 11, "default": invalid_slot != "default"}],
        "auto_llm": {"model_id": 11},
    }
    if invalid_slot == "auto":
        payload["auto_llm"] = {"model_id": 22}
        failed_slot = "auto_llm.model_id"
    else:
        payload["llm_list"].append({"model_id": 22, "default": invalid_slot == "default"})
        failed_slot = "llm_list.22.model_id"
    with Session(candidates.engine) as session, session.begin():
        native.seed_default(session, key="assistant_llm", payload=payload)
        session.execute(
            update(LLMModel)
            .where(LLMModel.id == 22)
            .values(**({"online": False} if invalid_state == "offline" else {"model_type": "embedding"}))
        )

    user = UserPayload(user_id=7, user_name="editor", tenant_id=101, user_role=[])
    rows = await LLMService.get_assistant_llm_list(None, user)
    assert [model.id for server in rows for model in server.models] == [11]
    with pytest.raises(ResourceReferenceInvalidError):
        await candidates.facade.arequire_default_slot("assistant_llm", failed_slot)
    with Session(candidates.engine) as session:
        original = session.scalar(select(TenantSystemModelConfig).where(TenantSystemModelConfig.key == "assistant_llm"))
        assert json.loads(original.value) == payload


async def test_all_assistant_models_offline_returns_empty_candidates(candidates):
    with Session(candidates.engine) as session, session.begin():
        native.seed_default(session, key="assistant_llm", payload={"llm_list": [{"model_id": 11}]})
        session.execute(update(LLMModel).where(LLMModel.id.in_([11, 22])).values(online=False))
    user = UserPayload(user_id=7, user_name="editor", tenant_id=101, user_role=[])
    assert await LLMService.get_assistant_llm_list(None, user) == []


async def test_assistant_model_endpoint_keeps_healthy_choices_when_another_model_is_offline(candidates):
    with Session(candidates.engine) as session, session.begin():
        native.seed_default(
            session,
            key="assistant_llm",
            payload={"llm_list": [{"model_id": 22, "default": True}, {"model_id": 11}]},
        )
        session.execute(update(LLMModel).where(LLMModel.id == 22).values(online=False))
    app = FastAPI()
    app.include_router(router)
    user = UserPayload(user_id=7, user_name="editor", tenant_id=101, user_role=[])
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.get("/llm/assistant/llm_list")
    assert response.status_code == 200
    body = response.json()
    assert body["status_code"] == 200 and body["status_message"] == "SUCCESS"
    assert [model["id"] for server in body["data"] for model in server["models"]] == [11]


async def test_unavailable_reference_runtime_is_not_treated_as_an_empty_list(candidates, monkeypatch):
    error = RuntimeError("reference verification unavailable")
    monkeypatch.setattr(candidates.facade, "aget_default", AsyncMock(side_effect=error))
    with pytest.raises(RuntimeError, match="verification unavailable"):
        await LLMService.aget_available_default("assistant_llm", AssistantLLMConfig)
