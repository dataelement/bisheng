"""覆盖 AC: AC-18, AC-19, AC-21, AC-30. Actual LLM classes, isolated DAO reads."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.common.errcode.dsh import DshModelNotAllowedError
from bisheng.core.context.tenant import current_tenant_id, is_tenant_filter_bypassed, set_current_tenant_id


@pytest.fixture
def models(monkeypatch):
    from bisheng.llm.domain.services.llm import LLMDao, LLMService

    model = SimpleNamespace(
        id=42, tenant_id=2, server_id=8, online=True, model_type="llm", model_name="m", config={"temperature": 0.5}
    )
    server = SimpleNamespace(id=8, tenant_id=2, type="openai", config={"model": "current"})

    async def read_model(model_id, *, cache=False):
        assert cache is False
        return model if is_tenant_filter_bypassed() or model.tenant_id == 2 else None

    monkeypatch.setattr(LLMDao, "aget_model_by_id", AsyncMock(side_effect=read_model))
    monkeypatch.setattr(LLMDao, "aget_server_by_id", AsyncMock(return_value=server))
    monkeypatch.setattr(LLMDao, "aget_shared_server_ids_for_leaf", AsyncMock(return_value=[8]))
    token = set_current_tenant_id(2)
    yield LLMService, LLMDao, model, server
    current_tenant_id.reset(token)


async def test_snapshot_reuses_authorized_model_and_uncached_provider(models):
    service, dao, model, server = models
    fresh_model, fresh_server = await service.get_dsh_model_snapshot(42)
    dao.aget_model_by_id.assert_awaited_once_with(42)
    dao.aget_server_by_id.assert_awaited_once_with(8, cache=False)
    assert fresh_model is model
    assert fresh_server is server


@pytest.mark.parametrize(
    "mutation", ["offline", "wrong_type", "deleted_model", "deleted_server", "mismatched_owner", "foreign_owner"]
)
async def test_unavailable_and_cross_tenant_models_refused(models, mutation):
    service, dao, model, server = models
    if mutation == "offline":
        model.online = False
    if mutation == "wrong_type":
        model.model_type = "embedding"
    if mutation == "deleted_model":
        dao.aget_model_by_id.side_effect = AsyncMock(return_value=None)
    if mutation == "deleted_server":
        dao.aget_server_by_id.return_value = None
    if mutation == "mismatched_owner":
        server.tenant_id = 3
    if mutation == "foreign_owner":
        model.tenant_id = server.tenant_id = 3
    with pytest.raises(DshModelNotAllowedError):
        await service.get_dsh_model_snapshot(42)


async def test_root_shared_allowed_only_via_current_canonical_authorization(models):
    service, dao, model, server = models
    model.tenant_id = server.tenant_id = 1
    assert (await service.get_dsh_model_snapshot(42))[0].tenant_id == 1
    dao.aget_shared_server_ids_for_leaf.return_value = []
    with pytest.raises(DshModelNotAllowedError):
        await service.get_dsh_model_snapshot(42)


async def test_catalog_batches_shared_models_and_rechecks_on_next_read(models, monkeypatch):
    service, dao, model, server = models
    root_models = [SimpleNamespace(id=i, tenant_id=1, server_id=9, online=True, model_type="llm") for i in (43, 44)]
    rejected = [
        SimpleNamespace(id=45, tenant_id=3, server_id=9, online=True, model_type="llm"),
        SimpleNamespace(id=46, tenant_id=1, server_id=9, online=False, model_type="llm"),
        SimpleNamespace(id=47, tenant_id=1, server_id=9, online=True, model_type="embedding"),
        SimpleNamespace(id=48, tenant_id=2, server_id=9, online=True, model_type="llm"),
        SimpleNamespace(id=49, tenant_id=1, server_id=10, online=True, model_type="llm"),
    ]
    root_server = SimpleNamespace(id=9, tenant_id=1)
    read_models = AsyncMock(return_value=[model, *root_models, *rejected])
    read_servers = AsyncMock(return_value=[server, root_server])
    monkeypatch.setattr(dao, "aget_model_by_ids", read_models)
    monkeypatch.setattr(dao, "aget_server_by_ids", read_servers)
    dao.aget_shared_server_ids_for_leaf.return_value = [9, 10]
    ids = [44, 43, 42, 45, 46, 47, 48, 49, 100]

    result = await service.get_dsh_model_catalog_snapshots(ids)
    assert list(result) == [44, 43, 42]
    assert result[43] == (root_models[0], root_server)
    read_models.assert_awaited_once_with(ids)
    assert set(read_servers.await_args.args[0]) == {8, 9, 10}
    read_servers.assert_awaited_once()
    dao.aget_shared_server_ids_for_leaf.assert_awaited_once_with(2, raise_on_error=True)
    dao.aget_model_by_id.assert_not_awaited()

    dao.aget_shared_server_ids_for_leaf.return_value = []
    assert list(await service.get_dsh_model_catalog_snapshots(ids)) == [42]

    from bisheng.common.errcode.permission import PermissionServiceUnavailableError

    dao.aget_shared_server_ids_for_leaf.side_effect = PermissionServiceUnavailableError()
    with pytest.raises(PermissionServiceUnavailableError):
        await service.get_dsh_model_catalog_snapshots(ids)


def test_builder_uses_same_snapshot_without_cache_lookup(monkeypatch):
    from bisheng.llm.domain.llm.base import BishengBase

    class Recording(BishengBase):
        def __init__(self, **kwargs):
            object.__setattr__(self, "values", kwargs)

    monkeypatch.setattr(BishengBase, "get_model_server_info_sync", lambda *args: pytest.fail("unexpected cache read"))
    model = SimpleNamespace(id=42, model_name="latest", server_id=8, config={"version": 2})
    server = SimpleNamespace(id=8, config={"version": 3})
    result = Recording.get_class_instance_from_snapshot(model_info=model, server_info=server, user_id=20, max_retries=0)
    assert result.values["model_info"].config["version"] == 2
    assert result.values["max_retries"] == 0
    assert "user_kwargs" not in model.config
    assert result.values["server_info"].config["version"] == 3
    assert result.values["model_id"] == 42
    assert result.values["model_info"] is model
    with pytest.raises(ValueError):
        Recording.get_class_instance_from_snapshot(model_info=model, server_info=server, model_id=43)


def test_actual_bisheng_wrapper_receives_no_retry_provider_config(monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from bisheng.llm.domain.services.llm import BishengLLM, LLMModel, LLMServer, LLMService

    captured = {}

    def create_provider(**kwargs):
        captured.update(kwargs)
        return FakeListChatModel(responses=["ok"])

    monkeypatch.setattr(BishengLLM, "_get_llm_class", staticmethod(lambda kind: create_provider))
    model = LLMModel(
        id=42,
        server_id=8,
        tenant_id=2,
        model_name="test",
        model_type="llm",
        online=True,
        config={"user_kwargs": {"max_retries": 5}},
    )
    server = LLMServer(id=8, tenant_id=2, name="test", type="openai", config={})
    wrapper = LLMService.build_dsh_llm(model, server, user_id=20)
    assert isinstance(wrapper, BishengLLM)
    assert captured["max_retries"] == 0
    assert model.config["user_kwargs"]["max_retries"] == 5


@pytest.mark.parametrize("provider", ["openai", "qwen"])
@pytest.mark.parametrize("serialized", [False, True])
@pytest.mark.parametrize("configured_retries", [None, 5])
async def test_real_clients_keep_retry_override_local_to_dsh(provider, serialized, configured_retries):
    from sqlalchemy import inspect
    from sqlalchemy.orm import make_transient_to_detached

    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.llm.domain.services.llm import BishengLLM, LLMModel, LLMServer, LLMService

    advanced = {"extra_body": {"custom_option": True}}
    if configured_retries is not None:
        advanced["max_retries"] = configured_retries
    model = LLMModel(
        id=42,
        server_id=8,
        tenant_id=2,
        model_name="test",
        model_type="llm",
        online=True,
        config={"user_kwargs": json.dumps(advanced) if serialized else advanced},
    )
    server = LLMServer(
        id=8,
        tenant_id=2,
        name="test",
        type=provider,
        config={"openai_api_key": "test-placeholder", "openai_api_base": "http://127.0.0.1:1/v1"},
    )
    # Loaded ORM rows are clean: this is the state that triggered ObjectDereferencedError.
    make_transient_to_detached(model)
    make_transient_to_detached(server)
    original_config = json.dumps(model.config, sort_keys=True)
    original_server_config = json.dumps(server.config, sort_keys=True)
    dsh = LLMService.build_dsh_llm(model, server, user_id=20)
    ordinary = BishengLLM(
        model_id=model.id,
        model_info=model,
        server_info=server,
        app_id="test",
        app_name="test",
        app_type=ApplicationTypeEnum.DSH_DESKTOP,
        user_id=20,
    )
    try:
        assert dsh.llm.root_client.max_retries == 0
        assert dsh.llm.root_async_client.max_retries == 0
        expected = configured_retries if configured_retries is not None else 2
        assert ordinary.llm.root_client.max_retries == expected
        assert ordinary.llm.root_async_client.max_retries == expected
        assert dsh.model_info is model and dsh.server_info is server
        assert json.dumps(model.config, sort_keys=True) == original_config
        assert json.dumps(server.config, sort_keys=True) == original_server_config
        assert not inspect(model).modified and not inspect(server).modified
    finally:
        dsh.llm.root_client.close()
        ordinary.llm.root_client.close()
        await dsh.llm.root_async_client.close()
        await ordinary.llm.root_async_client.close()


@pytest.mark.parametrize("task", [True, False])
async def test_workbench_builds_from_exact_fresh_pair_and_refuses_offline(models, monkeypatch, task):
    from bisheng.llm.domain.llm import BishengLLM

    service, dao, model, server = models
    build = Mock(return_value=object())
    monkeypatch.setattr(BishengLLM, "get_class_instance_from_snapshot", build)

    async def create():
        if task:
            return await service.get_bisheng_linsight_llm(7, model_id="42")
        return await service.get_bisheng_llm(user_id=7, model_id="42", workbench_selection=True)

    assert await create() is build.return_value
    assert build.call_args.kwargs["model_info"] is model
    assert build.call_args.kwargs["server_info"] is server
    assert build.call_args.kwargs["workbench_selection"] is True
    dao.aget_server_by_id.assert_awaited_once_with(8, cache=False)
    model.online = False
    with pytest.raises(DshModelNotAllowedError):
        await create()
    build.assert_called_once()


@pytest.mark.parametrize("change", ["hidden", "offline", "revoked", "rebound", "wrong_type", "deleted"])
async def test_reused_workbench_client_rechecks_access_before_provider(models, monkeypatch, change):
    from copy import copy

    from bisheng.dsh.domain.services import chat_credits, model_access, model_catalog

    _, dao, model, server = models
    model.tenant_id = server.tenant_id = 1
    client = SimpleNamespace(user_id=7, workbench_selection=True, model_info=copy(model), server_info=copy(server))
    monkeypatch.setattr(chat_credits, "governed", lambda _: False)
    monkeypatch.setattr(model_access, "require_model_operator", AsyncMock(return_value=False))
    visible = AsyncMock(return_value={42})
    monkeypatch.setattr(model_catalog, "read_visible_model_ids", visible)
    provider = AsyncMock(return_value="ok")

    @chat_credits.account_async
    async def invoke(client):
        return await provider()

    @chat_credits.account_async_stream
    async def stream(client):
        yield await provider()

    assert await invoke(client) == "ok"
    if change == "hidden":
        visible.return_value = set()
    elif change == "offline":
        model.online = False
    elif change == "revoked":
        dao.aget_shared_server_ids_for_leaf.return_value = []
    elif change == "rebound":
        server.id = model.server_id = 9
        dao.aget_shared_server_ids_for_leaf.return_value = [9]
    elif change == "wrong_type":
        model.model_type = "embedding"
    else:
        dao.aget_server_by_id.return_value = None

    with pytest.raises(DshModelNotAllowedError):
        await invoke(client)
    with pytest.raises(DshModelNotAllowedError):
        await anext(stream(client))
    provider.assert_awaited_once()


@pytest.mark.parametrize("administrator", [False, True])
async def test_billed_workbench_rejects_offline_model_before_ledger(models, monkeypatch, administrator):
    from bisheng.dsh.domain.services import chat_credits, model_access

    _, _, model, server = models
    client = SimpleNamespace(user_id=7, workbench_selection=True, model_info=model, server_info=server)
    monkeypatch.setattr(model_access, "require_model_operator", AsyncMock(return_value=administrator))
    admission = AsyncMock()
    monkeypatch.setattr(chat_credits, "_admit_call", admission)
    model.online = False
    with pytest.raises(DshModelNotAllowedError):
        await chat_credits.start(client)
    admission.assert_not_awaited()


def test_sync_workbench_calls_stop_before_provider_on_revocation(models, monkeypatch):
    from bisheng.dsh.domain.services import chat_credits, model_access, model_catalog

    _, _, model, server = models
    client = SimpleNamespace(user_id=7, workbench_selection=True, model_info=model, server_info=server)
    monkeypatch.setattr(chat_credits, "governed", lambda _: False)
    monkeypatch.setattr(model_access, "require_model_operator", AsyncMock(return_value=False))
    monkeypatch.setattr(model_catalog, "read_visible_model_ids", AsyncMock(return_value=set()))
    provider = Mock()

    @chat_credits.account_sync
    def invoke(client):
        return provider()

    @chat_credits.account_sync_stream
    def stream(client):
        yield provider()

    with pytest.raises(DshModelNotAllowedError):
        invoke(client)
    with pytest.raises(DshModelNotAllowedError):
        next(stream(client))
    provider.assert_not_called()
