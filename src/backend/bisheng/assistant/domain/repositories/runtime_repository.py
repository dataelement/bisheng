"""Atomic workspace operations inside the caller's database transaction."""

from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import PurePosixPath
from uuid import uuid4

from sqlalchemy import case, delete, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from bisheng.assistant.domain.models.runtime import AssistantSkillBinding, AssistantWorkspace, AssistantWorkspaceFile
from bisheng.assistant.domain.schemas.runtime import RunContext, WorkspaceFileWrite, WorkspaceRun
from bisheng.common.errcode.assistant import AssistantWorkspaceBusyError, AssistantWorkspaceUnavailableError
from bisheng.core.context.tenant import get_current_tenant_id, is_tenant_filter_bypassed
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.session import MessageSession


class RuntimeRepository:
    async def alist_bindings(self, session, assistant_id):
        return list(
            (
                await session.execute(
                    select(AssistantSkillBinding)
                    .where(
                        AssistantSkillBinding.tenant_id == self.tenant(),
                        AssistantSkillBinding.assistant_id == assistant_id,
                    )
                    .order_by(AssistantSkillBinding.skill_id)
                )
            ).scalars()
        )

    async def areplace_bindings(self, session, assistant_id, selected, selected_by):
        tenant = self.tenant()
        existing = {row.skill_id: row for row in await self.alist_bindings(session, assistant_id)}
        ids = {item.skill_id for item in selected}
        removed = set(existing) - ids
        if removed:
            query = delete(AssistantSkillBinding).where(
                AssistantSkillBinding.assistant_id == assistant_id,
                AssistantSkillBinding.skill_id.in_(removed),
                AssistantSkillBinding.tenant_id == tenant,
            )
            await session.execute(apply_strict_tenant_filter(query, AssistantSkillBinding.tenant_id))
        for item in selected:
            if item.skill_id in existing:
                continue
            session.add(
                AssistantSkillBinding(
                    tenant_id=tenant,
                    assistant_id=assistant_id,
                    skill_id=item.skill_id,
                    kind=item.kind,
                    owner_user_id=item.owner_user_id,
                    name_snapshot=item.name,
                    selected_by=selected_by,
                )
            )
        await session.flush()

    @staticmethod
    def tenant(tenant_id: int | None = None) -> int:
        current = get_current_tenant_id()
        if type(current) is not int or current <= 0 or is_tenant_filter_bypassed():
            raise AssistantWorkspaceUnavailableError()
        if tenant_id is not None and current != tenant_id:
            raise AssistantWorkspaceUnavailableError()
        return current

    def workspace_query(self, workspace_id: str):
        return select(AssistantWorkspace).where(
            AssistantWorkspace.id == workspace_id, AssistantWorkspace.tenant_id == self.tenant()
        )

    async def aget_workspace(self, session, workspace_id: str, *, lock=False):
        query = self.workspace_query(workspace_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await session.execute(query)).scalar_one_or_none()

    async def alock_parent(self, session, workspace, *, chat_id=None):
        chat_id = chat_id or workspace.chat_id
        if workspace.mode != "persistent" or not chat_id:
            return
        parent = (
            await session.execute(
                select(MessageSession)
                .where(MessageSession.chat_id == chat_id, MessageSession.tenant_id == self.tenant())
                .with_for_update()
            )
        ).scalar_one_or_none()
        if (
            parent is None
            or parent.is_delete
            or parent.flow_id != workspace.owner_id
            or parent.flow_type != (10 if workspace.owner_type == "workflow" else 5)
        ):
            raise AssistantWorkspaceUnavailableError()
        if workspace.subject_type == "user" and (
            parent.api_subject_type is not None or parent.user_id != workspace.subject_id
        ):
            raise AssistantWorkspaceUnavailableError()
        if workspace.subject_type == "service_account" and (
            parent.api_subject_type != "service_account"
            or parent.api_subject_id != workspace.subject_id
            or sha256((parent.external_user_id or "").encode()).hexdigest() != workspace.external_subject_key
        ):
            raise AssistantWorkspaceUnavailableError()
        if workspace.subject_type == "public_v3" and parent.api_subject_type != "public_v3":
            raise AssistantWorkspaceUnavailableError()
        return parent

    async def aparent_exists(self, session, chat_id):
        return (
            await session.execute(
                select(MessageSession.chat_id).where(
                    MessageSession.chat_id == chat_id, MessageSession.tenant_id == self.tenant()
                )
            )
        ).scalar_one_or_none() is not None

    async def aget_or_create(self, session, context: RunContext, scope_key: str, now: datetime):
        tenant = self.tenant(context.execution_tenant_id)
        row = None
        if context.context_id:
            row = await self.aget_workspace(session, context.context_id)
            if row is None and context.require_existing_context:
                raise AssistantWorkspaceUnavailableError()
        if row is None:
            row = (
                await session.execute(
                    select(AssistantWorkspace).where(
                        AssistantWorkspace.tenant_id == tenant, AssistantWorkspace.scope_key == scope_key
                    )
                )
            ).scalar_one_or_none()
        external = context.external_subject_key
        if context.subject.subject_type == "service_account":
            external = sha256((context.subject.external_user_id or "").encode()).hexdigest()
        if row is not None:
            if (
                row.mode != context.mode
                or row.owner_id != context.app_id
                or row.node_id != context.node_id
                or row.subject_type != context.subject.subject_type
                or row.subject_id != context.subject.subject_id
                or row.external_subject_key != external
                or row.debug_owner_id != context.debug_owner_id
                or (row.chat_id is not None and context.chat_id is not None and row.chat_id != context.chat_id)
            ):
                raise AssistantWorkspaceUnavailableError()
            if row.state != "open" or (row.mode == "debug" and now - row.last_seen_at >= timedelta(seconds=120)):
                raise AssistantWorkspaceUnavailableError()
            if row.chat_id is None and context.chat_id is not None:
                await self.alock_parent(session, row, chat_id=context.chat_id)
                row = await self.aget_workspace(session, row.id, lock=True)
                if row.state != "open":
                    raise AssistantWorkspaceUnavailableError()
                row.chat_id, row.scope_key = context.chat_id, scope_key
                await session.flush()
            return row
        row = AssistantWorkspace(
            id=context.context_id or uuid4().hex,
            tenant_id=tenant,
            scope_key=scope_key,
            mode=context.mode,
            owner_type="workflow" if context.source_channel.startswith("workflow_") else "assistant",
            owner_id=context.app_id,
            chat_id=context.chat_id,
            node_id=context.node_id,
            subject_type=context.subject.subject_type,
            subject_id=context.subject.subject_id,
            external_subject_key=external,
            debug_owner_id=context.debug_owner_id,
            last_seen_at=now,
        )
        await self.alock_parent(session, row)
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError as error:
            raise AssistantWorkspaceBusyError() from error
        return row

    async def aacquire(self, session, row, run_id: str, now: datetime, batch_key: str):
        await self.alock_parent(session, row)
        row = await self.aget_workspace(session, row.id, lock=True)
        if row.state != "open":
            raise AssistantWorkspaceUnavailableError()
        if row.active_run_id and row.lease_until and row.lease_until > now:
            raise AssistantWorkspaceBusyError()
        old_epoch = row.lease_epoch
        query = (
            update(AssistantWorkspace)
            .where(
                AssistantWorkspace.id == row.id,
                AssistantWorkspace.state == "open",
                AssistantWorkspace.lease_epoch == old_epoch,
            )
            .values(
                active_run_id=run_id,
                lease_epoch=old_epoch + 1,
                lease_until=now + timedelta(seconds=90),
                update_time=now,
            )
        )
        result = await session.execute(apply_strict_tenant_filter(query, AssistantWorkspace.tenant_id))
        if result.rowcount != 1:
            raise AssistantWorkspaceBusyError()
        return WorkspaceRun(row.id, run_id, old_epoch + 1, row.tenant_id, batch_key)

    @staticmethod
    def assert_live(row, run: WorkspaceRun, now: datetime):
        if (
            row is None
            or row.state != "open"
            or row.tenant_id != run.tenant_id
            or row.active_run_id != run.run_id
            or row.lease_epoch != run.epoch
            or row.lease_until is None
            or row.lease_until <= now
            or (row.mode == "debug" and now - row.last_seen_at >= timedelta(seconds=120))
        ):
            raise AssistantWorkspaceUnavailableError()
        return row

    def get_live(self, session, run, now):
        self.tenant(run.tenant_id)
        return self.assert_live(session.execute(self.workspace_query(run.workspace_id)).scalar_one_or_none(), run, now)

    async def aget_live(self, session, run, now, *, lock=False):
        self.tenant(run.tenant_id)
        return self.assert_live(await self.aget_workspace(session, run.workspace_id, lock=lock), run, now)

    async def alist_files(self, session, workspace_id, batch_key):
        return list(
            (
                await session.execute(
                    select(AssistantWorkspaceFile)
                    .where(
                        AssistantWorkspaceFile.tenant_id == self.tenant(),
                        AssistantWorkspaceFile.workspace_id == workspace_id,
                        AssistantWorkspaceFile.batch_key == batch_key,
                        AssistantWorkspaceFile.state == "ready",
                    )
                    .order_by(AssistantWorkspaceFile.relative_path)
                )
            ).scalars()
        )

    async def aget_file(self, session, file_id):
        return (
            await session.execute(
                select(AssistantWorkspaceFile)
                .execution_options(populate_existing=True)
                .where(AssistantWorkspaceFile.tenant_id == self.tenant(), AssistantWorkspaceFile.id == file_id)
            )
        ).scalar_one_or_none()

    async def apublish(self, session, run: WorkspaceRun, writes: list[WorkspaceFileWrite], now, *, release=True):
        row = await self.aget_live(session, run, now)
        await self.alock_parent(session, row)
        await self.aget_live(session, run, now, lock=True)
        published = []
        prefix = f"assistant-workspace/{run.tenant_id}/{run.workspace_id}/runs/{run.run_id}/"
        for write in writes:
            if not write.object_key.startswith(prefix):
                raise AssistantWorkspaceUnavailableError()
            path_key = sha256(f"{run.batch_key}\0{write.relative_path}".encode()).hexdigest()
            existing = (
                await session.execute(
                    select(AssistantWorkspaceFile).where(
                        AssistantWorkspaceFile.tenant_id == run.tenant_id,
                        AssistantWorkspaceFile.workspace_id == run.workspace_id,
                        AssistantWorkspaceFile.path_key == path_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = AssistantWorkspaceFile(
                    tenant_id=run.tenant_id, workspace_id=run.workspace_id, path_key=path_key, batch_key=run.batch_key
                )
            existing.relative_path, existing.filename = write.relative_path, PurePosixPath(write.relative_path).name
            existing.role, existing.object_key, existing.content_hash = write.role, write.object_key, write.content_hash
            existing.size, existing.last_run_id, existing.warning = write.size, run.run_id, write.warning
            existing.update_time = now
            session.add(existing)
            published.append(existing)
        if release:
            row.active_run_id, row.lease_until = None, None
        row.update_time = now
        session.add(row)
        await session.flush()
        return published

    async def arenew(self, session, run, now):
        row = await self.aget_live(session, run, now, lock=True)
        row.lease_until, row.update_time = now + timedelta(seconds=90), now
        session.add(row)

    async def afinish(self, session, run, now):
        row = await self.aget_workspace(session, run.workspace_id, lock=True)
        if row is not None and row.active_run_id == run.run_id and row.lease_epoch == run.epoch:
            row.active_run_id, row.lease_until, row.update_time = None, None, now
            session.add(row)

    async def aclose(self, session, workspace_id, now):
        row = await self.aget_workspace(session, workspace_id, lock=True)
        if row is not None and row.state == "open":
            row.state, row.closed_at, row.cleanup_pending = "closed", now, True
            row.active_run_id, row.lease_until = None, None
            row.lease_epoch += 1
            row.update_time = now
            session.add(row)
        return row

    async def atouch(self, session, workspace_id, now):
        row = await self.aget_workspace(session, workspace_id, lock=True)
        if row is None or row.state != "open":
            raise AssistantWorkspaceUnavailableError()
        if row.mode == "debug" and now - row.last_seen_at >= timedelta(seconds=120):
            raise AssistantWorkspaceUnavailableError()
        row.last_seen_at = now
        session.add(row)

    async def aclose_chat(self, session, chat_id, now):
        query = (
            update(AssistantWorkspace)
            .where(AssistantWorkspace.chat_id == chat_id, AssistantWorkspace.state == "open")
            .values(
                state="closed",
                closed_at=now,
                cleanup_pending=True,
                active_run_id=None,
                lease_until=None,
                lease_epoch=AssistantWorkspace.lease_epoch + 1,
                update_time=now,
            )
        )
        await session.execute(apply_strict_tenant_filter(query, AssistantWorkspace.tenant_id))

    async def acleanup_candidates(self, session, *, limit=500):
        query = (
            select(AssistantWorkspace.id)
            .where(AssistantWorkspace.tenant_id == self.tenant())
            .order_by(
                case((AssistantWorkspace.last_cleanup_at.is_(None), 0), else_=1),
                AssistantWorkspace.last_cleanup_at.asc(),
                AssistantWorkspace.cleanup_pending.desc(),
                AssistantWorkspace.create_time.asc(),
            )
            .limit(limit)
        )
        return list((await session.execute(query)).scalars())

    async def aprepare_cleanup(self, session, workspace_id, now):
        row = await self.aget_workspace(session, workspace_id)
        if row is None:
            return None, False
        parent_valid = True
        try:
            await self.alock_parent(session, row)
        except AssistantWorkspaceUnavailableError:
            parent_valid = False
        row = await self.aget_workspace(session, workspace_id, lock=True)
        expired = (
            (row.mode == "debug" and now - row.last_seen_at >= timedelta(seconds=120))
            or (row.mode == "ephemeral" and (row.lease_until is None or row.lease_until <= now))
            or (row.mode == "persistent" and not row.chat_id and now - row.last_seen_at >= timedelta(minutes=30))
        )
        closed = row.state == "open" and (expired or not parent_valid)
        if closed:
            row = await self.aclose(session, row.id, now)
        elif row.state == "open" and row.active_run_id and (row.lease_until is None or row.lease_until <= now):
            row.active_run_id, row.lease_until = None, None
            row.lease_epoch += 1
        row.last_cleanup_at = now
        session.add(row)
        await session.flush()
        session.expunge(row)
        return row, closed

    async def acleanup_protected(self, session, workspace_id):
        row = await self.aget_workspace(session, workspace_id, lock=True)
        if row is None:
            raise AssistantWorkspaceUnavailableError()
        keys = (
            set(
                (
                    await session.execute(
                        select(AssistantWorkspaceFile.object_key).where(
                            AssistantWorkspaceFile.tenant_id == self.tenant(),
                            AssistantWorkspaceFile.workspace_id == workspace_id,
                        )
                    )
                ).scalars()
            )
            if row.state == "open"
            else set()
        )
        active = (
            f"assistant-workspace/{row.tenant_id}/{row.id}/runs/{row.active_run_id}/"
            if row.state == "open" and row.active_run_id
            else None
        )
        return keys, active, row.state

    async def arecord_cleanup(self, session, workspace_id, *, pending, error, state, now):
        row = await self.aget_workspace(session, workspace_id, lock=True)
        if row is not None:
            row.cleanup_pending = pending or row.state != state
            row.cleanup_error = error
            row.last_cleanup_at = now
            session.add(row)
