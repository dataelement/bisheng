from loguru import logger
from redis.exceptions import RedisError

from bisheng.chat_session.domain.repositories import search
from bisheng.chat_session.domain.services.chat_message_service import _resolve_leaf_tenant_id
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.core.cache.redis_manager import get_redis_client_sync


def actor(user):
    return SessionSubject.natural_person(tenant_id=_resolve_leaf_tenant_id(user), user_id=user.user_id)


def results(user, keyword, offset):
    subject = actor(user)
    page = search.search(subject, keyword.strip(), offset if keyword.strip() else 0)
    if keyword.strip():
        try:
            page["indexing"] = bool(
                get_redis_client_sync().connection.exists(f"chat:index:{subject.tenant_id}:backfill")
            )
        except RedisError:
            # Progress is advisory. Do not fail search if the worker heartbeat is unavailable.
            logger.warning("Search progress unavailable tenant={}", subject.tenant_id)
    return page


def window(user, request):
    return search.locate(actor(user), request.chat_id, request.target, request.direction)
