"""F011 tenant tree shared constants.

Single source of truth for strings that span the mount / unmount / migrate /
orphan flows and land in ``audit_log.action`` (spec §5.4.2). Using the enum
(value) consistently prevents the "action name typo silently hides the
audit row" class of bug that plain strings allow.
"""

from __future__ import annotations

from enum import Enum


class TenantAuditAction(str, Enum):
    """Structured ``audit_log.action`` values owned by F011.

    Additional actions reserved for downstream features are documented in
    spec §5.4.2 and must be registered there before being emitted. Adding
    a member here is the code-level counterpart to that registration.
    """

    MOUNT = "tenant.mount"
    UNMOUNT = "tenant.unmount"
    DISABLE = "tenant.disable"
    ORPHANED = "tenant.orphaned"
    RESOURCE_MIGRATE = "resource.migrate_tenant"
    # v2.5.1 F012 — primary-department change → leaf tenant relocation
    USER_TENANT_RELOCATED = "user.tenant_relocated"
    USER_TENANT_RELOCATE_BLOCKED = "user.tenant_relocate_blocked"
    # v2.5.1 F014 — existing non-SSO account adopted by an SSO login sync
    USER_SOURCE_MIGRATED = "user.source_migrated"
    # F018 (v2.5.1) — owner transfer within a tenant's visible set.
    RESOURCE_TRANSFER_OWNER = "resource.transfer_owner"
    # F017 (v2.5.1) — Root resource share toggle (AC-01 / AC-05).
    RESOURCE_SHARE_ENABLE = "resource.share_enable"
    RESOURCE_SHARE_DISABLE = "resource.share_disable"
    # F019 (v2.5.1) — admin tenant-scope switch (Redis, non-JWT); AC-14.
    ADMIN_SCOPE_SWITCH = "admin.scope_switch"
    # F020 (v2.5.1) — LLM server/model lifecycle under Tenant-tree (AC-12).
    LLM_SERVER_CREATE = "llm.server.create"
    LLM_SERVER_UPDATE = "llm.server.update"
    LLM_SERVER_DELETE = "llm.server.delete"
    LLM_SERVER_TOGGLE_SHARE = "llm.server.toggle_share"
    LLM_MODEL_UPDATE_ONLINE = "llm.model.update_online"
    LLM_MODEL_UPDATE_STATUS = "llm.model.update_status"
    # F027 (v3.1.0) — tenant lifecycle and admin grants (AC-13 / AC-14).
    UPDATE = "tenant.update"
    QUOTA_UPDATE = "tenant.quota_update"
    DELETE = "tenant.delete"
    ENABLE = "tenant.enable"
    ADMIN_GRANT = "tenant.admin_grant"
    ADMIN_REVOKE = "tenant.admin_revoke"


class DeletionSource(str, Enum):
    """Origin of a department deletion event that DepartmentDeletionHandler
    must fan out. Kept separate from ``TenantAuditAction`` because it is
    metadata payload, not the action itself.
    """

    SSO_REALTIME = "sso_realtime"
    CELERY_RECONCILE = "celery_reconcile"
    MANUAL = "manual"


class UserTenantSyncTrigger(str, Enum):
    """Why ``UserTenantSyncService.sync_user`` was invoked — goes into
    ``audit_log.metadata.trigger`` so operators can tell a login-time sync
    apart from a primary-dept-change sync apart from a Celery reconcile.
    """

    LOGIN = "login"
    DEPT_CHANGE = "dept_change"
    CELERY_RECONCILE = "celery_reconcile"
    MANUAL = "manual"
    # Subtree backfill: dept newly mounted as a Child Tenant — every
    # primary-dept user under the subtree is force-synced so the new Child's
    # member list is populated immediately, instead of waiting for each
    # user's next login (PRD §4.5 "自动成为该子租户成员" semantics).
    MOUNT_BACKFILL = "mount.backfill"
    # Subtree re-derive: dept unmounted — users under it should fall back to
    # the nearest surviving ancestor mount (typically Root).
    UNMOUNT_REDERIVE = "unmount.rederive"
    # Subtree relocated: dept moved to a different parent — users may now
    # belong to a different leaf tenant.
    DEPT_MOVED = "department.moved"
