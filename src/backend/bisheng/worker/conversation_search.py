"""Independent, resumable per-tenant historical indexing and repair."""

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from bisheng.chat_session.domain.repositories.search_index import reconcile_batch
from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.information.reconcile import _active_tenant_ids
from bisheng.worker.main import bisheng_celery


@bisheng_celery.task(name="chat.index_history", ignore_result=True)
def index_history():
    redis = get_redis_client_sync().connection
    errors = []
    for tenant in run_async_task(_active_tenant_ids):
        try:
            with tenant_execution_scope(tenant):
                advance(redis, tenant)
        except (RedisError, SQLAlchemyError, ValueError, TypeError) as exc:
            # One tenant's bad batch must not starve all later tenants.
            exc.add_note(f"conversation history tenant={tenant}")
            errors.append(exc)
    if errors:
        raise ExceptionGroup("Conversation history indexing failed", errors)


def advance(redis, tenant):
    prefix = f"chat:index:{tenant}:"
    if redis.exists(prefix + "pause"):
        return
    lock = redis.lock(prefix + "lock", timeout=300, blocking=False)
    if not lock.acquire():
        return
    try:
        cursor = redis.get(prefix + "cursor")
        if isinstance(cursor, bytes):
            cursor = cursor.decode()
        initial = not redis.exists(prefix + "complete")
        # Each tick is bounded. Resume only after the database transaction commits.
        for _ in range(5 if initial else 1):
            cursor = reconcile_batch(tenant, cursor)
            if cursor is None:
                redis.set(prefix + "complete", 1)
                redis.delete(prefix + "cursor")
                redis.delete(prefix + "backfill")
                redis.set(prefix + "pause", 1, ex=900)
                break
            redis.set(prefix + "cursor", cursor)
            if initial:
                redis.set(prefix + "backfill", 1, ex=120)
    finally:
        lock.release()
