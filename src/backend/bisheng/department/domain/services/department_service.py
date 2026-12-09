"""DepartmentService — core business logic for department tree management.

Part of F002-department-tree.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass
from hashlib import sha256
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, update
from sqlmodel import select

from bisheng.common.errcode.department import (
    DepartmentArchivedReadonlyError,
    DepartmentCircularMoveError,
    DepartmentHasChildrenError,
    DepartmentHasMembersError,
    DepartmentInvalidPasswordError,
    DepartmentInvalidRolesError,
    DepartmentMemberDeleteBlockedError,
    DepartmentMemberDeleteForbiddenError,
    DepartmentMemberExistsError,
    DepartmentMemberNotFoundError,
    DepartmentNameDuplicateError,
    DepartmentNotArchivedError,
    DepartmentNotFoundError,
    DepartmentParentArchivedError,
    DepartmentPermissionDeniedError,
    DepartmentRootExistsError,
    DepartmentSourceReadonlyError,
)
from bisheng.common.errcode.permission import PermissionInvalidResourceError
from bisheng.common.services.config_service import settings
from bisheng.common.subject_search import normalize_keyword
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.database.models.audit_log import EventType
from bisheng.database.models.department import (
    Department,
    DepartmentDao,
    UserDepartment,
    UserDepartmentDao,
)
from bisheng.database.models.department_admin_grant import (
    DEPARTMENT_ADMIN_GRANT_SOURCE_MANUAL,
    DepartmentAdminGrantDao,
)
from bisheng.database.models.user_group import UserGroupDao
from bisheng.department.domain.repositories.department_member_repository import DepartmentMemberRepository
from bisheng.department.domain.repositories.directory_repository import DirectoryRepository
from bisheng.department.domain.repositories.management_search_repository import ManagementSearchRepository
from bisheng.department.domain.schemas.department_schema import (
    DepartmentCreate,
    DepartmentLocalMemberCreate,
    DepartmentMemberAdd,
    DepartmentMemberEditApply,
    DepartmentMoveRequest,
    DepartmentTreeNode,
    DepartmentUpdate,
)
from bisheng.department.domain.schemas.directory_scope import current_directory_scope
from bisheng.department.domain.services.department_change_handler import (
    DepartmentChangeHandler,
)
from bisheng.department.domain.services.department_projection_scope import (
    DepartmentProjectionRuntime,
    PreparedDepartmentProjection,
)
from bisheng.department.domain.services.directory_scope import directory_business_data_scope
from bisheng.permission.domain.services.department_change_handler import (
    DepartmentProjectionContext,
    F048DepartmentChangeHandler,
)
from bisheng.permission.domain.services.legacy_rbac_sync_service import LegacyRBACSyncService
from bisheng.permission.domain.services.projection_plan import ProjectionPlan

logger = logging.getLogger(__name__)


def _audit_department(
    login_user,
    event_type: str,
    *,
    object_id: str,
    object_name: str,
    note: str,
    object_type: str = "department",
) -> None:
    from bisheng.api.services.audit_log import AuditLogService

    operator_id = int(getattr(login_user, "user_id", 0) or 0)
    with directory_business_data_scope():
        AuditLogService.record(
            operator_id=operator_id,
            operator_name=getattr(login_user, "user_name", "") or ("system" if operator_id == 0 else ""),
            system_id="system",
            event_type=event_type,
            object_type=object_type,
            object_id=object_id,
            object_name=object_name,
            note=note,
        )


async def _directory_children_existence(ids, include_archived=False):
    if current_directory_scope.get() is not None:
        return await DirectoryRepository.children_existence(ids, include_archived)
    return await DepartmentDao.aget_children_existence(ids, include_archived=include_archived)


# AdminRole = 1, same as bisheng.database.constants.AdminRole
_ADMIN_ROLE_ID = 1


def _is_admin(login_user) -> bool:
    """Check the legacy system-admin identity on the login payload."""
    if bool(getattr(login_user, "is_global_super", False)):
        return True
    if hasattr(login_user, "user_role") and isinstance(login_user.user_role, list):
        return _ADMIN_ROLE_ID in login_user.user_role
    return False


async def _require_editable_member_target(login_user, user_id: int, role_ids: set[int]) -> None:
    if user_id == login_user.user_id and _is_admin(login_user):
        return
    from bisheng.utils.http_middleware import _check_is_global_super

    if _ADMIN_ROLE_ID in role_ids or await _check_is_global_super(user_id, role_ids=role_ids, force_refresh=True):
        raise DepartmentPermissionDeniedError()


async def _check_permission(
    login_user,
    dept_internal_id: int | None = None,
) -> None:
    """Check system, department, then tenant administration.

    Args:
        login_user: Current user payload.
        dept_internal_id: Database ID of the target department. When provided,
            checks if the user is an admin of that department or an ancestor.

    The DB parent walk is a compatibility fallback for incomplete historical
    department projection data and never widens scope beyond the org tree.
    """
    directory = current_directory_scope.get()
    if directory is not None:
        if dept_internal_id is None:
            raise DepartmentPermissionDeniedError()
        await DirectoryRepository.require_department(dept_internal_id)
    else:
        # Gateway-owned controls use this same business-owner boundary without
        # entering the organization API's storage translation.
        from bisheng.common.request_scope import get_admitted_request_scope

        admitted = get_admitted_request_scope()
        if admitted is not None and admitted.kind in {"tenant", "personal"} and dept_internal_id is not None:
            from bisheng.department.application.business_scope import department_policy_facts

            facts = await department_policy_facts(int(dept_internal_id))
            if facts.business_tenant_id != admitted.tenant_id:
                raise DepartmentPermissionDeniedError()
    # L1: System admin → pass
    if _is_admin(login_user):
        return
    # L2: Department admin through the permission application.
    if dept_internal_id is not None:
        try:
            from bisheng.permission.application import (
                PermissionObject,
                PermissionSubject,
                get_permission_relation_api,
            )

            permissions = await get_permission_relation_api()
            subject = PermissionSubject("user", str(login_user.user_id))
            is_dept_admin = await permissions.check(
                subject=subject,
                relation="admin",
                resource=PermissionObject("department", str(dept_internal_id)),
            )
            if is_dept_admin:
                return
            # L2b: tolerate incomplete historical parent projection.
            seen: set[int] = {int(dept_internal_id)}
            row = await DepartmentDao.aget_by_id(int(dept_internal_id))
            while row is not None and row.parent_id is not None:
                pid = int(row.parent_id)
                if pid in seen:
                    break
                seen.add(pid)
                if await permissions.check(
                    subject=subject,
                    relation="admin",
                    resource=PermissionObject("department", str(pid)),
                ):
                    return
                row = await DepartmentDao.aget_by_id(pid)
        except Exception:
            logger.warning(
                "Permission check failed for dept admin, user=%d dept=%d",
                login_user.user_id,
                dept_internal_id,
            )
    # L3: Tenant admin → permitted within the user's mount-subtree (Child Admin
    # reach per PRD §4.5). Root tenant returns None from
    # ``_aget_user_tenant_root_path`` and falls through to the deny below;
    # Root admins are sys-admins that already passed L1.
    if dept_internal_id is not None and await _is_tenant_admin(login_user):
        tenant_root_path = await _aget_user_tenant_root_path(login_user)
        if tenant_root_path:
            target = await DepartmentDao.aget_by_id(int(dept_internal_id))
            if target is not None and target.path and target.path.startswith(tenant_root_path):
                return
    raise DepartmentPermissionDeniedError()


async def _is_tenant_admin(login_user) -> bool:
    """Check whether the current user has tenant-admin rights."""
    tenant_id = getattr(login_user, "tenant_id", None)
    if tenant_id is None:
        return False
    try:
        from bisheng.permission.application import is_tenant_admin

        return await is_tenant_admin(login_user.user_id, int(tenant_id))
    except Exception as e:
        logger.warning(
            "Permission check failed for tenant admin, user=%s tenant=%s: %s",
            getattr(login_user, "user_id", None),
            tenant_id,
            e,
        )
        return False


async def _aget_user_tenant_root_path(login_user) -> str | None:
    """Path of the user's leaf-tenant mount department, or None.

    Used by the tenant-admin scope check: a Child Admin reaches departments
    under (and including) their tenant's mount point. Returns ``None`` for
    Root tenant — Root admins are super admins and bypass the path filter.
    """
    tenant_id = getattr(login_user, "tenant_id", None)
    if tenant_id is None:
        return None
    from bisheng.database.models.tenant import ROOT_TENANT_ID, TenantDao

    if int(tenant_id) == ROOT_TENANT_ID:
        return None
    tenant = await TenantDao.aget_by_id(int(tenant_id))
    if tenant is None or tenant.root_dept_id is None:
        return None
    mount = await DepartmentDao.aget_by_id(int(tenant.root_dept_id))
    if mount is None or not mount.path:
        return None
    return mount.path


async def _aget_user_scope(login_user) -> tuple[bool, set[str]]:
    """Three-tier visibility scope, shared by ``aget_tree`` and the F038 lazy
    children/search/path-tree endpoints so they cannot drift.

    Returns ``(is_sys_admin, admin_paths)``:
    - system admin → ``(True, set())`` (full tree; no path filter, no FGA lookup)
    - otherwise → ``(False, {materialized paths the user may see})`` = union of the
      dept-admin subtree roots and the tenant-admin mount point.

    Raises :class:`DepartmentPermissionDeniedError` when a non-sys-admin has no
    admin departments and is not a tenant admin (same point/timing as the old
    inline check in ``aget_tree``).

    A node ``d`` is visible iff ``is_sys_admin`` or
    ``any(d.path.startswith(p) for p in admin_paths)``.
    """
    directory = current_directory_scope.get()
    if _is_admin(login_user):
        return (False, {directory.root_path}) if directory else (True, set())
    admin_depts = await DepartmentDao.aget_user_admin_departments(login_user.user_id)
    is_tenant_admin = await _is_tenant_admin(login_user)
    if not admin_depts and not is_tenant_admin:
        raise DepartmentPermissionDeniedError()
    admin_paths: set[str] = {d.path for d in admin_depts if d.path}
    if is_tenant_admin:
        tenant_root_path = await _aget_user_tenant_root_path(login_user)
        if tenant_root_path:
            admin_paths.add(tenant_root_path)
    if directory:
        admin_paths = {
            directory.root_path if directory.root_path.startswith(path) else path
            for path in admin_paths
            if directory.contains(path) or directory.root_path.startswith(path)
        }
    return False, admin_paths


def _parse_path_ids(path: str | None) -> list[int]:
    """Ancestor→self id chain parsed from a materialized path ``/1/21/106/``.

    Returns ``[1, 21, 106]`` — the last segment is the node's OWN id (paths are
    built as ``parent.path + self.id + '/'``). Empty/garbage segments skipped. F038.
    """
    ids: list[int] = []
    for part in (path or "").split("/"):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            continue
    return ids


def _layer_status_visible(status: str | None, include_archived: bool) -> bool:
    if include_archived:
        return status in {"active", "archived"}
    return status == "active"


def _path_in_scope(path: str | None, is_sys_admin: bool, admin_paths: set[str]) -> bool:
    """F038 visibility predicate, identical to ``aget_tree``'s
    ``d.path.startswith(p)``: system admin sees all; otherwise a node is visible
    iff its path is at/under one admin path (path ends with the node's own id, so
    siblings never match)."""
    directory = current_directory_scope.get()
    if directory is not None and not directory.contains(path):
        return False
    if is_sys_admin:
        return True
    return bool(path) and any(path.startswith(p) for p in admin_paths)


def _topmost_paths(paths: set[str]) -> set[str]:
    """Keep only subtree-root paths, dropping any nested under another (AC-12:
    a user who admins both an ancestor and its descendant sees only the topmost
    as a root-layer node)."""
    return {p for p in paths if not any(p != q and p.startswith(q) for q in paths)}


def _dept_node_dict(d, *, has_children: bool = False, matched: bool = False) -> dict:
    """Plain-dict tree node (F038 decision 7: build dict + ORJSON, bypassing
    pydantic/jsonable_encoder). Field set mirrors :class:`DepartmentTreeNode`."""
    return {
        "id": d.id,
        "dept_id": d.dept_id,
        "external_id": getattr(d, "external_id", None),
        "name": d.name,
        "parent_id": d.parent_id,
        "path": d.path,
        "sort_order": d.sort_order,
        "source": d.source,
        "status": d.status,
        "is_tenant_root": bool(getattr(d, "is_tenant_root", 0)),
        "mounted_tenant_id": getattr(d, "mounted_tenant_id", None),
        "has_children": has_children,
        "matched": matched,
        "children": [],
    }


def _get_dept_id_prefix() -> str:
    from bisheng.common.services.config_service import settings

    prefix = settings.get_from_db("dept_id_prefix")
    return prefix if isinstance(prefix, str) and prefix else "BS"


def _is_registration_enabled() -> bool:
    """Whether self-registration is enabled in system config."""
    from bisheng.common.services.config_service import settings

    env_conf = settings.get_from_db("env") or {}
    if not isinstance(env_conf, dict):
        return True

    raw = env_conf.get("enable_registration", True)
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def generate_dept_id(prefix: str = "BS") -> str:
    """Generate a business key like 'BS@a3f7e9'."""
    return f"{prefix}@{secrets.token_hex(3)}"


def _password_meets_prd_policy(plain: str) -> bool:
    """至少 8 位，含大写、小写、数字、符号。复用 UserService 的统一规则与
    PASSWORD_STRENGTH_CHECK env 开关，避免与登录/改密处的校验出现分叉。"""
    from bisheng.user.domain.services.user import UserService

    return UserService.password_meets_policy(plain)


async def _get_dept_or_raise(session, dept_id: str) -> Department:
    """Look up department by business key, raise DepartmentNotFoundError if missing."""
    result = await session.exec(select(Department).where(Department.dept_id == dept_id))
    dept = result.first()
    if not dept:
        raise DepartmentNotFoundError()
    return dept


async def _get_dept_and_check_permission(session, dept_id: str, login_user) -> Department:
    """Look up department + permission check without leaking resource existence.

    Non-admin users get DepartmentPermissionDeniedError for both
    'not found' and 'no access' to prevent enumeration.
    """
    result = await session.exec(select(Department).where(Department.dept_id == dept_id))
    dept = result.first()
    if not dept:
        if _is_admin(login_user):
            raise DepartmentNotFoundError()
        raise DepartmentPermissionDeniedError()
    await _check_permission(login_user, dept_internal_id=dept.id)
    return dept


async def _can_access_dept(login_user, dept_internal_id: int) -> bool:
    """Non-throwing variant of ``_check_permission`` for soft scope filtering.

    Used by member-edit flows to skip target-user departments that fall outside
    the operator's admin scope (e.g. an affiliate row in another tenant subtree)
    instead of failing the whole request with 21009.
    """
    try:
        await _check_permission(login_user, dept_internal_id=int(dept_internal_id))
        return True
    except DepartmentPermissionDeniedError:
        return False


async def _ensure_department_can_archive(session, dept: Department) -> None:
    """Validate archive preconditions before mutating department state."""
    children = (
        await session.exec(
            select(Department).where(
                Department.parent_id == dept.id,
                Department.status == "active",
            )
        )
    ).first()
    if children:
        raise DepartmentHasChildrenError()

    count_result = await session.exec(
        select(func.count(UserDepartment.id)).where(
            UserDepartment.department_id == dept.id,
        )
    )
    if count_result.one() > 0:
        raise DepartmentHasMembersError()


async def _ensure_department_can_purge(session, dept: Department) -> None:
    """Validate permanent-delete preconditions before deleting related rows."""
    child = (
        await session.exec(
            select(Department.id).where(
                Department.parent_id == dept.id,
            )
        )
    ).first()
    if child is not None:
        raise DepartmentHasChildrenError()

    count_result = await session.exec(
        select(func.count(UserDepartment.id)).where(
            UserDepartment.department_id == dept.id,
        )
    )
    if count_result.one() > 0:
        raise DepartmentHasMembersError()


@dataclass(frozen=True, slots=True)
class DepartmentProjectionRecord:
    tenant_id: int
    department_id: int
    parent_id: int | None
    path: str
    status: str


class DepartmentProjectionAuthorizationPort:
    """Pass only business-verified department topology to F048 projection."""

    def __init__(self, handler: F048DepartmentChangeHandler) -> None:
        self._handler = handler

    async def project_moved(
        self,
        *,
        context: DepartmentProjectionContext,
        department: DepartmentProjectionRecord,
        new_parent: DepartmentProjectionRecord,
    ):
        ancestor_ids = tuple(_parse_path_ids(new_parent.path))
        if (
            department.department_id != context.department_id
            or department.tenant_id != context.tenant_id
            or new_parent.tenant_id != context.tenant_id
            or department.status != "active"
            or new_parent.status != "active"
            or department.parent_id is None
            or new_parent.department_id == department.department_id
            or new_parent.department_id not in ancestor_ids
            or department.department_id in ancestor_ids
            or new_parent.path.startswith(department.path)
        ):
            raise PermissionInvalidResourceError()
        return await self._handler.project_moved(
            context=context,
            old_parent_id=department.parent_id,
            new_parent_id=new_parent.department_id,
        )


@dataclass(frozen=True, slots=True)
class _PreparedDepartmentProjection:
    runtime: DepartmentProjectionRuntime
    prepared: PreparedDepartmentProjection


def _uses_f048_department_projection() -> bool:
    """Use the lazy projection context whenever OpenFGA is enabled."""

    return settings.openfga.enabled


async def _prepare_department_projection(
    *,
    department: Department,
    login_user,
    operation_type: str,
    operation_facts: tuple[object, ...],
    plan_builder,
) -> _PreparedDepartmentProjection | None:
    """Prepare a durable plan from facts already verified by DepartmentService."""

    if not _uses_f048_department_projection():
        return None
    if department.id is None or department.tenant_id is None:
        raise PermissionInvalidResourceError(msg="Department projection identity is incomplete")

    from bisheng.department.domain.services.department_projection_scope import (
        get_department_projection_runtime,
    )
    from bisheng.permission.application.access import get_f048_runtime

    runtime = await get_department_projection_runtime()
    permission_runtime = await get_f048_runtime()
    catalog = await permission_runtime.current_catalog()
    operator_id = int(getattr(login_user, "user_id", 0) or 0)
    if operator_id < 0:
        raise PermissionInvalidResourceError(msg="Department projection operator is invalid")
    nonce = secrets.token_hex(16)
    canonical = "|".join(
        str(value)
        for value in (
            department.tenant_id,
            department.id,
            department.permission_projection_version,
            operation_type,
            *operation_facts,
            nonce,
        )
    )
    idempotency_key = "f048:department:" + sha256(canonical.encode("utf-8")).hexdigest()[:47]
    context = DepartmentProjectionContext(
        tenant_id=int(department.tenant_id),
        department_id=int(department.id),
        expected_version=int(department.permission_projection_version or 0),
        store_id=catalog.store_id,
        model_id=catalog.model_id,
        operator_id=operator_id,
        idempotency_key=idempotency_key,
    )
    plan: ProjectionPlan = plan_builder(runtime.handler, context)
    prepared = await runtime.prepare(plan)
    return _PreparedDepartmentProjection(
        runtime=runtime,
        prepared=prepared,
    )


async def _bind_department_projection(
    session,
    attempt: _PreparedDepartmentProjection | None,
) -> None:
    if attempt is not None:
        await attempt.runtime.bind(session, attempt.prepared)


async def _abandon_department_projection(
    attempt: _PreparedDepartmentProjection | None,
    error: Exception,
) -> None:
    if attempt is None:
        return
    try:
        await attempt.runtime.abandon(attempt.prepared, error)
    except Exception:
        logger.exception("Failed to abandon department projection after business rollback")


async def _execute_department_projection(
    attempt: _PreparedDepartmentProjection | None,
) -> None:
    if attempt is not None:
        await attempt.runtime.execute(attempt.prepared)


async def _resume_department_projection_if_needed(
    department: Department,
) -> bool:
    """Resume the operation durably bound to a PROJECTING department row."""

    if (
        not _uses_f048_department_projection()
        or department.permission_projection_state != "PROJECTING"
        or not department.permission_projection_operation_id
    ):
        return False
    from bisheng.department.domain.services.department_projection_scope import (
        get_department_projection_runtime,
    )

    runtime = await get_department_projection_runtime()
    outcome = await runtime.reconcile_operation(
        int(department.permission_projection_operation_id),
    )
    department.permission_projection_version = outcome.target_version
    department.permission_projection_state = "CURRENT"
    return True


class DepartmentMembershipProjectionService:
    """Mutate one membership and its F048 identity tuple as one operation."""

    @classmethod
    async def aadd_member(
        cls,
        *,
        user_id: int,
        department_id: int,
        is_primary: int,
        source: str,
        operator_id: int = 0,
    ) -> bool:
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                department = (await session.exec(select(Department).where(Department.id == department_id))).first()
                if department is None or department.status != "active":
                    raise DepartmentNotFoundError()
                await _resume_department_projection_if_needed(department)
                existing = (
                    await session.exec(
                        select(UserDepartment).where(
                            UserDepartment.user_id == user_id,
                            UserDepartment.department_id == department_id,
                        )
                    )
                ).first()
                if existing is not None:
                    return False

                projection = await _prepare_department_projection(
                    department=department,
                    login_user=SimpleNamespace(user_id=operator_id),
                    operation_type="DEPARTMENT_MEMBERS_ADD",
                    operation_facts=(user_id,),
                    plan_builder=lambda handler, context: handler.build_members_added_plan(
                        context=context,
                        user_ids=(int(user_id),),
                    ),
                )
                session.add(
                    UserDepartment(
                        user_id=user_id,
                        department_id=department_id,
                        is_primary=is_primary,
                        source=source,
                    )
                )
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            await DepartmentChangeHandler.execute_async(
                DepartmentChangeHandler.on_members_added(
                    department_id,
                    [user_id],
                )
            )
        return True

    @classmethod
    async def aremove_member(
        cls,
        *,
        user_id: int,
        department_id: int,
        operator_id: int = 0,
    ) -> bool:
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                department = (await session.exec(select(Department).where(Department.id == department_id))).first()
                if department is None:
                    raise DepartmentNotFoundError()
                await _resume_department_projection_if_needed(department)
                membership = (
                    await session.exec(
                        select(UserDepartment).where(
                            UserDepartment.user_id == user_id,
                            UserDepartment.department_id == department_id,
                        )
                    )
                ).first()
                if membership is None:
                    return False

                projection = await _prepare_department_projection(
                    department=department,
                    login_user=SimpleNamespace(user_id=operator_id),
                    operation_type="DEPARTMENT_MEMBER_REMOVE",
                    operation_facts=(user_id,),
                    plan_builder=lambda handler, context: handler.build_member_removed_plan(
                        context=context,
                        user_id=int(user_id),
                    ),
                )
                await session.delete(membership)
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            await DepartmentChangeHandler.execute_async(
                DepartmentChangeHandler.on_member_removed(
                    department_id,
                    user_id,
                )
            )
        return True


class DepartmentTopologyProjectionService:
    """Mutate verified topology and project its parent edge through the ledger."""

    @staticmethod
    def _synced_path(parent_path: str, department_id: int) -> str:
        base = (parent_path or "").strip()
        if base and not base.endswith("/"):
            base = f"{base}/"
        if not base.startswith("/"):
            base = f"/{base}" if base else "/"
        return f"{base}{department_id}/".replace("//", "/")

    @classmethod
    async def aupsert_synced_department(
        cls,
        *,
        source: str,
        external_id: str,
        name: str,
        parent_id: int | None,
        parent_path: str,
        sort_order: int,
        last_sync_ts: int,
        tenant_id: int = 1,
        operator_id: int = 0,
    ) -> Department:
        """Commit an SSO upsert and its parent projection binding atomically."""

        normalized_parent_id = int(parent_id) if parent_id else None
        projection = None
        business_committed = False
        topology_changed = False
        old_parent_id: int | None = None
        department: Department | None = None
        try:
            async with get_async_db_session() as session:
                statement = (
                    select(Department)
                    .where(
                        Department.source == source,
                        Department.external_id == external_id,
                    )
                    .with_for_update()
                )
                department = (await session.exec(statement)).first()
                previous_path = department.path if department is not None else None
                previous_parent = department.parent_id if department is not None else None
                before_users = []
                if department is not None and previous_parent != normalized_parent_id:
                    from bisheng.user.application.policy_bindings import (
                        affected_policy_users,
                        retire_invalid_policy_bindings,
                    )

                    before_users = await affected_policy_users(session=session, subtree_path=previous_path)
                    await retire_invalid_policy_bindings(
                        before_users, session=session, derive_primary_home=True, operator_id=operator_id
                    )
                was_active = bool(
                    department is not None and department.status == "active" and int(department.is_deleted or 0) == 0
                )
                if was_active:
                    old_parent_id = int(department.parent_id) if department.parent_id else None

                if department is None:
                    department = Department(
                        dept_id=f"{source.upper()}@{external_id}",
                        name=name,
                        parent_id=normalized_parent_id,
                        tenant_id=tenant_id,
                        path=parent_path,
                        sort_order=sort_order,
                        source=source,
                        external_id=external_id,
                        status="active",
                        is_deleted=0,
                        last_sync_ts=last_sync_ts,
                    )
                    session.add(department)
                    await session.flush()
                else:
                    department.name = name
                    department.parent_id = normalized_parent_id
                    department.sort_order = sort_order
                    department.status = "active"
                    department.is_deleted = 0
                    department.last_sync_ts = last_sync_ts

                if department.id is None:
                    raise PermissionInvalidResourceError(msg="Synced department has no durable ID")
                department.path = cls._synced_path(
                    parent_path,
                    int(department.id),
                )
                if previous_path and previous_path != department.path:
                    await session.execute(
                        update(Department)
                        .where(
                            Department.tenant_id == department.tenant_id,
                            Department.id != department.id,
                            Department.path.like(f"{previous_path}%"),
                        )
                        .values(path=func.replace(Department.path, previous_path, department.path))
                    )
                session.add(department)
                await session.flush()

                topology_changed = old_parent_id != normalized_parent_id
                if topology_changed:
                    if old_parent_id is None and normalized_parent_id is not None:

                        def plan_builder(handler, context):
                            return handler.build_created_plan(
                                context=context,
                                parent_id=normalized_parent_id,
                            )

                        operation_type = "DEPARTMENT_CREATE"
                    elif old_parent_id is not None and normalized_parent_id is None:

                        def plan_builder(handler, context):
                            return handler.build_archived_plan(
                                context=context,
                                parent_id=old_parent_id,
                            )

                        operation_type = "DEPARTMENT_PARENT_REMOVE"
                    else:

                        def plan_builder(handler, context):
                            return handler.build_moved_plan(
                                context=context,
                                old_parent_id=int(old_parent_id),
                                new_parent_id=int(normalized_parent_id),
                            )

                        operation_type = "DEPARTMENT_MOVE"
                    projection = await _prepare_department_projection(
                        department=department,
                        login_user=SimpleNamespace(user_id=operator_id),
                        operation_type=operation_type,
                        operation_facts=(
                            old_parent_id,
                            normalized_parent_id,
                            source,
                            external_id,
                        ),
                        plan_builder=plan_builder,
                    )
                    await _bind_department_projection(session, projection)

                if topology_changed:
                    from bisheng.user.application.policy_bindings import (
                        affected_policy_users,
                        retire_invalid_policy_bindings,
                    )

                    affected = set(before_users) | set(
                        await affected_policy_users(session=session, subtree_path=department.path)
                    )
                    await retire_invalid_policy_bindings(
                        affected, session=session, derive_primary_home=True, operator_id=operator_id
                    )
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None and topology_changed:
            await DepartmentChangeHandler.execute_async(
                DepartmentChangeHandler.on_reparented(
                    int(department.id),
                    old_parent_id,
                    normalized_parent_id,
                )
            )
        return department

    @classmethod
    async def aarchive_synced_department(
        cls,
        *,
        department_id: int,
        last_sync_ts: int,
        operator_id: int = 0,
    ) -> Department | None:
        """Commit an SSO archive and removal of its parent edge atomically."""

        projection = None
        business_committed = False
        topology_changed = False
        old_parent_id: int | None = None
        department: Department | None = None
        try:
            async with get_async_db_session() as session:
                statement = select(Department).where(Department.id == department_id).with_for_update()
                department = (await session.exec(statement)).first()
                if department is None:
                    return None
                if department.status == "active" and int(department.is_deleted or 0) == 0:
                    old_parent_id = int(department.parent_id) if department.parent_id else None
                topology_changed = old_parent_id is not None
                if topology_changed:
                    projection = await _prepare_department_projection(
                        department=department,
                        login_user=SimpleNamespace(user_id=operator_id),
                        operation_type="DEPARTMENT_ARCHIVE",
                        operation_facts=(
                            old_parent_id,
                            last_sync_ts,
                        ),
                        plan_builder=lambda handler, context: handler.build_archived_plan(
                            context=context,
                            parent_id=int(old_parent_id),
                        ),
                    )

                department.status = "archived"
                department.is_deleted = 1
                department.last_sync_ts = last_sync_ts
                session.add(department)
                await session.flush()
                await _bind_department_projection(session, projection)
                from bisheng.user.application.policy_bindings import (
                    affected_policy_users,
                    retire_invalid_policy_bindings,
                )

                affected = await affected_policy_users(session=session, subtree_path=department.path)
                await retire_invalid_policy_bindings(
                    affected, session=session, derive_primary_home=True, operator_id=operator_id
                )
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None and topology_changed:
            await DepartmentChangeHandler.execute_async(
                DepartmentChangeHandler.on_reparented(
                    department_id,
                    old_parent_id,
                    None,
                )
            )
        return department

    @classmethod
    async def areconcile_parent_change(
        cls,
        *,
        department_id: int,
        old_parent_id: int | None,
        new_parent_id: int | None,
        operator_id: int = 0,
    ) -> bool:
        old_parent_id = int(old_parent_id) if old_parent_id else None
        new_parent_id = int(new_parent_id) if new_parent_id else None
        if old_parent_id == new_parent_id:
            return False
        if old_parent_id is None and new_parent_id is None:
            return False

        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                department = (await session.exec(select(Department).where(Department.id == department_id))).first()
                if department is None:
                    raise DepartmentNotFoundError()
                if new_parent_id is not None and int(department.parent_id or 0) != new_parent_id:
                    raise PermissionInvalidResourceError(msg=("Department parent changed before permission projection"))

                if old_parent_id is None:

                    def plan_builder(handler, context):
                        return handler.build_created_plan(
                            context=context,
                            parent_id=int(new_parent_id),
                        )

                    operation_type = "DEPARTMENT_CREATE"
                elif new_parent_id is None:

                    def plan_builder(handler, context):
                        return handler.build_archived_plan(
                            context=context,
                            parent_id=int(old_parent_id),
                        )

                    operation_type = "DEPARTMENT_ARCHIVE"
                else:

                    def plan_builder(handler, context):
                        return handler.build_moved_plan(
                            context=context,
                            old_parent_id=int(old_parent_id),
                            new_parent_id=int(new_parent_id),
                        )

                    operation_type = "DEPARTMENT_MOVE"

                projection = await _prepare_department_projection(
                    department=department,
                    login_user=SimpleNamespace(user_id=operator_id),
                    operation_type=operation_type,
                    operation_facts=(
                        old_parent_id,
                        new_parent_id,
                    ),
                    plan_builder=plan_builder,
                )
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            await DepartmentChangeHandler.execute_async(
                DepartmentChangeHandler.on_reparented(
                    department_id,
                    old_parent_id,
                    new_parent_id,
                )
            )
        return True


class DepartmentService:
    @classmethod
    async def acreate_department(
        cls,
        data: DepartmentCreate,
        login_user,
    ) -> Department:
        await _check_permission(login_user, dept_internal_id=data.parent_id)

        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                # Validate parent exists and is active
                parent = (await session.exec(select(Department).where(Department.id == data.parent_id))).first()
                if not parent or parent.status != "active":
                    raise DepartmentNotFoundError(msg="Parent department not found")

                # Check name duplicate at same level
                dup = (
                    await session.exec(
                        select(Department).where(
                            Department.parent_id == data.parent_id,
                            Department.name == data.name,
                            Department.status == "active",
                        )
                    )
                ).first()
                if dup:
                    raise DepartmentNameDuplicateError()

                # Generate dept_id with retry (3 attempts + 1 fallback).
                dept_id = None
                for _ in range(3):
                    candidate = generate_dept_id(_get_dept_id_prefix())
                    existing = (await session.exec(select(Department).where(Department.dept_id == candidate))).first()
                    if not existing:
                        dept_id = candidate
                        break
                if dept_id is None:
                    dept_id = f"BS@{secrets.token_hex(6)}"

                # INSERT department
                dept = Department(
                    dept_id=dept_id,
                    name=data.name,
                    parent_id=data.parent_id,
                    tenant_id=getattr(parent, "tenant_id", None),
                    sort_order=data.sort_order,
                    default_role_ids=data.default_role_ids,
                    source="local",
                    external_id=dept_id,
                    status="active",
                    create_user=login_user.user_id,
                )
                session.add(dept)
                await session.flush()
                await session.refresh(dept)

                # UPDATE path (two-phase: need auto_increment id first)
                dept.path = f"{parent.path}{dept.id}/"
                session.add(dept)
                projection = await _prepare_department_projection(
                    department=dept,
                    login_user=login_user,
                    operation_type="DEPARTMENT_CREATE",
                    operation_facts=(parent.id,),
                    plan_builder=lambda handler, context: handler.build_created_plan(
                        context=context,
                        parent_id=int(parent.id),
                    ),
                )
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
                await session.refresh(dept)
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            ops = DepartmentChangeHandler.on_created(dept.id, parent.id)
            await DepartmentChangeHandler.execute_async(ops)

        # Set initial admins if provided
        if data.admin_user_ids:
            ops = DepartmentChangeHandler.on_admin_set(dept.id, data.admin_user_ids)
            await DepartmentChangeHandler.execute_async(ops)
            for uid in data.admin_user_ids:
                await DepartmentAdminGrantDao.aupsert(
                    int(uid),
                    int(dept.id),
                    DEPARTMENT_ADMIN_GRANT_SOURCE_MANUAL,
                )

        _audit_department(
            login_user,
            EventType.CREATE_DEPARTMENT.value,
            object_id=str(dept.id),
            object_name=dept.name,
            note=f"部门={dept.name}；上级={data.parent_id}；结果=成功",
        )
        return dept

    @classmethod
    async def aget_tree(cls, login_user) -> list[DepartmentTreeNode]:
        # System admin → full tree. Otherwise return the union of
        # dept-admin subtrees and tenant-admin mount subtree (PRD §4.5).
        # Both flags are queried independently so a user who is both
        # gets the union, not just the first hit.
        # F038: scope computed via the shared helper so the lazy children/search
        # endpoints can't drift from the tree's visibility (see _aget_user_scope).
        is_sys_admin, admin_paths = await _aget_user_scope(login_user)

        async with get_async_db_session() as session:
            # Get all departments (including archived) for current tenant
            result = await session.exec(select(Department).where(Department.status.in_(["active", "archived"])))
            depts = result.all()

            if not depts:
                return []

            # Subtree filter for non-sys-admin: union of dept-admin subtrees
            # and the tenant-admin mount subtree (Child Admin per PRD §4.5).
            if not is_sys_admin and admin_paths:
                depts = [d for d in depts if _path_in_scope(d.path, False, admin_paths)]
                if not depts:
                    return []

        # F027 AC-13: per-node user-count field removed from the tree response.
        # The previous batched ``COUNT(UserDepartment.id) GROUP BY department_id``
        # query is gone; the single-dept GET still populates the count (AC-15).

        # Build tree in memory
        nodes = {}
        for d in depts:
            nodes[d.id] = DepartmentTreeNode(
                id=d.id,
                dept_id=d.dept_id,
                external_id=getattr(d, "external_id", None),
                name=d.name,
                parent_id=d.parent_id,
                path=d.path,
                sort_order=d.sort_order,
                source=d.source,
                status=d.status,
                is_tenant_root=bool(getattr(d, "is_tenant_root", 0)),
                mounted_tenant_id=getattr(d, "mounted_tenant_id", None),
                children=[],
            )

        roots = []
        for node in nodes.values():
            if node.parent_id is not None and node.parent_id in nodes:
                nodes[node.parent_id].children.append(node)
            else:
                roots.append(node)

        # Sort children by sort_order
        def _sort(node_list: list[DepartmentTreeNode]):
            node_list.sort(key=lambda n: n.sort_order)
            for n in node_list:
                _sort(n.children)

        _sort(roots)
        return roots

    @classmethod
    async def aget_children_layer(
        cls, login_user, parent_id: int | None = None, include_archived: bool = False
    ) -> list[dict]:
        """F038: ONE visible layer of the tree (lazy load).

        - ``parent_id is None`` → root layer: system admin gets the tenant root(s)
          (``parent_id IS NULL``); a dept/tenant admin gets their topmost admin
          departments (AC-12), i.e. the scope roots themselves.
        - ``parent_id`` given → that node's direct children, after a scope check
          that raises :class:`DepartmentPermissionDeniedError` (or
          :class:`DepartmentNotFoundError` for sys-admin on a missing node)
          WITHOUT leaking out-of-scope existence/name (AC-15).

        Each node carries ``has_children`` from one batched existence query (no
        N+1). Returns plain dicts (decision 7).
        """
        is_sys_admin, admin_paths = await _aget_user_scope(login_user)

        if parent_id is None:
            if is_sys_admin:
                depts = await DepartmentDao.aget_children(None, include_archived=include_archived)
            else:
                topmost_ids = [ids[-1] for p in _topmost_paths(admin_paths) if (ids := _parse_path_ids(p))]
                depts = await DepartmentDao.aget_by_ids(topmost_ids)
                # The directory root is loaded by id, so it skips the child-layer
                # status clause. An archived root would otherwise stay selectable.
                depts = [dept for dept in depts if _layer_status_visible(dept.status, include_archived)]
                depts = sorted(depts, key=lambda d: (d.sort_order, d.id))
        else:
            parent = await DepartmentDao.aget_by_id(parent_id)
            if parent is None:
                if is_sys_admin:
                    raise DepartmentNotFoundError()
                raise DepartmentPermissionDeniedError()
            if not _path_in_scope(parent.path, is_sys_admin, admin_paths):
                raise DepartmentPermissionDeniedError()
            depts = await DepartmentDao.aget_children(parent_id, include_archived=include_archived)

        depts = [d for d in depts if _path_in_scope(d.path, is_sys_admin, admin_paths)]
        if not depts:
            return []
        existence = await _directory_children_existence([d.id for d in depts], include_archived=include_archived)
        return [_dept_node_dict(d, has_children=d.id in existence) for d in depts]

    @classmethod
    async def asearch_tree(cls, login_user, keyword: str, limit: int = 50, include_archived: bool = False) -> dict:
        """F038: server-side name search → pruned tree (matches + their in-scope
        ancestors), so the frontend can expand/locate without loading the whole
        tree (decision 4).

        Blank/whitespace keyword returns empty WITHOUT a query (AC-08). Ancestors
        are clamped to the user's scope so names above it never leak (AC-13 /
        gotcha 4). ``truncated`` is set when matches exceed ``limit``.
        """
        is_sys_admin, admin_paths = await _aget_user_scope(login_user)
        try:
            kw = normalize_keyword(keyword or "")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not kw:
            return {"roots": [], "total_matches": 0, "truncated": False}
        # Non-sys-admin with an EMPTY visible scope sees nothing — return empty
        # WITHOUT a query (mirrors aget_children_layer's root layer). Otherwise the
        # empty ``admin_paths`` would degrade to an UNSCOPED ``name LIKE`` (the DAO
        # treats ``[]`` like ``None``), and although _abuild_pruned_forest then drops
        # every out-of-scope row, ``total_matches`` would still leak a tenant-wide
        # match count.
        if not is_sys_admin and not admin_paths:
            return {"roots": [], "total_matches": 0, "truncated": False}
        limit = max(1, min(limit, 200))
        path_prefixes = None if is_sys_admin else list(admin_paths)
        matched = await ManagementSearchRepository.department_matches(
            kw, path_prefixes=path_prefixes, limit=limit + 1, include_archived=include_archived
        )
        truncated = len(matched) > limit
        matched = matched[:limit]
        matched_ids = {d.id for d in matched}
        roots = await cls._abuild_pruned_forest(matched, matched_ids, is_sys_admin, admin_paths, include_archived)
        return {"roots": roots, "total_matches": len(matched), "truncated": truncated}

    @classmethod
    async def aget_path_tree(cls, login_user, dept_id: int, include_archived: bool = False) -> dict:
        """F038: locate/reveal — pruned tree from the (in-scope) root down to
        ``dept_id`` (internal id), for echoing a deep selected value. Missing or
        out-of-scope target raises :class:`DepartmentPermissionDeniedError`
        without leaking (AC-15); sys-admin gets NotFound on a truly missing id.
        """
        is_sys_admin, admin_paths = await _aget_user_scope(login_user)
        target = await DepartmentDao.aget_by_id(dept_id)
        if target is None or not _path_in_scope(target.path, is_sys_admin, admin_paths):
            if is_sys_admin and target is None:
                raise DepartmentNotFoundError()
            raise DepartmentPermissionDeniedError()
        roots = await cls._abuild_pruned_forest([target], {target.id}, is_sys_admin, admin_paths, include_archived)
        return {"roots": roots, "total_matches": 1, "truncated": False}

    @classmethod
    async def abuild_forest_within_subtree(
        cls,
        seeds,
        matched_ids: set[int],
        *,
        confined_to_path: str | None = None,
        include_archived: bool = False,
    ) -> list[dict]:
        """The same pruned-forest assembly, for a caller whose scope is a
        department subtree rather than an administrator's scope.

        The grant-subject pickers (F048) ask "who may be granted this resource",
        so their visibility is the resource's own department binding — not who
        the caller administers. ``confined_to_path=None`` means the whole tenant.
        """

        return await cls._abuild_pruned_forest(
            seeds,
            matched_ids,
            confined_to_path is None,
            {confined_to_path} if confined_to_path else set(),
            include_archived,
        )

    @classmethod
    async def _abuild_pruned_forest(
        cls, seeds, matched_ids: set[int], is_sys_admin: bool, admin_paths: set[str], include_archived: bool
    ) -> list[dict]:
        """Assemble the minimal forest containing ``seeds`` and their ancestors,
        clamped to the visible scope; ``matched_ids`` get ``matched=True``.

        ``has_children`` reflects REAL child existence (one batched query), so a
        node on the pruned path still shows an expand affordance to load its full
        child layer beyond what the search surfaced. F038 decisions 4 & 5.
        """
        if not seeds:
            return []
        # Every id on each seed→root chain (the path already lists ancestors+self).
        needed: set[int] = set()
        for d in seeds:
            needed.update(_parse_path_ids(d.path))
        depts = await DepartmentDao.aget_by_ids(list(needed))
        # Path ancestors are loaded by id. An archived ancestor must not become a
        # selectable row when the caller asked for active departments only.
        depts = [dept for dept in depts if _layer_status_visible(dept.status, include_archived)]
        # Clamp to scope: ancestors above the admin boundary are dropped (no leak).
        visible = [d for d in depts if _path_in_scope(d.path, is_sys_admin, admin_paths)]
        if not visible:
            return []
        existence = await _directory_children_existence([d.id for d in visible], include_archived=include_archived)
        nodes = {d.id: _dept_node_dict(d, has_children=d.id in existence, matched=d.id in matched_ids) for d in visible}
        roots: list[dict] = []
        for d in visible:
            parent_node = nodes.get(d.parent_id) if d.parent_id is not None else None
            if parent_node is not None:
                parent_node["children"].append(nodes[d.id])
            else:
                roots.append(nodes[d.id])

        def _sort(layer: list[dict]):
            layer.sort(key=lambda n: (n["sort_order"], n["id"]))
            for n in layer:
                _sort(n["children"])

        _sort(roots)
        return roots

    @classmethod
    async def aget_department(cls, dept_id: str, login_user) -> dict:
        async with get_async_db_session() as session:
            dept = await _get_dept_or_raise(session, dept_id)

            count_result = await session.exec(
                select(func.count(UserDepartment.id)).where(
                    UserDepartment.department_id == dept.id,
                )
            )
            member_count = count_result.one()

        await _check_permission(login_user, dept_internal_id=dept.id)

        data = dept.model_dump()
        data["member_count"] = member_count
        return data

    @classmethod
    async def aupdate_department(
        cls,
        dept_id: str,
        data: DepartmentUpdate,
        login_user,
    ) -> Department:
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)

            if dept.status == "archived":
                raise DepartmentArchivedReadonlyError()

            # Source-readonly check
            if dept.source != "local" and data.name is not None:
                raise DepartmentSourceReadonlyError()

            # Name duplicate check
            if data.name is not None:
                dup = (
                    await session.exec(
                        select(Department).where(
                            Department.parent_id == dept.parent_id,
                            Department.name == data.name,
                            Department.status == "active",
                            Department.id != dept.id,
                        )
                    )
                ).first()
                if dup:
                    raise DepartmentNameDuplicateError()

            old_default_roles = list(dept.default_role_ids or [])
            old_name = dept.name
            # Apply updates (only non-None fields)
            if data.name is not None:
                dept.name = data.name
            if data.sort_order is not None:
                dept.sort_order = data.sort_order
            if data.default_role_ids is not None:
                dept.default_role_ids = data.default_role_ids

            session.add(dept)
            await session.commit()
            await session.refresh(dept)

        if data.admin_user_ids is not None:
            await cls.aset_admins(dept_id, list(data.admin_user_ids), login_user)

        if data.apply_default_roles_to_existing_members:
            raw_grant = (
                list(data.default_role_ids) if data.default_role_ids is not None else list(dept.default_role_ids or [])
            )
            role_ids_for_grant = [int(x) for x in raw_grant if x is not None]
            async with get_async_db_session() as session:
                member_rows = await session.exec(
                    select(UserDepartment.user_id).where(
                        UserDepartment.department_id == dept.id,
                    ),
                )
                member_user_ids = [int(x) for x in member_rows.all()]
            await cls._grant_default_roles_to_users(
                dept_id,
                member_user_ids,
                role_ids_for_grant,
                login_user,
            )

        if data.default_role_ids is not None or data.apply_default_roles_to_existing_members:
            _audit_department(
                login_user,
                "update_dept_default_role",
                object_id=str(dept.id),
                object_name=dept.name,
                note=(
                    f"原角色={old_default_roles}；新角色={list(dept.default_role_ids or [])}；"
                    f"应用存量={'是' if data.apply_default_roles_to_existing_members else '否'}；"
                    f"影响人数={len(member_user_ids) if data.apply_default_roles_to_existing_members else 0}；结果=成功"
                ),
            )

        # Default roles and admins already write their own events; record only the basic fields here.
        changed = [k for k in ("name", "sort_order") if getattr(data, k) is not None]
        if changed:
            rename = f"原名称={old_name}；" if old_name != dept.name else ""
            _audit_department(
                login_user,
                EventType.UPDATE_DEPARTMENT.value,
                object_id=str(dept.id),
                object_name=dept.name,
                note=f"部门={dept.name}；{rename}修改项={changed}；结果=成功",
            )
        return dept

    @classmethod
    async def adelete_department(cls, dept_id: str, login_user) -> None:
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(
                    session,
                    dept_id,
                    login_user,
                )
                if dept.dept_id == "BS@guest":
                    raise DepartmentPermissionDeniedError(msg="Guest department cannot be deleted")

                await _ensure_department_can_archive(session, dept)

                parent_id = dept.parent_id
                if parent_id is not None:
                    projection = await _prepare_department_projection(
                        department=dept,
                        login_user=login_user,
                        operation_type="DEPARTMENT_ARCHIVE",
                        operation_facts=(parent_id,),
                        plan_builder=lambda handler, context: handler.build_archived_plan(
                            context=context,
                            parent_id=int(parent_id),
                        ),
                    )
                dept.status = "archived"
                session.add(dept)
                await _bind_department_projection(session, projection)
                from bisheng.user.application.policy_bindings import (
                    affected_policy_users,
                    retire_invalid_policy_bindings,
                )

                affected = await affected_policy_users(session=session, subtree_path=dept.path)
                await retire_invalid_policy_bindings(
                    affected, session=session, derive_primary_home=True, operator_id=login_user.user_id
                )
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None and parent_id is not None:
            ops = DepartmentChangeHandler.on_archived(dept.id, parent_id)
            await DepartmentChangeHandler.execute_async(ops)

        # Notify Gateway to clean up traffic control rules
        import json

        from bisheng.core.cache.redis_manager import get_redis_client_sync

        try:
            redis_client = get_redis_client_sync()
            msg = json.dumps({"id": dept.id})
            redis_client.rpush("delete_department", msg, expiration=86400)
            redis_client.publish("delete_department", msg)
        except Exception:
            logger.warning("Failed to publish delete_department event for dept %s", dept.id)

        _audit_department(
            login_user,
            EventType.DELETE_DEPARTMENT.value,
            object_id=str(dept.id),
            object_name=dept.name,
            note=f"部门={dept.name}；结果=成功",
        )

    @classmethod
    async def apurge_department(cls, dept_id: str, login_user) -> None:
        """Permanently delete an archived department and clean up all references."""
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            if dept.dept_id == "BS@guest":
                raise DepartmentPermissionDeniedError(msg="Guest department cannot be deleted")

            if dept.status != "archived":
                raise DepartmentNotArchivedError()

            await _ensure_department_can_purge(session, dept)

            dept_internal_id = dept.id

            member_user_ids: list[int] = []

            # Delete department-scoped roles and their user_role bindings
            from bisheng.database.models.role import Role
            from bisheng.user.domain.models.user_role import UserRole

            scoped_role_ids = (await session.exec(select(Role.id).where(Role.department_id == dept_internal_id))).all()
            if scoped_role_ids:
                await session.exec(delete(UserRole).where(UserRole.role_id.in_(scoped_role_ids)))
                await session.exec(delete(Role).where(Role.department_id == dept_internal_id))

            # Physical delete
            await session.delete(dept)
            await session.commit()

        # Collect direct department admins through the permission application.
        admin_user_ids: list[int] = []
        try:
            from bisheng.permission.application import PermissionObject, get_permission_relation_api

            permissions = await get_permission_relation_api()
            admin_ids = await permissions.list_subject_ids(
                resource=PermissionObject("department", str(dept_internal_id)),
                relation="admin",
                subject_type="user",
            )
            admin_user_ids = [int(user_id) for user_id in admin_ids if user_id.isdigit()]
        except Exception:
            logger.warning("Permission lookup failed during purge of department %s", dept_id)

        # Clean up OpenFGA tuples
        ops = DepartmentChangeHandler.on_purged(dept_internal_id, member_user_ids, admin_user_ids)
        await DepartmentChangeHandler.execute_async(ops)
        _audit_department(
            login_user,
            EventType.PURGE_DEPARTMENT.value,
            object_id=str(dept_internal_id),
            object_name=dept.name,
            note=f"部门={dept.name}；结果=成功",
        )

    @classmethod
    async def arestore_department(cls, dept_id: str, login_user) -> None:
        """Restore an archived department to active status."""
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(
                    session,
                    dept_id,
                    login_user,
                )
                if dept.status != "archived":
                    raise DepartmentNotArchivedError(msg="Only archived departments can be restored")

                parent_id = dept.parent_id
                if parent_id is not None:
                    parent = (await session.exec(select(Department).where(Department.id == parent_id))).first()
                    if parent and parent.status == "archived":
                        raise DepartmentParentArchivedError()
                    projection = await _prepare_department_projection(
                        department=dept,
                        login_user=login_user,
                        operation_type="DEPARTMENT_RESTORE",
                        operation_facts=(parent_id,),
                        plan_builder=lambda handler, context: handler.build_restored_plan(
                            context=context,
                            parent_id=int(parent_id),
                        ),
                    )

                dept.status = "active"
                session.add(dept)
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None and parent_id is not None:
            ops = DepartmentChangeHandler.on_created(dept.id, parent_id)
            await DepartmentChangeHandler.execute_async(ops)
        _audit_department(
            login_user,
            EventType.RESTORE_DEPARTMENT.value,
            object_id=str(dept.id),
            object_name=dept.name,
            note=f"部门={dept.name}；结果=成功",
        )

    @classmethod
    async def amove_department(
        cls,
        dept_id: str,
        data: DepartmentMoveRequest,
        login_user,
    ) -> Department:
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(
                    session,
                    dept_id,
                    login_user,
                )

                DirectoryRepository.require_subtree(dept.path)

                # Load new parent
                new_parent = (await session.exec(select(Department).where(Department.id == data.new_parent_id))).first()
                if not new_parent or new_parent.status != "active":
                    raise DepartmentNotFoundError(msg="New parent department not found")

                if not await cls._department_in_admin_writable_scope(login_user, new_parent):
                    raise DepartmentPermissionDeniedError()

                # Circular detection: can't move to self or own subtree.
                if data.new_parent_id == dept.id:
                    raise DepartmentCircularMoveError()
                if new_parent.path.startswith(dept.path):
                    raise DepartmentCircularMoveError()

                # INV-T1: reject moves under another mount point.
                await DepartmentDao.aassert_reparent_legal(
                    dept.id,
                    new_parent.id,
                )

                old_parent_id = dept.parent_id
                if old_parent_id is None:
                    raise DepartmentPermissionDeniedError(msg="Root department cannot be moved")
                from bisheng.user.application.policy_bindings import (
                    affected_policy_users,
                    retire_invalid_policy_bindings,
                )

                before_users = await affected_policy_users(session=session, subtree_path=dept.path)
                await retire_invalid_policy_bindings(
                    before_users, session=session, derive_primary_home=True, operator_id=login_user.user_id
                )
                old_path = dept.path
                new_path = f"{new_parent.path}{dept.id}/"
                projection = await _prepare_department_projection(
                    department=dept,
                    login_user=login_user,
                    operation_type="DEPARTMENT_MOVE",
                    operation_facts=(
                        old_parent_id,
                        data.new_parent_id,
                    ),
                    plan_builder=lambda handler, context: handler.build_moved_plan(
                        context=context,
                        old_parent_id=int(old_parent_id),
                        new_parent_id=int(data.new_parent_id),
                    ),
                )

                # Batch update subtree paths.
                await session.execute(
                    update(Department)
                    .where(Department.path.like(f"{old_path}%"), Department.tenant_id == dept.tenant_id)
                    .values(
                        path=func.replace(
                            Department.path,
                            old_path,
                            new_path,
                        )
                    )
                )

                dept.parent_id = data.new_parent_id
                dept.path = new_path
                session.add(dept)
                await _bind_department_projection(session, projection)
                from bisheng.user.application.policy_bindings import (
                    affected_policy_users,
                    retire_invalid_policy_bindings,
                )

                affected = await affected_policy_users(session=session, subtree_path=new_path)
                await retire_invalid_policy_bindings(
                    affected, session=session, derive_primary_home=True, operator_id=login_user.user_id
                )
                await session.commit()
                business_committed = True
                await session.refresh(dept)
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            ops = DepartmentChangeHandler.on_moved(
                dept.id,
                old_parent_id,
                data.new_parent_id,
            )
            await DepartmentChangeHandler.execute_async(ops)

        # Re-derive user_tenant for primary users under the moved subtree —
        # crossing into a different parent's subtree may change the resolved
        # leaf tenant (a different mount point upstream). Same-parent reorder
        # never changes the leaf, so we skip it. Best-effort: a sync hiccup
        # must not roll back the move that already committed; login-time
        # lazy sync will pick up missed users on their next login.
        if old_parent_id != data.new_parent_id:
            try:
                from bisheng.tenant.domain.constants import UserTenantSyncTrigger
                from bisheng.tenant.domain.services.user_tenant_sync_service import (
                    UserTenantSyncService,
                )

                sync_result = await UserTenantSyncService.sync_subtree_primary_users(
                    dept_path=dept.path,
                    trigger=UserTenantSyncTrigger.DEPT_MOVED,
                )
                from bisheng.tenant.application.sync_result import assert_subtree_sync_complete

                assert_subtree_sync_complete(sync_result)
            except Exception:
                logger.exception("Department move committed; user tenant synchronization incomplete")
                raise

        _audit_department(
            login_user,
            "move_department",
            object_id=str(dept.id),
            object_name=dept.name,
            note=f"被移动部门={dept.name}；原上级={old_parent_id}；目标上级={data.new_parent_id}；结果=成功",
        )
        return dept

    @classmethod
    async def acreate_root_department(
        cls,
        tenant_id: int,
        name: str = "默认组织",
    ) -> Department:
        """Create the root department for a tenant.

        Uses bypass_tenant_filter() since this operates on a specific tenant_id.
        Called by init_data (F002) and tenant creation flow (F012).
        """
        from bisheng.core.context.tenant import bypass_tenant_filter
        from bisheng.database.models.tenant import Tenant

        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                # Check if root already exists
                existing = (
                    await session.exec(
                        select(Department).where(
                            Department.parent_id.is_(None),
                            Department.tenant_id == tenant_id,
                            Department.status == "active",
                        )
                    )
                ).first()
                if existing:
                    raise DepartmentRootExistsError()

                # Generate dept_id for root
                dept_id = generate_dept_id(_get_dept_id_prefix())

                dept = Department(
                    dept_id=dept_id,
                    name=name,
                    parent_id=None,
                    tenant_id=tenant_id,
                    path="",
                    source="local",
                    external_id=dept_id,
                    status="active",
                )
                session.add(dept)
                await session.flush()
                await session.refresh(dept)

                # Set path to /{id}/
                dept.path = f"/{dept.id}/"
                session.add(dept)

                # Update tenant.root_dept_id
                tenant = (await session.exec(select(Tenant).where(Tenant.id == tenant_id))).first()
                if tenant:
                    tenant.root_dept_id = dept.id
                    session.add(tenant)

                await session.commit()
                await session.refresh(dept)

        return dept

    @classmethod
    async def _grant_default_roles_to_users(
        cls,
        dept_id: str,
        user_ids: list[int],
        default_role_ids: list[int],
        login_user,
    ) -> None:
        """Grant department default roles to users (assignable domain, skip AdminRole, idempotent)."""
        if not default_role_ids or not user_ids:
            return
        from bisheng.department.application.business_scope import membership_policy_facts
        from bisheng.user.application.policy_bindings import grant_policy_bindings, read_policy_subject

        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)
        eligible = []
        for uid in sorted(set(user_ids)):
            subject = await read_policy_subject(uid)
            if await membership_policy_facts(int(dept.id), subject.home_tenant_id) is not None:
                eligible.append(subject)
        if not eligible:
            return
        allowed_ids = {row["id"] for row in await cls.aget_assignable_roles(dept_id, login_user)}
        picked = set(default_role_ids) & allowed_ids
        for subject in eligible:
            await grant_policy_bindings(subject.user_id, subject.home_tenant_id, picked, operator_id=login_user.user_id)

    @classmethod
    async def aadd_members(
        cls,
        dept_id: str,
        data: DepartmentMemberAdd,
        login_user,
    ) -> None:
        default_role_ids_snapshot: list[int] = []
        new_member_ids: list[int] = []
        is_primary_add = int(data.is_primary or 0) == 1
        projection = None
        resumed_projection = False
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(
                    session,
                    dept_id,
                    login_user,
                )
                if dept.status == "archived":
                    raise DepartmentArchivedReadonlyError()
                resumed_projection = await _resume_department_projection_if_needed(
                    dept,
                )
                if is_primary_add:
                    from bisheng.department.application.business_scope import department_policy_facts
                    from bisheng.user.application.policy_bindings import read_policy_subject

                    target_facts = await department_policy_facts(int(dept.id))
                    if not login_user.is_admin():
                        for uid in data.user_ids:
                            subject = await read_policy_subject(uid)
                            primary = next((row for row in subject.memberships if row.is_primary), None)
                            if primary is not None:
                                if not await _can_access_dept(login_user, primary.department_id):
                                    raise DepartmentPermissionDeniedError()
                            elif subject.home_tenant_id != target_facts.business_tenant_id:
                                raise DepartmentPermissionDeniedError()
                raw_defaults = dept.default_role_ids or []
                default_role_ids_snapshot = [int(x) for x in raw_defaults if x is not None]

                # Batch check for existing members (single query instead of N).
                existing_result = await session.exec(
                    select(UserDepartment.user_id).where(
                        UserDepartment.user_id.in_(data.user_ids),
                        UserDepartment.department_id == dept.id,
                    )
                )
                existing_ids = existing_result.all()
                new_member_ids = sorted(set(data.user_ids) - set(existing_ids))
                if existing_ids:
                    if not (resumed_projection and set(existing_ids) == set(data.user_ids)):
                        raise DepartmentMemberExistsError(
                            msg=(f"Users {existing_ids} are already members of this department"),
                        )

                if not is_primary_add and not existing_ids:
                    from bisheng.user.application.policy_bindings import retire_invalid_policy_bindings

                    await retire_invalid_policy_bindings(
                        data.user_ids, session=session, derive_primary_home=True, operator_id=login_user.user_id
                    )
                    projection = await _prepare_department_projection(
                        department=dept,
                        login_user=login_user,
                        operation_type="DEPARTMENT_MEMBERS_ADD",
                        operation_facts=tuple(sorted(set(data.user_ids))),
                        plan_builder=lambda handler, context: handler.build_members_added_plan(
                            context=context,
                            user_ids=tuple(data.user_ids),
                        ),
                    )
                    # Secondary add: bulk insert + one atomic FGA dispatch.
                    for uid in data.user_ids:
                        session.add(
                            UserDepartment(
                                user_id=uid,
                                department_id=dept.id,
                                is_primary=0,
                                source="local",
                            )
                        )
                    await _bind_department_projection(
                        session,
                        projection,
                    )
                    await session.commit()
                    business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        if is_primary_add:
            # F012: setting is_primary=1 is a primary-department change. Route
            # per uid through the canonical service so the user's existing
            # primary is demoted (avoid dual-primary state) and
            # ``UserTenantSyncService.sync_user`` follows the leaf-tenant
            # swap. ``TenantRelocateBlockedError`` propagates to the API
            # layer for 409 translation when the user owns resources under
            # the old tenant and ``enforce_transfer_before_relocate`` is on.
            from bisheng.user.domain.services.user_department_service import (
                UserDepartmentService,
            )

            for uid in data.user_ids:
                await UserDepartmentService.change_primary_department(
                    int(uid),
                    int(dept.id),
                    operator_id=int(login_user.user_id),
                )
        else:
            await _execute_department_projection(projection)
            if projection is None and not resumed_projection:
                ops = DepartmentChangeHandler.on_members_added(
                    dept.id,
                    data.user_ids,
                )
                await DepartmentChangeHandler.execute_async(ops)

        # 部门「默认角色」：加入本部门后自动授予（可分配域内、且用户尚未拥有）
        await cls._grant_default_roles_to_users(
            dept_id,
            new_member_ids,
            default_role_ids_snapshot,
            login_user,
        )
        from bisheng.user.domain.models.user import UserDao

        users = await UserDao.aget_user_by_ids(list(data.user_ids)) or []
        names = {int(u.user_id): u.user_name for u in users}
        for uid in data.user_ids:
            _audit_department(
                login_user,
                EventType.ADD_DEPT_MEMBER.value,
                object_id=str(uid),
                object_name=names.get(int(uid), ""),
                object_type="user_conf",
                note=f"部门={dept.name}；主部门={'是' if is_primary_add else '否'}；结果=成功",
            )

    @classmethod
    async def aremove_member(
        cls,
        dept_id: str,
        user_id: int,
        login_user,
    ) -> None:
        projection = None
        resumed_projection = False
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(
                    session,
                    dept_id,
                    login_user,
                )
                if dept.status == "archived":
                    raise DepartmentArchivedReadonlyError()
                resumed_projection = await _resume_department_projection_if_needed(
                    dept,
                )

                ud = (
                    await session.exec(
                        select(UserDepartment).where(
                            UserDepartment.user_id == user_id,
                            UserDepartment.department_id == dept.id,
                        )
                    )
                ).first()
                if not ud and not resumed_projection:
                    raise DepartmentMemberNotFoundError()

                if ud is not None:
                    projection = await _prepare_department_projection(
                        department=dept,
                        login_user=login_user,
                        operation_type="DEPARTMENT_MEMBER_REMOVE",
                        operation_facts=(user_id,),
                        plan_builder=lambda handler, context: handler.build_member_removed_plan(
                            context=context,
                            user_id=int(user_id),
                        ),
                    )
                    await session.delete(ud)
                    from bisheng.user.application.policy_bindings import retire_invalid_policy_bindings

                    await retire_invalid_policy_bindings(
                        [user_id], session=session, derive_primary_home=True, operator_id=login_user.user_id
                    )
                    await _bind_department_projection(session, projection)
                    await session.commit()
                    business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None and not resumed_projection:
            ops = DepartmentChangeHandler.on_member_removed(
                dept.id,
                user_id,
            )
        else:
            ops = []
        ops += DepartmentChangeHandler.on_admin_removed(
            dept.id,
            [user_id],
        )
        await DepartmentChangeHandler.execute_async(ops)
        await DepartmentAdminGrantDao.adelete(user_id, int(dept.id))
        from bisheng.knowledge.domain.services.department_knowledge_space_service import (
            DepartmentKnowledgeSpaceService,
        )

        await DepartmentKnowledgeSpaceService.sync_department_admin_memberships(
            request=None,
            login_user=login_user,
            department_id=dept.id,
            added_user_ids=[],
            removed_user_ids=[user_id],
        )
        from bisheng.user.domain.models.user import UserDao

        user = await UserDao.aget_user(user_id)
        _audit_department(
            login_user,
            EventType.REMOVE_DEPT_MEMBER.value,
            object_id=str(user_id),
            object_name=user.user_name if user else "",
            object_type="user_conf",
            note=f"部门={dept.name}；结果=成功",
        )

    @classmethod
    async def _aget_department_admin_user_ids(cls, dept_internal_id: int) -> set[int]:
        """Return direct department admins from the permission application."""
        try:
            from bisheng.permission.application import PermissionObject, get_permission_relation_api

            permissions = await get_permission_relation_api()
            user_ids = await permissions.list_subject_ids(
                resource=PermissionObject("department", str(dept_internal_id)),
                relation="admin",
                subject_type="user",
            )
        except Exception:
            logger.warning(
                "Permission lookup failed for department admin ids dept=%s",
                dept_internal_id,
            )
            return set(
                await DepartmentAdminGrantDao.aget_user_ids_by_department(
                    int(dept_internal_id),
                )
            )
        return {int(user_id) for user_id in user_ids if user_id.isdigit()}

    @classmethod
    async def aget_admins(
        cls,
        dept_id: str,
        login_user,
    ) -> list[dict]:
        """Get admin users of a department from the permission service."""
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)

        user_ids = list(await cls._aget_department_admin_user_ids(dept.id))
        if not user_ids:
            return []

        from bisheng.user.domain.models.user import User

        async with get_async_db_session() as session:
            result = await session.exec(
                select(User.user_id, User.user_name).where(
                    User.user_id.in_(user_ids),
                    User.delete == 0,
                )
            )
            return [{"user_id": r[0], "user_name": r[1]} for r in result.all()]

    @classmethod
    async def aset_admins(
        cls,
        dept_id: str,
        user_ids: list[int],
        login_user,
    ) -> list[dict]:
        """Set department admins (full replace). Returns updated admin list."""
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)

            if dept.status == "archived":
                raise DepartmentArchivedReadonlyError()

        # Get current admins from FGA
        current_admins = await cls.aget_admins(dept_id, login_user)
        current_ids = {a["user_id"] for a in current_admins}
        new_ids = set(user_ids)

        to_add = list(new_ids - current_ids)
        to_remove = list(current_ids - new_ids)

        if to_add:
            ops = DepartmentChangeHandler.on_admin_set(dept.id, to_add)
            await DepartmentChangeHandler.execute_async(ops)
            for uid in to_add:
                await DepartmentAdminGrantDao.aupsert(
                    int(uid),
                    int(dept.id),
                    DEPARTMENT_ADMIN_GRANT_SOURCE_MANUAL,
                )
        if to_remove:
            ops = DepartmentChangeHandler.on_admin_removed(dept.id, to_remove)
            await DepartmentChangeHandler.execute_async(ops)
            await DepartmentAdminGrantDao.adelete_for_department_users(
                int(dept.id),
                [int(u) for u in to_remove],
            )

        if to_add or to_remove:
            from bisheng.knowledge.domain.services.department_knowledge_space_service import (
                DepartmentKnowledgeSpaceService,
            )

            await DepartmentKnowledgeSpaceService.sync_department_admin_memberships(
                request=None,
                login_user=login_user,
                department_id=dept.id,
                added_user_ids=to_add,
                removed_user_ids=to_remove,
            )
            _audit_department(
                login_user,
                "update_dept_admin",
                object_id=str(dept.id),
                object_name=dept.name,
                note=f"增加={to_add}；移除={to_remove}；结果=成功",
            )

        return await cls.aget_admins(dept_id, login_user)

    @classmethod
    async def aget_members(
        cls,
        dept_id: str,
        page: int,
        limit: int,
        keyword: str,
        login_user,
        is_primary: int | None = None,
        *,
        include_descendants: bool = False,
        include_archived: bool = False,
    ) -> dict:

        # Cap pagination params
        page = max(1, page)
        limit = max(1, min(limit, 100))

        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            visible_paths = None
            if include_descendants:
                is_admin, admin_paths = await _aget_user_scope(login_user)
                if not _path_in_scope(dept.path, is_admin, admin_paths):
                    raise DepartmentPermissionDeniedError()
                visible_paths = None if is_admin else admin_paths
            rows, total, direct_total = await DepartmentMemberRepository.page(
                session,
                dept.id,
                page,
                limit,
                keyword,
                is_primary,
                subtree=dept if include_descendants else None,
                visible_paths=visible_paths,
                include_archived=include_archived,
            )

        # Batch enrich: user_groups and roles
        user_ids = {r.user_id for r in rows}
        user_groups_map: dict = {}
        role_display: dict = {}

        if user_ids:
            with directory_business_data_scope():
                async with get_async_db_session() as session:
                    # User groups
                    from bisheng.database.models.group import Group
                    from bisheng.database.models.user_group import UserGroup
                    from bisheng.user_group.domain.services.user_group_service import (
                        _can_view_all_groups,
                    )

                    viewer_group_ids: set[int] = set()
                    if not await _can_view_all_groups(login_user):
                        raw_visible_group_ids = await UserGroupDao.aget_user_visible_group_ids(
                            login_user.user_id,
                        )
                        viewer_group_ids = {
                            int(x[0]) if isinstance(x, tuple) else int(x)
                            for x in raw_visible_group_ids or []
                            if x is not None
                        }
                    ug_stmt = (
                        select(
                            UserGroup.user_id,
                            Group.id,
                            Group.group_name,
                        )
                        .join(Group, UserGroup.group_id == Group.id)
                        .where(
                            UserGroup.user_id.in_(user_ids),
                        )
                    )
                    if not await _can_view_all_groups(login_user):
                        if viewer_group_ids:
                            ug_stmt = ug_stmt.where(
                                or_(
                                    Group.visibility == "public",
                                    Group.create_user == login_user.user_id,
                                    Group.id.in_(viewer_group_ids),
                                ),
                            )
                        else:
                            ug_stmt = ug_stmt.where(
                                or_(
                                    Group.visibility == "public",
                                    Group.create_user == login_user.user_id,
                                ),
                            )
                    ug_result = await session.exec(ug_stmt)
                    for uid, gid, gname in ug_result.all():
                        user_groups_map.setdefault(uid, []).append(
                            {"id": gid, "group_name": gname},
                        )

            from bisheng.role.application.member_role_display import read_member_role_display

            with directory_business_data_scope():
                role_display = await read_member_role_display(
                    user_ids,
                    tenant_id=get_current_tenant_id(),
                    include_issues=_is_admin(login_user),
                )
        department_ids = sorted({r.department_id for r in rows})
        admin_user_ids = await asyncio.gather(
            *(cls._aget_department_admin_user_ids(department_id) for department_id in department_ids)
        )
        admins_by_department = dict(zip(department_ids, admin_user_ids, strict=True))

        def _last_modified(row) -> object:
            """成员行「修改时间」：取加入部门、用户创建、用户最近更新中的最晚时刻。"""
            times = [
                row.member_join_time,
                row.user_create_time,
                row.user_update_time,
            ]
            valid = [x for x in times if x is not None]
            return max(valid) if valid else None

        def _person_id_for_row(row) -> str | None:
            ext = getattr(row, "user_external_id", None)
            if ext:
                return str(ext)
            return None

        data = [
            {
                "user_id": r.user_id,
                "user_name": r.user_name,
                "_has_avatar": r.user_has_avatar,
                "person_id": _person_id_for_row(r),
                "department_id": r.department_id,
                "is_primary": r.is_primary,
                "source": r.source,
                "create_time": r.member_join_time,
                "update_time": _last_modified(r),
                "enabled": r.user_deleted == 0,
                "disable_source": getattr(r, "user_disable_source", None),
                "user_groups": user_groups_map.get(r.user_id, []),
                **role_display.get(r.user_id, {"roles": []}),
                "is_department_admin": r.user_id in admins_by_department[r.department_id],
                **(
                    {
                        "department": {
                            "dept_id": r.department_dept_id,
                            "name": r.department_name,
                            "status": r.department_status,
                        },
                    }
                    if include_descendants
                    else {}
                ),
            }
            for r in rows
        ]
        result = {"data": await cls._with_member_avatars(data), "total": total}
        if include_descendants:
            result["direct_total"] = direct_total
        return result

    @classmethod
    async def aget_global_members_search(
        cls,
        keyword: str,
        page: int,
        limit: int,
        login_user,
        root_dept_id: int | None = None,
    ) -> dict:
        """Search members by username across visible org tree (primary department only).

        数据范围与左侧部门树一致（系统超管 / 租户管理员 / 部门管理员子树与树接口相同），
        但不再物化整棵树：可见性直接由部门 ``path`` 前缀在 SQL 里裁剪。

        - 系统超管：可见全部活跃部门，``admin_paths is None`` 表示无需过滤——既跳过
          :meth:`aget_tree`（超管下会把全部 3w+ 部门加载进内存），也去掉等价于恒真的
          ``Department.id.in_(全部活跃部门)`` 过滤（达梦 async 驱动序列化数万 bind param
          耗时极高，是该接口的主瓶颈）。
        - 非超管：仅取管理员部门 / 租户挂载点的 ``path`` 前缀（通常 <10 个），在 SQL 里以
          ``or_(Department.path LIKE p%)`` 裁剪子树，语义与 :meth:`aget_tree` 完全一致。
        - ``root_dept_id``：在调用者可见范围内进一步收窄到指定部门子树，供租户挂载等
          必须从目标子树选择用户的场景使用。
        """
        try:
            kw = normalize_keyword(keyword or "")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not kw:
            return {"data": [], "total": 0}
        page = max(1, page)
        limit = max(1, min(limit, 50))

        # 可见性裁剪：``admin_paths is None`` = 系统超管（不加过滤）。非超管时与
        # :meth:`aget_tree` 的 admin 路径集合构造逐项一致（dept-admin 子树 ∪ 租户挂载子树）。
        is_admin, visible = await _aget_user_scope(login_user)
        admin_paths = None if is_admin else visible
        if admin_paths == set():
            return {"data": [], "total": 0}

        requested_root_path: str | None = None
        if root_dept_id is not None:
            requested_root = await DepartmentDao.aget_by_id(int(root_dept_id))
            if requested_root is None or requested_root.status != "active" or not requested_root.path:
                return {"data": [], "total": 0}
            if admin_paths is not None and not any(requested_root.path.startswith(path) for path in admin_paths):
                raise DepartmentPermissionDeniedError()
            requested_root_path = requested_root.path

        result = await ManagementSearchRepository.global_members(
            kw, page, limit, admin_paths=admin_paths, requested_root_path=requested_root_path
        )
        return {**result, "data": await cls._with_member_avatars(result["data"])}

    @staticmethod
    async def _with_member_avatars(rows: list[dict]) -> list[dict]:
        from bisheng.user.application.avatar import read_visible_user_avatar_urls

        user_ids = [row["user_id"] for row in rows if row.pop("_has_avatar", False)]
        tenant_id = get_current_tenant_id()
        if tenant_id is None or not user_ids:
            return rows
        avatars = await read_visible_user_avatar_urls((tenant_id, user_id) for user_id in user_ids)
        for row in rows:
            avatar = avatars.get((tenant_id, row["user_id"]))
            if avatar:
                row["avatar"] = avatar
        return rows

    @staticmethod
    async def _aget_ancestor_chain_ids(session, dept: Department) -> list[int]:
        """沿 parent_id 自当前部门上至根，返回内部 id 列表（含当前与各级祖先）。

        用于角色可分配判定：作用域为部门 S 的角色，仅当「当前上下文部门 T 落在 S 的子树下」
        （即 S 为 T 的祖先或与 T 相同）时可授予；等价于 Role.department_id ∈ 本列表。
        """
        chain: list[int] = []
        seen: set[int] = set()
        current: Department | None = dept
        while current is not None and current.id is not None:
            cid = int(current.id)
            if cid in seen:
                break
            seen.add(cid)
            chain.append(cid)
            pid = current.parent_id
            if pid is None:
                break
            current = (await session.exec(select(Department).where(Department.id == int(pid)))).first()
        return chain

    @classmethod
    async def aget_assignable_roles(cls, dept_id: str, login_user) -> list[dict]:
        """Candidates follow verified department business ownership, independent of actor home."""
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)
        return (await cls._aget_assignable_roles_catalog([dept], login_user)).get(dept.dept_id, [])

    @classmethod
    async def _aget_assignable_roles_catalog(cls, depts: list[Department], login_user) -> dict:
        from bisheng.department.application.business_scope import department_policy_facts
        from bisheng.role.application.effective_roles import assignable_role_catalog

        accessible = [dept for dept in depts if await _can_access_dept(login_user, int(dept.id))]
        facts = [await department_policy_facts(int(dept.id)) for dept in accessible]
        roles = await assignable_role_catalog(facts)
        return {
            dept.dept_id: [
                {
                    "id": role.id,
                    "role_name": role.role_name,
                    "role_type": role.role_type,
                    "department_id": role.department_id,
                }
                for role in roles.get(int(dept.id), [])
            ]
            for dept in accessible
        }

    @classmethod
    async def acreate_local_member(
        cls,
        dept_id: str,
        data: DepartmentLocalMemberCreate,
        login_user,
    ) -> dict:
        """在部门内创建本地账号：主属当前部门、指定角色、生成人员 ID（external_id）；用户组非必填。"""
        from bisheng.database.constants import AdminRole
        from bisheng.user.domain.models.user import User
        from bisheng.user.domain.rules.identity import validate_account, validate_nickname
        from bisheng.user.domain.services.account_identity_service import AccountIdentityService
        from bisheng.user.domain.services.user import UserService
        from bisheng.utils import md5_hash

        default_role_ids_snapshot: list[int] = []
        async with get_async_db_session() as session:
            dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            if dept.status == "archived":
                raise DepartmentArchivedReadonlyError()
            raw_defaults = dept.default_role_ids or []
            default_role_ids_snapshot = [int(x) for x in raw_defaults if x is not None]

        plain = UserService.decrypt_password_plain(data.password)
        if not UserService.password_meets_policy(plain):
            raise DepartmentInvalidPasswordError()

        person_id = validate_account(data.person_id)
        validate_nickname(data.user_name)

        assignable = await cls.aget_assignable_roles(dept_id, login_user)
        allowed_ids = {r["id"] for r in assignable}
        explicit_ids = [int(x) for x in (data.role_ids or [])]
        default_filtered = [rid for rid in default_role_ids_snapshot if rid != AdminRole and rid in allowed_ids]
        final_role_ids = list(dict.fromkeys(explicit_ids + default_filtered))
        if AdminRole in final_role_ids or not set(final_role_ids).issubset(allowed_ids):
            raise DepartmentInvalidRolesError()

        pwd_hash = md5_hash(plain)
        user = User(
            user_name=data.user_name,
            password=pwd_hash,
            source="local",
            external_id=person_id,
        )
        user = await AccountIdentityService.acreate_local(user, role_ids=[], group_ids=[])
        await LegacyRBACSyncService.sync_user_auth_created(
            user.user_id,
            [],
        )

        await cls.ainitialize_local_member(user, dept_id, login_user)
        _audit_department(
            login_user,
            "create_local_user",
            object_id=str(user.user_id),
            object_name=user.user_name,
            object_type="user_conf",
            note="来源=组织成员；结果=成功",
        )

        from bisheng.department.application.business_scope import department_policy_facts
        from bisheng.user.application.policy_bindings import grant_policy_bindings

        await grant_policy_bindings(
            user.user_id,
            (await department_policy_facts(int(dept.id))).business_tenant_id,
            final_role_ids,
            operator_id=login_user.user_id,
        )

        return {
            "user_id": user.user_id,
            "user_name": user.user_name,
            "person_id": person_id,
            "dept_id": dept.dept_id,
        }

    @classmethod
    async def ainitialize_local_member(cls, user, dept_id, login_user):
        """Attach a newly created account through the existing org projection and Home sync."""
        projection = None
        business_committed = False
        try:
            async with get_async_db_session() as session:
                dept = await _get_dept_and_check_permission(session, dept_id, login_user)
                if (
                    await session.exec(select(UserDepartment.id).where(UserDepartment.user_id == user.user_id))
                ).first() is not None:
                    raise DepartmentMemberExistsError()
                projection = await _prepare_department_projection(
                    department=dept,
                    login_user=login_user,
                    operation_type="DEPARTMENT_MEMBERS_ADD",
                    operation_facts=(user.user_id,),
                    plan_builder=lambda handler, context: handler.build_members_added_plan(
                        context=context,
                        user_ids=(int(user.user_id),),
                    ),
                )
                ud = UserDepartment(
                    user_id=user.user_id,
                    department_id=dept.id,
                    is_primary=1,
                    source="local",
                )
                session.add(ud)
                await _bind_department_projection(session, projection)
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                await _abandon_department_projection(projection, exc)
            raise

        await _execute_department_projection(projection)
        if projection is None:
            ops = DepartmentChangeHandler.on_members_added(
                dept.id,
                [user.user_id],
            )
            await DepartmentChangeHandler.execute_async(ops)

        # F012: a brand-new user has no UserTenant row yet — without sync the
        # tenant user list (queries UserTenant) would not show this user
        # until first login (where the password-login fallback writes a Root
        # row first) or the 6h reconcile. sync_user upserts the correct leaf
        # immediately. owned_count is 0 for a new user, so
        # enforce_transfer_before_relocate cannot block this path.
        from bisheng.tenant.domain.constants import UserTenantSyncTrigger
        from bisheng.tenant.domain.services.user_tenant_sync_service import (
            UserTenantSyncService,
        )

        home = await UserTenantSyncService.sync_user(
            user.user_id,
            trigger=UserTenantSyncTrigger.DEPT_CHANGE,
        )
        return home

    @classmethod
    def _person_display_id(cls, user) -> str:
        """Only the raw external identifier is an account; never use a department ID."""
        return str(user.external_id) if getattr(user, "external_id", None) is not None else ""

    @classmethod
    async def _manageable_group_options(cls, login_user) -> list[dict]:
        """Return groups the current user can actually mutate."""
        with directory_business_data_scope():
            from bisheng.user_group.domain.services.user_group_service import UserGroupService

            res = await UserGroupService.alist_manageable_group_options(login_user)
            out = []
            for x in res or []:
                out.append(
                    {
                        "id": x["id"],
                        "group_name": x.get("group_name", ""),
                        "visibility": x.get("visibility", "public"),
                    }
                )
            return out

    @classmethod
    async def _assignable_role_id_set(cls, dept_key: str, login_user) -> set:
        rows = await cls.aget_assignable_roles(dept_key, login_user)
        return {int(r["id"]) for r in rows}

    @classmethod
    async def _department_in_admin_writable_scope(
        cls,
        login_user,
        dept: Department,
    ) -> bool:
        """主部门可选范围：超管 / 部门管理员 / 子租户管理员（Child Admin）。

        Mirrors ``_check_permission``'s three-tier scope so a Child Admin can
        repoint a user's primary department anywhere inside their tenant
        mount-subtree, not only inside FGA dept-admin paths.
        """
        if not dept or getattr(dept, "status", "") != "active" or dept.id is None:
            return False
        return await _can_access_dept(login_user, int(dept.id))

    @classmethod
    async def _apply_local_primary_department_change(
        cls,
        user_id: int,
        new_dept_id: int,
        login_user=None,
    ) -> None:
        """将本地用户主部门切到 new_dept_id：从原主部门移除，不再保留为附属。

        Triggers ``UserTenantSyncService.sync_user`` after the dept swap so
        cross-tenant primary changes (调岗) take effect immediately rather
        than waiting for the next login or the 6h reconcile. Propagates
        ``TenantRelocateBlockedError`` when ``enforce_transfer_before_relocate``
        is on and the user owns resources under the old tenant.
        """
        old_dept_id_for_fga: int | None = None
        fga_add_new: bool = False
        projections: list[_PreparedDepartmentProjection] = []
        business_committed = False
        projection_actor = login_user or SimpleNamespace(user_id=user_id)
        try:
            async with get_async_db_session() as session:
                uds = list(
                    (
                        await session.exec(
                            select(UserDepartment).where(UserDepartment.user_id == user_id),
                        )
                    ).all()
                )
                primary_rows = [u for u in uds if int(u.is_primary or 0) == 1]
                old_primary = primary_rows[0] if primary_rows else None

                if old_primary and int(old_primary.department_id) == int(new_dept_id):
                    return

                target_ud = next(
                    (u for u in uds if int(u.department_id) == int(new_dept_id)),
                    None,
                )

                from bisheng.user.application.policy_bindings import retire_invalid_policy_bindings

                await retire_invalid_policy_bindings(
                    [user_id],
                    session=session,
                    derive_primary_home=True,
                    operator_id=login_user.user_id if login_user else None,
                )

                if _uses_f048_department_projection():
                    projection_dept_ids = {int(new_dept_id)}
                    if old_primary is not None:
                        projection_dept_ids.add(int(old_primary.department_id))
                    departments = (
                        await session.exec(select(Department).where(Department.id.in_(sorted(projection_dept_ids))))
                    ).all()
                    department_by_id = {int(item.id): item for item in departments}
                    if len(department_by_id) != len(projection_dept_ids):
                        raise DepartmentNotFoundError()

                    if old_primary is not None:
                        old_department_id = int(old_primary.department_id)
                        old_projection = await _prepare_department_projection(
                            department=department_by_id[old_department_id],
                            login_user=projection_actor,
                            operation_type=("DEPARTMENT_MEMBER_REMOVE"),
                            operation_facts=(user_id,),
                            plan_builder=lambda handler, context: handler.build_member_removed_plan(
                                context=context,
                                user_id=int(user_id),
                            ),
                        )
                        if old_projection is not None:
                            projections.append(old_projection)
                    if target_ud is None:
                        new_projection = await _prepare_department_projection(
                            department=department_by_id[int(new_dept_id)],
                            login_user=projection_actor,
                            operation_type=("DEPARTMENT_MEMBERS_ADD"),
                            operation_facts=(user_id,),
                            plan_builder=lambda handler, context: handler.build_members_added_plan(
                                context=context,
                                user_ids=(int(user_id),),
                            ),
                        )
                        if new_projection is not None:
                            projections.append(new_projection)

                if old_primary is not None:
                    old_dept_id_for_fga = int(old_primary.department_id)
                    await session.delete(old_primary)

                if target_ud:
                    target_ud.is_primary = 1
                    session.add(target_ud)
                else:
                    session.add(
                        UserDepartment(
                            user_id=user_id,
                            department_id=new_dept_id,
                            is_primary=1,
                            source="local",
                        )
                    )
                    fga_add_new = True

                for projection in projections:
                    await _bind_department_projection(session, projection)
                from bisheng.user.application.policy_bindings import retire_invalid_policy_bindings

                await retire_invalid_policy_bindings(
                    [user_id],
                    session=session,
                    derive_primary_home=True,
                    operator_id=login_user.user_id if login_user else None,
                )
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                for projection in projections:
                    await _abandon_department_projection(
                        projection,
                        exc,
                    )
            raise

        for projection in projections:
            await _execute_department_projection(projection)

        if old_dept_id_for_fga is not None:
            # 离开原部门后不再担任该部门的部门管理员（仅 FGA admin 关系）
            ops_rm = (
                []
                if projections
                else DepartmentChangeHandler.on_member_removed(
                    old_dept_id_for_fga,
                    user_id,
                )
            )
            ops_rm += DepartmentChangeHandler.on_admin_removed(
                old_dept_id_for_fga,
                [user_id],
            )
            await DepartmentChangeHandler.execute_async(ops_rm)
            await DepartmentAdminGrantDao.adelete(user_id, int(old_dept_id_for_fga))
            # 撤销部门管理员后，清理其在原部门知识空间的派生绑定
            # (space_channel_member 行 + knowledge_space#manager 元组)，否则越权残留。
            from bisheng.knowledge.domain.services.department_knowledge_space_service import (
                DepartmentKnowledgeSpaceService,
            )

            await DepartmentKnowledgeSpaceService.cleanup_removed_department_admins(
                department_id=int(old_dept_id_for_fga),
                user_ids=[user_id],
            )
        if fga_add_new and not projections:
            ops_add = DepartmentChangeHandler.on_members_added(new_dept_id, [user_id])
            await DepartmentChangeHandler.execute_async(ops_add)

        # F012 leaf-tenant sync — see method docstring. Lazy import to keep
        # the department → tenant module dependency off the top-level graph.
        from bisheng.tenant.domain.constants import UserTenantSyncTrigger
        from bisheng.tenant.domain.services.user_tenant_sync_service import (
            UserTenantSyncService,
        )

        await UserTenantSyncService.sync_user(
            user_id,
            trigger=UserTenantSyncTrigger.DEPT_CHANGE,
        )
        from bisheng.user.domain.models.user import UserDao

        member = await UserDao.aget_user(user_id)
        _audit_department(
            login_user,
            "change_member_dept",
            object_id=str(user_id),
            object_name=member.user_name if member else "",
            object_type="user_conf",
            note=f"用户={user_id}；原部门={old_dept_id_for_fga or '无'}；新部门={new_dept_id}；结果=成功",
        )

    @classmethod
    async def _count_user_owned_data_assets(cls, user_id: int) -> dict:
        """删除人员前：统计用户作为创建者挂载的常见数据资产。"""
        with directory_business_data_scope():
            from bisheng.database.models.assistant import Assistant
            from bisheng.database.models.flow import Flow
            from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum

            async with get_async_db_session() as session:
                k = await session.scalar(
                    select(func.count(Knowledge.id)).where(
                        Knowledge.user_id == user_id,
                        Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                    ),
                )
                f = await session.scalar(
                    select(func.count(Flow.id)).where(Flow.is_delete == 0).where(Flow.user_id == user_id),
                )
                a = await session.scalar(
                    select(func.count(Assistant.id)).where(
                        Assistant.user_id == user_id,
                        Assistant.is_delete == 0,
                    ),
                )
            return {
                "knowledge_spaces": int(k or 0),
                "flows": int(f or 0),
                "assistants": int(a or 0),
            }

    @classmethod
    async def acheck_local_member_delete(
        cls,
        dept_id: str,
        user_id: int,
        login_user,
    ) -> dict:
        """删除人员前预检：是否挂载数据资产。"""
        from bisheng.database.constants import AdminRole
        from bisheng.user.application.policy_bindings import read_policy_subject
        from bisheng.user.domain.models.user import UserDao

        async with get_async_db_session() as session:
            ctx_dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            if ctx_dept.status == "archived":
                raise DepartmentArchivedReadonlyError()
            mem = (
                await session.exec(
                    select(UserDepartment).where(
                        UserDepartment.user_id == user_id,
                        UserDepartment.department_id == ctx_dept.id,
                    ),
                )
            ).first()
        if not mem:
            raise DepartmentMemberNotFoundError()

        user = await UserDao.aget_user(user_id)
        if not user or user.delete != 0:
            raise DepartmentMemberNotFoundError()
        if getattr(user, "source", "local") != "local":
            raise DepartmentMemberDeleteForbiddenError()

        subject = await read_policy_subject(user_id)
        if any(int(r.role_id) == AdminRole for r in subject.bindings):
            raise DepartmentPermissionDeniedError()

        counts = await cls._count_user_owned_data_assets(user_id)
        total = sum(counts.values())
        return {"has_assets": total > 0, "counts": counts}

    @classmethod
    async def adelete_local_organization_member(
        cls,
        dept_id: str,
        user_id: int,
        login_user,
    ) -> None:
        """删除本地人员账号：清部门关系、角色（保留超管）、用户组，软删用户。"""
        from bisheng.database.constants import AdminRole
        from bisheng.database.models.user_group import UserGroup
        from bisheng.user.domain.models.user import User
        from bisheng.user.domain.models.user_role import UserRole

        await cls.acheck_local_member_delete(dept_id, user_id, login_user)
        counts = await cls._count_user_owned_data_assets(user_id)
        if sum(counts.values()) > 0:
            raise DepartmentMemberDeleteBlockedError(
                msg="User has data assets",
                counts=counts,
            )

        uds = await UserDepartmentDao.aget_user_departments(user_id)
        dept_ids = [int(u.department_id) for u in uds]

        projections: list[_PreparedDepartmentProjection] = []
        business_committed = False
        try:
            async with get_async_db_session() as session:
                if dept_ids and _uses_f048_department_projection():
                    departments = (await session.exec(select(Department).where(Department.id.in_(dept_ids)))).all()
                    department_by_id = {int(item.id): item for item in departments}
                    if len(department_by_id) != len(set(dept_ids)):
                        raise DepartmentNotFoundError()
                    for did in dict.fromkeys(dept_ids):
                        projection = await _prepare_department_projection(
                            department=department_by_id[did],
                            login_user=login_user,
                            operation_type=("DEPARTMENT_MEMBER_REMOVE"),
                            operation_facts=(user_id,),
                            plan_builder=lambda handler, context: handler.build_member_removed_plan(
                                context=context,
                                user_id=int(user_id),
                            ),
                        )
                        if projection is not None:
                            projections.append(projection)

                await session.exec(delete(UserDepartment).where(UserDepartment.user_id == user_id))
                await session.exec(
                    delete(UserRole).where(
                        UserRole.user_id == user_id,
                        UserRole.role_id != AdminRole,
                    ),
                )
                await session.exec(delete(UserGroup).where(UserGroup.user_id == user_id))
                db_user = (await session.exec(select(User).where(User.user_id == user_id))).first()
                if db_user:
                    db_user.delete = 1
                    session.add(db_user)
                for projection in projections:
                    await _bind_department_projection(session, projection)
                from bisheng.user.application.policy_bindings import retire_invalid_policy_bindings

                await retire_invalid_policy_bindings(
                    [user_id], session=session, derive_primary_home=True, operator_id=login_user.user_id
                )
                await session.commit()
                business_committed = True
        except Exception as exc:
            if not business_committed:
                for projection in projections:
                    await _abandon_department_projection(
                        projection,
                        exc,
                    )
            raise

        for projection in projections:
            await _execute_department_projection(projection)

        if db_user:
            from bisheng.user.domain.services.user import UserService

            await UserService.ainvalidate_jwt_after_account_disabled(user_id)

        if not projections:
            for did in dept_ids:
                ops = DepartmentChangeHandler.on_member_removed(
                    did,
                    user_id,
                )
                await DepartmentChangeHandler.execute_async(ops)

        _audit_department(
            login_user,
            EventType.DELETE_LOCAL_ACCOUNT.value,
            object_id=str(user_id),
            object_name=db_user.user_name if db_user else "",
            object_type="user_conf",
            note="来源=组织成员；结果=成功",
        )

    @classmethod
    async def aget_member_edit_form(
        cls,
        dept_id: str,
        user_id: int,
        login_user,
    ) -> dict:
        """PRD 3.2.2：编辑人员弹窗数据（区分主属本地/第三方/兼职）。"""
        from bisheng.database.models.group import GroupDao
        from bisheng.database.models.user_group import UserGroupDao
        from bisheng.user.application.policy_bindings import read_policy_subject
        from bisheng.user.domain.models.user import UserDao

        async with get_async_db_session() as session:
            ctx_dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            if ctx_dept.status == "archived":
                raise DepartmentArchivedReadonlyError()
            mem = (
                await session.exec(
                    select(UserDepartment).where(
                        UserDepartment.user_id == user_id,
                        UserDepartment.department_id == ctx_dept.id,
                    )
                )
            ).first()
        if not mem:
            raise DepartmentMemberNotFoundError()

        user = await UserDao.aget_user(user_id)
        if not user or user.delete != 0:
            raise DepartmentMemberNotFoundError()

        subject = await read_policy_subject(user_id)
        await _require_editable_member_target(login_user, user_id, {int(row.role_id) for row in subject.bindings})
        from bisheng.role.application.effective_roles import load_effective_roles

        # A stale primary/home projection must not look like an editable policy.
        effective = await load_effective_roles(user_id, expected_home_tenant_id=subject.home_tenant_id)
        role_ids_user = set(effective.role_ids)

        all_uds = await UserDepartmentDao.aget_user_departments(user_id)
        dept_int_ids = list({ud.department_id for ud in all_uds})
        depts = await DepartmentDao.aget_by_ids(dept_int_ids)
        # Drop departments outside the operator's admin scope so a tenant /
        # department admin can still edit the parts they manage even when the
        # target user has affiliate rows in foreign subtrees. ``ctx_dept`` is
        # already permission-checked above and stays in the visible set.
        accessible_depts = []
        for d in depts:
            if d.id == ctx_dept.id or await _can_access_dept(login_user, int(d.id)):
                accessible_depts.append(d)
        depts = accessible_depts
        dept_by_id = {d.id: d for d in depts}

        if mem.is_primary == 0:
            edit_mode = "affiliate"
        elif getattr(user, "source", "local") == "local":
            edit_mode = "local_primary"
        else:
            edit_mode = "synced_primary"

        from bisheng.department.application.business_scope import membership_policy_facts

        applicable = {
            int(d.id) for d in depts if await membership_policy_facts(int(d.id), subject.home_tenant_id) is not None
        }
        catalog = await cls._aget_assignable_roles_catalog([d for d in depts if int(d.id) in applicable], login_user)
        catalog.update({d.dept_id: [] for d in depts if int(d.id) not in applicable})
        policy_editable = int(ctx_dept.id) in applicable
        primary_ud = next((x for x in all_uds if x.is_primary == 1), None)
        can_manage_primary = primary_ud is not None and primary_ud.department_id in dept_by_id
        editable_catalogs = [catalog.get(ctx_dept.dept_id, [])] if edit_mode == "affiliate" else catalog.values()
        assignable_ids = {int(role["id"]) for options in editable_catalogs for role in options}
        # Existing grants remain effective even when they cannot be assigned again.
        assigned_roles = (
            [
                {
                    "id": int(role.id),
                    "role_name": role.role_name,
                    "scope": "global"
                    if role.role_type == "global"
                    else "tenant"
                    if role.tenant_id == subject.home_tenant_id
                    else "other_tenant",
                    "department_scoped": role.department_id is not None,
                    "assignable": int(role.id) in assignable_ids,
                    "revocable": can_manage_primary or int(role.id) in assignable_ids,
                }
                for role in effective.roles
            ]
            if policy_editable
            else []
        )

        primary_block = None
        primary_role_ids: list[int] = []
        if primary_ud:
            pd = dept_by_id.get(primary_ud.department_id)
            if pd:
                ap = {int(r["id"]) for r in catalog.get(pd.dept_id, [])}
                primary_role_ids = sorted(list(role_ids_user & ap))
                primary_block = {
                    "id": pd.id,
                    "dept_id": pd.dept_id,
                    "name": pd.name,
                    "role_ids": primary_role_ids,
                }

        affiliate_rows = []
        for ud in sorted(all_uds, key=lambda x: x.id or 0):
            if ud.is_primary != 0:
                continue
            d = dept_by_id.get(ud.department_id)
            if not d:
                continue
            ap = {int(r["id"]) for r in catalog.get(d.dept_id, [])}
            affiliate_rows.append(
                {
                    "dept_id": d.dept_id,
                    "name": d.name,
                    "role_ids": sorted(list(role_ids_user & ap)),
                    "policy_editable": int(d.id) in applicable,
                }
            )

        ctx_assignable_ids = {int(r["id"]) for r in catalog.get(ctx_dept.dept_id, [])}
        context_role_ids = sorted(list(role_ids_user & ctx_assignable_ids))

        with directory_business_data_scope():
            ug_links = await UserGroupDao.aget_user_group(user_id)
            admin_group_links = await UserGroupDao.aget_user_admin_group(user_id)
            member_group_ids = [int(x.group_id) for x in ug_links]
            locked_group_ids = [int(x.group_id) for x in admin_group_links]
            current_group_ids = sorted(list(dict.fromkeys(member_group_ids + locked_group_ids)))
            manageable_groups = await cls._manageable_group_options(login_user)
            manageable_group_ids = {int(item["id"]) for item in manageable_groups if item.get("id") is not None}
            missing_current_group_ids = [
                group_id for group_id in current_group_ids if group_id not in manageable_group_ids
            ]
            if missing_current_group_ids:
                missing_groups = await GroupDao.aget_group_by_ids(missing_current_group_ids)
                existing_missing_group_ids = {int(group.id) for group in missing_groups}
                for group in missing_groups:
                    manageable_groups.append(
                        {
                            "id": group.id,
                            "group_name": group.group_name,
                            "visibility": group.visibility,
                        }
                    )
                existing_group_ids = manageable_group_ids | existing_missing_group_ids
                current_group_ids = [group_id for group_id in current_group_ids if group_id in existing_group_ids]
                locked_group_ids = [group_id for group_id in locked_group_ids if group_id in existing_group_ids]
        return {
            "edit_mode": edit_mode,
            "policy_editable": policy_editable,
            "role_apply_status": "APPLICABLE" if policy_editable else "NOT_APPLICABLE_CROSS_TENANT",
            "role_binding_mode": "PERSON_IN_HOME_TENANT",
            "user": {
                "user_id": user.user_id,
                "user_name": user.user_name,
                "person_id": cls._person_display_id(user),
                "source": getattr(user, "source", "local") or "local",
            },
            "context": {
                "dept_id": ctx_dept.dept_id,
                "name": ctx_dept.name,
                "is_primary": int(mem.is_primary or 0),
            },
            "primary_department": primary_block,
            "affiliate_rows": affiliate_rows,
            "assignable_roles_catalog": catalog,
            "assigned_roles": assigned_roles,
            "context_role_ids": context_role_ids,
            "manageable_groups": manageable_groups,
            "current_group_ids": current_group_ids,
            "locked_group_ids": locked_group_ids,
            "can_change_primary": edit_mode == "local_primary",
        }

    @classmethod
    async def aapply_member_edit(
        cls,
        dept_id: str,
        user_id: int,
        data: DepartmentMemberEditApply,
        login_user,
        *,
        ip_address: str | None = None,
    ) -> None:
        """Keep personnel writes intact and commit the validated nickname last."""
        from bisheng.common.errcode.base import BaseErrorCode
        from bisheng.database.constants import AdminRole
        from bisheng.user.application.policy_bindings import read_policy_subject
        from bisheng.user.domain.models.user import UserDao
        from bisheng.user.domain.rules.identity import validate_nickname_change
        from bisheng.user.domain.schemas.nickname import NicknameActor
        from bisheng.user.domain.services.nickname_service import NicknameService

        async with get_async_db_session() as session:
            ctx_dept = await _get_dept_and_check_permission(session, dept_id, login_user)
            if ctx_dept.status == "archived":
                raise DepartmentArchivedReadonlyError()
            mem = (
                await session.exec(
                    select(UserDepartment).where(
                        UserDepartment.user_id == user_id,
                        UserDepartment.department_id == ctx_dept.id,
                    )
                )
            ).first()
        if not mem:
            raise DepartmentMemberNotFoundError()

        user = await UserDao.aget_user(user_id)
        if not user or user.delete != 0:
            raise DepartmentMemberNotFoundError()

        subject = await read_policy_subject(user_id)
        role_ids_user = {int(row.role_id) for row in subject.bindings}
        await _require_editable_member_target(login_user, user_id, role_ids_user)
        # Administrator identity is retained outside ordinary role replacement.
        role_ids_user.discard(AdminRole)

        if mem.is_primary == 0:
            edit_mode = "affiliate"
        elif getattr(user, "source", "local") == "local":
            edit_mode = "local_primary"
        else:
            edit_mode = "synced_primary"

        proposed = data.user_name
        nickname_changed = False
        actor = NicknameActor(
            user_id=login_user.user_id,
            user_name=getattr(login_user, "user_name", "") or "",
            tenant_id=subject.home_tenant_id,
            ip_address=ip_address,
        )
        if proposed is not None and edit_mode == "local_primary":
            try:
                nickname_changed = validate_nickname_change(user.user_name, proposed)
            except BaseErrorCode as error:
                await NicknameService.arecord_failure(user_id, proposed, actor, reason=error.message)
                raise

        try:
            await cls._aapply_member_fields(ctx_dept, user_id, data, login_user, edit_mode, role_ids_user)
        except Exception as error:
            if nickname_changed:
                reason = (
                    f"Personnel edit rejected ({error.code})"
                    if isinstance(error, BaseErrorCode)
                    else "Personnel edit failed before nickname commit"
                )
                await NicknameService.arecord_failure(user_id, proposed, actor, reason=reason)
            raise

        if nickname_changed:
            await NicknameService.arename_managed(user_id, proposed, actor)

    @classmethod
    async def _aapply_member_fields(
        cls,
        ctx_dept: Department,
        user_id: int,
        data: DepartmentMemberEditApply,
        login_user,
        edit_mode: str,
        role_ids_user: set[int],
    ) -> None:
        """Verify tenant policy before owner writes; nickname commits in the caller."""
        from bisheng.database.constants import AdminRole
        from bisheng.user.application.policy_bindings import read_policy_subject

        subject = await read_policy_subject(user_id)
        from bisheng.department.application.business_scope import department_policy_facts, membership_policy_facts

        policy_requested = any(
            value is not None
            for value in (data.context_role_ids, data.primary_role_ids, data.affiliate_roles, data.revoke_role_ids)
        )
        revoke_ids = set(data.revoke_role_ids or [])
        if revoke_ids:
            # The authorized department must belong to this person's current Home.
            if (
                AdminRole in revoke_ids
                or not revoke_ids.issubset({int(row.role_id) for row in subject.bindings})
                or await membership_policy_facts(int(ctx_dept.id), subject.home_tenant_id) is None
            ):
                raise DepartmentInvalidRolesError()
            primary = next((member for member in subject.memberships if member.is_primary), None)
            if primary is None or (
                primary.department_id != ctx_dept.id
                and not await _can_access_dept(login_user, int(primary.department_id))
            ):
                # An affiliate-only manager cannot revoke grants outside their own role catalog.
                allowed_revoke = await cls._assignable_role_id_set(ctx_dept.dept_id, login_user)
                if not revoke_ids.issubset(allowed_revoke):
                    raise DepartmentPermissionDeniedError()
        if edit_mode == "affiliate" and policy_requested:
            if await membership_policy_facts(int(ctx_dept.id), subject.home_tenant_id) is None:
                raise DepartmentInvalidRolesError()
        # Validate the final primary department before committing name, groups or membership.
        target = None
        final_home = subject.home_tenant_id
        if edit_mode == "local_primary" and data.primary_department_id is not None:
            from bisheng.department.application.business_scope import load_policy_edit_department

            target = await load_policy_edit_department(int(data.primary_department_id))
            if not target:
                raise DepartmentNotFoundError()
            if not await cls._department_in_admin_writable_scope(login_user, target):
                raise DepartmentPermissionDeniedError()
            final_home = (await department_policy_facts(int(target.id))).business_tenant_id
        if policy_requested and target is None:
            from bisheng.role.application.effective_roles import load_effective_roles

            # Validate convergence before the earlier name/group commits as well.
            await load_effective_roles(user_id, expected_home_tenant_id=subject.home_tenant_id)
        if not policy_requested:
            if edit_mode == "local_primary" and data.primary_department_id is not None:
                async with get_async_db_session() as session:
                    target = (
                        await session.exec(
                            select(Department).where(
                                Department.id == int(data.primary_department_id),
                            ),
                        )
                    ).first()
                if not target:
                    raise DepartmentNotFoundError()
                if not await cls._department_in_admin_writable_scope(login_user, target):
                    raise DepartmentPermissionDeniedError()
                primary_row = await UserDepartmentDao.aget_user_primary_department(user_id)
                cur_pid = int(primary_row.department_id) if primary_row else None
                if cur_pid is None or cur_pid != int(target.id):
                    await cls._apply_local_primary_department_change(
                        user_id,
                        int(target.id),
                        login_user,
                    )

            if edit_mode != "affiliate" and data.group_ids is not None:
                from bisheng.user_group.domain.services.user_group_service import (
                    UserGroupService,
                )

                req = [int(x) for x in data.group_ids]
                with directory_business_data_scope():
                    await UserGroupService.areplace_user_memberships(
                        user_id,
                        req,
                        login_user,
                    )
            return

        replace_ids: set[int] = set()
        picked: set[int] = set()
        if edit_mode == "affiliate":
            if data.primary_role_ids is not None or data.affiliate_roles is not None:
                raise DepartmentInvalidRolesError()
            if data.context_role_ids is not None:
                replace_ids = await cls._assignable_role_id_set(ctx_dept.dept_id, login_user)
                picked = {int(x) for x in data.context_role_ids}
                if not picked.issubset(replace_ids):
                    raise DepartmentInvalidRolesError()
        else:
            if data.context_role_ids is not None:
                raise DepartmentInvalidRolesError()
            all_uds = await UserDepartmentDao.aget_user_departments(user_id)
            depts = await DepartmentDao.aget_by_ids([row.department_id for row in all_uds])
            by_key = {dept.dept_id: dept for dept in depts}
            primary_ud = next((row for row in all_uds if row.is_primary), None)
            pdept = target or next((dept for dept in depts if primary_ud and dept.id == primary_ud.department_id), None)
            if not pdept:
                raise DepartmentInvalidRolesError()
            if data.primary_role_ids is not None:
                allowed = await cls._assignable_role_id_set(pdept.dept_id, login_user)
                requested = {int(x) for x in data.primary_role_ids}
                if not requested.issubset(allowed):
                    raise DepartmentInvalidRolesError()
                replace_ids |= allowed
                picked |= requested
            seen = set()
            secondary_ids = {row.department_id for row in all_uds if not row.is_primary}
            for row in data.affiliate_roles or []:
                dept = by_key.get(str(row.dept_id))
                if row.dept_id in seen or dept is None or dept.id not in secondary_ids:
                    raise DepartmentInvalidRolesError()
                seen.add(row.dept_id)
                if await membership_policy_facts(int(dept.id), final_home) is None:
                    # Old forms may submit a displayed foreign row with no policy; never grant there.
                    if row.role_ids:
                        raise DepartmentInvalidRolesError()
                    continue
                allowed = await cls._assignable_role_id_set(dept.dept_id, login_user)
                requested = {int(x) for x in row.role_ids}
                if not requested.issubset(allowed):
                    raise DepartmentInvalidRolesError()
                replace_ids |= allowed
                picked |= requested
        if picked & revoke_ids:
            raise DepartmentInvalidRolesError()
        replace_ids |= revoke_ids
        new_roles = (role_ids_user - replace_ids) | picked

        if AdminRole in new_roles:
            raise DepartmentInvalidRolesError()

        if edit_mode == "local_primary" and data.primary_department_id is not None:
            from bisheng.department.application.business_scope import load_policy_edit_department

            target = await load_policy_edit_department(int(data.primary_department_id))
            if not target:
                raise DepartmentNotFoundError()
            if not await cls._department_in_admin_writable_scope(login_user, target):
                raise DepartmentPermissionDeniedError()
            primary_row = await UserDepartmentDao.aget_user_primary_department(user_id)
            cur_pid = int(primary_row.department_id) if primary_row else None
            if cur_pid is None or cur_pid != int(target.id):
                await cls._apply_local_primary_department_change(
                    user_id,
                    int(target.id),
                    login_user,
                )

        if edit_mode != "affiliate" and data.group_ids is not None:
            from bisheng.user_group.domain.services.user_group_service import (
                UserGroupService,
            )

            req = [int(x) for x in data.group_ids]
            with directory_business_data_scope():
                await UserGroupService.areplace_user_memberships(
                    user_id,
                    req,
                    login_user,
                )

        from bisheng.user.application.policy_bindings import replace_policy_bindings

        await replace_policy_bindings(user_id, final_home, replace_ids, picked, operator_id=login_user.user_id)
