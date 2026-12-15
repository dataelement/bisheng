"""The API process must have ONE event loop for its process-wide async clients.

Regression for "got Future attached to a different loop" in the FastAPI
process (test env H, 2026-12-14): sync code in a plain thread (thread_pool ->
title generation -> chat_credits) reached the shared aiomysql pool through
``run_async_safe``'s private background loop, and LangChain ran
``LLMUsageCallbackHandler`` on a throwaway ``asyncio.Runner`` loop. Each left a
pooled connection bound to a loop other than the uvicorn serving loop, and the
next request that checked it out (``/user/info``, ``/brand/runtime-config``)
returned 500. The lifespan now registers the serving loop as the bridge loop.
"""

import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import bisheng.main as main
from bisheng.utils import async_utils


class _LoopBoundClient:
    """Like a pooled aiomysql connection: usable only on the loop that opened it."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()

    async def ping(self) -> str:
        fut = self.loop.create_future()
        self.loop.call_soon(fut.set_result, "pong")
        return await fut  # raises "attached to a different loop" on any other loop


@asynccontextmanager
async def _noop_cm():
    yield


async def _anoop(*args, **kwargs):
    return None


def _noop(*args, **kwargs):
    return None


@pytest.fixture
def stubbed_lifespan(monkeypatch):
    service = SimpleNamespace(start=_noop, stop=_anoop)
    for name, value in {
        "initialize_app_context": _anoop,
        "_register_permission_runtime_contexts": _noop,
        "_prepare_native_reference_permissions": _anoop,
        "_register_app_publish_composition": _noop,
        "_register_resource_reference_composition": _noop,
        "open_api_call_audit_service": service,
        "model_call_record_writer": service,
        "init_default_data": _anoop,
        "flush_pending_access_records": _anoop,
        "thread_pool": SimpleNamespace(tear_down=_noop),
        "close_app_context": _anoop,
    }.items():
        monkeypatch.setattr(main, name, value)
    for target, value in {
        "bisheng.telemetry.composition.register": _noop,
        "bisheng.admin.application.request_admission.install_request_admission": _noop,
        "bisheng.app_runtime.domain.services.entry_authz_service.diagnose_obo_configuration": _noop,
        "bisheng.linsight.domain.services.task_mode_menu_backfill.backfill_linsight_task_mode_web_menu": _anoop,
        "bisheng.dsh.domain.services.workbench_visibility_backfill.backfill_workbench_model_visibility": _noop,
        "bisheng.linsight.domain.services.skill_bundle_backfill.backfill_skill_bundles_from_local_disk": _anoop,
        "bisheng.linsight.domain.services.builtin_skill_seeder.seed_builtin_skills": _anoop,
        "bisheng.dsh.api.endpoints.mobile.close_mobile_service": _anoop,
    }.items():
        monkeypatch.setattr(target, value)
    async_utils.set_preferred_bridge_loop(None)
    yield SimpleNamespace(
        state=SimpleNamespace(
            open_mcp_runtime=SimpleNamespace(lifespan=_noop_cm),
            work_mcp_runtime=SimpleNamespace(run=_noop_cm),
        )
    )
    async_utils.set_preferred_bridge_loop(None)


async def test_plain_thread_run_async_safe_uses_serving_loop(stubbed_lifespan):
    async with main.lifespan(stubbed_lifespan):
        client = _LoopBoundClient()  # opened on the serving loop, like the request path
        outcome: dict = {}

        def plain_thread() -> None:  # a bisheng.utils.threadpool worker, not an AnyIO thread
            try:
                outcome["value"] = async_utils.run_async_safe(client.ping(), timeout=2)
            except Exception as exc:
                outcome["value"] = exc

        thread = threading.Thread(target=plain_thread)
        thread.start()
        await asyncio.to_thread(thread.join)
        assert outcome["value"] == "pong"

    assert async_utils._preferred_loop is None


async def test_transient_loop_callback_uses_serving_loop(stubbed_lifespan):
    async with main.lifespan(stubbed_lifespan):
        client = _LoopBoundClient()

        def sync_invoke() -> str:  # LangChain drives async callbacks on an asyncio.Runner
            with asyncio.Runner() as runner:
                return runner.run(async_utils.run_on_bridge_loop(client.ping()))

        assert await asyncio.to_thread(sync_invoke) == "pong"
