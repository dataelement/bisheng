"""All queries start with the caller's natural-person partition."""

import json

from sqlalchemy import and_, case, func, or_
from sqlmodel import col, select

from bisheng.chat_session.domain.models.project import ChatProject as Project
from bisheng.chat_session.domain.models.project import ChatProjectMembership as Membership
from bisheng.chat_session.domain.models.search import ConversationText as Text
from bisheng.chat_session.domain.services.search_text import CATEGORIES, fragment, visible_text
from bisheng.core.database import get_sync_db_session
from bisheng.database.models.message import ChatMessage as Message
from bisheng.database.models.session import MessageSession as Chat
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Version

TYPES = (5, 10, 15, 20)
MARKER = "session"


def owned(subject, stmt):
    return subject.filter_statement(stmt).where(col(Chat.flow_type).in_(TYPES))


def link(model):
    return and_(model.tenant_id == Chat.tenant_id, model.user_id == Chat.user_id, model.chat_id == Chat.chat_id)


def scope(subject, model):
    return and_(model.tenant_id == subject.tenant_id, model.user_id == subject.subject_id)


def snapshot(db, subject, ids, keys=None):
    """Read a bounded group of source sessions. Versions may predate task messages."""
    tasks = {}
    result = {}
    query = select(Message).where(
        Message.tenant_id == subject.tenant_id,
        col(Message.chat_id).in_(ids),
        col(Message.category).in_((*CATEGORIES, "task")),
    )
    if keys is not None:
        query = query.where(col(Message.id).in_([int(k) for k in keys if k.isdecimal()]))
    rows = db.exec(query)
    for m in rows:
        if m.category == "task":
            try:
                version = json.loads(m.extra or "{}").get("linsight_session_version_id")
            except (ValueError, AttributeError):
                continue
            tasks[m.chat_id, version] = m
            continue
        value = visible_text(m.category, m.message)
        if value.strip():
            result[m.chat_id, str(m.id)] = (m.create_time, m.id, m.category == "question", value)
    versions = select(Version).where(scope(subject, Version), col(Version.session_id).in_(ids))
    if keys is not None:
        versions = versions.where(
            col(Version.id).in_([v for _, v in tasks] + [k[2:] for k in keys if k.startswith("v:")])
        )
    for v in db.exec(versions):
        m = tasks.get((v.session_id, v.id))
        answer = (v.output_result or {}).get("answer") if isinstance(v.output_result, dict) else None
        body = "\n\n".join(
            filter(None, [v.question, visible_text("answer", answer) if isinstance(answer, str) else ""])
        )
        if body:
            result[v.session_id, str(m.id) if m else "v:" + v.id] = (
                m.create_time if m else v.create_time,
                m.id if m else 0,
                False,
                body,
            )
    return result


def dirty(subject, limit):
    # A final reply can arrive after the session timestamp was last touched.
    # Include the last stored message even for same-second writes.
    last_id = (
        select(func.coalesce(func.max(Message.id), 0))
        .where(Message.tenant_id == subject.tenant_id, Message.chat_id == Chat.chat_id)
        .correlate(Chat)
        .scalar_subquery()
    )
    latest_version = (
        select(func.max(Version.update_time))
        .where(scope(subject, Version), Version.session_id == Chat.chat_id)
        .correlate(Chat)
        .scalar_subquery()
    )
    stamp = case((latest_version > Chat.update_time, latest_version), else_=Chat.update_time)
    return (
        owned(
            subject,
            select(Chat.chat_id, stamp.label("stamp"), last_id.label("last_id")).outerjoin(
                Text, and_(link(Text), Text.source_id == MARKER)
            ),
        )
        .where(or_(col(Text.created).is_(None), Text.created < stamp, Text.sequence != last_id))
        .order_by(col(Chat.update_time).desc(), col(Chat.chat_id).desc())
        .limit(limit)
    )


def refresh(subject, limit=40):
    """One batch per transaction. Use a session marker to track the indexed source revision."""
    with get_sync_db_session() as db:
        query = dirty(subject, limit)
        pending = db.exec(query).all()
        if not pending:
            return False
        ids = [key for key, _, _ in pending]
        rows = snapshot(db, subject, ids)
        previous = db.exec(select(Text).where(scope(subject, Text), col(Text.chat_id).in_(ids))).all()
        for old in previous:
            db.delete(old)
        db.flush()

        def add(chat, key, created, sequence, value):
            db.add(
                Text(
                    tenant_id=subject.tenant_id,
                    user_id=subject.subject_id,
                    chat_id=chat,
                    source_id=key,
                    created=created,
                    sequence=sequence,
                    body=value.lower(),
                )
            )

        for (chat, key), (created, sequence, _, body) in rows.items():
            add(chat, key, created, sequence, body)
        for key, stamp, last_id in pending:
            add(key, MARKER, stamp, last_id, " ")
        db.commit()
        return len(ids) == limit


def search(subject, keyword, offset):
    with get_sync_db_session() as db:
        title = func.coalesce(func.nullif(Chat.name, ""), Chat.flow_name, "")
        stmt = owned(subject, select(Chat))
        if keyword:
            value = keyword.lower().replace("=", "==").replace("%", "=%").replace("_", "=_")
            pattern = "%" + value + "%"
            first = func.lower(title).like(pattern, escape="=")
            hits = select(Text.chat_id).where(
                scope(subject, Text), Text.source_id != MARKER, col(Text.body).like(pattern, escape="=")
            )
            stmt = stmt.where(or_(first, col(Chat.chat_id).in_(hits))).order_by(case((first, 0), else_=1))
        stmt = stmt.order_by(col(Chat.update_time).desc(), col(Chat.chat_id).desc())
        total = db.exec(select(func.count()).select_from(stmt.order_by(None).subquery())).one() if keyword else 0
        page = db.exec(stmt.offset(offset).limit(20 if keyword else 10)).all()
        ids = [c.chat_id for c in page]
        # Keep optional labels out of tenant-filtered pagination.
        projects = (
            dict(
                db.exec(
                    select(Membership.chat_id, Project.name)
                    .join(Project, Project.id == Membership.project_id)
                    .where(
                        scope(subject, Membership),
                        scope(subject, Project),
                        col(Project.deleted_at).is_(None),
                        col(Membership.chat_id).in_(ids),
                    )
                ).all()
            )
            if ids
            else {}
        )
        matches = {}
        if keyword and ids:
            ranked = (
                select(
                    Text.source_id,
                    func.row_number()
                    .over(
                        partition_by=Text.chat_id,
                        order_by=(col(Text.created).desc(), col(Text.sequence).desc(), col(Text.source_id).desc()),
                    )
                    .label("position"),
                )
                .where(
                    scope(subject, Text),
                    col(Text.chat_id).in_(ids),
                    Text.source_id != MARKER,
                    col(Text.body).like(pattern, escape="="),
                )
                .subquery()
            )
            keys = set(db.exec(select(ranked.c.source_id).where(ranked.c.position == 1)).all())
            for (chat, key), (created, seq, _, body) in snapshot(db, subject, ids, keys).items():
                snippet = fragment(body, keyword)
                if snippet and (chat not in matches or (created, seq, key) > matches[chat][:3]):
                    matches[chat] = (created, seq, key, snippet)
        items = []
        for c in page:
            hit = matches.get(c.chat_id)
            label = c.name or c.flow_name or ""
            if keyword and not hit and keyword.lower() not in label.lower():
                continue
            items.append(
                {
                    "chat_id": c.chat_id,
                    "title": label,
                    "flow_id": c.flow_id,
                    "flow_type": c.flow_type,
                    "project": projects.get(c.chat_id),
                    "app": c.flow_name if c.flow_type in (5, 10) else None,
                    "updated": c.update_time,
                    "target": hit[2] if hit else None,
                    "snippet": hit[3] if hit else None,
                }
            )
        return {
            "indexing": db.exec(dirty(subject, 1)).first() is not None,
            "items": items,
            "total": total,
            "next": offset + 20 if offset + 20 < total else None,
        }


def locate(subject, chat_id, target, direction):
    with get_sync_db_session() as db:
        chat = db.exec(owned(subject, select(Chat)).where(Chat.chat_id == chat_id)).first()
        if not chat:
            return None
        base = select(Text).where(scope(subject, Text), Text.chat_id == chat_id, Text.source_id != MARKER)
        anchor = db.exec(base.where(Text.source_id == target)).first()
        if not anchor:
            return None

        def side(older):
            columns = [col(Text.created), col(Text.sequence), col(Text.source_id)]
            stamp = [anchor.created, anchor.sequence, anchor.source_id]
            filters = []
            for i, column in enumerate(columns):
                filters.append(
                    and_(*(columns[j] == stamp[j] for j in range(i)), column < stamp[i] if older else column > stamp[i])
                )
            return db.exec(
                base.where(or_(*filters)).order_by(*(c.desc() if older else c.asc() for c in columns)).limit(21)
            ).all()

        left = side(True) if direction != "newer" else []
        right = side(False) if direction != "older" else []
        keys = [*reversed(left[:20]), *([anchor] if direction == "around" else []), *right[:20]]
        source = snapshot(db, subject, [chat_id], {row.source_id for row in [anchor, *keys]})
        if (chat_id, target) not in source:
            return None
        items = []
        for row in keys:
            data = source.get((chat_id, row.source_id))
            if data:
                items.append({"id": row.source_id, "question": data[2], "text": data[3]})
        return {
            "items": items,
            "older": left[19].source_id if len(left) > 20 else None,
            "newer": right[19].source_id if len(right) > 20 else None,
        }
