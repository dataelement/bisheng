"""F027 AC-15: taking a model online or offline writes one ``llm.model.online`` row."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from bisheng.llm.domain.models.llm_server import LLMDao, LLMModel
from bisheng.llm.domain.services import llm as module


@pytest.fixture
def case(monkeypatch):
    model = LLMModel(id=701, server_id=70, tenant_id=3, name="Qwen Max", model_name="qwen-max", model_type="llm")
    audit = AsyncMock()
    monkeypatch.setattr(module.LLMService, "_require_model_writable", AsyncMock(return_value=model))
    monkeypatch.setattr(LLMDao, "aupdate_model_online", AsyncMock())
    monkeypatch.setattr(module.AuditLogDao, "ainsert_v2", audit)
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 3)
    return SimpleNamespace(audit=audit, user=SimpleNamespace(user_id=33, user_name="alice", tenant_id=3))


@pytest.mark.parametrize(("online", "note"), [(True, "上线"), (False, "下线")])
async def test_online_toggle_writes_one_row(case, online, note):
    await module.LLMService.update_model_online(701, online, case.user)

    case.audit.assert_awaited_once()
    kw = case.audit.await_args.kwargs
    assert kw["action"] == "llm.model.online"
    assert (kw["operator_id"], kw["operator_name"]) == (33, "alice")
    assert (kw["target_type"], kw["target_id"], kw["object_name"]) == ("llm_model", "701", "Qwen Max")
    assert kw["note"] == note
    assert kw["metadata"]["online"] is online
    assert kw["tenant_id"] == 3


async def test_denied_toggle_writes_nothing(case, monkeypatch):
    monkeypatch.setattr(
        module.LLMService, "_require_model_writable", AsyncMock(side_effect=HTTPException(status_code=403))
    )
    with pytest.raises(HTTPException):
        await module.LLMService.update_model_online(701, True, case.user)
    case.audit.assert_not_awaited()


async def test_audit_failure_does_not_fail_the_toggle(case):
    case.audit.side_effect = RuntimeError("db down")
    result = await module.LLMService.update_model_online(701, False, case.user)
    assert result.online is False
