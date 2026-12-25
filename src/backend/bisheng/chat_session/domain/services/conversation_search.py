from threading import Lock

from sqlalchemy.exc import IntegrityError

from bisheng.chat_session.domain.repositories import search
from bisheng.chat_session.domain.services.chat_message_service import _resolve_leaf_tenant_id
from bisheng.chat_session.domain.session_subject import SessionSubject

_running: set[SessionSubject] = set()
_guard = Lock()


def actor(user):
    return SessionSubject.natural_person(tenant_id=_resolve_leaf_tenant_id(user), user_id=user.user_id)


def backfill(subject):
    # Polling and multiple tabs should not rebuild the same history in this worker.
    with _guard:
        if subject in _running:
            return
        _running.add(subject)
    try:
        for _ in range(10):
            if not search.refresh(subject, 100):
                break
    except IntegrityError:
        # Another worker can commit the same batch first.
        return
    finally:
        with _guard:
            _running.discard(subject)


def results(user, keyword, offset):
    subject = actor(user)
    return search.search(subject, keyword.strip(), offset if keyword.strip() else 0)


def window(user, request):
    return search.locate(actor(user), request.chat_id, request.target, request.direction)
