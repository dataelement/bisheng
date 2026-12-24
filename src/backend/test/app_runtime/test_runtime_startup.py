"""Native startup pools and the generated environment's actual SQL seed path."""

import asyncio
import importlib
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from bisheng.app_runtime.domain.services import system_profile_service as service
from test.app_runtime.test_runtime_profiles import definition


@pytest.mark.parametrize("outcome", ["success", "noop", "invalid", "initialize", "cancel"])
async def test_runtime_startup_owns_and_disposes_native_pool(monkeypatch, tmp_path, outcome):
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeProfile, RuntimeProfileDefault
    from bisheng.core.context.manager import ApplicationContextManager

    config_module = importlib.import_module("bisheng.common.services.config_service")
    context_module = importlib.import_module("bisheng.core.context.manager")
    context = ApplicationContextManager()
    monkeypatch.setattr(context_module, "app_context", context)
    original = config_module.settings
    monkeypatch.setattr(
        config_module,
        "settings",
        original.model_copy(
            update={
                "app_runtime": original.app_runtime.model_copy(update={"enabled": True}),
                "database_url": f"sqlite+aiosqlite:///{tmp_path / 'startup.db'}",
                "database_pool": SimpleNamespace(as_engine_kwargs=lambda: {}),
            }
        ),
    )
    monkeypatch.setattr(service, "default_profiles", lambda: [definition()])
    get = context.async_get_instance
    prepared = False
    disposed = []

    async def native_get(name):
        nonlocal prepared
        connection = await get(name)
        if not prepared:
            prepared = True
            event.listen(
                connection.async_engine.sync_engine,
                "engine_disposed",
                lambda engine: disposed.append(asyncio.get_running_loop().is_closed()),
            )
            async with connection.async_engine.begin() as transaction:
                for model in (RuntimeProfile, RuntimeProfileDefault):
                    await transaction.run_sync(model.__table__.create)
            if outcome == "initialize":
                raise RuntimeError("initialization failed after native pool allocation")
            if outcome == "noop":
                await service.seed_official_catalog()
            if outcome == "invalid":
                monkeypatch.setattr(
                    service, "default_profiles", lambda: (_ for _ in ()).throw(ValueError("invalid image"))
                )
            if outcome == "cancel":
                raise asyncio.CancelledError()
        return connection

    monkeypatch.setattr(context, "async_get_instance", native_get)
    if outcome in {"success", "noop"}:
        await service.initialize_enabled_runtime()
    elif outcome == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await service.initialize_enabled_runtime()
    else:
        with pytest.raises((RuntimeError, ValueError)):
            await service.initialize_enabled_runtime()
    assert disposed == [False]
