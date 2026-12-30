"""Conversation-scoped leases and the only publication path for assistant files."""

import asyncio
import json
import tempfile
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from loguru import logger

from bisheng.assistant.domain.repositories.runtime_repository import RuntimeRepository
from bisheng.assistant.domain.schemas.runtime import RunContext, WorkspaceRun
from bisheng.assistant.domain.services.workspace_backend import AssistantWorkspaceBackend
from bisheng.common.errcode.assistant import AssistantAttachmentInvalidError, AssistantWorkspaceUnavailableError
from bisheng.core.database import get_async_db_session, get_sync_db_session


class AssistantObjectStore:
    """Private workspace bytes; never generates a presigned URL."""

    def __init__(self, storage=None, *, leases=None):
        if storage is None:
            from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync

            storage = get_minio_storage_sync()
        self.storage = storage
        from bisheng.assistant.domain.services.object_leases import ObjectLeases

        self.leases = leases or ObjectLeases()

    def producing(self, prefix):
        return self.leases.hold("producer:" + prefix)

    def producers_active(self, prefix):
        return self.leases.active("producer:" + prefix)

    def put(self, key, data):
        self.storage.put_object_sync(bucket_name=self.storage.bucket, object_name=key, file=data)

    def get(self, key):
        from minio.error import S3Error

        try:
            with self.leases.hold(key):
                return self.storage.get_object_sync(bucket_name=self.storage.bucket, object_name=key)
        except S3Error as exc:
            # S3Error is frozen and cannot be carried through LangGraph's error
            # boundary (it assigns __traceback__). Missing bytes are a normal
            # unavailable-file result; keep infrastructure failures diagnosable.
            if exc.code in {"NoSuchKey", "NoSuchObject", "NoSuchBucket"}:
                raise FileNotFoundError(key) from None
            raise OSError(f"Workspace object read failed: {exc.code}") from None

    def keys(self, prefix):
        return [
            obj.object_name
            for obj in self.storage.minio_client_sync.list_objects(self.storage.bucket, prefix=prefix, recursive=True)
        ]

    def delete(self, key):
        return self.leases.delete_if_idle(
            key, lambda: self.storage.minio_client_sync.remove_object(self.storage.bucket, key)
        )

    def stream(self, key, *, offset=0, length=0):
        """Caller holds a read lease before releasing its pointer transaction."""
        response = self.storage.minio_client_sync.get_object(self.storage.bucket, key, offset=offset, length=length)
        try:
            yield from response.stream(64 * 1024)
        finally:
            response.close()
            response.release_conn()


class WorkspaceService:
    def __init__(
        self, *, sessions=get_async_db_session, sync_sessions=get_sync_db_session, store=None, clock=datetime.utcnow
    ):
        self.sessions, self.sync_sessions = sessions, sync_sessions
        self._store, self.clock, self.repository = store, clock, RuntimeRepository()

    @property
    def store(self):
        if self._store is None:
            self._store = AssistantObjectStore()
        return self._store

    @staticmethod
    def scope_key(context: RunContext):
        if context.mode == "ephemeral":
            return uuid4().hex
        scope = [
            context.execution_tenant_id,
            context.mode,
            context.subject.storage_partition,
            context.app_id,
            context.node_id,
            context.external_subject_key,
            context.context_id if context.mode == "debug" else (context.chat_id or context.context_id),
        ]
        if not scope[-1]:
            raise AssistantWorkspaceUnavailableError()
        return sha256(json.dumps(scope, separators=(",", ":")).encode()).hexdigest()

    async def prepare_context(self, context):
        async with self.sessions() as session, session.begin():
            row = await self.repository.aget_or_create(session, context, self.scope_key(context), self.clock())
            await session.flush()
            session.expunge(row)
            return row

    async def input_metadata(self, context, requested):
        """Resolve caller selectors to this subject's committed original files."""
        from bisheng.tool.domain.services.image_runtime import image_filename

        if not requested:
            return []
        async with self.sessions() as session, session.begin():
            if context.mode == "persistent" and context.context_id and context.chat_id:
                pending = await self.repository.aget_workspace(session, context.context_id)
                if (
                    pending is not None
                    and pending.chat_id is None
                    and not await self.repository.aparent_exists(session, context.chat_id)
                ):
                    # First-message attachments are validated before the conversation is persisted.
                    context = replace(context, chat_id=None)
            workspace = await self.repository.aget_or_create(session, context, self.scope_key(context), self.clock())
            await self.repository.alock_parent(session, workspace)
            rows = {
                row.id: row
                for row in await self.repository.alist_files(session, workspace.id, "default")
                if row.role == "input" or (row.role == "output" and image_filename(row.filename))
            }
            result = []
            for selector in requested:
                identifier = selector.get("file_id") if isinstance(selector, dict) else selector
                row = rows.get(identifier) if isinstance(identifier, str) else None
                if row is None or (
                    isinstance(selector, dict) and selector.get("content_hash") not in (None, row.content_hash)
                ):
                    raise AssistantAttachmentInvalidError()
                result.append(
                    {
                        "file_id": row.id,
                        "file_name": row.filename,
                        "file_url": f"/api/v1/assistant/runtime/files/{row.id}",
                        "content_hash": row.content_hash,
                        "size": row.size,
                        "warning": row.warning,
                    }
                )
            return result

    async def begin(self, context, *, batch_key="default"):
        async with self.sessions() as session, session.begin():
            row = await self.repository.aget_or_create(session, context, self.scope_key(context), self.clock())
            return await self.repository.aacquire(session, row, uuid4().hex, self.clock(), batch_key)

    async def backend(self, run: WorkspaceRun):
        async with self.sessions() as session:
            await self.repository.aget_live(session, run, self.clock())
            committed = await self.repository.alist_files(session, run.workspace_id, run.batch_key)

        def check_live():
            with self.sync_sessions() as session:
                self.repository.get_live(session, run, self.clock())

        return AssistantWorkspaceBackend(
            run=run,
            store=self.store,
            committed=committed,
            check_live=check_live,
            file_dir=Path(tempfile.gettempdir())
            / "bisheng-assistant-cache"
            / str(run.tenant_id)
            / run.workspace_id
            / run.run_id
            / sha256(run.batch_key.encode()).hexdigest()[:16],
        )

    async def publish(self, run, backend, *, release=True):
        async with self.sessions() as session, session.begin():
            published = await self.repository.apublish(
                session, run, list(backend.writes.values()), self.clock(), release=release
            )
            for row in published:
                session.expunge(row)
            return published

    async def files(self, workspace_id, *, batch_key="default"):
        async with self.sessions() as session:
            row = await self.repository.aget_workspace(session, workspace_id)
            if row is None or row.state != "open":
                raise AssistantWorkspaceUnavailableError()
            return await self.repository.alist_files(session, workspace_id, batch_key)

    async def renew(self, run):
        async with self.sessions() as session, session.begin():
            await self.repository.arenew(session, run, self.clock())

    async def finish(self, run):
        async with self.sessions() as session, session.begin():
            await self.repository.afinish(session, run, self.clock())

    async def close(self, workspace_id):
        async with self.sessions() as session, session.begin():
            await self.repository.aclose(session, workspace_id, self.clock())

    async def close_chat(self, chat_id):
        async with self.sessions() as session, session.begin():
            await self.repository.aclose_chat(session, chat_id, self.clock())

    async def maintain_tenant(self):
        self.repository.tenant()
        async with self.sessions() as session:
            ids = await self.repository.acleanup_candidates(session)
        summary = {"closed": 0, "removed": 0, "pending": 0, "failures": 0, "oldest_pending_seconds": 0}
        for workspace_id in ids:
            async with self.sessions() as session, session.begin():
                row, closed = await self.repository.aprepare_cleanup(session, workspace_id, self.clock())
            if row is None:
                continue
            summary["closed"] += int(closed)
            prefix = f"assistant-workspace/{row.tenant_id}/{row.id}/"
            pending, error, state = False, None, row.state
            try:
                # A producer registers before its final live check. Closed
                # scopes cannot start a new put after the last producer exits.
                producing = hasattr(self.store, "producers_active") and await asyncio.to_thread(
                    self.store.producers_active, prefix.rstrip("/")
                )
                if producing:
                    pending = True
                else:
                    keys = await asyncio.to_thread(self.store.keys, prefix)
                    # Capture authoritative protection AFTER listing. Any run
                    # represented in the list that is neither active nor current
                    # can never publish later under its old fenced run ID.
                    async with self.sessions() as session, session.begin():
                        protected, active, state = await self.repository.acleanup_protected(session, row.id)
                    for key in keys:
                        if key in protected or (active and key.startswith(active)):
                            continue
                        removed = await asyncio.to_thread(self.store.delete, key)
                        if removed is False:
                            pending = True
                        else:
                            summary["removed"] += 1
                    if state == "closed" and await asyncio.to_thread(self.store.keys, prefix):
                        pending = True
            except Exception as exc:
                pending, error = True, type(exc).__name__
                summary["failures"] += 1
                logger.exception("assistant workspace cleanup failed workspace={}", row.id)
            async with self.sessions() as session, session.begin():
                await self.repository.arecord_cleanup(
                    session, row.id, pending=pending, error=error, state=state, now=self.clock()
                )
            if pending:
                summary["pending"] += 1
                summary["oldest_pending_seconds"] = max(
                    summary["oldest_pending_seconds"],
                    int((self.clock() - (row.closed_at or row.create_time)).total_seconds()),
                )
        return summary
