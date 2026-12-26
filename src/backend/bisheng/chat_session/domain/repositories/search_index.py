"""Index writes only. Neither list nor search requests call this module."""

from collections import defaultdict

from sqlalchemy import delete, func
from sqlmodel import col, select

from bisheng.chat_session.domain.repositories.search import MARKER, TYPES, Chat, Message, Text, Version, scope, snapshot
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.core.database import get_sync_db_session

BATCH = 100


def _personal(tenant_id):
    return select(Chat.chat_id, Chat.user_id, Chat.flow_type, Chat.update_time).where(
        Chat.tenant_id == tenant_id,
        Chat.is_delete == False,  # noqa: E712
        col(Chat.api_subject_type).is_(None),
        col(Chat.flow_type).in_(TYPES),
    )


def _replace(db, subject, ids, keys=None):
    rows = snapshot(db, subject, ids, keys)
    remove = delete(Text).where(scope(subject, Text), col(Text.chat_id).in_(ids))
    if keys is not None:
        remove = remove.where(col(Text.source_id).in_(keys))
    db.exec(remove)
    for (chat, key), (created, sequence, _, body) in rows.items():
        db.add(
            Text(
                tenant_id=subject.tenant_id,
                user_id=subject.subject_id,
                chat_id=chat,
                source_id=key,
                created=created,
                sequence=sequence,
                body=body.lower(),
            )
        )


def update_messages(tenant_id, chat_id, keys):
    """Read the committed version under the same per-chat lock as reconciliation."""
    with get_sync_db_session() as db:
        chat = db.exec(_personal(tenant_id).where(Chat.chat_id == chat_id).with_for_update()).first()
        if not chat:
            return
        subject = SessionSubject.natural_person(tenant_id=tenant_id, user_id=chat.user_id)
        # A report can move from a synthetic version key to its associated task message.
        if chat.flow_type == 20 or not keys:
            _replace(db, subject, [chat_id])
        else:
            for start in range(0, len(keys), BATCH):
                _replace(db, subject, [chat_id], keys[start : start + BATCH])
        db.commit()


def reconcile_batch(tenant_id, after=None, limit=BATCH):
    """Compare one page of source metadata, then lock only changed sessions for repair."""
    with get_sync_db_session() as db:
        query = _personal(tenant_id)
        if after is not None:
            query = query.where(Chat.chat_id > after)
        chats = db.exec(query.order_by(Chat.chat_id).limit(limit)).all()
        if not chats:
            return None
        ids = [c.chat_id for c in chats]
        stats = {
            chat: (last, changed, count)
            for chat, last, changed, count in db.exec(
                select(Message.chat_id, func.max(Message.id), func.max(Message.update_time), func.count())
                .where(Message.tenant_id == tenant_id, col(Message.chat_id).in_(ids))
                .group_by(Message.chat_id)
            )
        }
        reports = {
            (chat, user): (changed, count)
            for chat, user, changed, count in db.exec(
                select(Version.session_id, Version.user_id, func.max(Version.update_time), func.count())
                .where(Version.tenant_id == tenant_id, col(Version.session_id).in_(ids))
                .group_by(Version.session_id, Version.user_id)
            )
        }
        markers = {
            (row.chat_id, row.user_id): (row.created, row.sequence, row.body)
            for row in db.exec(
                select(Text).where(
                    Text.tenant_id == tenant_id,
                    col(Text.user_id).in_({c.user_id for c in chats}),
                    col(Text.chat_id).in_(ids),
                    Text.source_id == MARKER,
                )
            )
        }
        revisions = {}
        for chat, user, _, updated in chats:
            last, changed, count = stats.get(chat, (0, None, 0))
            version, versions = reports.get((chat, user), (None, 0))
            stamp = max(d for d in (updated, changed, version) if d is not None)
            revision = stamp, last, f"{count}/{versions}"
            if markers.get((chat, user)) != revision:
                revisions[chat, user] = revision
        if revisions:
            # Read current sources after acquiring the lock, even on MySQL REPEATABLE READ.
            db.commit()
            changed_ids = [chat for chat, user in revisions]
            by_owner = defaultdict(list)
            for chat, user, _, _ in db.exec(
                _personal(tenant_id).where(col(Chat.chat_id).in_(changed_ids)).order_by(Chat.chat_id).with_for_update()
            ):
                if (chat, user) in revisions:
                    by_owner[user].append(chat)
            for user, owned in by_owner.items():
                subject = SessionSubject.natural_person(tenant_id=tenant_id, user_id=user)
                _replace(db, subject, owned)
                for chat in owned:
                    stamp, last, counts = revisions[chat, user]
                    db.add(
                        Text(
                            tenant_id=tenant_id,
                            user_id=user,
                            chat_id=chat,
                            source_id=MARKER,
                            created=stamp,
                            sequence=last,
                            body=counts,
                        )
                    )
            db.commit()
        return ids[-1] if len(ids) == limit else None
