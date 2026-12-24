"""F014 batch department sync — ``POST /api/v1/departments/sync``.

Gateway pushes upsert + remove deltas in bulk. Each item goes through
:class:`OrgSyncTsGuard` before being applied so that the Celery
reconciliation (F015) and the realtime push converge on the same answer
when their messages collide (INV-T12).

Per-item failures are isolated: one malformed ``external_id`` cannot abort
the rest of the batch (AC-11). The response summarises the batch so the
Gateway can diff against its own local counters without resorting to
querying ``org_sync_log``.
"""

from __future__ import annotations

from collections import deque

from loguru import logger

from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    current_tenant_id,
    set_current_tenant_id,
)
from bisheng.database.models.department import Department, DepartmentDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.department.domain.services.department_archive_cleanup_service import (
    DepartmentArchiveCleanupService,
)
from bisheng.department.domain.services.department_service import (
    DepartmentTopologyProjectionService,
)
from bisheng.org_sync.domain.services.ts_guard import (
    GuardDecision,
    OrgSyncTsGuard,
)
from bisheng.sso_sync.domain.constants import DEFAULT_SSO_SYNC_SOURCE
from bisheng.sso_sync.domain.schemas.payloads import (
    BatchResult,
    DepartmentsSyncRequest,
    DepartmentUpsertItem,
)
from bisheng.sso_sync.domain.services.dept_upsert_service import (
    DeptUpsertService,
)
from bisheng.tenant.domain.constants import DeletionSource
from bisheng.tenant.domain.services.department_deletion_handler import (
    DepartmentDeletionHandler,
)


class DepartmentsSyncService:
    SOURCE = DEFAULT_SSO_SYNC_SOURCE

    @staticmethod
    def _parent_first_upserts(
        items: list[DepartmentUpsertItem],
    ) -> list[DepartmentUpsertItem]:
        """Return the batch in parent-before-child order where possible.

        Gateway normally emits a depth-first tree, but a flat source may put a
        child before its parent.  Applying that input verbatim makes the child
        fail with ``SsoDeptParentMissingError`` even though its parent is in
        the same request. A FIFO queue keeps ready items in discovery order;
        cycles/missing parents remain subject to the existing per-item error
        handling.
        """
        external_ids = {item.external_id for item in items}
        children: dict[str, list[int]] = {}
        unresolved: set[int] = set()
        ready: deque[int] = deque()
        for index, item in enumerate(items):
            parent_id = item.parent_external_id
            if parent_id and parent_id in external_ids:
                unresolved.add(index)
                children.setdefault(parent_id, []).append(index)
            else:
                ready.append(index)

        ordered: list[DepartmentUpsertItem] = []
        while ready:
            index = ready.popleft()
            item = items[index]
            ordered.append(item)
            for child_index in children.get(item.external_id, []):
                if child_index in unresolved:
                    unresolved.remove(child_index)
                    ready.append(child_index)

        if unresolved:
            # Preserve the current behavior for malformed cycles: each item
            # is attempted and recorded by _apply_upsert.
            ordered.extend(items[index] for index in sorted(unresolved))

        return ordered

    @classmethod
    async def execute(
        cls,
        payload: DepartmentsSyncRequest,
        request_ip: str = "",
        row_source: str = DEFAULT_SSO_SYNC_SOURCE,
    ) -> BatchResult:
        result = BatchResult()

        with bypass_tenant_filter():
            token = set_current_tenant_id(ROOT_TENANT_ID)
            try:
                # Preload parent rows once per batch. For a push of N items
                # sharing M distinct parents, this replaces O(N) parent
                # lookups inside ``upsert_from_sync_payload`` with M
                # lookups up front; items inserting a brand-new parent in
                # the same batch still hit the DAO fallback inside the
                # upsert service (cache miss → single query).
                parent_cache = await cls._preload_parent_cache(
                    payload.upsert,
                    row_source,
                )

                # Resolve the single platform root once per batch so every
                # gateway top-level department hangs under it (single-root
                # invariant). None on legacy envs → fall back to no-root.
                default_root = await DepartmentDao.aget_tenant_root_via_pointer(
                    ROOT_TENANT_ID,
                )

                # Kept as an argument for compatibility with isolated helper
                # tests. F048 projects every verified item through its ledger.
                fga_ops: list = []

                # --- upsert round ---
                for item in cls._parent_first_upserts(payload.upsert):
                    await cls._apply_upsert(
                        item,
                        payload.source_ts,
                        result,
                        parent_cache,
                        row_source,
                        default_root,
                        fga_ops,
                    )
                    # Freshly upserted rows can become parents for later
                    # items in the same batch — keep the cache in sync so
                    # subsequent children don't re-query the DAO.
                    if item.external_id not in parent_cache:
                        fresh = await DepartmentDao.aget_by_source_external_id(
                            row_source,
                            item.external_id,
                        )
                        if fresh is not None:
                            parent_cache[item.external_id] = fresh

                # --- remove round ---
                for ext_id in payload.remove:
                    await cls._apply_remove(
                        ext_id,
                        payload.source_ts,
                        result,
                        request_ip,
                        row_source,
                        fga_ops,
                    )

                await cls._reconcile_absent_on_full_snapshot(
                    payload,
                    result,
                    request_ip,
                    row_source,
                    fga_ops,
                )

            finally:
                current_tenant_id.reset(token)

        return result

    @classmethod
    async def _preload_parent_cache(
        cls,
        upsert_items,
        row_source: str,
    ) -> dict[str, Department]:
        """Gather every parent_external_id referenced by the upsert batch
        and load them with a single DAO lookup per distinct parent.
        Items whose parent is itself part of the same batch are
        skipped — they'll be cached after their own upsert lands.
        """
        item_ext_ids = {it.external_id for it in upsert_items}
        parent_ext_ids = {
            it.parent_external_id
            for it in upsert_items
            if it.parent_external_id and it.parent_external_id not in item_ext_ids
        }
        cache: dict[str, Department] = {}
        for ext in parent_ext_ids:
            row = await DepartmentDao.aget_by_source_external_id(row_source, ext)
            if row is not None:
                cache[ext] = row
        return cache

    @classmethod
    async def _reconcile_absent_on_full_snapshot(
        cls,
        payload: DepartmentsSyncRequest,
        result: BatchResult,
        request_ip: str,
        row_source: str,
        fga_ops: list | None = None,
    ) -> None:
        """PRD §5: third-party dept IDs not in this import → archive (like remove)."""
        if not payload.full_snapshot:
            return
        # Union flat WeCom id list (department/list) with DFS upsert ids. Gateway builds
        # upsert from a filtered tree; if that tree omits a node that still exists in
        # WeCom, snapshot-only present would wrongly archive it (e.g. B archived when
        # only C/D were deleted). Using the union matches "still in WeCom if either
        # payload branch says so".
        snap_ids: set[str] = set()
        if payload.snapshot_external_ids:
            snap_ids = {str(x).strip() for x in payload.snapshot_external_ids if x is not None and str(x).strip()}
        up_ids: set[str] = {
            str(it.external_id).strip()
            for it in payload.upsert
            if it.external_id is not None and str(it.external_id).strip()
        }
        present = snap_ids | up_ids
        if not present:
            logger.warning(
                "F014 full_snapshot absent reconcile skipped: empty present set "
                "(no snapshot_external_ids and no upsert)",
            )
            return
        if snap_ids and up_ids and snap_ids != up_ids:
            logger.info(
                "F014 full_snapshot present union: only_in_snapshot={} only_in_upsert={}",
                sorted(snap_ids - up_ids)[:16],
                sorted(up_ids - snap_ids)[:16],
            )
        active = await DepartmentDao.aget_active_synced_departments_by_source(
            row_source,
        )
        snap_n = len(payload.snapshot_external_ids or [])
        logger.info(
            "F014 full_snapshot reconcile inputs: present_n={} "
            "snapshot_external_ids_n={} upsert_n={} active_wecom_rows={}",
            len(present),
            snap_n,
            len(payload.upsert),
            len(active),
        )
        absent: list[Department] = [d for d in active if str(d.external_id).strip() not in present]
        if not absent:
            return
        logger.info(
            "F014 full_snapshot absent reconcile: archiving {} dept(s), sample external_ids={}",
            len(absent),
            [str(d.external_id) for d in absent[:8]],
        )
        absent.sort(key=lambda d: len(d.path or ""), reverse=True)
        for d in absent:
            ext = str(d.external_id).strip()
            await cls._apply_remove(
                ext,
                payload.source_ts,
                result,
                request_ip,
                row_source,
                fga_ops,
            )

    # -----------------------------------------------------------------------
    # Per-item handlers (each in its own try/except — per AC-11).
    # -----------------------------------------------------------------------

    @classmethod
    async def _apply_upsert(
        cls,
        item: DepartmentUpsertItem,
        source_ts: int | None,
        result: BatchResult,
        parent_cache: dict[str, Department] | None = None,
        row_source: str = DEFAULT_SSO_SYNC_SOURCE,
        default_root: Department | None = None,
        fga_ops: list | None = None,
    ) -> None:
        try:
            existing = await DepartmentDao.aget_by_source_external_id(
                row_source,
                item.external_id,
            )
            incoming_ts = int(item.ts or source_ts or 0)
            decision = await OrgSyncTsGuard.check_and_update(
                existing,
                incoming_ts,
                "upsert",
            )
            if decision == GuardDecision.SKIP_TS:
                result.skipped_ts_conflict += 1
                logger.debug(
                    "F014 upsert skipped by ts guard: external_id={} incoming_ts={} last={}",
                    item.external_id,
                    incoming_ts,
                    getattr(existing, "last_sync_ts", 0),
                )
                return
            await DeptUpsertService.upsert_from_sync_payload(
                existing=existing,
                item=item,
                source=row_source,
                last_sync_ts=incoming_ts,
                parent_cache=parent_cache,
                default_root=default_root,
            )
            result.applied_upsert += 1
        except Exception as exc:
            # AC-11: one malformed external_id, DB constraint violation or
            # transient failure must not abort the whole batch; record and
            # move on.
            logger.warning(
                "F014 upsert error for {}: {}",
                item.external_id,
                type(exc).__name__,
            )
            result.errors.append(
                {
                    "type": "upsert_error",
                    "external_id": item.external_id,
                    "error": str(exc),
                }
            )

    @classmethod
    async def _apply_remove(
        cls,
        external_id: str,
        source_ts: int | None,
        result: BatchResult,
        request_ip: str,
        row_source: str = DEFAULT_SSO_SYNC_SOURCE,
        fga_ops: list | None = None,
    ) -> None:
        try:
            dept = await DepartmentDao.aget_by_source_external_id(
                row_source,
                external_id,
            )
            if dept is None:
                # Nothing to do; not an error. Happens on double-delete.
                logger.debug(
                    "F014 remove skipped: external_id={} not present",
                    external_id,
                )
                return

            incoming_ts = int(source_ts or 0)
            decision = await OrgSyncTsGuard.check_and_update(
                dept,
                incoming_ts,
                "remove",
            )
            if decision == GuardDecision.SKIP_TS:
                result.skipped_ts_conflict += 1
                logger.debug(
                    "F014 remove skipped by ts guard: external_id={} incoming_ts={} last={}",
                    external_id,
                    incoming_ts,
                    dept.last_sync_ts,
                )
                return

            mounted_before = dept.mounted_tenant_id
            archived = await DepartmentTopologyProjectionService.aarchive_synced_department(
                department_id=int(dept.id),
                last_sync_ts=incoming_ts,
            )
            if archived is None:
                return
            await DepartmentArchiveCleanupService.arun_for_archived_department(
                int(dept.id),
                reason="f014_department_remove",
            )
            # F011 orphan handler owns the tenant.orphaned audit + notify
            # pipeline; we only trigger it with the right deletion_source.
            await DepartmentDeletionHandler.on_deleted(
                dept_id=dept.id,
                deletion_source=DeletionSource.SSO_REALTIME,
            )
            if mounted_before:
                result.orphan_triggered.append(mounted_before)
            result.applied_remove += 1
            await cls._cascade_archive_descendants_after_sso_remove(
                dept,
                incoming_ts,
                result,
                fga_ops,
            )
        except Exception as exc:
            logger.warning(
                "F014 remove error for {}: {}",
                external_id,
                type(exc).__name__,
            )
            result.errors.append(
                {
                    "type": "remove_error",
                    "external_id": external_id,
                    "error": str(exc),
                }
            )

    @classmethod
    async def _cascade_archive_descendants_after_sso_remove(
        cls,
        archived_parent_snapshot: Department,
        incoming_ts: int,
        result: BatchResult,
        fga_ops: list | None = None,
    ) -> None:
        """PRD §5: archive active sub-departments (e.g. source=local) under SSO path."""
        prefix = (archived_parent_snapshot.path or "").strip()
        if not prefix:
            return
        if not prefix.endswith("/"):
            prefix = f"{prefix}/"
        if prefix in ("/", "//"):
            logger.warning(
                "F014 cascade skipped: unsafe path prefix for dept_id={}",
                archived_parent_snapshot.id,
            )
            return
        tid = int(archived_parent_snapshot.tenant_id)
        pid = int(archived_parent_snapshot.id or 0)
        if not pid:
            return
        descendants = await DepartmentDao.aget_active_descendants_under_path(
            tenant_id=tid,
            path_prefix=prefix,
            exclude_id=pid,
        )
        if not descendants:
            return
        descendants.sort(key=lambda d: len(d.path or ""), reverse=True)
        for row in descendants:
            cid = int(row.id or 0)
            if not cid:
                continue
            try:
                mounted_before = row.mounted_tenant_id
                snap = await DepartmentTopologyProjectionService.aarchive_synced_department(
                    department_id=cid,
                    last_sync_ts=incoming_ts,
                )
                if snap is None:
                    continue
                await DepartmentArchiveCleanupService.arun_for_archived_department(
                    cid,
                    reason="f014_department_cascade",
                )
                await DepartmentDeletionHandler.on_deleted(
                    dept_id=cid,
                    deletion_source=DeletionSource.SSO_REALTIME,
                )
                if mounted_before:
                    result.orphan_triggered.append(mounted_before)
                result.applied_remove += 1
            except Exception as exc:
                logger.warning(
                    "F014 cascade archive failed dept_id={}: {}",
                    cid,
                    type(exc).__name__,
                )
                result.errors.append(
                    {
                        "type": "cascade_archive_error",
                        "external_id": str(cid),
                        "error": str(exc),
                    }
                )
