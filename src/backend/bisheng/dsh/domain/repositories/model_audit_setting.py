"""Tenant-mode transactions with atomic, idempotent change history."""

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from bisheng.common.errcode.dsh import DshOperationConflictError
from bisheng.common.errcode.dsh_audit import DshAuditEncryptionUnavailableError, DshAuditQueryInvalidError
from bisheng.core.context.tenant import strict_tenant_filter
from bisheng.dsh.domain.models.model_audit_setting import (
    DshModelAuditDepartmentSetting,
    DshModelAuditPolicyBatch,
    DshModelAuditSetting,
    DshModelAuditSettingChange,
)
from bisheng.dsh.domain.repositories.admin_operation import require_tenant
from bisheng.dsh.domain.repositories.content_safety_queries import naive_utc
from bisheng.dsh.domain.schemas.model_audit import AuditModeCommand, AuditModeSnapshot


class AuditPolicyChangedError(RuntimeError):
    """A fresh transaction is required before deciding this request's mode."""


class DshModelAuditSettingRepository:
    def __init__(self, session: Session):
        self.session = session

    def _row(self, *, lock=False):
        require_tenant()
        statement = select(DshModelAuditSetting).execution_options(populate_existing=True)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        with strict_tenant_filter():
            return self.session.exec(statement).one_or_none()

    def lock_retention(self) -> DshModelAuditSetting:
        """Serialize retention/admission before request locks, in the caller transaction.

        Coverage AC: AC-39, AC-43, AC-51, AC-53.
        An absent row is not a portable lock. Its unique tenant INSERT must flush;
        a competing INSERT escapes so the transaction owner retries a fresh session.
        """
        tenant = require_tenant()
        row = self._row(lock=True)
        if row is None:
            row = DshModelAuditSetting(tenant_id=tenant)
            self.session.add(row)
            self.session.flush()
        return row

    def begin_cleanup(self, *, before) -> DshModelAuditSetting:
        """Prepare a monotonic checkpoint; the caller commits before purging batches."""
        cutoff = naive_utc(before)
        row = self.lock_retention()
        previous = row.audit_deleted_before
        if previous is not None and cutoff < naive_utc(previous):
            raise ValueError("Audit cleanup cutoff cannot move backwards")
        if previous is None or cutoff > naive_utc(previous) or row.cleanup_before is None:
            row.audit_deleted_before = cutoff
            row.cleanup_before = cutoff
            row.cleanup_after_started_at = row.cleanup_after_request_id = None
            self.session.add(row)
            self.session.flush()
        return row

    def read(self) -> AuditModeSnapshot:
        row = self._row()
        return AuditModeSnapshot(mode=row.mode, version=row.version) if row else AuditModeSnapshot()

    def _overrides(self, ids=None):
        statement = select(DshModelAuditDepartmentSetting)
        if ids is not None:
            statement = statement.where(DshModelAuditDepartmentSetting.department_id.in_(ids))
        with strict_tenant_filter():
            return {
                row.department_id: row
                for row in self.session.exec(statement.execution_options(populate_existing=True)).all()
            }

    def read_effective(self, user_id: int) -> AuditModeSnapshot:
        from bisheng.department.application.business_scope import primary_membership_policy_facts_sync

        tenant = require_tenant()
        before = self.read()
        if before.mode == "OFF":
            return before
        primary = primary_membership_policy_facts_sync(user_id, tenant, session=self.session)
        ids = primary.facts.ancestor_ids[1:] if primary.facts else ()
        overrides = self._overrides(ids)
        mode = next((overrides[id].mode for id in reversed(ids) if id in overrides), before.mode)
        after = primary_membership_policy_facts_sync(user_id, tenant, session=self.session)
        if primary != after or before != self.read():
            raise AuditPolicyChangedError("Audit policy changed while reading")
        return AuditModeSnapshot(mode=mode, version=before.version)

    def _directory(self):
        from bisheng.department.application.business_scope import business_departments_sync

        departments = business_departments_sync(require_tenant(), session=self.session)
        by_id = {row.id: row for row in departments}
        roots = [row for row in departments if row.parent_id not in by_id]
        if len(roots) != 1:
            raise DshAuditQueryInvalidError()
        return by_id, roots[0].id

    def departments(self, *, parent_id=None, keyword=None, cursor=None, limit=50):
        if not 1 <= limit <= 100 or (parent_id is not None and keyword):
            raise DshAuditQueryInvalidError()
        if cursor is not None and (not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 19):
            raise DshAuditQueryInvalidError()
        after = int(cursor) if cursor is not None else 0
        keyword = (keyword or "").strip()
        if len(keyword) > 128:
            raise DshAuditQueryInvalidError()
        by_id, root = self._directory()
        if parent_id is not None and parent_id not in by_id:
            raise DshAuditQueryInvalidError()
        snapshot, overrides = self.read(), self._overrides()
        candidates = [
            row
            for row in by_id.values()
            if row.id != root
            and row.id > after
            and (
                keyword.casefold() in row.name.casefold()
                if keyword
                else row.parent_id == (root if parent_id is None else parent_id)
            )
        ]
        candidates.sort(key=lambda row: row.id)
        items = []
        parents = {row.parent_id for row in by_id.values()}
        for row in candidates[:limit]:
            lineage, current = [], row
            while current.id != root:
                if current.id in {part.id for part in lineage} or current.parent_id not in by_id:
                    raise DshAuditQueryInvalidError()
                lineage.append(current)
                current = by_id[current.parent_id]
            configured = overrides.get(row.id)
            source = next((part.id for part in lineage if part.id in overrides), None)
            mode = overrides[source].mode if source is not None else snapshot.mode
            items.append(
                {
                    "department_id": row.id,
                    "parent_id": None if row.parent_id == root else row.parent_id,
                    "name": row.name,
                    "has_children": row.id in parents,
                    "configured_mode": configured.mode if configured else "INHERIT",
                    "effective_mode": "OFF" if snapshot.mode == "OFF" else mode,
                    "inherited_from": None
                    if configured
                    else {
                        "type": "DEPARTMENT" if source is not None else "TENANT",
                        "id": source if source is not None else require_tenant(),
                    },
                    "path": [{"department_id": part.id, "name": part.name} for part in reversed(lineage)],
                }
            )
        return {
            "version": snapshot.version,
            "items": items,
            "next_cursor": str(items[-1]["department_id"]) if len(candidates) > limit else None,
        }

    def change(
        self, command: AuditModeCommand, *, actor_user_id: int, content_available: bool = False
    ) -> AuditModeSnapshot:
        tenant = require_tenant()
        try:
            row = self.lock_retention()
        except IntegrityError:
            raise DshOperationConflictError() from None
        payload = {
            "expected_version": command.expected_version,
            "mode": command.mode,
            "department_changes": sorted(
                (item.model_dump() for item in command.department_changes), key=lambda item: item["department_id"]
            ),
        }
        with strict_tenant_filter():
            batch = self.session.exec(
                select(DshModelAuditPolicyBatch).where(DshModelAuditPolicyBatch.operation_id == command.operation_id)
            ).one_or_none()
            previous = self.session.exec(
                select(DshModelAuditSettingChange).where(
                    DshModelAuditSettingChange.operation_id == command.operation_id
                )
            ).one_or_none()
        if batch:
            if batch.actor_user_id != actor_user_id or batch.request_payload != payload:
                raise DshOperationConflictError()
            return AuditModeSnapshot(mode=batch.result_mode, version=batch.result_version)
        if previous:
            if (
                command.department_changes
                or command.mode is None
                or (previous.actor_user_id, previous.expected_version, previous.after_mode)
                != (actor_user_id, command.expected_version, command.mode)
            ):
                raise DshOperationConflictError()
            return AuditModeSnapshot(mode=previous.after_mode, version=previous.result_version)
        if row.version != command.expected_version:
            raise DshOperationConflictError()
        if (
            command.mode == "CONTENT" or any(item.mode == "CONTENT" for item in command.department_changes)
        ) and not content_available:
            raise DshAuditEncryptionUnavailableError()
        if command.department_changes:
            by_id, root = self._directory()
            if any(
                item.department_id not in by_id or item.department_id == root for item in command.department_changes
            ):
                raise DshAuditQueryInvalidError()
        before, version = row.mode, row.version
        try:
            with self.session.begin_nested():
                existing = self._overrides([item.department_id for item in command.department_changes])
                changes = []
                for item in command.department_changes:
                    override = existing.get(item.department_id)
                    changes.append(
                        {
                            "department_id": item.department_id,
                            "before": override.mode if override else "INHERIT",
                            "after": item.mode,
                        }
                    )
                    if item.mode == "INHERIT":
                        if override is not None:
                            self.session.delete(override)
                    else:
                        override = override or DshModelAuditDepartmentSetting(
                            tenant_id=tenant, department_id=item.department_id
                        )
                        override.mode, override.updated_by = item.mode, actor_user_id
                        self.session.add(override)
                row.mode, row.version, row.updated_by = command.mode or before, version + 1, actor_user_id
                self.session.add(row)
                self.session.add(
                    DshModelAuditSettingChange(
                        tenant_id=tenant,
                        operation_id=command.operation_id,
                        actor_user_id=actor_user_id,
                        before_mode=before,
                        after_mode=row.mode,
                        expected_version=version,
                        result_version=row.version,
                    )
                )
                self.session.add(
                    DshModelAuditPolicyBatch(
                        tenant_id=tenant,
                        operation_id=command.operation_id,
                        actor_user_id=actor_user_id,
                        request_payload=payload,
                        department_changes=changes,
                        result_mode=row.mode,
                        result_version=row.version,
                    )
                )
                self.session.flush()
        except IntegrityError:
            raise DshOperationConflictError() from None
        return AuditModeSnapshot(mode=row.mode, version=row.version)
