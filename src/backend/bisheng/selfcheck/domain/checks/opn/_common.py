"""Helpers shared by the OPN checks."""

import asyncio

from bisheng.common.dependencies.user_deps import UserPayload

# Hosts a browser never uses to reach the platform: an address built from them is an internal one.
INTERNAL_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "backend", "bisheng-backend", "::1")


async def admin(ctx) -> UserPayload:
    """The global super admin who started the run; probes that read admin views act as this user."""
    from bisheng.selfcheck.domain.services.bot_account import starter_identity

    return await starter_identity(ctx.run_id)


def _active_queues(timeout: float) -> dict:
    from bisheng.worker.main import bisheng_celery

    return bisheng_celery.control.inspect(timeout=timeout).active_queues() or {}


async def queue_consumers(queue: str, timeout: float = 10.0) -> list[str]:
    """Celery worker nodes that consume ``queue`` (empty list: nobody does).

    Same wait as INF-011: a worker busy with the smoke tests answered after 3 s on 119, so
    OPN-001 said \"no worker\" while INF-011 saw it.
    """
    replies = await asyncio.to_thread(_active_queues, timeout)
    return sorted(node for node, queues in replies.items() if any(q.get("name") == queue for q in queues or []))


async def tenant_names(tenant_ids: list[int]) -> dict[int, str]:
    """Tenant names for display; an id stays the label when the lookup fails."""
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.database.models.tenant import TenantDao

    try:
        with bypass_tenant_filter():
            names = {t.id: t.tenant_name for t in await TenantDao.aget_by_ids(list(tenant_ids))}
    except Exception:
        names = {}
    return {tid: names.get(tid) or f"编号 {tid}" for tid in tenant_ids}


async def model_names(model_ids: list) -> dict:
    """Model display names; an id stays the label when the lookup fails."""
    from bisheng.llm.domain.models.llm_server import LLMDao

    try:
        models = await LLMDao.aget_model_by_ids([int(m) for m in model_ids])
        names = {str(m.id): m.name or m.model_name for m in models}
    except Exception:
        names = {}
    return {m: names.get(str(m)) or f"编号 {m}" for m in model_ids}


async def user_names(user_ids: list[int]) -> str:
    """Account names for display; an id stays the label when the lookup fails."""
    from bisheng.user.domain.models.user import UserDao

    try:
        names = {u.user_id: u.user_name for u in await UserDao.aget_user_by_ids(list(user_ids)) or []}
    except Exception:
        names = {}
    return "、".join(names.get(uid) or f"用户编号 {uid}" for uid in user_ids)


def is_internal_host(host: str) -> bool:
    from urllib.parse import urlsplit

    return (urlsplit(f"//{host or ''}").hostname or "") in INTERNAL_HOSTS
