"""Space recycle authorization, lifecycle transitions, and listing."""

from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from loguru import logger
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import with_expression
from sqlmodel import col, select

from bisheng.approval.domain.ports.approval_status_reader import ApprovalStatusReadPort
from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.knowledge_space import (
    KnowledgeSpaceInvalidCursorError,
    SpaceFileChangeApproverUnavailableError,
    SpaceFileChangeConflictError,
    SpaceFileChangeInvalidStateError,
    SpaceFileNotFoundError,
    SpaceNotFoundError,
    SpacePermissionDeniedError,
)
from bisheng.common.errcode.permission import PermissionPublishNotReadyError, PermissionServiceUnavailableError
from bisheng.core.database import get_async_db_session
from bisheng.database.models.audit_log import AuditLog
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleEntry as Entry,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleMember as Member,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    RecycleState,
)
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
from bisheng.permission.application.business_authorization import batch_check_verified_business_actions
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL

if TYPE_CHECKING:
    from bisheng.knowledge.domain.models.knowledge import Knowledge
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

BATCH_LIMIT = 50
QUEUE_MEMBER_LIMIT = 200
RETENTION = timedelta(days=30)
ORIGINAL_PARENT_MESSAGES = {
    "original_parent_missing": "原目录已删除，无法恢复。文件仍保留在回收站。",
    "original_parent_trashed": "请先恢复原目录。",
}


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def next_purge_day(now: datetime) -> datetime:
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def is_due_for_purge(entry: Entry, now: datetime) -> bool:
    return entry.state == RecycleState.TRASHED and entry.expire_at is not None and entry.expire_at <= now


def original_parent_block(entry: Entry, parent: KnowledgeFile | None, locked: bool) -> str | None:
    if entry.original_parent_id is None:
        return None
    if (
        parent is None
        or parent.id != entry.original_parent_id
        or parent.knowledge_id != entry.space_id
        or parent.file_type != FileType.DIR.value
    ):
        return "original_parent_missing"
    return "original_parent_trashed" if locked else None


def original_parent_id(file: KnowledgeFile) -> int | None:
    path = (file.file_level_path or "").rstrip("/")
    return int(path.rsplit("/", 1)[-1]) if path else None


def audit_entry(session, entry: Entry, action: str, operator_id: int, source: str) -> None:
    session.add(AuditLog(
        tenant_id=entry.tenant_id,
        operator_id=operator_id,
        operator_tenant_id=entry.tenant_id,
        operator_name=entry.requested_by_name or (entry.deleter_name if operator_id == entry.deleter_id else "system"),
        system_id="knowledge_space",
        object_name=entry.file_name,
        action=f"knowledge_space.recycle.{action}",
        target_type=(
            "knowledge_space" if entry.file_type == repo.SPACE_RESOURCE_TYPE
            else "folder" if entry.file_type == FileType.DIR.value else "knowledge_file"
        ),
        target_id=str(entry.resource_id),
        audit_metadata={
            "space_id": entry.space_id, "original_parent_id": entry.original_parent_id,
            "original_path": entry.original_path, "source": source, **(entry.audit_identity or {}),
        },
    ))


async def publish_trash(session, entry: Entry, *, source: str) -> None:
    entry.state = RecycleState.TRASHED
    entry.trashed_at = utc_now()
    entry.expire_at = entry.trashed_at + RETENTION
    entry.error_message = None
    session.add(entry)
    await repo.set_index_goal(session, entry, hidden=True)
    audit_entry(session, entry, "trash", entry.deleter_id, source)


def dispatch_recycle(tenant_id: int, entry_id: int, *, countdown: int = 0) -> None:
    from bisheng.worker.knowledge.recycle_tasks import process_space_recycle_entry

    try:
        process_space_recycle_entry.apply_async(
            args=[tenant_id, entry_id], headers={"tenant_id": tenant_id}, countdown=countdown,
        )
    except Exception:
        logger.exception("Recycle task dispatch failed for entry {}", entry_id)


class KnowledgeSpaceRecycleService:
    def __init__(
        self, owner: "KnowledgeSpaceService", *, operation_source: str | None = None, audit_identity: dict | None = None,
        approval_status_port: ApprovalStatusReadPort | None = None,
    ):
        self.approval_status_port = approval_status_port
        self.owner = owner
        self.operation_source = operation_source
        self.audit_identity = audit_identity

    @property
    def tenant_id(self) -> int:
        return self.owner._file_change_visibility_service().require_explicit_tenant()

    @property
    def user_id(self) -> int:
        return int(self.owner.login_user.user_id)

    def _source(self) -> str:
        if self.operation_source:
            return self.operation_source
        path = getattr(getattr(self.owner.request, "url", None), "path", "")
        return "API" if path.startswith("/api/v2/") else "GUI"

    def _operator_identity(self) -> tuple[int, str]:
        if self.audit_identity and self.audit_identity.get("identity_mode") == "S":
            return self.audit_identity["service_account_id"], self.audit_identity["service_account_name"]
        return self.user_id, self.owner.login_user.user_name or ""

    async def delete_space(self, space_id: int) -> None:
        await self.owner._require_action("knowledge_space", space_id, "delete")
        async with get_async_db_session() as session:
            async with session.begin():
                space = await repo.get_space(session, self.tenant_id, space_id, lock=True)
                if space is None:
                    raise SpaceNotFoundError()
                entry = (await session.exec(repo.entry_rows(self.tenant_id, space_id).where(
                    Entry.state == RecycleState.SPACE_PURGING,
                ))).first()
                if entry is None:
                    now = utc_now()
                    entry = Entry(
                        tenant_id=self.tenant_id, space_id=space_id, resource_id=space_id,
                        file_type=repo.SPACE_RESOURCE_TYPE, file_name=space.name, deleter_id=self.user_id,
                        deleter_name=self.owner.login_user.user_name or "", operation_key=f"space:{space_id}",
                        state=RecycleState.SPACE_PURGING, created_at=now, operation_at=now,
                        operation_source=self._source(),
                    )
                    session.add(entry)
                    await session.flush()
                entry_id = entry.id
        dispatch_recycle(self.tenant_id, entry_id)

    async def _space(self, session, space_id: int, *, lock: bool = False):
        space = await repo.get_space(session, self.tenant_id, space_id, lock=lock)
        if space is None or await repo.space_is_deleting(session, self.tenant_id, space_id):
            raise SpaceNotFoundError()
        return space

    async def _delete_allowed(self, rows) -> set[int]:
        allowed = set()
        for kind in ("folder", "knowledge_file"):
            ids = [
                int(getattr(row, "resource_id", None) or row.id)
                for row in rows
                if kind == ("folder" if row.file_type == FileType.DIR.value else "knowledge_file")
            ]
            for offset in range(0, len(ids), 100):
                chunk = ids[offset:offset + 100]
                actions = await self.owner._batch_actions(kind, chunk, ("delete",))
                allowed.update(file_id for file_id in chunk if "delete" in actions.get(str(file_id), ()))
        return allowed

    async def _permitted_files(
        self, session, space: "Knowledge", candidates: set[tuple[int, int]], action: Literal["delete", "visible"],
    ) -> dict[tuple[int, int], KnowledgeFile]:
        """Resolve current files and permission snapshots in batches, as in the normal file list."""
        if not candidates:
            return {}
        actor = await self.owner._permission_actor()
        unrestricted = actor.super_admin and actor.data_scope == DATA_SCOPE_ALL
        adapter = None if unrestricted else await self.owner._resource_adapter("knowledge_file")
        ids = sorted({identifier for identifier, _ in candidates})
        permitted = {}
        for offset in range(0, len(ids), 100):
            query = repo.file_rows(self.tenant_id, space.id).where(col(KnowledgeFile.id).in_(ids[offset:offset + 100]))
            files = [row for row in (await session.exec(query)).all() if (row.id, row.file_type) in candidates]
            if not files:
                continue
            if unrestricted:
                permitted.update({(row.id, row.file_type): row for row in files})
                continue
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=files, knowledge=space, actor=actor, action=action,
            )
            decisions = await batch_check_verified_business_actions(actor=actor, targets=targets, actions=(action,))
            for row in files:
                kind = "folder" if row.file_type == FileType.DIR.value else "knowledge_file"
                if action in decisions.get((kind, str(row.id)), ()):
                    permitted[(row.id, row.file_type)] = row
        return permitted

    async def _parent_blocks(self, session, space_id: int, entries: list[Entry]) -> dict[int, str | None]:
        ids = sorted({entry.original_parent_id for entry in entries if entry.original_parent_id is not None})
        if not ids:
            return {entry.id: None for entry in entries}
        rows = (await session.exec(repo.file_rows(self.tenant_id, space_id).where(col(KnowledgeFile.id).in_(ids)))).all()
        by_id = {row.id: row for row in rows}
        locked = set((await session.exec(repo.member_query(self.tenant_id, space_id).where(
            col(Member.resource_id).in_(ids),
        ))).all())
        return {
            entry.id: original_parent_block(entry, by_id.get(entry.original_parent_id),
                                            entry.original_parent_id in locked)
            for entry in entries
        }

    async def list_items(self, space_id: int, *, keyword=None, page_size=10, cursor=None, deleter_id=None,
                         file_type=None, sort_by="delete_time", sort_order="desc", access_only=False):
        fields = {
            "delete_time": func.coalesce(Entry.trashed_at, Entry.created_at),
            "file_name": col(Entry.file_name), "file_type": col(Entry.file_type), "file_size": repo.entry_size(),
        }
        if sort_by not in fields or sort_order not in ("asc", "desc"):
            raise KnowledgeSpaceInvalidCursorError()
        page_size = min(max(page_size or 10, 1), 100)
        batch_size = min(page_size + 1, 100)
        field = fields[sort_by]
        ascending = sort_order == "asc"
        context = f"recycle|{self.tenant_id}|{space_id}|{sort_by}|{sort_order}|{keyword}|{deleter_id}|{file_type}"
        async with get_async_db_session() as session:
            space = await self._space(session, space_id)
            if access_only:
                # Older clients still probe menu visibility. Only actual recycle entries need authorization.
                return {"allowed": True}
            query = repo.entry_rows(self.tenant_id, space_id, field.label("cursor_value")).options(
                with_expression(Entry.file_size, fields["file_size"]),
            ).where(
                col(Entry.state).in_(RecycleState.ACTIVE),
            )
            if keyword:
                query = query.where(col(Entry.file_name).contains(keyword, autoescape=True))
            if deleter_id is not None:
                query = query.where(Entry.deleter_id == deleter_id)
            if file_type is not None:
                query = query.where(Entry.file_type == file_type)
            query = query.order_by(
                field.asc() if ascending else field.desc(), col(Entry.id).asc() if ascending else col(Entry.id).desc(),
            ).limit(batch_size)
            try:
                after = decode_cursor(cursor, expected_key_len=2, expected_context=context)
                if after:
                    after[0] = self._convert_cursor_value(sort_by, after[0])
                    if type(after[1]) is not int:
                        raise ValueError("invalid row ID")
            except (CursorDecodeError, ValueError, TypeError) as error:
                raise KnowledgeSpaceInvalidCursorError() from error
            matches: list[Entry] = []
            next_cursor = None
            while True:
                page = query
                if after is not None:
                    value, entry_id = after
                    comparison = field > value if ascending else field < value
                    tie = col(Entry.id) > entry_id if ascending else col(Entry.id) < entry_id
                    page = page.where(or_(comparison, and_(field == value, tie)))
                rows = (await session.exec(page)).all()
                permitted = await self._permitted_files(
                    session, space, {(entry.resource_id, entry.file_type) for entry, _ in rows}, "delete",
                )
                for entry, cursor_value in rows:
                    if (entry.resource_id, entry.file_type) in permitted:
                        if len(matches) >= page_size:
                            next_cursor = encode_cursor(after, context=context)
                            break
                        matches.append(entry)
                    after = [int(cursor_value) if sort_by == "file_size" else cursor_value, entry.id]
                if next_cursor or len(rows) < batch_size:
                    break
            now = utc_now()
            return {
                "data": await self._render_items(session, space, matches, now=now),
                "next_cursor": next_cursor, "has_more": next_cursor is not None, "page_size": page_size,
                "server_time": now.replace(tzinfo=UTC),
            }

    @staticmethod
    def _convert_cursor_value(sort_by, value):
        if sort_by == "delete_time":
            return datetime.fromisoformat(value)
        if sort_by == "file_name" and isinstance(value, str):
            return value
        if sort_by in ("file_type", "file_size") and type(value) is int:
            return value
        raise ValueError("invalid sort key")

    async def _reviewable_restores(self, space_id: int, requests) -> dict[int, int]:
        from bisheng.knowledge.domain.services.knowledge_space_file_change_approver_resolver import (
            KnowledgeSpaceFileChangeApproverResolver,
        )

        if self.approval_status_port is None:
            return {}
        candidates = {
            row.approval_instance_id: row for row in requests
            if row.execution_state == "not_started" and row.approval_instance_id and row.applicant_user_id != self.user_id
        }
        if not candidates:
            return {}
        try:
            if not await KnowledgeSpaceFileChangeApproverResolver.is_current_approver(
                tenant_id=self.tenant_id, space_id=space_id, user_id=self.user_id,
            ):
                return {}
        except SpaceFileChangeApproverUnavailableError:
            logger.warning("Restore approver lookup unavailable for space {}", space_id)
            return {}
        statuses = await self.approval_status_port.get_statuses(
            tenant_id=self.tenant_id, approval_instance_ids=tuple(candidates),
        )
        return {
            row.resource_id: row.id for instance_id, row in candidates.items()
            if instance_id in statuses and statuses[instance_id].status == "pending"
        }

    async def _render_items(self, session, space: "Knowledge", entries: list[Entry], *, now: datetime) -> list[dict]:
        space_id = space.id
        requests = await repo.pending_restores(session, self.tenant_id, space_id, [entry.resource_id for entry in entries])
        pending = {row.resource_id for row in requests}
        reviewable = await self._reviewable_restores(space_id, requests)
        blocks = await self._parent_blocks(session, space_id, entries)
        paths = {entry.id: [int(part) for part in (entry.original_path or "").split("/") if part.isdecimal()]
                 for entry in entries}
        parents = await self._permitted_files(
            session, space, {(folder_id, FileType.DIR.value) for path in paths.values() for folder_id in path}, "visible",
        )
        parent_names = {row.id: row.file_name for row in parents.values()}
        visible_paths = {}
        for entry_id, path in paths.items():
            suffix = []
            for folder_id in reversed(path):
                if folder_id not in parent_names:
                    break
                suffix.append(parent_names[folder_id])
            visible_paths[entry_id] = "/".join(reversed(suffix)) or None
        return [{
            "resource_id": entry.resource_id, "file_type": entry.file_type, "file_name": entry.file_name,
            "file_size": int(entry.file_size), "parent_path": visible_paths[entry.id],
            "delete_time": entry.trashed_at.replace(tzinfo=UTC) if entry.trashed_at else None,
            "expire_time": entry.expire_at.replace(tzinfo=UTC) if entry.expire_at else None,
            "deleter_id": entry.deleter_id,
            "deleter_name": entry.deleter_name,
            "status": "restore_pending" if entry.resource_id in pending and entry.state == RecycleState.TRASHED else entry.state,
            **({"restore_approval_request_id": reviewable[entry.resource_id]}
               if entry.state == RecycleState.TRASHED and entry.resource_id in reviewable else {}),
            "can_restore": entry.state == RecycleState.TRASHED and entry.resource_id not in pending
            and not blocks[entry.id] and not is_due_for_purge(entry, now),
            "can_purge": entry.state in (RecycleState.TRASHED, RecycleState.PURGE_FAILED) and entry.resource_id not in pending,
            "restore_block_reason": blocks[entry.id],
            "error_message": (
                "彻底删除失败，请重试。" if entry.state == RecycleState.PURGE_FAILED
                else ORIGINAL_PARENT_MESSAGES.get(entry.error_message, "恢复失败，请重试。")
                if entry.state == RecycleState.TRASHED and entry.error_message else None
            ),
        } for entry in entries]

    @staticmethod
    def _ids(ids: list[int]) -> list[int]:
        if not 1 <= len(ids) <= BATCH_LIMIT or any(type(value) is not int or value <= 0 for value in ids):
            raise SpaceFileChangeInvalidStateError(msg="Select between 1 and 50 knowledge space items.")
        return list(dict.fromkeys(ids))

    async def _batch(self, action, space_id: int, ids: list[int], approval_request_id: int | None = None) -> dict:
        results = []
        for resource_id in self._ids(ids):
            try:
                results.append(await action(space_id, resource_id, approval_request_id))
            except (PermissionPublishNotReadyError, PermissionServiceUnavailableError):
                raise
            except BaseErrorCode as error:
                results.append({"resource_id": resource_id, "decision": "invalid", "error_code": error.code,
                                "error_message": error.message, **error.kwargs})
        return {"items": results}

    async def trash(self, space_id: int, ids: list[int], *, approval_request_id=None, expected_path=None) -> dict:
        action = partial(self._trash, expected_path=expected_path)
        return await self._batch(action, space_id, ids, approval_request_id)

    async def restore(self, space_id: int, ids: list[int], *, approval_request_id=None) -> dict:
        return await self._batch(self._restore, space_id, ids, approval_request_id)

    async def purge(self, space_id: int, ids: list[int]) -> dict:
        return await self._batch(self._purge, space_id, ids)

    async def _trash(
        self, space_id: int, resource_id: int, approval_request_id: int | None = None, *, expected_path=None,
    ):
        async with get_async_db_session() as session:
            async with session.begin():
                await self._space(session, space_id, lock=True)
                root = (await session.exec(repo.file_rows(self.tenant_id, space_id).where(
                    KnowledgeFile.id == resource_id,
                ).with_for_update())).first()
                if root is None:
                    raise SpaceFileNotFoundError()
                if expected_path is not None and str(root.file_level_path or "") != expected_path:
                    raise SpaceFileChangeConflictError(msg="The file location changed. Confirm the current location and retry.")
                rows = [root, *await repo.descendants(session, self.tenant_id, root)]
                direct_ids = {row.id for row in rows}
                primary_documents = select(KnowledgeDocumentVersion.document_id).where(
                    col(KnowledgeDocumentVersion.knowledge_file_id).in_(direct_ids),
                    KnowledgeDocumentVersion.is_primary == True,  # noqa: E712
                )
                versions = select(KnowledgeDocumentVersion.knowledge_file_id).where(
                    col(KnowledgeDocumentVersion.document_id).in_(primary_documents),
                )
                rows.extend((await session.exec(repo.file_rows(self.tenant_id, space_id).where(
                    col(KnowledgeFile.id).in_(versions), col(KnowledgeFile.id).not_in(direct_ids),
                ))).all())
                locked = set((await session.exec(repo.member_query(self.tenant_id, space_id))).all())
                already = await repo.load_entry(session, self.tenant_id, space_id, resource_id)
                if resource_id not in await self._delete_allowed([root]):
                    raise SpacePermissionDeniedError()
                if already is not None and already.state in (RecycleState.TRASHED, RecycleState.DELETING):
                    decision = "queued" if already.state == RecycleState.DELETING else "direct"
                    return {"resource_id": resource_id, "decision": decision,
                            "delete_time": already.trashed_at.replace(tzinfo=UTC) if already.trashed_at else None}
                if resource_id in locked:
                    raise SpaceFileChangeConflictError()
                rows = [row for row in rows if row.id not in locked]
                if any(row.status == KnowledgeFileStatus.REBUILDING.value for row in rows):
                    raise SpaceFileChangeConflictError(msg="Wait for the file or space index rebuild to finish.")
                if {row.id for row in rows} != await self._delete_allowed(rows):
                    raise SpacePermissionDeniedError()
                now = utc_now()
                key = f"approval:trash:{approval_request_id}" if approval_request_id is not None else uuid4().hex
                if approval_request_id is not None:
                    seen = (await session.exec(repo.entry_rows(self.tenant_id, space_id).where(
                        Entry.operation_key == key,
                    ))).first()
                    if seen is not None:
                        return {"resource_id": resource_id, "decision": "direct",
                                "delete_time": seen.trashed_at.replace(tzinfo=UTC) if seen.trashed_at else None}
                operator_id, operator_name = self._operator_identity()
                entry = Entry(
                    tenant_id=self.tenant_id, space_id=space_id, resource_id=resource_id,
                    file_type=root.file_type, file_name=root.file_name,
                    file_size=(
                        sum(int(row.file_size or 0) for row in rows if row.file_type == FileType.FILE.value)
                        if root.file_type == FileType.DIR.value else int(root.file_size or 0)
                    ),
                    original_parent_id=original_parent_id(root), original_path=root.file_level_path,
                    deleter_id=operator_id, audit_identity=self.audit_identity,
                    deleter_name=operator_name, operation_key=key,
                    state=RecycleState.DELETING, created_at=now, operation_at=now, operation_source=self._source(),
                )
                session.add(entry)
                await session.flush()
                for row in rows:
                    session.add(Member(tenant_id=self.tenant_id, resource_id=row.id, entry_id=entry.id,
                                       space_id=space_id, file_type=row.file_type))
                await session.flush()
                queued = len(rows) > QUEUE_MEMBER_LIMIT
                if not queued:
                    await publish_trash(session, entry, source=entry.operation_source)
                identifier, delete_time = entry.id, entry.trashed_at
        dispatch_recycle(self.tenant_id, identifier)
        return {"resource_id": resource_id, "decision": "queued" if queued else "direct",
                "delete_time": delete_time.replace(tzinfo=UTC) if delete_time else None}

    async def _restore_entry(self, session, space_id: int, resource_id: int, approval_request_id: int | None, *, lock=False):
        entry = await repo.load_entry(session, self.tenant_id, space_id, resource_id, lock=lock)
        if entry is None:
            raise SpaceFileNotFoundError()
        if resource_id not in await self._delete_allowed([entry]):
            raise SpacePermissionDeniedError()
        if entry.restore_request_id == approval_request_id and approval_request_id is not None and entry.state == RecycleState.RESTORING:
            return entry
        if entry.state != RecycleState.TRASHED or (
            approval_request_id is None and is_due_for_purge(entry, utc_now())
        ):
            raise SpaceFileChangeInvalidStateError()
        if approval_request_id is None and await repo.restore_pending_ids(session, self.tenant_id, space_id, [resource_id]):
            raise SpaceFileChangeConflictError()
        reason = (await self._parent_blocks(session, space_id, [entry]))[entry.id]
        if reason:
            raise SpaceFileChangeInvalidStateError(msg=ORIGINAL_PARENT_MESSAGES[reason], reason=reason)
        members = await repo.entry_members(session, entry)
        if {member.resource_id for member in members} != await self._delete_allowed(members):
            raise SpacePermissionDeniedError()
        parent_id = entry.original_parent_id
        parent = await session.get(KnowledgeFile, parent_id) if parent_id is not None else None
        if await repo.restore_name_conflicts(session, self.tenant_id, entry, parent):
            raise SpaceFileNameConflict()
        return entry

    async def validate_restore(self, space_id: int, resource_id: int, approval_request_id: int | None = None):
        async with get_async_db_session() as session:
            await self._space(session, space_id)
            return await self._restore_entry(session, space_id, resource_id, approval_request_id)

    async def _restore(self, space_id: int, resource_id: int, approval_request_id: int | None):
        async with get_async_db_session() as session:
            async with session.begin():
                await self._space(session, space_id, lock=True)
                entry = await self._restore_entry(session, space_id, resource_id, approval_request_id, lock=True)
                if entry.state != RecycleState.RESTORING:
                    entry.state = RecycleState.RESTORING
                    entry.operation_at = utc_now()
                    entry.requested_by, entry.requested_by_name = self._operator_identity()
                    entry.operation_source = self._source()
                    entry.audit_identity = self.audit_identity
                    entry.restore_request_id = approval_request_id
                    entry.next_attempt_at = None
                    entry.error_message = None
                    session.add(entry)
                    await repo.set_index_goal(session, entry, hidden=False)
                entry_id = entry.id
        dispatch_recycle(self.tenant_id, entry_id)
        return {"resource_id": resource_id, "decision": "queued"}

    async def _purge(self, space_id: int, resource_id: int, _approval_request_id=None):
        async with get_async_db_session() as session:
            async with session.begin():
                await self._space(session, space_id, lock=True)
                entry = await repo.load_entry(session, self.tenant_id, space_id, resource_id, lock=True)
                if entry is None:
                    raise SpaceFileNotFoundError()
                if entry.state not in (RecycleState.TRASHED, RecycleState.PURGE_FAILED):
                    raise SpaceFileChangeInvalidStateError()
                if await repo.restore_pending_ids(session, self.tenant_id, space_id, [resource_id]):
                    raise SpaceFileChangeConflictError()
                members = await repo.entry_members(session, entry)
                if {member.resource_id for member in members} != await self._delete_allowed(members):
                    raise SpacePermissionDeniedError()
                entry.state = RecycleState.PURGING
                entry.requested_by = self.user_id
                entry.requested_by_name = self.owner.login_user.user_name
                entry.operation_source = self._source()
                entry.audit_identity = self.audit_identity
                entry.operation_at = utc_now()
                entry.next_attempt_at = None
                entry.error_message = None
                session.add(entry)
                entry_id = entry.id
        dispatch_recycle(self.tenant_id, entry_id)
        return {"resource_id": resource_id, "decision": "queued"}

    async def clear(self, space_id: int) -> dict:
        after = 0
        results = []
        while True:
            async with get_async_db_session() as session:
                await self._space(session, space_id)
                rows = (await session.exec(repo.entry_rows(self.tenant_id, space_id).where(
                    col(Entry.id) > after, col(Entry.state).in_((RecycleState.TRASHED, RecycleState.PURGE_FAILED)),
                ).order_by(col(Entry.id)).limit(BATCH_LIMIT))).all()
                if not rows:
                    return {"items": results}
                after = rows[-1].id
                allowed = await self._delete_allowed(rows)
                pending = await repo.restore_pending_ids(session, self.tenant_id, space_id, sorted(allowed))
                ids = [row.resource_id for row in rows if row.resource_id in allowed - pending]
            if ids:
                data = await self.purge(space_id, ids)
                results.extend(item for item in data["items"] if item["decision"] != "invalid")


class SpaceFileNameConflict(SpaceFileChangeConflictError):
    Msg = "The original folder already contains a file or folder with this name."
