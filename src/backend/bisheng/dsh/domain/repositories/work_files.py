"""Only this repository opens transactions. All interactive lookups require both identity keys."""

from contextlib import asynccontextmanager

from sqlalchemy import func
from sqlmodel import select

from bisheng.core.context.tenant import strict_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.database.models.tenant import Tenant
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion


class WorkFiles:
    def __init__(self, tenant_id, user_id, sessions=get_async_db_session):
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.sessions = sessions

    @asynccontextmanager
    async def transaction(self, *, write=False):
        with strict_tenant_filter():
            async with self.sessions() as session, session.begin():
                if write:
                    # Serialize quota reservations and first creation even when no file row exists.
                    row = await session.exec(select(Tenant.id).where(Tenant.id == self.tenant_id).with_for_update())
                    row.one()
                yield Records(session, self.tenant_id, self.user_id)


class Records:
    def __init__(self, db, tenant, user):
        self.db = db
        self.tenant = tenant
        self.user = user

    def owned(self, model):
        return (model.tenant_id == self.tenant, model.user_id == self.user)

    def add(self, model, **values):
        row = model(tenant_id=self.tenant, user_id=self.user, **values)
        self.db.add(row)
        return row

    async def one(self, model, **where):
        q = select(model).where(*self.owned(model)).filter_by(**where)
        return (await self.db.exec(q)).one_or_none()

    async def visible(self, now, after, limit):
        q = (
            select(WorkFile, WorkVersion)
            .join(WorkVersion, WorkVersion.version_id == WorkFile.current_version)
            .where(
                *self.owned(WorkFile),
                *self.owned(WorkVersion),
                WorkFile.file_id == WorkVersion.file_id,
                WorkFile.state == "ready",
                WorkFile.expires_at > now,
                WorkVersion.state == "ready",
                WorkFile.file_id > after,
            )
            .order_by(WorkFile.file_id)
            .limit(limit)
        )
        return (await self.db.exec(q)).all()

    async def usage(self):
        q = (
            select(WorkVersion.user_id, WorkVersion.state, func.sum(WorkVersion.size), func.count())
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.state != "deleted")
            .group_by(WorkVersion.user_id, WorkVersion.state)
        )
        total = personal = active = 0
        for uid, state, size, count in (await self.db.exec(q)).all():
            total += int(size)
            if uid == self.user:
                personal += int(size)
                if state in ("reserved", "writing"):
                    active += count
        return total, personal, active

    async def due(self, now, limit=100):
        # Called only by the scheduled tenant worker, never from a client request.
        files = select(WorkFile).where(
            WorkFile.tenant_id == self.tenant, WorkFile.state == "ready", WorkFile.expires_at <= now
        )
        tasks = select(WorkTask).where(
            WorkTask.tenant_id == self.tenant,
            WorkTask.state.in_(["waiting", "writing", "reserved"]),
            WorkTask.deadline <= now,
        )
        return [(await self.db.exec(q.limit(limit))).all() for q in (files, tasks)]

    async def garbage(self):
        q = (
            select(WorkVersion)
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.state == "garbage")
            .order_by(WorkVersion.created_at)
            .limit(100)
        )
        return [(v.user_id, v.version_id, v.object_key) for v in (await self.db.exec(q)).all()]

    async def space_file_exists(self, file_id, space_id, parent_id):
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile

        q = select(KnowledgeFile).where(KnowledgeFile.id == file_id, KnowledgeFile.knowledge_id == space_id)
        item = (await self.db.exec(q)).one_or_none()
        if not item:
            return False
        parts = (item.file_level_path or "").strip("/").split("/")
        return parts[-1] == (str(parent_id) if parent_id else "")

    async def discard(self, owner, version_id):
        q = select(WorkVersion).where(
            WorkVersion.tenant_id == self.tenant, WorkVersion.user_id == owner, WorkVersion.version_id == version_id
        )
        version = (await self.db.exec(q)).one_or_none()
        if version and version.state != "deleted":
            version.state = "garbage"
