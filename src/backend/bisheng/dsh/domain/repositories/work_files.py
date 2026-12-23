"""Only this repository opens transactions. All interactive lookups require both identity keys."""

import json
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

    async def register_copy(self, session, task_id, marker, file_id, now):
        """Fence late writers in the same transaction that creates the space file."""
        query = select(WorkTask).where(
            WorkTask.tenant_id == self.tenant_id,
            WorkTask.user_id == self.user_id,
            WorkTask.task_id == task_id,
            WorkTask.action == "copy",
        )
        task = (await session.execute(query.with_for_update())).scalar_one_or_none()
        if not task or task.state != "copying" or task.deadline <= now or task.result != marker:
            return False
        task.result = json.dumps({**json.loads(marker), "registered_id": file_id})
        return True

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

    async def one(self, model, *, lock=False, **where):
        q = select(model).where(*self.owned(model)).filter_by(**where)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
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

    async def expire_unused(self, now):
        # No PUT can have started for a reserved version. Release it under the same tenant lock as content().
        q = (
            select(WorkTask, WorkVersion)
            .join(WorkVersion, WorkVersion.version_id == WorkTask.version_id)
            .where(
                *self.owned(WorkTask),
                *self.owned(WorkVersion),
                WorkTask.action == "upload",
                WorkTask.state == "reserved",
                WorkTask.deadline <= now,
                WorkVersion.state == "reserved",
            )
            .with_for_update()
        )
        for task, version in (await self.db.exec(q)).all():
            task.state, version.state = "expired", "deleted"

    async def usage(self, now):
        # Do not mutate another member's tasks. Their unstarted reservations stop
        # consuming tenant quota at the same deadline at which content() rejects PUT.
        expired = (
            select(WorkTask.task_id)
            .where(
                WorkTask.tenant_id == self.tenant,
                WorkTask.user_id == WorkVersion.user_id,
                WorkTask.version_id == WorkVersion.version_id,
                WorkTask.action == "upload",
                WorkTask.state == "reserved",
                WorkTask.deadline <= now,
            )
            .exists()
        )
        q = (
            select(WorkVersion.user_id, WorkVersion.state, func.sum(WorkVersion.size), func.count())
            .where(
                WorkVersion.tenant_id == self.tenant,
                WorkVersion.state != "deleted",
                (WorkVersion.state != "reserved") | ~expired,
            )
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
        tasks = (
            select(WorkTask)
            .where(
                WorkTask.tenant_id == self.tenant,
                WorkTask.state.in_(
                    ["waiting", "writing", "reserved", "copying", "approving", "reconcile", "finalizing"]
                ),
                WorkTask.deadline <= now,
            )
            .order_by(WorkTask.deadline, WorkTask.task_id)
        )
        return [(await self.db.exec(q.limit(limit).with_for_update())).all() for q in (files, tasks)]

    async def abandoned_uploads(self, limit=100):
        # A concurrent first upload may still be using the same logical file.
        await self.db.flush()
        active = (
            select(WorkVersion.version_id)
            .where(
                WorkVersion.tenant_id == self.tenant,
                WorkVersion.user_id == WorkFile.user_id,
                WorkVersion.file_id == WorkFile.file_id,
                WorkVersion.state.in_(["reserved", "writing", "ready"]),
            )
            .exists()
        )
        query = (
            select(WorkFile)
            .where(
                WorkFile.tenant_id == self.tenant,
                WorkFile.state == "pending",
                WorkFile.current_version.is_(None),
                ~active,
            )
            .limit(limit)
            .with_for_update()
        )
        return (await self.db.exec(query)).all()

    async def garbage(self):
        q = (
            select(WorkVersion)
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.state.in_(("garbage", "late_garbage")))
            .order_by(WorkVersion.created_at)
            .limit(100)
        )
        return [(v.user_id, v.version_id, v.object_key, v.state) for v in (await self.db.exec(q)).all()]

    async def approval(self, approval_id, owner):
        from bisheng.approval.domain.models.approval_request import ApprovalRequest, ApprovalRequestTypeEnum

        query = select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.tenant_id == self.tenant,
            ApprovalRequest.applicant_user_id == owner,
            ApprovalRequest.request_type == ApprovalRequestTypeEnum.DEPARTMENT_KNOWLEDGE_SPACE_FILE_UPLOAD.value,
        )
        return (await self.db.exec(query)).one_or_none()

    async def space_file(self, file_id, space_id, parent_id, owner):
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile

        q = select(KnowledgeFile).where(
            KnowledgeFile.id == file_id,
            KnowledgeFile.tenant_id == self.tenant,
            KnowledgeFile.knowledge_id == space_id,
            KnowledgeFile.user_id == owner,
        )
        item = (await self.db.exec(q)).one_or_none()
        if not item:
            return None
        parts = (item.file_level_path or "").strip("/").split("/")
        return item if parts[-1] == (str(parent_id) if parent_id else "") else None

    async def discard(self, owner, version_id):
        q = select(WorkVersion).where(
            WorkVersion.tenant_id == self.tenant, WorkVersion.user_id == owner, WorkVersion.version_id == version_id
        )
        version = (await self.db.exec(q)).one_or_none()
        if version and version.state != "deleted":
            # A reserved version has never entered object storage.
            version.state = "deleted" if version.state == "reserved" else "garbage"
