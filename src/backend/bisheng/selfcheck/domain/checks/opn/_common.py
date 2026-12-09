"""Helpers shared by the OPN checks."""

import asyncio

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.selfcheck.domain.models.run import SelfcheckRunDao

# Hosts a browser never uses to reach the platform: an address built from them is an internal one.
INTERNAL_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0", "backend", "bisheng-backend", "::1")


async def admin(ctx) -> UserPayload:
    """The global super admin who started the run; probes that read admin views act as this user."""
    run = await SelfcheckRunDao.aget(ctx.run_id)
    from bisheng.user.domain.models.user import UserDao

    user = await UserDao.aget_user(run.started_by)
    return await UserPayload.init_login_user(user.user_id, user.user_name)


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


def is_internal_host(host: str) -> bool:
    from urllib.parse import urlsplit

    return (urlsplit(f"//{host or ''}").hostname or "") in INTERNAL_HOSTS
