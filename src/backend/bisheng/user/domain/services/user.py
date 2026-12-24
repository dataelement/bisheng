from base64 import b64decode
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

import rsa
from fastapi import Depends, HTTPException, Request, UploadFile
from loguru import logger
from minio.error import MinioException
from urllib3.exceptions import HTTPError

from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.errcode.storage import BrowserObjectBucketError
from bisheng.common.errcode.user import (
    AmbiguousAccountError,
    CaptchaError,
    UserForbiddenError,
    UserNoRoleForLoginError,
    UserNoWebMenuForLoginError,
    UserPasswordExpireError,
    UserPasswordMaxTryError,
    UserPasswordStrengthError,
    UserValidateError,
)
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.common.schemas.telemetry.event_data_schema import UserLoginEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.core.context.base import ContextError
from bisheng.core.context.tenant import (
    DEFAULT_TENANT_ID,
    bypass_tenant_filter,
    current_tenant_id,
    set_current_tenant_id,
)
from bisheng.core.database import get_async_db_session
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.browser_object_path import parse_browser_object_reference
from bisheng.core.storage.minio.minio_manager import get_minio_storage, get_minio_storage_sync
from bisheng.database.constants import AdminRole, DefaultRole
from bisheng.database.models.department import DepartmentDao
from bisheng.database.models.user_group import UserGroupDao
from bisheng.permission.domain.services.legacy_rbac_sync_service import LegacyRBACSyncService
from bisheng.user.domain.models.user import User, UserCreate, UserDao, UserLogin, UserRead
from bisheng.utils import generate_uuid, get_request_ip, md5_hash
from bisheng.utils.constants import RSA_KEY

from ..const import USER_CURRENT_SESSION, USER_PASSWORD_ERROR
from .auth import AuthJwt, LoginUser
from .captcha import verify_captcha

if TYPE_CHECKING:
    from bisheng.api.v1.schemas import CreateUserReq

# Allowed avatar file types and their MIME types
ALLOWED_AVATAR_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MAX_AVATAR_SIZE = 10 * 1024 * 1024  # 10MB
AVATAR_OBJECT_PREFIX = "avatar/"


class UserService:
    @classmethod
    def list_management_users(cls, user_ids=None, keyword=None, page=0, limit=0):
        from bisheng.user.domain.repositories.management_search_repository import ManagementSearchRepository

        try:
            return ManagementSearchRepository.list_users(user_ids, keyword, page, limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @staticmethod
    def management_department_hints(user_ids):
        from bisheng.user.domain.repositories.management_search_repository import ManagementSearchRepository

        return ManagementSearchRepository.department_hints(user_ids)

    @staticmethod
    def _dsh_enabled() -> bool:
        return True

    @classmethod
    def _persist_profile_in_session(cls, session, changed: User, *, from_sync: bool = False) -> User:
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        user, profile_changed = UserDshProfileRepository.apply_detached_changes(session, changed, from_sync=from_sync)
        if cls._dsh_enabled() and profile_changed:
            cls._record_profile_in_session(session, user)
        return UserDshProfileRepository.detach(session, user)

    @staticmethod
    def _record_profile_in_session(session, user: User):
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        snapshot = UserDshProfileRepository.bump_snapshot(session, user)
        return snapshot

    @classmethod
    def persist_profile_update(cls, changed: User, *, session_scope=None, from_sync: bool = False) -> User:
        """Persist user changes and local profile version in the same transaction."""
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        with (session_scope or UserDshProfileRepository.transaction)() as session:
            return cls._persist_profile_in_session(session, changed, from_sync=from_sync)

    @classmethod
    async def apersist_profile_update(cls, changed: User, *, from_sync: bool = False) -> User:
        async with get_async_db_session() as session:
            user = await session.run_sync(
                lambda sync: cls._persist_profile_in_session(sync, changed, from_sync=from_sync)
            )
            await session.commit()
            return user

    @classmethod
    async def activate_tenant_with_profile(cls, user_id: int, tenant_id: int):
        """Keep membership, JWT version and local profile version in one transaction."""
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        async with get_async_db_session() as session:

            def activate(sync):
                user = UserDshProfileRepository.activate_tenant(sync, user_id, tenant_id)
                cls._record_profile_in_session(sync, user)

            await session.run_sync(activate)
            await session.commit()

    @staticmethod
    async def batch_dsh_profiles(user_ids: list[int]) -> dict[int, dict]:
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        async with get_async_db_session() as session:
            return await session.run_sync(lambda sync: UserDshProfileRepository.batch_snapshot(sync, user_ids))

    @classmethod
    async def scan_dsh_profiles(cls, *, after_user_id: int = 0, limit: int = 100):
        """Read a bounded authoritative cursor page for monotonic projection repair."""
        from bisheng.user.domain.repositories.dsh_profile import UserDshProfileRepository

        if not cls._dsh_enabled():
            return {"items": [], "next_user_id": after_user_id, "has_more": False}
        async with get_async_db_session() as session:

            def scan(sync):
                ids = UserDshProfileRepository.cursor_ids(sync, after_user_id=after_user_id, limit=limit)
                snapshots = UserDshProfileRepository.batch_snapshot(sync, ids)
                return {
                    "items": list(snapshots.values()),
                    "next_user_id": ids[-1] if ids else after_user_id,
                    "has_more": len(ids) == limit,
                }

            return await session.run_sync(scan)

    @classmethod
    async def ainvalidate_jwt_after_account_disabled(cls, user_id: int) -> None:
        """Invalidate issued JWTs and revoke credentials after account disablement."""
        try:
            await UserDao.aincrement_token_version(user_id)
        except Exception as exc:
            logger.warning(
                "aincrement_token_version failed after account disabled user_id={}: {}",
                user_id,
                type(exc).__name__,
            )
        try:
            from bisheng.database.models.tenant import UserTenantDao
            from bisheng.open_api.domain.models.api_credential import REVOKE_REASON_SUBJECT_DISABLED
            from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService

            membership = await UserTenantDao.aget_active_user_tenant(user_id)
            if membership is not None:
                await PersonalTokenService.cascade_revoke(
                    tenant_id=membership.tenant_id,
                    user_id=user_id,
                    reason=REVOKE_REASON_SUBJECT_DISABLED,
                )
        except Exception as exc:
            # Resolver still rejects the disabled holder after its short cache expires.
            logger.warning(
                "personal token revoke failed after account disabled user_id={}: {}",
                user_id,
                exc,
            )

    @classmethod
    def _normalize_avatar_object_name(cls, avatar: str | None, bucket: str | None = None) -> str | None:
        if not avatar:
            return avatar

        avatar = avatar.strip()
        path = urlsplit(avatar).path if "://" in avatar or avatar.startswith("/") else avatar.split("?", 1)[0]
        reference = parse_browser_object_reference(f"/{path.lstrip('/')}", bucket or "", "")
        if reference:
            path = unquote(reference[1])
        else:
            path = unquote(path).lstrip("/")
            if bucket and path.startswith(f"{bucket}/"):
                path = path[len(bucket) + 1 :]

        if path.startswith(AVATAR_OBJECT_PREFIX):
            return path
        return None

    @classmethod
    def get_avatar_share_link_sync(cls, avatar: str | None) -> str | None:
        if not avatar:
            return avatar

        minio_client = get_minio_storage_sync()
        object_name = cls._normalize_avatar_object_name(avatar, minio_client.bucket)
        if not object_name:
            return avatar
        return minio_client.get_share_link_sync(object_name)

    @classmethod
    async def get_avatar_share_link(cls, avatar: str | None) -> str | None:
        if not avatar:
            return avatar

        minio_client = await get_minio_storage()
        object_name = cls._normalize_avatar_object_name(avatar, minio_client.bucket)
        if not object_name:
            return avatar
        return await minio_client.get_share_link(object_name)

    @classmethod
    async def get_display_avatar_url(cls, user_id: int | None, avatar: str | None) -> str | None:
        avatar = (avatar or "").strip()
        if not avatar:
            return None
        try:
            return await cls.get_avatar_share_link(avatar)
        except (BrowserObjectBucketError, ContextError, MinioException, HTTPError, OSError, ValueError) as error:
            # Avatar storage can fail independently of the verified profile or roster.
            logger.warning("Avatar link unavailable for user {} ({})", user_id, type(error).__name__)
            return None

    @classmethod
    async def build_user_read(cls, user: User, **kwargs) -> UserRead:
        user_data = user.model_dump()
        user_data.update(kwargs)
        user_data["avatar"] = await cls.get_display_avatar_url(user.user_id, user_data.get("avatar"))
        return UserRead(**user_data)

    @classmethod
    def build_user_read_sync(cls, user: User, **kwargs) -> UserRead:
        user_data = user.model_dump()
        user_data.update(kwargs)
        user_data["avatar"] = cls.get_avatar_share_link_sync(user_data.get("avatar"))
        return UserRead(**user_data)

    @classmethod
    def decrypt_password_plain(cls, password: str) -> str:
        """Decrypt RSA before hashing; without RSA configuration use the development plaintext input."""
        if value := get_redis_client_sync().get(RSA_KEY):
            private_key = value[1]
            return rsa.decrypt(b64decode(password), private_key).decode("utf-8")
        return password

    @classmethod
    def decrypt_md5_password(cls, password: str):
        plain = cls.decrypt_password_plain(password)
        return md5_hash(plain)

    @classmethod
    def password_meets_policy(cls, plain: str) -> bool:
        from bisheng.user.domain.rules.identity import password_meets_policy

        return password_meets_policy(plain)

    @classmethod
    def validate_password_strength(cls, plain: str) -> None:
        if not cls.password_meets_policy(plain):
            raise UserPasswordStrengthError()

    @classmethod
    def decrypt_md5_password_strict(cls, password: str) -> str:
        """Decrypt to plaintext, enforce the strength policy, then MD5.

        Use at every point that *sets* a new password (register, admin
        create / reset, change password). Login and old-password checks must
        keep using decrypt_md5_password so existing weak passwords still work.
        """
        plain = cls.decrypt_password_plain(password)
        cls.validate_password_strength(plain)
        return md5_hash(plain)

    @classmethod
    async def create_user(cls, request: Request, login_user: LoginUser, req_data: "CreateUserReq"):
        """
        Create User
        """
        user = User(
            user_name=req_data.user_name,
            password=cls.decrypt_md5_password_strict(req_data.password),
            source="local",
            external_id=req_data.external_id if req_data.external_id is not None else req_data.user_name,
        )
        group_ids = []
        role_ids = []
        for one in req_data.group_roles or []:
            group_ids.append(one.group_id)
            role_ids.extend(one.role_ids)
        group_ids = list(dict.fromkeys(group_ids))
        role_ids = list(dict.fromkeys(role_ids))
        if not role_ids:
            role_ids = [DefaultRole]
        from bisheng.common.errcode.role import RolePermissionDeniedError
        from bisheng.common.request_scope import get_admitted_request_scope
        from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
        from bisheng.department.application.business_scope import department_policy_facts
        from bisheng.department.application.directory import initialize_account_at_mount, management_directory_facts
        from bisheng.role.application.effective_roles import validate_policy_role_ids
        from bisheng.tenant.domain.services.user_tenant_sync_service import UserTenantSyncService
        from bisheng.user.application.policy_bindings import grant_policy_bindings

        admitted = get_admitted_request_scope()
        target = admitted.tenant_id if admitted is not None and admitted.kind == "tenant" else 1
        directory = await management_directory_facts(target) if target != 1 else None
        facts = await department_policy_facts(directory.root_id) if directory else None
        await validate_policy_role_ids(target, role_ids, facts.ancestor_ids if facts else ())
        if group_ids:
            from bisheng.database.models.group import GroupDao

            groups = GroupDao.get_group_by_ids(group_ids)
            if {row.id for row in groups} != set(group_ids) or any(row.tenant_id != target for row in groups):
                raise RolePermissionDeniedError()
        from bisheng.user.domain.services.account_identity_service import AccountIdentityService

        user = AccountIdentityService.create_local(user, group_ids=group_ids, role_ids=[])
        if directory is not None:
            home = await initialize_account_at_mount(user, directory, login_user)
            if home.id != target:
                raise RolePermissionDeniedError()
        else:
            # Preserve legacy unassigned Root accounts; a child view uses its proven mount above.
            with tenant_execution_scope(1), strict_tenant_filter():
                home = await UserTenantSyncService.sync_user(user.user_id)
        await grant_policy_bindings(user.user_id, home.id, role_ids, operator_id=login_user.user_id)
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.utils import get_request_ip

        AuditLogService.record(
            operator_id=login_user.user_id,
            operator_name=login_user.user_name,
            system_id="system",
            event_type="create_local_user",
            object_type="user_conf",
            object_id=str(user.user_id),
            object_name=user.user_name,
            ip_address=get_request_ip(request),
            note="来源=系统管理；结果=成功",
        )
        return user

    @staticmethod
    def get_error_password_key(user_id: int) -> str:
        return USER_PASSWORD_ERROR.format(int(user_id))

    @staticmethod
    def _home_tenant_id(user_id: int) -> int | None:
        """Home tenant for login-time audit rows, which are written before any tenant context exists."""
        if not user_id:
            return None
        from bisheng.database.models.tenant import UserTenantDao

        try:
            active = UserTenantDao.get_active_user_tenant(user_id)
        except Exception:
            logger.opt(exception=True).warning("login audit home tenant lookup failed user_id={}", user_id)
            return None
        return active.tenant_id if active else None

    @classmethod
    def _audit_login_failure(
        cls, request, *, account: str, reason: str, user_id: int = 0, source: str = "密码登录"
    ) -> None:
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.utils import get_request_ip

        home_tenant_id = cls._home_tenant_id(user_id)
        AuditLogService.record(
            tenant_id=home_tenant_id,
            operator_tenant_id=home_tenant_id,
            operator_id=user_id,
            operator_name=account if user_id else "system",
            system_id="system",
            event_type="user_login",
            object_type="none",
            object_name=account,
            ip_address=get_request_ip(request),
            note=f"结果=失败；原因={reason}；来源={source}",
        )

    @classmethod
    def _audit_auto_forbid(cls, request, db_user) -> None:
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.utils import get_request_ip

        AuditLogService.record(
            tenant_id=cls._home_tenant_id(db_user.user_id),
            operator_tenant_id=DEFAULT_TENANT_ID,  # system trigger, spec §5.4
            operator_id=0,
            operator_name="system",
            system_id="system",
            event_type="forbid_user",
            object_type="user_conf",
            object_id=str(db_user.user_id),
            object_name=db_user.user_name,
            ip_address=get_request_ip(request),
            note="触发=系统；原因=连续密码错误；结果=成功",
        )

    @classmethod
    async def clear_error_password_key(cls, user_id: int):
        error_key = cls.get_error_password_key(user_id)
        (await get_redis_client()).delete(error_key)

    @classmethod
    async def judge_user_password(cls, db_user: User, password: str) -> None:
        redis_client = await get_redis_client()

        password_conf = await settings.get_password_conf()
        if not db_user.password:
            raise UserValidateError()

        if db_user.password == password:
            # Determine if the password has not been changed for a long time
            if password_conf.password_valid_period and password_conf.password_valid_period > 0:
                if (datetime.now() - db_user.password_update_time).days >= password_conf.password_valid_period:
                    raise UserPasswordExpireError()
            return

        # Determine if the number of errors needs to be logged
        if not password_conf.login_error_time_window or not password_conf.max_error_times:
            raise UserValidateError()
        # Number of errors plus1
        error_key = cls.get_error_password_key(db_user.user_id)
        error_num = await redis_client.aincr(error_key)
        if error_num == 1:
            # First time setupkeyExpiration date
            await redis_client.aexpire_key(error_key, password_conf.login_error_time_window * 60)
        if error_num and int(error_num) >= password_conf.max_error_times:
            # Maximum number of errors reached, account banned
            db_user.delete = 1
            await UserDao.aupdate_user(db_user)
            await cls.ainvalidate_jwt_after_account_disabled(db_user.user_id)
            raise UserPasswordMaxTryError()
        raise UserValidateError()

    @classmethod
    async def user_register(cls, user: UserCreate):
        # Captcha Verification
        if settings.get_from_db("use_captcha"):
            if not user.captcha_key or not await verify_captcha(user.captcha, user.captcha_key):
                raise CaptchaError()

        from bisheng.user.domain.rules.identity import validate_account, validate_nickname
        from bisheng.user.domain.services.account_identity_service import AccountIdentityService

        validate_account(user.external_id)
        validate_nickname(user.user_name)
        # Validate the stored hash, not the RSA ciphertext (344 characters).
        password_hash = cls.decrypt_md5_password_strict(user.password)
        db_user = User.model_validate(user, update={"password": password_hash})
        db_user.source, db_user.delete, db_user.disable_source = "local", 0, None
        # Under JudgmentadminDoes the user exist
        assigned_tenant_id = await cls._resolve_registration_tenant_id()

        tenant_token = None
        if settings.multi_tenant.enabled:
            tenant_token = set_current_tenant_id(int(assigned_tenant_id))
        try:
            db_user = await AccountIdentityService.acreate_local(db_user, bootstrap=True)
            await LegacyRBACSyncService.sync_user_auth_created(
                db_user.user_id,
                [AdminRole if db_user.user_id == 1 else DefaultRole],
            )

            await cls._ensure_user_default_tenant_association(
                db_user.user_id,
                tenant_id=assigned_tenant_id,
            )
            await cls._ensure_user_guest_department_membership(db_user.user_id)
            if settings.multi_tenant.enabled:
                from bisheng.tenant.domain.services.user_tenant_sync_service import UserTenantSyncService

                await UserTenantSyncService.sync_user(db_user.user_id)
            await cls.areconcile_first_user_dashboard_permissions(db_user.user_id)
            from bisheng.api.services.audit_log import AuditLogService

            # Inside the tenant scope so the row lands in the new user's tenant.
            AuditLogService.record(
                operator_id=db_user.user_id,
                operator_name=db_user.user_name,
                system_id="system",
                event_type="register_user",
                object_type="user_conf",
                object_id=str(db_user.user_id),
                object_name=db_user.user_name,
                note="来源=自助注册；结果=成功",
            )
            return db_user
        finally:
            if tenant_token is not None:
                current_tenant_id.reset(tenant_token)

    @classmethod
    async def areconcile_first_user_dashboard_permissions(cls, user_id: int) -> None:
        """Bind seeded dashboard examples after the first admin is durable."""

        if user_id != 1 or not settings.openfga.enabled:
            return
        from bisheng.api.services.f048_preset_dashboard_bootstrap import (
            reconcile_preset_dashboard_permissions,
        )

        await reconcile_preset_dashboard_permissions()

    @classmethod
    async def _ensure_user_guest_department_membership(cls, user_id: int) -> None:
        """Join the default temporary guest department after registration."""
        from sqlmodel import select

        from bisheng.database.models.department import Department, UserDepartment

        guest_dept_id = "BS@guest"
        async with get_async_db_session() as session:
            dept = (
                await session.exec(
                    select(Department).where(
                        Department.dept_id == guest_dept_id,
                        Department.status == "active",
                    )
                )
            ).first()
            if not dept:
                return
            exists = (
                await session.exec(
                    select(UserDepartment).where(
                        UserDepartment.user_id == user_id,
                        UserDepartment.department_id == dept.id,
                    )
                )
            ).first()
            if exists:
                return
            department_id = int(dept.id)

        from bisheng.department.domain.services.department_service import (
            DepartmentMembershipProjectionService,
        )

        await DepartmentMembershipProjectionService.aadd_member(
            user_id=user_id,
            department_id=department_id,
            is_primary=1,
            source="local",
            operator_id=user_id,
        )

    @classmethod
    async def _resolve_registration_tenant_id(cls) -> int:
        """Resolve the tenant_id used for anonymous self-registration."""
        from bisheng.database.models.tenant import TenantDao

        code = (settings.multi_tenant.default_tenant_code or "default").strip() or "default"
        with bypass_tenant_filter():
            tenant = await TenantDao.aget_by_code(code)
        return int(tenant.id) if tenant else DEFAULT_TENANT_ID

    @classmethod
    async def _ensure_user_default_tenant_association(
        cls,
        user_id: int,
        tenant_id: int | None = None,
    ) -> int:
        """Ensure a user has a default tenant row and return its tenant_id."""
        from bisheng.database.models.tenant import UserTenantDao

        existing = await UserTenantDao.aget_user_tenants(user_id)
        if existing:
            for row in existing:
                if getattr(row, "is_default", 0) == 1:
                    return int(row.tenant_id)
            return int(existing[0].tenant_id)
        if tenant_id is None:
            tenant_id = await cls._resolve_registration_tenant_id()
        await UserTenantDao.aadd_user_to_tenant(user_id=user_id, tenant_id=tenant_id, is_default=1)
        return int(tenant_id)

    @classmethod
    async def _reject_login_if_user_has_no_usable_access(
        cls,
        db_user: User,
        *,
        role_ids: list[int] | None = None,
        is_department_admin: bool | None = None,
    ) -> UnifiedResponseModel | None:
        """Reject users without any role or organizational administration, or without an effective entry menu.

        In approval mode, a top-level workstation or admin menu alone is sufficient for entry.

        No service-account guard is needed here: service accounts are not rows
        of ``user`` (F053 design K15 / K17), so no login path can ever hand one
        in as ``db_user``.
        """
        # Before middleware establishes tenant context, verify the real home
        # policy and independent administration. Bypass permits fact reads;
        # it does not make foreign ordinary bindings effective.
        with bypass_tenant_filter():
            from bisheng.role.application.effective_roles import load_effective_roles

            policy = await load_effective_roles(db_user.user_id)
            resolved_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
            if AdminRole in resolved_role_ids:
                return None
            if await LoginUser.is_home_tenant_admin(db_user.user_id, policy=policy):
                return None
            if is_department_admin is None:
                is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(db_user.user_id))
            if not resolved_role_ids:
                if is_department_admin:
                    return None
                group_admins = await UserGroupDao.aget_user_admin_group(db_user.user_id)
                if group_admins:
                    return None
                return UserNoRoleForLoginError.return_resp()

            if is_department_admin:
                return None

            if not await LoginUser.user_has_workbench_or_admin_effective_menu(
                db_user,
                role_ids=resolved_role_ids,
                is_department_admin=is_department_admin,
            ):
                return UserNoWebMenuForLoginError.return_resp()
            return None

    @classmethod
    async def authenticate_password(cls, request: Request, user: UserLogin):
        """Validate password identity and Home policy without issuing credentials."""

        if await settings.aget_from_db("use_captcha"):
            if not user.captcha_key or not await verify_captcha(user.captcha, user.captcha_key):
                cls._audit_login_failure(request, account=user.user_name, reason="验证码错误")
                raise CaptchaError()

        from bisheng.user.domain.services.account_identity_service import AccountIdentityService

        try:
            db_user = await AccountIdentityService.aresolve_login(user.user_name)
        except UserForbiddenError:
            cls._audit_login_failure(request, account=user.user_name, reason="账号已停用")
            return UserForbiddenError.return_resp()
        except AmbiguousAccountError:
            cls._audit_login_failure(request, account=user.user_name, reason="账号匹配多个用户")
            raise
        if db_user is None:
            cls._audit_login_failure(request, account=user.user_name, reason="账号不存在")
            return UserValidateError.return_resp()
        password = cls.decrypt_md5_password(user.password)
        try:
            await cls.judge_user_password(db_user, password)
        except UserPasswordExpireError:
            cls._audit_login_failure(request, account=db_user.user_name, reason="密码已过期", user_id=db_user.user_id)
            raise
        except UserPasswordMaxTryError:
            cls._audit_login_failure(request, account=db_user.user_name, reason="连续密码错误", user_id=db_user.user_id)
            cls._audit_auto_forbid(request, db_user)
            raise
        except UserValidateError:
            cls._audit_login_failure(request, account=db_user.user_name, reason="密码错误", user_id=db_user.user_id)
            return UserValidateError.return_resp()

        await cls.clear_error_password_key(db_user.user_id)

        # Multi-tenant login flow
        tenant_id = None
        requires_tenant_selection = False
        tenants_list = None

        if settings.multi_tenant.enabled:
            from bisheng.common.errcode.tenant import (
                NoTenantsAvailableError,
                TenantDisabledError,
            )
            from bisheng.database.models.department import (
                UserDepartmentDao,
            )
            from bisheng.database.models.tenant import TenantDao, UserTenantDao

            # Reject login when the user's primary department mounts to a
            # disabled child tenant. TenantResolver intentionally walks past
            # non-active mount points to keep users functional during
            # archive/orphan transitions; ``disabled`` is different — PRD
            # treats it as a member-level freeze. Without this guard a member
            # of a disabled tenant would get fallback-routed to Root and log
            # in normally, which contradicts the operator's intent.
            with bypass_tenant_filter():
                primary_dept = await UserDepartmentDao.aget_user_primary_department(
                    db_user.user_id,
                )
                if primary_dept is not None:
                    mount_dept = await DepartmentDao.aget_ancestors_with_mount(
                        primary_dept.department_id,
                    )
                    if mount_dept is not None and mount_dept.mounted_tenant_id:
                        mount_tenant = await TenantDao.aget_by_id(
                            mount_dept.mounted_tenant_id,
                        )
                        if mount_tenant is not None and mount_tenant.status == "disabled":
                            cls._audit_login_failure(
                                request, account=db_user.user_name, reason="租户已禁用", user_id=db_user.user_id
                            )
                            raise TenantDisabledError()

            user_tenants = await UserTenantDao.aget_user_tenants_with_details(db_user.user_id)
            active_tenants = [t for t in user_tenants if t.get("status") == "active"]

            if len(active_tenants) == 0:
                # Attach legacy users without membership to the configured default tenant when available.
                code = (settings.multi_tenant.default_tenant_code or "default").strip() or "default"
                with bypass_tenant_filter():
                    default_tenant = await TenantDao.aget_by_code(code)
                    if default_tenant is None:
                        default_tenant = await TenantDao.aget_by_id(DEFAULT_TENANT_ID)
                if default_tenant and default_tenant.status == "active":
                    await UserTenantDao.aadd_user_to_tenant(
                        user_id=db_user.user_id,
                        tenant_id=default_tenant.id,
                        is_default=1,
                    )
                    user_tenants = await UserTenantDao.aget_user_tenants_with_details(db_user.user_id)
                    active_tenants = [t for t in user_tenants if t.get("status") == "active"]
                if len(active_tenants) == 0:
                    cls._audit_login_failure(
                        request, account=db_user.user_name, reason="没有可用租户", user_id=db_user.user_id
                    )
                    raise NoTenantsAvailableError()
            elif len(active_tenants) == 1:
                tenant_id = active_tenants[0]["tenant_id"]
                await UserTenantDao.aupdate_last_access_time(db_user.user_id, tenant_id)
            else:
                # Multiple tenants: issue temporary JWT with tenant_id=0
                tenant_id = 0
                requires_tenant_selection = True
                tenants_list = active_tenants

        # v2.5.1 F012: resolve canonical leaf tenant + bump token_version.
        # sync_user is a no-op when the resolved leaf already matches the
        # active user_tenant row; otherwise it swaps the row, writes the
        # audit log and rewrites FGA tuples. A failure cannot authorize a
        # guessed legacy home before the current policy is verified.
        try:
            from bisheng.tenant.domain.constants import UserTenantSyncTrigger
            from bisheng.tenant.domain.services.user_tenant_sync_service import (
                UserTenantSyncService,
            )

            leaf = await UserTenantSyncService.sync_user(
                db_user.user_id,
                trigger=UserTenantSyncTrigger.LOGIN,
            )
            # Override tenant_id for JWT payload — the resolver is the
            # authoritative source for leaf tenancy in v2.5.1.
            if leaf is not None and getattr(leaf, "id", None):
                tenant_id = leaf.id
        except Exception as exc:
            from bisheng.common.errcode.base import BaseErrorCode
            from bisheng.common.errcode.role import RolePolicyUnavailableError

            if isinstance(exc, BaseErrorCode):
                raise
            logger.exception("Login tenant synchronization failed for user={}", db_user.user_id)
            raise RolePolicyUnavailableError() from exc

        from bisheng.role.application.effective_roles import load_effective_roles

        policy = await load_effective_roles(db_user.user_id, expected_home_tenant_id=tenant_id)
        login_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
        with bypass_tenant_filter():
            login_is_department_admin = False
            if not policy.is_identity_admin:
                login_is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(db_user.user_id))
        no_role_resp = await cls._reject_login_if_user_has_no_usable_access(
            db_user, role_ids=login_role_ids, is_department_admin=login_is_department_admin
        )
        if no_role_resp is not None:
            cls._audit_login_failure(request, account=db_user.user_name, reason="没有可用权限", user_id=db_user.user_id)
            return no_role_resp

        # Block login when the resolved leaf tenant is disabled/archived.
        # Without this gate the JWT is issued and the very next request gets
        # 403'd by the tenant-status middleware — users see "logged in then
        # immediately kicked out" instead of a clear error on the login form.
        # DB.status is authoritative; Redis blacklist is a defensive cross-check.
        if settings.multi_tenant.enabled and tenant_id and tenant_id > 0:
            from bisheng.common.errcode.tenant import TenantDisabledError
            from bisheng.database.models.tenant import TenantDao

            with bypass_tenant_filter():
                tenant_obj = await TenantDao.aget_by_id(tenant_id)
            if not tenant_obj or tenant_obj.status != "active":
                cls._audit_login_failure(
                    request, account=db_user.user_name, reason="租户已禁用", user_id=db_user.user_id
                )
                raise TenantDisabledError()
            try:
                from bisheng.tenant.domain.services.tenant_service import DISABLED_TENANT_KEY

                redis_client = await get_redis_client()
                if await redis_client.aget(DISABLED_TENANT_KEY.format(tenant_id)):
                    cls._audit_login_failure(
                        request, account=db_user.user_name, reason="租户已禁用", user_id=db_user.user_id
                    )
                    raise TenantDisabledError()
            except TenantDisabledError:
                raise
            except Exception as exc:
                logger.debug(
                    "tenant blacklist check skipped for tenant {}: {}",
                    tenant_id,
                    type(exc).__name__,
                )

        from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity

        fresh_token_version = await UserDao.aget_token_version(db_user.user_id)
        return PasswordLoginIdentity(
            user=db_user,
            tenant_id=tenant_id or DEFAULT_TENANT_ID,
            role_ids=tuple(login_role_ids),
            is_department_admin=login_is_department_admin,
            token_version=fresh_token_version,
            requires_tenant_selection=requires_tenant_selection,
            tenants_list=tenants_list,
        )

    @classmethod
    async def complete_password_login(cls, request, identity):
        from bisheng.api.services.audit_log import AuditLogService

        login_user = await LoginUser.init_login_user(
            identity.user.user_id, identity.user.user_name, role_ids=identity.role_ids
        )
        AuditLogService.user_login(login_user, get_request_ip(request))
        await telemetry_service.log_event(
            user_id=identity.user.user_id,
            event_type=BaseTelemetryTypeEnum.USER_LOGIN,
            trace_id=trace_id_var.get(),
            event_data=UserLoginEventData(method="password"),
            tenant_id=identity.tenant_id,
        )
        entry = await LoginUser.user_entry_payload_for_read(
            identity.user, role_ids=identity.role_ids, is_department_admin=identity.is_department_admin
        )
        return entry, login_user.is_global_super

    @classmethod
    async def user_login(cls, request: Request, user: UserLogin, auth_jwt: AuthJwt = Depends()):
        """Compatibility adapter; identity validation is shared with /auth/login."""
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity

        identity = await cls.authenticate_password(request, user)
        if not isinstance(identity, PasswordLoginIdentity):
            return identity
        db_user, tenant_id = identity.user, identity.tenant_id
        login_role_ids = list(identity.role_ids)
        login_is_department_admin = identity.is_department_admin
        fresh_token_version = identity.token_version
        requires_tenant_selection, tenants_list = identity.requires_tenant_selection, identity.tenants_list

        if getattr(request, "headers", {}).get("origin") or settings.platform_auth.mobile_cutover_ready is True:
            from bisheng.common.errcode.platform_auth import PlatformAuthError
            from bisheng.user.domain.services.platform_transport import deliver, require_origin
            from bisheng.user.platform_auth_runtime import platform_auth_service

            if request.headers.get("origin"):
                require_origin(request)
            elif settings.platform_auth.mobile_cutover_ready:
                raise PlatformAuthError(
                    "client_upgrade_required", minimum_client_version=settings.platform_auth.minimum_client_version
                )
            issued = await platform_auth_service().issue(db_user.user_id, tenant_id or DEFAULT_TENANT_ID, "bisheng-web")
            entry, _ = await cls.complete_password_login(request, identity)
            issued["default_entry"] = entry.get("default_entry", issued["default_entry"])
            return resp_200(deliver(auth_jwt.res, request, issued))

        # gen jwt token
        access_token = LoginUser.create_access_token(
            user=db_user,
            auth_jwt=auth_jwt,
            tenant_id=tenant_id,
            token_version=fresh_token_version,
        )

        # set cookies
        LoginUser.set_access_cookies(access_token, auth_jwt=auth_jwt)

        # Set the logged in user's currentcookie, .jwtValid for an additional hour
        redis_client = await get_redis_client()
        await redis_client.aset(
            USER_CURRENT_SESSION.format(db_user.user_id),
            access_token,
            auth_jwt.cookie_conf.jwt_token_expire_time + 3600,
        )

        # Log Audit Logs
        login_user = await LoginUser.init_login_user(
            db_user.user_id,
            db_user.user_name,
            role_ids=login_role_ids,
        )
        AuditLogService.user_login(login_user, get_request_ip(request))

        # RecordTelemetryJournal
        await telemetry_service.log_event(
            user_id=db_user.user_id,
            event_type=BaseTelemetryTypeEnum.USER_LOGIN,
            trace_id=trace_id_var.get(),
            event_data=UserLoginEventData(method="password"),
            tenant_id=identity.tenant_id,
        )

        # Build response with tenant info. is_global_super is already a bool
        # on LoginUser, populated by init_login_user; surface it so the
        # frontend can render admin menus without a /user/info round-trip.
        entry = await LoginUser.user_entry_payload_for_read(
            db_user,
            role_ids=login_role_ids,
            is_department_admin=login_is_department_admin,
        )
        extra_fields = {
            "access_token": access_token,
            "is_global_super": login_user.is_global_super,
            **entry,
        }
        if requires_tenant_selection:
            extra_fields["requires_tenant_selection"] = True
            extra_fields["tenants"] = tenants_list
        if tenant_id and tenant_id > 0:
            extra_fields["tenant_id"] = tenant_id
            tenant_info = next((t for t in (tenants_list or []) if t.get("tenant_id") == tenant_id), None)
            if not tenant_info and settings.multi_tenant.enabled:
                from bisheng.database.models.tenant import TenantDao

                with bypass_tenant_filter():
                    t_obj = await TenantDao.aget_by_id(tenant_id)
                if t_obj:
                    extra_fields["tenant_name"] = t_obj.tenant_name

        return resp_200(await cls.build_user_read(db_user, **extra_fields))

    @classmethod
    def get_user_all_info(
        cls,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        user_ids: list[int] | None = None,
        page: int = 1,
        page_size: int = 100,
    ) -> list[User]:
        """Get user information, including user group and role information"""
        return UserDao.get_user_with_group_role(
            page=page, page_size=page_size, user_ids=user_ids, start_time=start_time, end_time=end_time
        )

    @classmethod
    def get_first_user(cls) -> User | None:
        """Get the first user"""
        return UserDao.get_first_user()

    @classmethod
    async def get_user_by_id(cls, user_id: int) -> User | None:
        """Get user by username"""
        return await UserDao.aget_user(user_id)

    @classmethod
    async def update_avatar(cls, user_id: int, file: UploadFile) -> str:
        """
        Update user avatar
        :param user_id: User ID
        :param file: Uploaded avatar file
        :return: Avatar URL
        """
        # Validate file type
        if file.content_type not in ALLOWED_AVATAR_TYPES:
            raise HTTPException(status_code=400, detail="Invalid file type. Allowed types: jpg, png, webp, gif")

        # Read file content to check size
        content = await file.read()
        if len(content) > MAX_AVATAR_SIZE:
            raise HTTPException(status_code=400, detail="File size exceeds limit. Maximum size: 10MB")

        user = await UserDao.aget_user(user_id)
        if user is None or user.delete != 0:
            raise UserValidateError()

        # Generate object name for MinIO
        file_ext = ALLOWED_AVATAR_TYPES[file.content_type]
        object_name = f"avatar/{user_id}/{generate_uuid()}{file_ext}"

        # Prepare the response before changing the profile. Signing does not require the object to exist.
        minio_client = await get_minio_storage()
        avatar_url = await minio_client.get_share_link(object_name)
        await minio_client.put_object(
            object_name=object_name,
            file=content,
            content_type=file.content_type,
        )

        user.avatar = object_name
        await UserDao.aupdate_user(user)
        return avatar_url
