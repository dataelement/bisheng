"""Tenant-local reads for the personal web library. Work keeps its own lifecycle."""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import and_, func, or_
from sqlmodel import select

from bisheng.core.context.tenant import strict_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.database.models.flow import FlowType
from bisheng.database.models.session import MessageSession
from bisheng.dsh.domain.models.work_files import WorkFile, WorkVersion
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden


@dataclass(frozen=True)
class Candidate:
    entry_id: str
    modified: int
    record: LibraryChatItem | WorkVersion
    conversation_kind: str | None = None

    @property
    def key(self):
        return self.modified, self.entry_id


def _slice(query, timestamp, key, prefix, after, asc, limit):
    """Compare source-local keys without depending on the DB's string collation across sources."""
    if after:
        millis, entry_id = after
        beyond = timestamp > millis if asc else timestamp < millis
        if prefix == entry_id[:2]:
            tie = key > entry_id[2:] if asc else key < entry_id[2:]
            query = query.where(or_(beyond, and_(timestamp == millis, tie)))
        elif (prefix > entry_id[:2]) == asc:
            query = query.where(or_(beyond, timestamp == millis))
        else:
            query = query.where(beyond)
    return query.order_by(timestamp.asc() if asc else timestamp.desc(), key.asc() if asc else key.desc()).limit(limit)


class LibraryRepository:
    def __init__(self, user, sessions=get_async_db_session):
        self.tenant = user.tenant_id
        self.owner = user.user_id
        self.sessions = sessions

    def owned(self, model):
        return model.tenant_id == self.tenant, model.user_id == self.owner

    async def candidates(self, *, source, keyword, asc, after, limit, now, work_enabled):
        result = []
        with strict_tenant_filter():
            async with self.sessions() as db:
                if source != "work":
                    item = LibraryChatItem
                    query = (
                        select(item, MessageSession.flow_type)
                        .join(
                            MessageSession, and_(MessageSession.chat_id == item.chat_id, *self.owned(MessageSession))
                        )
                        .where(
                            *self.owned(item),
                            item.availability == "ready",
                            ~select(LibraryHidden.identity_key)
                            .where(LibraryHidden.identity_key == item.identity_key, *self.owned(LibraryHidden))
                            .exists(),
                        )
                    )
                    if keyword:
                        query = query.where(func.lower(item.name).contains(keyword, autoescape=True))
                    stmt = _slice(query, item.modified_at_ms, item.item_id, "c_", after, asc, limit)
                    for chat, flow in (await db.exec(stmt)).all():
                        kind = "linsight" if flow == FlowType.LINSIGHT.value else "chat"
                        result.append(Candidate("c_" + chat.item_id, chat.modified_at_ms, chat, kind))
                if work_enabled and source != "chat":
                    version = WorkVersion
                    time = func.coalesce(version.committed_at, version.created_at) * 1000
                    query = (
                        select(version, time)
                        .join(WorkFile, WorkFile.current_version == version.version_id)
                        .where(
                            *self.owned(WorkFile),
                            *self.owned(version),
                            WorkFile.file_id == version.file_id,
                            WorkFile.state == "ready",
                            WorkFile.expires_at > now,
                            version.state == "ready",
                        )
                    )
                    if keyword:
                        query = query.where(func.lower(version.filename).contains(keyword, autoescape=True))
                    stmt = _slice(query, time, version.file_id, "w_", after, asc, limit)
                    for work, millis in (await db.exec(stmt)).all():
                        result.append(Candidate("w_" + work.file_id, int(millis), work))
        return sorted(result, key=lambda row: row.key, reverse=not asc)[:limit]

    @asynccontextmanager
    async def transaction(self):
        with strict_tenant_filter():
            async with self.sessions() as db, db.begin():
                yield db

    @asynccontextmanager
    async def chat(self, ident, *, lock=False):
        async with self.transaction() as db:
            item, hidden = await self.read_chat(db, ident, lock=lock)
            yield item, hidden, db

    async def read_chat(self, db, ident, *, lock):
        """Serialize hide, copy registration and download grants on the same answer attachment."""
        stmt = select(LibraryChatItem).where(*self.owned(LibraryChatItem), LibraryChatItem.item_id == ident)
        if lock:
            stmt = stmt.with_for_update()
        item = (await db.exec(stmt)).one_or_none()
        hidden = None
        if item is not None:
            hide = select(LibraryHidden).where(
                *self.owned(LibraryHidden), LibraryHidden.identity_key == item.identity_key
            )
            hidden = (await db.exec(hide.with_for_update() if lock else hide)).one_or_none()
        return item, hidden

    async def hidden_receipt(self, db, receipt_key):
        stmt = select(LibraryHidden.hidden_at).where(
            *self.owned(LibraryHidden), LibraryHidden.receipt_key == receipt_key
        )
        return (await db.exec(stmt)).first()

    def hide(self, db, item, now, receipt_key):
        db.add(
            LibraryHidden(
                tenant_id=self.tenant,
                user_id=self.owner,
                identity_key=item.identity_key,
                hidden_at=now,
                receipt_key=receipt_key,
            )
        )

    async def is_copy(self, task_id):
        from bisheng.dsh.domain.models.work_files import WorkTask

        with strict_tenant_filter():
            async with self.sessions() as db:
                stmt = select(WorkTask.task_id).where(
                    *self.owned(WorkTask), WorkTask.task_id == task_id, WorkTask.action == "copy"
                )
                return (await db.exec(stmt)).first() is not None
