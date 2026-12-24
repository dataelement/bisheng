"""F014 SSO login-sync orchestration.

End-to-end handler for ``POST /api/v1/internal/sso/login-sync``. See spec
§5.1 for the full 11-step contract: HMAC → Redis dedup lock → parent-chain
check → tenant_mapping → user upsert (incl. cross-source adoption) →
UserDepartment primary/secondary assignment → UserTenantSyncService leaf
derivation → leaf status check → JWT signing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from loguru import logger

from bisheng.common.errcode.sso_sync import (
    SsoCrossSourceUserError,
    SsoTenantDisabledError,
    SsoUserLockBusyError,
)
from bisheng.common.errcode.user import UserForbiddenError
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    current_tenant_id,
    set_current_tenant_id,
)
from bisheng.database.constants import (
    USER_DISABLE_SOURCE_GATEWAY,
    USER_DISABLE_SOURCE_ORG_SYNC,
    AdminRole,
    DefaultRole,
)
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.department import DepartmentDao, UserDepartmentDao
from bisheng.database.models.department_admin_grant import (
    DEPARTMENT_ADMIN_GRANT_SOURCE_MANUAL,
    DEPARTMENT_ADMIN_GRANT_SOURCE_SSO,
    DepartmentAdminGrantDao,
)
from bisheng.database.models.role import RoleDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.department.domain.services.department_change_handler import (
    DepartmentChangeHandler,
)
from bisheng.department.domain.services.department_service import (
    DepartmentMembershipProjectionService,
    _uses_f048_department_projection,
)
from bisheng.permission.domain.services.legacy_rbac_sync_service import LegacyRBACSyncService
from bisheng.sso_sync.domain.constants import (
    DEFAULT_SSO_SYNC_SOURCE,
    WECOM_SOURCE,
)
from bisheng.sso_sync.domain.schemas.payloads import (
    LoginSyncRequest,
    LoginSyncResponse,
)
from bisheng.sso_sync.domain.services.dept_upsert_service import (
    DeptUpsertService,
)
from bisheng.sso_sync.domain.services.tenant_mapping_handler import (
    TenantMappingHandler,
)
from bisheng.tenant.domain.constants import (
    TenantAuditAction,
    UserTenantSyncTrigger,
)
from bisheng.tenant.domain.services.user_tenant_sync_service import (
    UserTenantSyncService,
)
from bisheng.user.domain.models.user import User, UserDao
from bisheng.user.domain.models.user_role import UserRoleDao
from bisheng.user.domain.services.auth import AuthJwt, LoginUser
from bisheng.user.domain.services.user import UserService

_USER_LOCK_KEY = "user:sso_lock:{external_user_id}"


class LoginSyncService:
    SOURCE = DEFAULT_SSO_SYNC_SOURCE

    #: Seeded guest department (临时访客), see ``init_data._init_default_root_department``.
    #: Used as the department fallback for SSO users whose payload carries no HR
    #: department, mirroring self-registration (``UserService.user_register``).
    GUEST_DEPT_ID = "BS@guest"

    @staticmethod
    def _disable_source_for_row(row_source: str, want_delete: int) -> str | None:
        if want_delete != 1:
            return None
        if row_source == WECOM_SOURCE:
            return USER_DISABLE_SOURCE_ORG_SYNC
        return USER_DISABLE_SOURCE_GATEWAY

    @classmethod
    async def execute(
        cls,
        payload: LoginSyncRequest,
        request_ip: str = "",
        row_source: str = DEFAULT_SSO_SYNC_SOURCE,
        *,
        org_batch: bool = False,
    ) -> LoginSyncResponse:
        ttl = int(getattr(settings.sso_sync, "user_lock_ttl_seconds", 30) or 30)
        lock_key = _USER_LOCK_KEY.format(
            external_user_id=payload.external_user_id,
        )

        async with _acquire_user_lock(lock_key, ttl=ttl) as acquired:
            if not acquired:
                raise SsoUserLockBusyError.http_exception(
                    "another SSO login for this account is in progress"
                )
            return await cls._execute_locked(
                payload,
                request_ip,
                row_source,
                org_batch=org_batch,
            )

    @classmethod
    async def _execute_locked(
        cls,
        payload: LoginSyncRequest,
        request_ip: str,
        row_source: str,
        *,
        org_batch: bool,
    ) -> LoginSyncResponse:
        with bypass_tenant_filter():
            token = set_current_tenant_id(ROOT_TENANT_ID)
            try:
                if payload.auto_register:
                    user = await cls._sync_profile(payload, request_ip, row_source, org_batch=org_batch)
                else:
                    user = await cls._existing_user(payload.external_user_id, row_source)

                # WeCom-style disable: keep department rows for org-tree placeholder (PRD 8b).
                if payload.auto_register and payload.account_disabled is True:
                    await UserService.ainvalidate_jwt_after_account_disabled(
                        int(user.user_id or 0),
                    )
                    return LoginSyncResponse(
                        user_id=int(user.user_id or 0),
                        leaf_tenant_id=ROOT_TENANT_ID,
                        token="",
                    )

                if user.delete:
                    if org_batch:
                        return LoginSyncResponse(user_id=user.user_id, leaf_tenant_id=ROOT_TENANT_ID, token="")
                    raise UserForbiddenError.http_exception()

                leaf_tenant = await UserTenantSyncService.sync_user(
                    user.user_id,
                    trigger=UserTenantSyncTrigger.LOGIN,
                )

                if leaf_tenant.status != "active":
                    logger.warning(
                        "F014 login blocked: user {} leaf tenant {} status={}",
                        user.user_id,
                        leaf_tenant.id,
                        leaf_tenant.status,
                    )
                    raise SsoTenantDisabledError.http_exception(f"tenant {leaf_tenant.id} status={leaf_tenant.status}")

                guard = await UserService._reject_login_if_user_has_no_usable_access(user)
                if guard is not None:
                    from bisheng.common.errcode.user import (
                        UserNoRoleForLoginError,
                        UserNoWebMenuForLoginError,
                    )

                    if guard.status_code == UserNoRoleForLoginError.Code:
                        raise UserNoRoleForLoginError()
                    raise UserNoWebMenuForLoginError()

                auth_jwt = AuthJwt()
                token_version = await UserDao.aget_enabled_token_version(user.user_id)
                if token_version is None:
                    raise UserForbiddenError.http_exception()
                access_token = LoginUser.create_access_token(
                    user,
                    auth_jwt,
                    tenant_id=leaf_tenant.id,
                    token_version=token_version,
                )
            finally:
                current_tenant_id.reset(token)

        return LoginSyncResponse(
            user_id=user.user_id,
            leaf_tenant_id=leaf_tenant.id,
            token=access_token,
        )

    @staticmethod
    async def _existing_user(external_id: str, source: str) -> User:
        # Recheck exact values even under a case-insensitive DB collation.
        user = await UserDao.aget_by_source_external_id(source, external_id)
        if (
            not external_id.strip()
            or user is None
            or user.source != source
            or user.external_id != external_id
            or user.delete != 0
        ):
            logger.warning(
                "SSO existing-only login denied source={} reason={}",
                source,
                "disabled" if user and user.delete else "no_exact_match",
            )
            raise UserForbiddenError.http_exception()
        return user

    @classmethod
    async def _sync_profile(
        cls, payload: LoginSyncRequest, request_ip: str, row_source: str, *, org_batch: bool
    ) -> User:
        # --- parent chain (enabled + disabled WeCom users share binding) ---
        if payload.primary_dept_external_id:
            all_exts = [payload.primary_dept_external_id] + list(payload.secondary_dept_external_ids or [])
            ext_to_dept = await DeptUpsertService.assert_parent_chain_exists(
                all_exts,
                source=row_source,
            )
            primary_dept = ext_to_dept[payload.primary_dept_external_id]
            secondary_depts = [
                ext_to_dept[e] for e in (payload.secondary_dept_external_ids or []) if e in ext_to_dept
            ]
        else:
            primary_dept = None
            secondary_depts = []

        await TenantMappingHandler.process(
            payload.tenant_mapping or [],
            request_ip=request_ip,
            dept_source=row_source,
        )

        user, full_department_override = await cls._upsert_user(
            payload,
            request_ip=request_ip,
            row_source=row_source,
            org_batch=org_batch,
        )

        if full_department_override:
            await cls._replace_departments_full(
                user.user_id,
                primary_dept.id if primary_dept is not None else None,
                [d.id for d in secondary_depts],
                row_source=row_source,
            )
        elif primary_dept is not None:
            await cls._ensure_primary(
                user.user_id,
                primary_dept.id,
                row_source=row_source,
            )
            reconcile_secondary = "secondary_dept_external_ids" in payload.model_fields_set
            await cls._ensure_secondaries(
                user.user_id,
                [d.id for d in secondary_depts],
                row_source=row_source,
                reconcile_remove=reconcile_secondary,
            )

        await cls._sync_department_admin_tuples(
            user.user_id,
            payload.department_admin_external_ids,
            row_source=row_source,
        )

        if user.delete or payload.account_disabled is True:
            return user

        # Guest fallback: an SSO user with no HR department (payload
        # carried none and no membership survived above) joins the guest
        # department, mirroring self-registration so the account is never
        # left department-less. Runs after the disable check so
        # disabled placeholder users are not given a guest membership.
        await cls._reconcile_guest_membership(
            user.user_id,
            row_source=row_source,
        )

        return user

    # -----------------------------------------------------------------------
    # Helper: user upsert with cross-source fallback.
    # -----------------------------------------------------------------------

    @staticmethod
    def _check_sync_allowed(user: User, upstream_disabled: bool | None, org_batch: bool) -> None:
        # Reject a blocked login before changing the profile or adopting a legacy account.
        # A batch may still refresh directory data without granting access.
        if not user.delete or org_batch or upstream_disabled is True:
            return
        if upstream_disabled is None or not user.disable_source:
            raise UserForbiddenError.http_exception()

    @classmethod
    async def _upsert_user(
        cls,
        payload: LoginSyncRequest,
        request_ip: str,
        row_source: str,
        *,
        org_batch: bool,
    ) -> tuple[User, bool]:
        ext = payload.external_user_id
        attrs = payload.user_attrs
        full_department_override = False
        user = await UserDao.aget_by_source_external_id(row_source, ext)
        if user is None:
            legacy = await UserDao.aget_by_external_id(ext)
            if legacy is not None:
                cls._check_sync_allowed(legacy, payload.account_disabled, org_batch)
                old_source = legacy.source
                write_migration_audit = False
                if old_source == row_source:
                    # Race: another writer flipped the row between our two
                    # lookups. Adopt it as-is, no migration audit needed.
                    user = legacy
                else:
                    legacy.source = row_source
                    write_migration_audit = True
                    full_department_override = old_source == "local"
                    user = legacy
                cls._apply_user_attrs(user, attrs)
                cls._touch_user_sync_time(user)
                await UserDao.aupdate_user(user)
                if write_migration_audit:
                    await AuditLogDao.ainsert_v2(
                        tenant_id=ROOT_TENANT_ID,
                        operator_id=0,
                        operator_tenant_id=ROOT_TENANT_ID,
                        action=TenantAuditAction.USER_SOURCE_MIGRATED.value,
                        target_type="user",
                        target_id=str(legacy.user_id),
                        metadata={
                            "old_source": old_source,
                            "new_source": row_source,
                            "external_id": ext,
                            "via": "sso_realtime",
                        },
                        ip_address=request_ip,
                    )
            else:
                new_delete = 1 if payload.account_disabled is True else 0
                ds = cls._disable_source_for_row(row_source, new_delete)
                new_user = User(
                    user_name=(attrs.name.strip() if attrs.name else "") or ext,
                    email=cls._normalize_contact_field(attrs.email),
                    phone_number=cls._normalize_contact_field(attrs.phone),
                    is_hidden=cls._coerce_hidden_flag(attrs.is_hidden),
                    external_id=ext,
                    source=row_source,
                    password="",
                    delete=new_delete,
                    disable_source=ds,
                )
                try:
                    user = await UserDao.add_user_and_default_role(new_user)
                    await LegacyRBACSyncService.sync_user_auth_created(
                        user.user_id,
                        [DefaultRole],
                    )
                    # 2.5 SSO-401 fix: pre-create the user_tenant row with
                    # is_active=1 so the subsequent login-time
                    # UserTenantSyncService.sync_user finds an active row
                    # whose tenant matches the no-primary-department leaf
                    # (ROOT_TENANT_ID) and hits the cheap no-op branch
                    # (user_tenant_sync_service.py:88). Without is_active=1
                    # the sync flips status + bumps token_version, which
                    # invalidates any JWT already on the client side.
                    # Old (migrated) users avoid this because F011's backfill
                    # set is_active=1 for them.
                    from bisheng.database.models.tenant import UserTenantDao

                    activated = await UserTenantDao.aactivate_user_tenant(
                        user.user_id,
                        ROOT_TENANT_ID,
                    )
                    logger.info(
                        "SSO new user created with active user_tenant: "
                        "user_id=%s external_id=%s source=%s tenant_id=%s",
                        user.user_id,
                        ext,
                        row_source,
                        activated.tenant_id,
                    )
                except Exception as e:  # pragma: no cover — rare integrity race
                    logger.error(
                        "F014 could not create SSO user %s: %s",
                        ext,
                        e,
                    )
                    raise SsoCrossSourceUserError.http_exception(f"failed to create user for external_id={ext}: {e}")
        else:
            cls._check_sync_allowed(user, payload.account_disabled, org_batch)
            cls._apply_user_attrs(user, attrs)
            cls._touch_user_sync_time(user)
            await UserDao.aupdate_user(user)

        # A manual disable (including historical rows) survives both upstream states.
        if user.delete and not user.disable_source:
            return user, full_department_override
        if payload.account_disabled is not None:
            want = int(payload.account_disabled)
            if user.delete != want:
                source = cls._disable_source_for_row(row_source, want)
                if not await UserDao.aapply_sync_status(user.user_id, want, source):
                    raise UserForbiddenError.http_exception()
                user.delete = want
                user.disable_source = source
                if want == 1:
                    # F045: an SSO-disabled account cannot stay the single admin
                    # of a department knowledge space — flip to pending-admin.
                    from bisheng.knowledge.domain.services.department_knowledge_space_service import (
                        DepartmentKnowledgeSpaceService,
                    )

                    await DepartmentKnowledgeSpaceService.handle_admin_invalidated(user.user_id)

        return user, full_department_override

    @staticmethod
    def _normalize_contact_field(val: str | None) -> str | None:
        """Strip; empty string → None. ``None`` means omit (do not overwrite in apply)."""
        if val is None:
            return None
        s = val.strip()
        return s if s else None

    @staticmethod
    def _coerce_hidden_flag(value) -> int:
        """The upstream jobGrade marker is a 0/1 flag: only an explicit 1 is
        stored as 1; every other case (absent, 0, anything else) is 0."""
        return 1 if value == 1 else 0

    @classmethod
    def _apply_user_attrs(cls, user: User, attrs) -> None:
        """Apply present HR attributes without clearing omitted fields."""
        if attrs.name:
            nm = attrs.name.strip()
            if nm and user.user_name != nm:
                user.user_name = nm
        if attrs.email is not None:
            ne = cls._normalize_contact_field(attrs.email)
            if user.email != ne:
                user.email = ne
        if attrs.phone is not None:
            np = cls._normalize_contact_field(attrs.phone)
            if user.phone_number != np:
                user.phone_number = np
        # The hide marker is a 0/1 flag — always converge the row to it: only
        # an explicit 1 stays 1, every other case (including an omitted field)
        # is stored as 0, so a person dropping off the list is un-hidden by the
        # next sync without needing an explicit 0.
        nh = cls._coerce_hidden_flag(attrs.is_hidden)
        if user.is_hidden != nh:
            user.is_hidden = nh

    @classmethod
    def _touch_user_sync_time(cls, user: User) -> None:
        """Mark a successful existing-user sync even when attrs are unchanged."""
        user.update_time = datetime.now()

    # -----------------------------------------------------------------------
    # Helper: UserDepartment primary + secondary management.
    # -----------------------------------------------------------------------

    @classmethod
    async def _reconcile_guest_membership(
        cls,
        user_id: int,
        *,
        row_source: str,
    ) -> None:
        """Keep guest-department membership consistent with the invariant
        "a user belongs to the guest department iff they have no other
        department".

        Mirrors self-registration (``UserService.user_register``): an SSO user
        whose payload carried no HR department — and who has no surviving
        membership — is placed in the guest department (临时访客) as primary, so
        the account is never left department-less. Conversely, once a real
        department has been assigned (e.g. by a later org-sync that demotes the
        guest placeholder to a secondary row), the guest membership is vacated.

        Guest is a ``source='local'`` department mounted under the root tenant,
        so making it primary keeps the leaf tenant at ``ROOT_TENANT_ID`` — the
        same tenant a department-less SSO user already resolved to. Idempotent
        and best-effort: a missing guest department is logged and skipped, never
        fatal to login.
        """
        guest = await DepartmentDao.aget_by_dept_id(cls.GUEST_DEPT_ID)
        if guest is None or getattr(guest, "status", "") != "active":
            logger.warning(
                "guest department {} missing/inactive; skip SSO guest fallback for user {}",
                cls.GUEST_DEPT_ID,
                user_id,
            )
            return

        guest_id = int(guest.id)
        memberships = await UserDepartmentDao.aget_user_departments(user_id)
        has_guest = any(int(m.department_id) == guest_id for m in memberships)
        has_real = any(int(m.department_id) != guest_id for m in memberships)

        if not memberships:
            # Orphan → join the guest department as primary. Track the row as a
            # bisheng-internal placeholder (source='local'), matching
            # self-registration, so provider-scoped reconcile never touches it.
            await DepartmentMembershipProjectionService.aadd_member(
                user_id=user_id,
                department_id=guest_id,
                is_primary=1,
                source="local",
            )
            await cls._sync_department_member_tuples(user_id, [guest_id])
        elif has_guest and has_real:
            # A real department now exists → vacate the guest placeholder.
            await cls._remove_department_membership(user_id, guest_id)

    @classmethod
    async def _ensure_primary(
        cls,
        user_id: int,
        dept_id: int,
        *,
        row_source: str,
    ) -> None:
        """Make (user_id, dept_id) the primary department, demoting any
        previous primary to ``is_primary=0``. Idempotent."""
        current = await UserDepartmentDao.aget_user_primary_department(user_id)
        if current is not None and current.department_id == dept_id:
            await cls._sync_department_member_tuples(user_id, [dept_id])
            return
        if current is not None:
            # Demote old primary in place instead of deleting to preserve
            # membership history; F012 sync_user reads only the flag.
            await UserDepartmentDao.aset_primary_flag(
                user_id,
                current.department_id,
                is_primary=0,
            )
        existing = await UserDepartmentDao.aget_membership(user_id, dept_id)
        if existing is not None:
            await UserDepartmentDao.aset_primary_flag(
                user_id,
                dept_id,
                is_primary=1,
            )
        else:
            await DepartmentMembershipProjectionService.aadd_member(
                user_id=user_id,
                department_id=dept_id,
                is_primary=1,
                source=row_source,
            )
        await cls._sync_department_member_tuples(user_id, [dept_id])

    @classmethod
    async def _replace_departments_full(
        cls,
        user_id: int,
        primary_dept_id: int | None,
        secondary_dept_ids: list[int],
        *,
        row_source: str,
    ) -> None:
        """Replace all department memberships from the imported payload."""
        desired_secondary_ids = [
            int(did) for did in secondary_dept_ids if did is not None and int(did) != int(primary_dept_id or 0)
        ]
        desired_dept_ids: list[int] = []
        if primary_dept_id is not None:
            desired_dept_ids.append(int(primary_dept_id))
        desired_dept_ids.extend(desired_secondary_ids)
        desired_dept_ids = list(dict.fromkeys(desired_dept_ids))

        current_memberships = await UserDepartmentDao.aget_user_departments(user_id)
        current_dept_ids = list(dict.fromkeys(int(row.department_id) for row in current_memberships))

        await cls._replace_department_scoped_roles(
            user_id,
            revoke_dept_ids=current_dept_ids,
            apply_dept_ids=desired_dept_ids,
        )

        for department_id in current_dept_ids:
            await cls._remove_department_membership(user_id, department_id)

        if primary_dept_id is not None:
            await DepartmentMembershipProjectionService.aadd_member(
                user_id=user_id,
                department_id=int(primary_dept_id),
                is_primary=1,
                source=row_source,
            )
        for department_id in desired_secondary_ids:
            await DepartmentMembershipProjectionService.aadd_member(
                user_id=user_id,
                department_id=int(department_id),
                is_primary=0,
                source=row_source,
            )

        await cls._sync_department_member_tuples(user_id, desired_dept_ids)

    @classmethod
    async def _replace_department_scoped_roles(
        cls,
        user_id: int,
        *,
        revoke_dept_ids: list[int],
        apply_dept_ids: list[int],
    ) -> None:
        """Revoke removed department-scoped roles, then apply target defaults."""
        current_roles = await UserRoleDao.aget_user_roles(user_id)
        current_role_ids = {int(row.role_id) for row in current_roles}

        target_role_ids = set(current_role_ids)
        if revoke_dept_ids and current_role_ids:
            role_rows = await RoleDao.aget_role_by_ids(list(current_role_ids))
            revoke_scope = {int(did) for did in revoke_dept_ids}
            revoke_role_ids = {
                int(role.id)
                for role in role_rows
                if getattr(role, "id", None) is not None
                and int(getattr(role, "department_id", 0) or 0) in revoke_scope
                and int(role.id) != AdminRole
            }
            target_role_ids -= revoke_role_ids

        if apply_dept_ids:
            dept_rows = await DepartmentDao.aget_by_ids(apply_dept_ids)
            default_role_ids = {
                int(role_id)
                for dept in dept_rows
                for role_id in (getattr(dept, "default_role_ids", None) or [])
                if role_id is not None and int(role_id) != AdminRole
            }
            target_role_ids.update(default_role_ids)

        need_add = sorted(target_role_ids - current_role_ids)
        need_del = sorted(current_role_ids - target_role_ids)
        if need_add:
            UserRoleDao.add_user_roles(user_id, need_add)
        if need_del:
            UserRoleDao.delete_user_roles(user_id, need_del)
        if need_add or need_del:
            await LegacyRBACSyncService.sync_user_role_change(
                user_id,
                current_role_ids,
                target_role_ids,
            )

    @classmethod
    async def _sync_department_member_tuples(
        cls,
        user_id: int,
        dept_ids: list[int],
    ) -> None:
        """Best-effort OpenFGA department membership repair for SSO login.

        Some older paths wrote ``user_department`` rows without the matching
        ``department#member`` tuple. Rewriting the member tuple during login is
        idempotent and lets department-resource grants work immediately.
        """
        if not dept_ids:
            return
        if _uses_f048_department_projection():
            return
        ops = []
        for dept_id in dict.fromkeys(int(did) for did in dept_ids):
            ops.extend(DepartmentChangeHandler.on_members_added(dept_id, [user_id]))
        await DepartmentChangeHandler.execute_async(ops)

    @classmethod
    async def _sync_department_admin_tuples(
        cls,
        user_id: int,
        admin_dept_external_ids: list[str] | None,
        *,
        row_source: str,
    ) -> None:
        """OpenFGA ``department#admin`` vs WeCom leader list + grant-source rows.

        - Field **omitted** (``None``): no FGA / DB grant changes (backward compatible).
        - Field **present** (including ``[]``): reconcile SSO departments the user
          belongs to. Only removes FGA ``admin`` when ``department_admin_grant``
          marks the grant as ``sso``; ``manual`` (management UI) is left intact.
        """
        if admin_dept_external_ids is None:
            return

        want = {str(x).strip() for x in admin_dept_external_ids if x and str(x).strip()}

        memberships = await UserDepartmentDao.aget_user_departments(user_id)
        dept_ids = list({m.department_id for m in memberships})
        depts = await DepartmentDao.aget_by_ids(dept_ids) if dept_ids else []
        dept_by_id = {int(d.id): d for d in depts if d.id is not None}

        reconcile_dept_ids: list[int] = []
        for row in memberships:
            dept = dept_by_id.get(int(row.department_id))
            if dept is None or getattr(dept, "source", "") != row_source:
                continue
            ext_raw = getattr(dept, "external_id", None)
            if not ext_raw or not str(ext_raw).strip():
                continue
            reconcile_dept_ids.append(int(dept.id))

        grants = await DepartmentAdminGrantDao.aget_by_user_and_departments(
            user_id,
            reconcile_dept_ids,
        )
        grant_by_dept = {int(g.department_id): g for g in grants}

        ops = []
        upsert_sso_dept_ids: list[int] = []
        delete_grant_dept_ids: list[int] = []

        for row in memberships:
            dept = dept_by_id.get(int(row.department_id))
            if dept is None:
                continue
            if getattr(dept, "source", "") != row_source:
                continue
            ext_raw = getattr(dept, "external_id", None)
            if not ext_raw:
                continue
            ext_key = str(ext_raw).strip()
            if not ext_key:
                continue
            did = int(dept.id)
            marker = grant_by_dept.get(did)

            if ext_key in want:
                if getattr(dept, "status", "") != "active":
                    continue
                if marker is not None and getattr(marker, "grant_source", "") == DEPARTMENT_ADMIN_GRANT_SOURCE_MANUAL:
                    continue
                ops.extend(DepartmentChangeHandler.on_admin_set(did, [user_id]))
                upsert_sso_dept_ids.append(did)
            else:
                if marker is not None and getattr(marker, "grant_source", "") == DEPARTMENT_ADMIN_GRANT_SOURCE_SSO:
                    ops.extend(DepartmentChangeHandler.on_admin_removed(did, [user_id]))
                    delete_grant_dept_ids.append(did)

        if ops:
            await DepartmentChangeHandler.execute_async(ops)

        for did in dict.fromkeys(upsert_sso_dept_ids):
            await DepartmentAdminGrantDao.aupsert(
                user_id,
                did,
                DEPARTMENT_ADMIN_GRANT_SOURCE_SSO,
            )
        for did in dict.fromkeys(delete_grant_dept_ids):
            await DepartmentAdminGrantDao.adelete(user_id, did)
            # F045 gives a department knowledge space one explicit admin, so a
            # department-admin revoke grants nothing to clear going forward —
            # but pre-F045 rows can still carry a derived binding, and this
            # cleanup only removes residue, so it stays on the revoke path.
            from bisheng.knowledge.domain.services.department_knowledge_space_service import (
                DepartmentKnowledgeSpaceService,
            )

            await DepartmentKnowledgeSpaceService.cleanup_removed_department_admins(
                department_id=did,
                user_ids=[user_id],
            )

    @classmethod
    async def _remove_sso_secondary_membership(
        cls,
        user_id: int,
        department_id: int,
    ) -> None:
        """Remove a secondary membership from an org-synced department.

        Mirrors management UI removal: member + admin FGA + ``department_admin_grant``.
        """
        await cls._remove_department_membership(user_id, department_id)

    @classmethod
    async def _remove_department_membership(
        cls,
        user_id: int,
        department_id: int,
    ) -> None:
        """Remove a department membership and its FGA/admin markers."""
        await DepartmentMembershipProjectionService.aremove_member(
            user_id=user_id,
            department_id=department_id,
        )
        ops = DepartmentChangeHandler.on_admin_removed(
            department_id,
            [user_id],
        )
        await DepartmentChangeHandler.execute_async(ops)
        await DepartmentAdminGrantDao.adelete(user_id, department_id)
        # Clear any pre-F045 derived binding; see the note on the reconcile path.
        from bisheng.knowledge.domain.services.department_knowledge_space_service import (
            DepartmentKnowledgeSpaceService,
        )

        await DepartmentKnowledgeSpaceService.cleanup_removed_department_admins(
            department_id=department_id,
            user_ids=[user_id],
        )

    @classmethod
    async def _reconcile_remove_sso_secondary_memberships(
        cls,
        user_id: int,
        want_secondary_ids: set[int],
        *,
        row_source: str,
    ) -> None:
        """Drop secondary rows for ``source=row_source`` departments not in ``want``."""
        memberships = await UserDepartmentDao.aget_user_departments(user_id)
        to_drop: list[int] = []
        for row in memberships:
            if int(getattr(row, "is_primary", 0) or 0) != 0:
                continue
            did = int(row.department_id)
            if did in want_secondary_ids:
                continue
            to_drop.append(did)
        if not to_drop:
            return
        unique_drop = list(dict.fromkeys(to_drop))
        depts = await DepartmentDao.aget_by_ids(unique_drop)
        dept_by_id = {int(d.id): d for d in depts if d.id is not None}
        for did in unique_drop:
            dept = dept_by_id.get(did)
            if dept is None:
                continue
            if getattr(dept, "source", "") != row_source:
                continue
            await cls._remove_sso_secondary_membership(user_id, did)

    @classmethod
    async def _ensure_secondaries(
        cls,
        user_id: int,
        dept_ids: list[int],
        *,
        row_source: str,
        reconcile_remove: bool,
    ) -> None:
        """Secondary departments: optional remove-then-add.

        When ``reconcile_remove`` is True (payload explicitly included
        ``secondary_dept_external_ids``), secondary memberships under
        ``department.source == row_source`` that are absent from ``dept_ids``
        are removed. Local-only departments are left unchanged.

        When False (field omitted), only add missing secondaries (legacy
        Gateway behaviour).
        """
        want_ids = {int(x) for x in dept_ids if x is not None}
        if reconcile_remove:
            await cls._reconcile_remove_sso_secondary_memberships(
                user_id,
                want_ids,
                row_source=row_source,
            )
        if not dept_ids:
            return
        existing_rows = await UserDepartmentDao.aget_memberships_in_depts(
            user_id,
            dept_ids,
        )
        existing_ids = {row.department_id for row in existing_rows}
        to_add = [d for d in dept_ids if d not in existing_ids]
        for dept_id in to_add:
            await DepartmentMembershipProjectionService.aadd_member(
                user_id=user_id,
                department_id=dept_id,
                is_primary=0,
                source=row_source,
            )
        await cls._sync_department_member_tuples(user_id, dept_ids)


# -----------------------------------------------------------------------
# Module-level helper: Redis SETNX-based per-user login lock.
# -----------------------------------------------------------------------


@asynccontextmanager
async def _acquire_user_lock(
    lock_key: str,
    ttl: int = 30,
) -> AsyncIterator[bool]:
    """SETNX + TTL in a single Redis roundtrip (``SET key value NX EX ttl``).

    Yields True iff we acquired the lock. On yield=False the caller must
    not run the protected flow. The lock is always released on exit
    (best-effort). Redis outages degrade gracefully to non-locked mode —
    blocking login during transient Redis failures would be worse than
    losing the dedup guarantee for the duration of the outage.
    """
    redis = None
    acquired = False
    try:
        redis = await get_redis_client()
        # Atomic SETNX + EX — avoids the two-step (setnx + expire) race
        # where a crash between the two leaves a TTL-less lock.
        result = await redis.async_connection.set(
            lock_key,
            b"1",
            nx=True,
            ex=ttl,
        )
        acquired = bool(result)
    except Exception as e:
        logger.warning(
            "F014 Redis lock acquire failed (%s); proceeding without lock",
            e,
        )
        acquired = True
        redis = None
    try:
        yield acquired
    finally:
        if redis is not None and acquired:
            try:
                await redis.adelete(lock_key)
            except Exception as e:  # pragma: no cover
                logger.warning("F014 Redis lock release failed: %s", e)
