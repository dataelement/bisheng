import threading
import time

from celery import Celery
from celery.concurrency.prefork import TaskPool as PreforkPool
from celery.signals import celeryd_after_setup, worker_process_init, worker_process_shutdown, worker_shutting_down
from loguru import logger

import bisheng.worker.tenant_context  # noqa: F401 — register tenant signals
from bisheng.bootstrap.approval_scenarios import bootstrap_approval_scenarios
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.context import close_app_context, initialize_app_context
from bisheng.core.logger import set_logger_config


def create_celery_app():
    """
    Celery Asynchronous Tasks
    :return:
    """
    bootstrap_approval_scenarios()
    set_logger_config(settings.logger_conf)
    # loop = app_ctx.get_event_loop()
    bisheng_celery = Celery(
        "bisheng",
        include=["bisheng.worker", "bisheng.worker.model_rate_limit"],
    )
    bisheng_celery.config_from_object("bisheng.worker.config")
    return bisheng_celery


_WORKER_START = False
_PREFORK = False
_WORKER_BEAT_SLEEP = 5  # seconds
WORKER_ALIVE_KEY = "celery_worker_alive_queues"

bisheng_celery = create_celery_app()


def worker_alive_beat(all_queues: list[str]):
    """Worker heartbeat function."""
    logger.debug(f"Worker heartbeat function: {all_queues}")
    redis_client = None
    while _WORKER_START:
        try:
            # upload worker alive timestamp to redis
            current_timestamp = str(int(time.time()))
            if redis_client is None:
                if _PREFORK:
                    # Keep the supervisor's heartbeat out of the task context inherited by children.
                    from bisheng.core.cache.redis_conn import RedisClient

                    redis_client = RedisClient(settings.redis_url)
                else:
                    redis_client = get_redis_client_sync()
            redis_client.hset(WORKER_ALIVE_KEY, mapping=dict.fromkeys(all_queues, current_timestamp))
            time.sleep(_WORKER_BEAT_SLEEP)
        except Exception as e:
            logger.error(f"Error in worker alive beat: {e}")
            time.sleep(_WORKER_BEAT_SLEEP * 2)
            continue
    if _PREFORK and redis_client is not None:
        redis_client.close()
    logger.debug("Worker alive beat stopped.")


def _register_worker_permission_contexts() -> None:
    """Register lazy permission contexts for Celery task execution."""

    if not settings.openfga.enabled:
        return

    from bisheng.api.services.f048_permission_runtime import (
        initialize_f048_worker_runtime,
    )
    from bisheng.department.domain.services.department_projection_scope import (
        get_department_projection_scope,
        register_department_projection_runtime_context,
    )
    from bisheng.permission.application.process_runtime import (
        register_f048_permission_runtime_context,
    )

    async def initialize(client):
        return await initialize_f048_worker_runtime(
            client,
            external_scopes={
                "department": get_department_projection_scope(),
            },
        )

    register_f048_permission_runtime_context(initialize)
    register_department_projection_runtime_context()


def _initialize_task_runtime() -> None:
    from bisheng.worker._asyncio_utils import run_async_task

    run_async_task(lambda: initialize_app_context(settings, instance_role="celery"))
    _register_worker_permission_contexts()


def _close_task_runtime() -> None:
    from bisheng.utils.async_utils import set_preferred_bridge_loop
    from bisheng.worker._asyncio_utils import run_async_task

    try:
        run_async_task(close_app_context)
    finally:
        set_preferred_bridge_loop(None)


@celeryd_after_setup.connect
def on_worker_init(*, instance, **kwargs):
    """Start the heartbeat once. Only task processes own async resources."""
    global _WORKER_START, _PREFORK
    _PREFORK = issubclass(instance.pool_cls, PreforkPool)
    if not _PREFORK:
        _initialize_task_runtime()
    all_queues = list(bisheng_celery.amqp.queues)
    _WORKER_START = True
    t = threading.Thread(target=worker_alive_beat, args=(all_queues,), daemon=True)
    t.start()
    logger.debug("Celery worker alive beat started.")


@worker_process_init.connect
def on_worker_process_init(**kwargs):
    # Celery's solo pool also emits this signal, without forking.
    if not _PREFORK:
        return
    from bisheng.worker._asyncio_utils import reset_worker_loop_after_fork

    reset_worker_loop_after_fork()
    try:
        _initialize_task_runtime()
    except Exception as exc:
        # Celery swallows ordinary signal handler exceptions. Never accept tasks
        # with partially initialized tenant or permission contexts.
        logger.exception("Failed to initialize prefork child runtime")
        raise SystemExit(1) from exc


@worker_process_shutdown.connect
def on_worker_process_shutdown(**kwargs):
    if _PREFORK:
        _close_task_runtime()


@worker_shutting_down.connect
def on_worker_shutdown(*args, **kwargs):
    global _WORKER_START
    _WORKER_START = False
    if not _PREFORK:
        _close_task_runtime()
