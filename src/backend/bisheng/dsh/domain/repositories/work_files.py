"""Only this repository opens transactions. All interactive lookups require both identity keys."""

import json
from contextlib import asynccontextmanager

from sqlalchemy import delete, update
from sqlmodel import select

from bisheng.core.context.tenant import strict_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.tenant import Tenant
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion


class WorkFiles:
    def __init__(self, tenant_id, user_id, sessions=get_async_db_session):
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.sessions = sessions

    async def lock_copy_source(self, session, task, now):
        # Serialize the snapshot boundary with removal and replacement.
        query = select(WorkFile.file_id).where(
            WorkFile.tenant_id == self.tenant_id,
            WorkFile.user_id == self.user_id,
            WorkFile.file_id == task.file_id,
            WorkFile.state == "ready",
            WorkFile.current_version == task.version_id,
            WorkFile.expires_at > now,
        )
        return (await session.execute(query.with_for_update())).scalar_one_or_none() is not None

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
        if not await self.lock_copy_source(session, task, now):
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
            task.state, version.state, version.delete_after = "expired", "deleted", now

    async def usage(self, now):
        from bisheng.role.domain.repositories.storage import work_usage

        return await work_usage(self.db, self.tenant, self.user, now)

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
        # Same lock order as reservation and finalization.
        due_tasks = (await self.db.exec(tasks.limit(limit).with_for_update())).all()
        due_files = (await self.db.exec(files.limit(limit).with_for_update())).all()
        return due_files, due_tasks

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

    async def claim_garbage(self, now, limit):
        # Advance the lease before external I/O. A crashed worker leaves a bounded retry.
        q = (
            select(WorkVersion)
            .where(
                WorkVersion.tenant_id == self.tenant,
                WorkVersion.state.in_(("garbage", "late_garbage")),
                WorkVersion.delete_after <= now,
            )
            .order_by(WorkVersion.delete_after, WorkVersion.created_at, WorkVersion.version_id)
            .limit(limit)
            .with_for_update()
        )
        claimed = []
        retry_groups = {}
        for version in (await self.db.exec(q)).all():
            delay = min(600 * 2 ** min(version.delete_attempts, 8), 86400)
            retry_groups.setdefault(delay, []).append(version.version_id)
            claimed.append((version.version_id, version.object_key, version.state))
        # Keep one SQL UPDATE per backoff tier even on drivers that expand executemany.
        for delay, version_ids in retry_groups.items():
            claim = (
                update(WorkVersion)
                .where(WorkVersion.tenant_id == self.tenant, WorkVersion.version_id.in_(version_ids))
                .values(delete_after=now + delay, delete_attempts=WorkVersion.delete_attempts + 1)
            )
            await self.db.execute(apply_strict_tenant_filter(claim, WorkVersion.tenant_id))
        return claimed

    async def acknowledge_deletes(self, state, version_ids, now):
        # A late PUT changes garbage to late_garbage. Never consume it with an older receipt.
        stmt = (
            update(WorkVersion)
            .where(
                WorkVersion.tenant_id == self.tenant,
                WorkVersion.state == state,
                WorkVersion.version_id.in_(version_ids),
            )
            .values(state="deleted", delete_after=now)
        )
        await self.db.execute(apply_strict_tenant_filter(stmt, WorkVersion.tenant_id))

    async def prune_metadata(self, cutoff, limit):
        # Operational rows only. Keep active references, unresolved copies and legacy approval receipts.
        terminal = WorkTask.state.in_(("failed", "expired", "rejected", "committed")) & (
            (WorkTask.action != "copy")
            | (WorkTask.state != "committed")
            | (WorkTask.result.is_not(None) & WorkTask.result.contains('"pending_approval": false'))
        )
        open_task = (
            select(WorkTask.task_id)
            .where(
                WorkTask.tenant_id == self.tenant,
                WorkTask.version_id == WorkVersion.version_id,
                ~terminal,
            )
            .exists()
        )
        versions = (
            WorkVersion.tenant_id == self.tenant,
            WorkVersion.state == "deleted",
            WorkVersion.delete_after <= cutoff,
            WorkVersion.created_at <= cutoff,
            ~open_task,
        )
        files = (
            WorkFile.tenant_id == self.tenant,
            WorkFile.state.in_(("expired", "removed")),
            WorkFile.expires_at <= cutoff,
            ~select(WorkVersion.version_id)
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.file_id == WorkFile.file_id)
            .exists(),
        )
        tasks = (
            WorkTask.tenant_id == self.tenant,
            terminal,
            # Receipts namespaced by other source adapters outlive the Work version lifecycle.
            ~WorkTask.task_id.contains(":"),
            WorkTask.deadline <= cutoff,
            ~select(WorkVersion.version_id)
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.version_id == WorkTask.version_id)
            .exists(),
        )
        # Locking a whole empty range can deadlock concurrent InnoDB claim/ack operations.
        # Read a bounded snapshot, then recheck every predicate on the exact keys being removed.
        for model, key, predicates in (
            (WorkVersion, WorkVersion.version_id, versions),
            (WorkFile, WorkFile.file_id, files),
            (WorkTask, WorkTask.task_id, tasks),
        ):
            ids = (await self.db.exec(select(key).where(*predicates).limit(limit))).all()
            if ids:
                stmt = delete(model).where(key.in_(ids), *predicates).execution_options(synchronize_session=False)
                await self.db.execute(apply_strict_tenant_filter(stmt, model.tenant_id))

    async def approval(self, approval_id, owner):
        from bisheng.approval.domain.models.approval_request import ApprovalRequest, ApprovalRequestTypeEnum

        query = select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.tenant_id == self.tenant,
            ApprovalRequest.applicant_user_id == owner,
            ApprovalRequest.request_type == ApprovalRequestTypeEnum.DEPARTMENT_KNOWLEDGE_SPACE_FILE_UPLOAD.value,
        )
        return (await self.db.exec(query)).one_or_none()

    async def space_file(self, file_id, space_id, parent_id, owner, *, lock=False):
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile

        q = select(KnowledgeFile).where(
            KnowledgeFile.id == file_id,
            KnowledgeFile.tenant_id == self.tenant,
            KnowledgeFile.knowledge_id == space_id,
            KnowledgeFile.user_id == owner,
        )
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        item = (await self.db.exec(q)).one_or_none()
        if not item:
            return None
        parts = (item.file_level_path or "").strip("/").split("/")
        return item if parts[-1] == (str(parent_id) if parent_id else "") else None

    async def discard_versions(self, owners, now):
        if not owners:
            return
        q = (
            select(WorkVersion)
            .where(WorkVersion.tenant_id == self.tenant, WorkVersion.version_id.in_(list(owners)))
            .with_for_update()
        )
        for version in (await self.db.exec(q)).all():
            if version.user_id != owners[version.version_id] or version.state == "deleted":
                continue
            # A reserved version has never entered object storage.
            version.state = "deleted" if version.state == "reserved" else "garbage"
            version.delete_after = now
