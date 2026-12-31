import asyncio
import functools
import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cached_property
from typing import Any, Self

import jwt
from fastapi import Depends, Request, Response
from pydantic import BaseModel, Field, PrivateAttr
from starlette.websockets import WebSocket

from bisheng.approval.domain.services.user_menu_access_service import UserMenuAccessService
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.exceptions.auth import JWTDecodeError
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import DEFAULT_TENANT_ID
from bisheng.core.session_activity import record_authenticated_activity
from bisheng.database.constants import AdminRole
from bisheng.database.models.department import DepartmentDao
from bisheng.database.models.group import GroupDao
from bisheng.database.models.role_access import AccessType, RoleAccessDao, WebMenuResource
from bisheng.database.models.user_group import UserGroupDao
from bisheng.role.domain.menu import UPLOAD, UPLOAD_OFF

from ..models.user import User, UserDao
from ..models.user_role import UserRoleDao

logger = logging.getLogger(__name__)

# Organization administrators receive the admin-console parent and system menu.
# All other business menus continue to come from role or personal grants.
_ORGANIZATION_ADMIN_WEB_MENU_SYSTEM = frozenset({"admin", "system_config", "sys"})

# Disabled parent menu sections keep stored child grants inactive, matching Roles.tsx.
_WORKBENCH_ENTRY_KEYS = frozenset({"workstation", "frontend"})
_ADMIN_ENTRY_KEYS = frozenset({"admin", "backend"})
_ROLE_UI_WORKBENCH_CHILDREN = frozenset(
    {
        "home",
        "capabilities",
        "square",
        "linsight_task_mode",
        WebMenuResource.UPLOAD_PERSONAL_SKILL.value,
        "apps",
        "subscription",
        "knowledge_space",
    }
)
_ROLE_UI_ADMIN_CHILDREN = frozenset(
    {
        "board",
        "model",
        "log",
        "knowledge",
        "create_knowledge",
        "build",
        "create_app",
        "plugin_workbench",
        "plugin_workbench_cloud",
        "evaluation",
        "dataset",
        "mark_task",
    }
)
# Second-level toggles that stay inactive while their visible parent option is off (Roles.tsx).
_ROLE_UI_CHILD_DEPENDENTS: dict[str, frozenset[str]] = {
    "plugin_workbench": frozenset({"plugin_workbench_cloud"}),
}

# Login requires an effective menu on either surface, including parent-only approval access.
_WEB_MENU_WORKBENCH_ALL = frozenset(
    {
        "workstation",
        "frontend",
        "home",
        "capabilities",
        "square",
        "linsight_task_mode",
        WebMenuResource.UPLOAD_PERSONAL_SKILL.value,
        "apps",
        "subscription",
        "knowledge_space",
    }
)
_WEB_MENU_ADMIN_ALL = frozenset(
    {
        "admin",
        "backend",
        "build",
        "create_app",
        "plugin_workbench",
        "plugin_workbench_cloud",
        "knowledge",
        "create_knowledge",
        "model",
        "tool",
        "mcp",
        "channel",
        "evaluation",
        "dataset",
        "mark_task",
        "board",
        "create_dashboard",
    }
)


def _effective_web_menu_strip_orphans(web_menu: list[str]) -> list[str]:
    """Drop second-level menu keys when their parent entry is absent."""
    s = set(web_menu)
    if not (s & _WORKBENCH_ENTRY_KEYS):
        s -= _ROLE_UI_WORKBENCH_CHILDREN
    if not (s & _ADMIN_ENTRY_KEYS):
        s -= _ROLE_UI_ADMIN_CHILDREN
    for parent, dependents in _ROLE_UI_CHILD_DEPENDENTS.items():
        if parent not in s:
            s -= dependents
    return list(s)


# F048 retires AccessType as a business-resource authorization input. Keeping
# these values explicit lets old callers fail loudly instead of falling back to
# the role_access table and creating a second ALLOW path.
_F048_RETIRED_ACCESS_TYPES = frozenset(
    {
        AccessType.KNOWLEDGE,
        AccessType.KNOWLEDGE_WRITE,
        AccessType.ASSISTANT_READ,
        AccessType.ASSISTANT_WRITE,
        AccessType.GPTS_TOOL_READ,
        AccessType.GPTS_TOOL_WRITE,
        AccessType.WORKFLOW,
        AccessType.WORKFLOW_WRITE,
        AccessType.DASHBOARD,
        AccessType.DASHBOARD_WRITE,
    }
)
_ACCESS_TYPE_TO_REBAC: dict[
    AccessType,
    tuple[tuple[str, str], ...],
] = {}


class AuthJwt:
    def __init__(self, req: Request = None, res: Response = None):
        self.req = req
        self.res = res
        # Deferred import: jwt_secret pulls the config table DAO, which must not
        # load before the database package is initialised.
        from bisheng.user.domain.services.jwt_secret import resolve_jwt_secret

        self.jwt_secret = resolve_jwt_secret()
        self.cookie_conf = settings.cookie_conf
        self._access_cookie_key = "access_token_cookie"
        self._encode_algorithm = "HS256"
        self._decode_algorithms = [self._encode_algorithm]

    def create_access_token(self, subject: dict, *, expires_in: int | None = None) -> str:
        """create jwt token"""
        if isinstance(subject, dict):
            subject = json.dumps(subject)
        payload = {
            "sub": subject,
            "exp": int(datetime.now(UTC).timestamp())
            + (expires_in if expires_in is not None else self.cookie_conf.jwt_token_expire_time),
            "iss": self.cookie_conf.jwt_iss,
        }
        token = jwt.encode(payload, self.jwt_secret, algorithm=self._encode_algorithm)
        return token

    def set_access_token(self, token: str, response: Response = None, max_age: int | None = None) -> None:
        """set jwt token to cookie"""
        response = response or self.res
        response.set_cookie(
            self._access_cookie_key,
            token,
            max_age=max_age or self.cookie_conf.max_age,
            path=self.cookie_conf.path,
            domain=self.cookie_conf.domain,
            secure=self.cookie_conf.secure,
            httponly=self.cookie_conf.httponly,
            samesite=self.cookie_conf.samesite,
        )

    def unset_access_token(self) -> None:
        self.res.delete_cookie(self._access_cookie_key, path=self.cookie_conf.path, domain=self.cookie_conf.domain)

    def get_subject(
        self, auth_from: str = "request", token: str | None = None, websocket: WebSocket | None = None
    ) -> dict:
        """decode jwt token"""
        if auth_from == "request":
            if not token:
                token = self.request_access_token()
        elif auth_from == "websocket":
            if websocket:
                token = websocket.cookies.get(self._access_cookie_key)
        elif auth_from == "headers":
            if not token:
                token = self.req.headers.get("Authorization").split(" ")[-1]
        else:
            raise ValueError("unsupported auth_from value")
        return self.decode_jwt_token(token)

    def request_access_token(self) -> str | None:
        """Cookie first, then Bearer. Phone clients only send the header."""
        if self.req is None:
            return None
        from bisheng.user.domain.services.platform_transport import access_credential

        platform = access_credential(self.req)
        if platform:
            return platform
        token = self.req.cookies.get(self._access_cookie_key)
        if token:
            return token
        authorization = (self.req.headers.get("Authorization") or "").strip()
        if authorization.lower().startswith("bearer "):
            return authorization[7:].strip() or None
        return None

    def decode_jwt_token(self, token: str | None) -> dict:
        """decode jwt token"""
        from bisheng.user.domain.services.platform_identity import is_platform_token

        if not token:
            raise JWTDecodeError(status_code=401, message="Authentication required")
        if is_platform_token(token):
            from bisheng.user.platform_auth_runtime import platform_auth_service

            claims = platform_auth_service().decode(token)
            return {
                "user_id": int(claims["sub"]),
                "user_name": "",
                "tenant_id": int(claims["tenant_id"]),
                "token_version": claims["token_version"],
                "platform_session": claims["session_id"],
            }
        try:
            payload = jwt.decode(
                token, self.jwt_secret, issuer=self.cookie_conf.jwt_iss, algorithms=self._decode_algorithms
            )
            subject = json.loads(payload.get("sub"))
            if (
                settings.platform_auth.reject_legacy_web_tokens
                and settings.platform_auth.mobile_cutover_ready
                and "dsh_web_session" not in subject
            ):
                from bisheng.common.errcode.platform_auth import PlatformAuthError

                raise PlatformAuthError("legacy_web_token_rejected")
            return subject
        except jwt.ExpiredSignatureError as e:
            raise JWTDecodeError(status_code=401, message="Token expired") from e
        except jwt.InvalidSignatureError as e:
            raise JWTDecodeError(status_code=401, message="Invalid token signature") from e
        except Exception as e:
            from bisheng.common.errcode.platform_auth import PlatformAuthError

            if isinstance(e, PlatformAuthError):
                raise
            raise JWTDecodeError(status_code=401, message="Invalid token") from e


class LoginUser(BaseModel):
    _role_policy: object = PrivateAttr(default=None)
    _runtime_credential_reference: dict | None = PrivateAttr(default=None)
    _dsh_web_session_tenant_id: int | None = PrivateAttr(default=None)
    user_id: int
    user_name: str = Field(default="")
    user_role: list[int] = Field(default_factory=list, description="Users GroupsIDVertical")
    group_cache: dict[int, Any] = Field(default_factory=dict, description="User Group Cache")
    tenant_id: int = Field(default=1, description="Current tenant ID")
    # v2.5.1 F012: JWT invalidation counter carried from JWT payload.
    # Middleware compares this against user.token_version and rejects
    # stale tokens (AC-09). Defaults to 0 so v2.5.0 JWTs still decode.
    token_version: int = Field(
        default=0,
        description="JWT invalidation counter (F012)",
    )
    # Pre-resolved global-super flag, populated by ``init_login_user`` from
    # ``_check_is_global_super`` (FGA tuple + RBAC AdminRole fallback). Kept
    # as a plain field rather than a method so callers and pydantic
    # serialisation share a single source of truth, and so test fixtures
    # can set it directly without mocking helpers.
    is_global_super: bool = Field(
        default=False,
        description="True iff system:global#super_admin",
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        provided_user_role = kwargs.get("user_role")
        self.user_id = kwargs.get("user_id")
        self.user_name = kwargs.get("user_name")
        self.user_role = provided_user_role or []
        self.group_cache = kwargs.get("group_cache", {})
        self.tenant_id = kwargs.get("tenant_id", DEFAULT_TENANT_ID)
        self.is_global_super = bool(kwargs.get("is_global_super", False))
        # token_version is validated by Pydantic Field(default=0) above.

        if provided_user_role is None:
            user_role = UserRoleDao.get_user_roles(self.user_id)
            self.user_role = [user_role.role_id for user_role in user_role]

    @cached_property
    def _check_admin(self):
        if isinstance(self.user_role, list):
            for one in self.user_role:
                if one == AdminRole:
                    return True
        return False

    def is_admin(self):
        return self.is_global_super or self._check_admin

    @staticmethod
    def wrapper_access_check(func):
        """
        Decorator for permissions check
        ifadminThe user does not perform subsequent specific check logic
        """

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if args[0].is_admin():
                return True
            return func(*args, **kwargs)

        return wrapper

    @staticmethod
    def async_wrapper_access_check(func):
        """
        Decorator for asynchronous permission checking
        ifadminThe user does not perform subsequent specific check logic
        """

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            if args[0].is_admin():
                return True
            return await func(*args, **kwargs)

        return wrapper

    def access_check(self, owner_user_id: int, target_id: str, access_type: AccessType) -> bool:
        """Check if the user has permission to a resource.

        F008 adapter: delegates to ReBAC (rebac_check) for mapped AccessType values.
        Falls back to legacy RoleAccessDao for unmapped types (backward compat).
        """
        if access_type in _F048_RETIRED_ACCESS_TYPES:
            raise RuntimeError("Business-resource AccessType checks were retired by F048")
        if self.is_admin():
            return True
        rebac_targets = self._rebac_targets_for_access_type(access_type)
        if rebac_targets:
            from bisheng.permission.domain.services.owner_service import _run_async_safe

            return any(
                _run_async_safe(self.rebac_check(relation, object_type, str(target_id)))
                for relation, object_type in rebac_targets
            )

        # Legacy fallback for unmapped AccessType
        if self.user_id == owner_user_id:
            return True
        if RoleAccessDao.judge_role_access(self.user_role, target_id, access_type):
            return True
        return False

    async def async_access_check(self, owner_user_id: int, target_id: str, access_type: AccessType) -> bool:
        """Async permission check — delegates to ReBAC for mapped types."""
        if access_type in _F048_RETIRED_ACCESS_TYPES:
            raise RuntimeError("Business-resource AccessType checks were retired by F048")
        if self.is_admin():
            return True
        rebac_targets = self._rebac_targets_for_access_type(access_type)
        if rebac_targets:
            results = await asyncio.gather(
                *[self.rebac_check(relation, object_type, str(target_id)) for relation, object_type in rebac_targets]
            )
            return any(results)

        # Legacy fallback for unmapped AccessType
        if self.user_id == owner_user_id:
            return True
        flag = await RoleAccessDao.ajudge_role_access(self.user_role, target_id, access_type)
        return True if flag else False

    @wrapper_access_check
    def copiable_check(self, owner_user_id: int) -> bool:
        """
        Check if the user has permission to copy a resource
        """
        # Determine if it belongs to my resource
        if self.user_id == owner_user_id:
            return True
        return False

    @wrapper_access_check
    def check_group_admin(self, group_id: int) -> bool:
        """
        Check if the user is an administrator of a group
        """
        # Determine if you are an administrator of a user group
        user_group = UserGroupDao.get_user_admin_group(self.user_id)
        if not user_group:
            return False
        for one in user_group:
            if one.group_id == group_id:
                return True
        return False

    @async_wrapper_access_check
    async def async_check_group_admin(self, group_id: int) -> bool:
        """
        Asynchronously check if the user is an administrator of a group
        """
        # Determine if you are an administrator of a user group
        user_group = await UserGroupDao.aget_user_admin_group(self.user_id, group_id)
        if not user_group:
            return False
        for one in user_group:
            if one.group_id == group_id:
                return True
        return False

    @wrapper_access_check
    def check_groups_admin(self, group_ids: list[int]) -> bool:
        """
        Check if the user is an administrator in the user group list, one of which istrue
        """
        user_groups = UserGroupDao.get_user_admin_group(self.user_id)
        for one in user_groups:
            if one.is_group_admin and one.group_id in group_ids:
                return True
        return False

    async def get_user_groups(self, user_id: int) -> list[dict]:
        """Query a list of roles for a user"""
        user_groups = await UserGroupDao.aget_user_group(user_id)
        user_group_ids: list[int] = [one_group.group_id for one_group in user_groups]
        res = []
        for i in range(len(user_group_ids) - 1, -1, -1):
            if self.group_cache.get(user_group_ids[i]):
                res.append(self.group_cache.get(user_group_ids[i]))
                del user_group_ids[i]
        # Query database for role information without caching
        if user_group_ids:
            group_list = await GroupDao.aget_group_by_ids(user_group_ids)
            for group_info in group_list:
                self.group_cache[group_info.id] = {"id": group_info.id, "name": group_info.group_name}
                res.append(self.group_cache.get(group_info.id))
        return res

    async def get_user_group_ids(self, user_id: int | None = None):
        if user_id is None:
            user_id = self.user_id
        user_groups = await UserGroupDao.aget_user_group(user_id)
        return [one_group.group_id for one_group in user_groups]

    def get_user_access_resource_ids(self, access_types: list[AccessType]) -> list[str]:
        """Query accessible resource IDs.

        F008 adapter: delegates to ReBAC list_accessible for mapped AccessType.
        Falls back to legacy RoleAccessDao for unmapped types.
        """
        if any(access_type in _F048_RETIRED_ACCESS_TYPES for access_type in access_types):
            raise RuntimeError("Business-resource AccessType lists were retired by F048")
        rebac_targets = self._rebac_targets_for_access_types(access_types)
        if rebac_targets:
            from bisheng.permission.domain.services.owner_service import _run_async_safe

            merged: dict[str, None] = {}
            for relation, object_type in rebac_targets:
                ids = _run_async_safe(self.rebac_list_accessible(relation, object_type)) or []
                for rid in ids:
                    merged[str(rid)] = None
            return list(merged.keys())

        # Legacy fallback
        role_access = RoleAccessDao.get_role_access_batch(self.user_role, access_types)
        return list({one.third_id for one in role_access})

    async def aget_user_access_resource_ids(self, access_types: list[AccessType]) -> list[str]:
        """Async version — delegates to ReBAC for mapped types."""
        if any(access_type in _F048_RETIRED_ACCESS_TYPES for access_type in access_types):
            raise RuntimeError("Business-resource AccessType lists were retired by F048")
        rebac_targets = self._rebac_targets_for_access_types(access_types)
        if rebac_targets:
            merged: dict[str, None] = {}
            results = await asyncio.gather(
                *[self.rebac_list_accessible(relation, object_type) for relation, object_type in rebac_targets]
            )
            for ids in results:
                for rid in ids or []:
                    merged[str(rid)] = None
            return list(merged.keys())

        # Legacy fallback
        role_access = await RoleAccessDao.aget_role_access_batch(self.user_role, access_types)
        return list({one.third_id for one in role_access})

    # ── Identity/LLM compatibility methods ──────────────────────

    async def rebac_check(self, relation: str, object_type: str, object_id: str) -> bool:
        """Check an identity/LLM relation through the permission application.

        F048 business resources are rejected by the caller contract and must
        use their business-owned verified target plus a concrete action.
        """
        from bisheng.permission.application import (
            PermissionObject,
            PermissionSubject,
            get_permission_relation_api,
        )

        permissions = await get_permission_relation_api()
        return await permissions.check(
            subject=PermissionSubject("user", str(self.user_id)),
            relation=relation,
            resource=PermissionObject(object_type, object_id),
        )

    async def rebac_list_accessible(self, relation: str, object_type: str) -> list[str] | None:
        """List identity/LLM objects through the compatibility port.

        F048 business-resource enumeration is intentionally unavailable here.
        """
        from bisheng.permission.application import PermissionSubject, get_permission_relation_api

        permissions = await get_permission_relation_api()
        resource_ids = await permissions.list_resource_ids(
            subject=PermissionSubject("user", str(self.user_id)),
            relation=relation,
            resource_type=object_type,
        )
        return list(resource_ids)

    @staticmethod
    def _rebac_targets_for_access_type(access_type: AccessType) -> tuple[tuple[str, str], ...]:
        return _ACCESS_TYPE_TO_REBAC.get(access_type, ())

    @classmethod
    def _rebac_targets_for_access_types(
        cls,
        access_types: Iterable[AccessType],
    ) -> list[tuple[str, str]]:
        merged: dict[tuple[str, str], None] = {}
        for access_type in access_types:
            for pair in cls._rebac_targets_for_access_type(access_type):
                merged[pair] = None
        return list(merged.keys())

    # some methods related to AuthJwt
    @classmethod
    def create_access_token(
        cls,
        user: User,
        auth_jwt: AuthJwt,
        tenant_id: int | None = None,
        token_version: int | None = None,
    ) -> str:
        """Create access token for user with tenant_id + token_version.

        v2.5.1 F012: ``token_version`` is read from the user row (falls back to
        ``getattr(user, 'token_version', 0)`` so v2.5.0 tests that build a
        bare User pydantic model without that field still work). Embedded in
        the JWT so the middleware can invalidate stale tokens.
        """
        if token_version is None:
            token_version = int(getattr(user, "token_version", 0) or 0)
        payload = {
            "user_id": user.user_id,
            "user_name": user.user_name,
            "tenant_id": tenant_id or DEFAULT_TENANT_ID,
            "token_version": token_version,
        }
        token = auth_jwt.create_access_token(subject=payload)
        return token

    @classmethod
    def set_access_cookies(cls, token: str, auth_jwt: AuthJwt, **kwargs) -> None:
        """set access token into cookie"""
        auth_jwt.set_access_token(token, **kwargs)

    @classmethod
    def unset_access_cookies(cls, auth_jwt: AuthJwt) -> None:
        auth_jwt.unset_access_token()

    @classmethod
    async def init_login_user(
        cls,
        user_id: int,
        user_name: str,
        tenant_id: int | None = None,
        token_version: int = 0,
        role_ids: Iterable[int] | None = None,
        require_current_super: bool = False,
    ) -> Self:
        from bisheng.role.application.effective_roles import load_effective_roles
        from bisheng.utils.http_middleware import _check_is_global_super

        policy = await load_effective_roles(user_id, expected_home_tenant_id=tenant_id)
        resolved_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
        super_options = {"role_ids": resolved_role_ids}
        if require_current_super:
            super_options["force_refresh"] = True
        is_global_super = await _check_is_global_super(user_id, **super_options)
        login_user = cls(
            user_id=user_id,
            user_name=user_name,
            user_role=resolved_role_ids,
            tenant_id=policy.home_tenant_id,
            token_version=token_version,
            is_global_super=is_global_super,
        )
        login_user._role_policy = policy
        return login_user

    @classmethod
    def init_login_user_sync(
        cls,
        user_id: int,
        user_name: str,
        tenant_id: int | None = None,
        token_version: int = 0,
    ) -> Self:
        from bisheng.role.application.effective_roles import load_effective_roles_sync

        policy = load_effective_roles_sync(user_id, expected_home_tenant_id=tenant_id)
        login_user = cls(
            user_id=user_id,
            user_name=user_name,
            user_role=([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids),
            tenant_id=policy.home_tenant_id,
            token_version=token_version,
        )
        login_user._role_policy = policy
        return login_user

    @classmethod
    async def get_login_user(cls, auth_jwt: AuthJwt = Depends()) -> Self:
        cached = getattr(getattr(getattr(auth_jwt, "req", None), "state", None), "admitted_login_user", None)
        if isinstance(cached, cls):
            return cached
        from bisheng.user.domain.services.platform_identity import authenticate_platform, is_platform_token

        if is_platform_token(auth_jwt.request_access_token()):
            user = await authenticate_platform(auth_jwt.req, identity_class=cls)
            await record_authenticated_activity(auth_jwt.req)
            return user
        subject = auth_jwt.get_subject()
        request = getattr(auth_jwt, "req", None)
        current_options = (
            {"require_current_super": True}
            if getattr(getattr(request, "state", None), "require_current_super", False) is True
            else {}
        )
        user = await cls.init_login_user(
            user_id=subject["user_id"],
            user_name=subject["user_name"],
            tenant_id=subject.get("tenant_id", DEFAULT_TENANT_ID),
            token_version=int(subject.get("token_version", 0) or 0),
            **current_options,
        )
        # Cookie first, then Bearer. Phone clients only send the header.
        token = auth_jwt.request_access_token()
        if token:
            claims = jwt.decode(
                token, auth_jwt.jwt_secret, issuer=auth_jwt.cookie_conf.jwt_iss, algorithms=auth_jwt._decode_algorithms
            )
            user._runtime_credential_reference = {
                "kind": "web_session",
                "user_id": user.user_id,
                "tenant_id": user.tenant_id,
                "token_version": user.token_version,
                "expires_at": datetime.fromtimestamp(claims["exp"], UTC).replace(tzinfo=None).isoformat(),
            }
        await record_authenticated_activity(request)
        return user

    @classmethod
    async def get_admin_user(cls, auth_jwt: AuthJwt = Depends()) -> Self:
        login_user = await cls.get_login_user(auth_jwt)
        if not login_user.is_admin():
            raise UnAuthorizedError.http_exception()
        return login_user

    @classmethod
    async def get_model_admin_user(cls, auth_jwt: AuthJwt = Depends()) -> Self:
        """Allow model-management access to super admins or users with model menu."""
        login_user = await cls.get_login_user(auth_jwt)
        if login_user.is_admin():
            return login_user
        await cls.assert_effective_web_menu_contains(login_user.user_id, "model")
        return login_user

    @classmethod
    async def get_app_creator_user(cls, auth_jwt: AuthJwt = Depends()) -> Self:
        """Admit super admins or users whose effective web_menu grants ``create_app``.

        Mirrors the gate on the build page: the "new app" entry is hidden for
        everyone else, and the create endpoints must refuse them too rather
        than trust the UI (NVDB F072 — hidden button, open API).
        """
        login_user = await cls.get_login_user(auth_jwt)
        if login_user.is_admin():
            return login_user
        await cls.assert_effective_web_menu_contains(login_user.user_id, WebMenuResource.CREATE_APP.value)
        return login_user

    @classmethod
    async def get_login_user_from_ws(
        cls, websocket: WebSocket, auth_jwt: AuthJwt = Depends(), t: str | None = None
    ) -> Self:
        cached = getattr(getattr(websocket, "state", None), "admitted_login_user", None)
        if isinstance(cached, cls):
            return cached
        from bisheng.user.domain.services.platform_identity import authenticate_platform, is_platform_token
        from bisheng.user.domain.services.platform_transport import access_credential

        candidate = t or access_credential(websocket)
        if is_platform_token(candidate):
            return await authenticate_platform(websocket, identity_class=cls, token=candidate)
        subject = auth_jwt.get_subject(auth_from="websocket", websocket=websocket, token=t)
        if "dsh_web_session" in subject:
            from bisheng.dsh.domain.services.web_session import validate_web_session

            await validate_web_session(websocket, subject)
        user = await cls.init_login_user(
            user_id=subject["user_id"],
            user_name=subject["user_name"],
            tenant_id=subject.get("tenant_id", DEFAULT_TENANT_ID),
            token_version=int(subject.get("token_version", 0) or 0),
            **(
                {"require_current_super": True}
                if getattr(getattr(websocket, "state", None), "require_current_super", False) is True
                else {}
            ),
        )
        if "dsh_web_session" in subject:
            # Set only after validate_web_session verified the device grant and
            # its exact tenant. This is not a client-selectable management view.
            user._dsh_web_session_tenant_id = int(subject["tenant_id"])
        return user

    @classmethod
    async def get_admin_user_from_ws(
        cls, websocket: WebSocket, auth_jwt: AuthJwt = Depends(), t: str | None = None
    ) -> Self:
        login_user = await cls.get_login_user_from_ws(websocket, auth_jwt, t)
        if not login_user.is_admin():
            raise UnAuthorizedError.http_exception()
        return login_user

    @classmethod
    async def is_home_tenant_admin(cls, user_id: int, *, policy=None) -> bool:
        """Verify administration of the person's actual home, never a management view."""
        from bisheng.permission.application import is_tenant_admin
        from bisheng.role.application.effective_roles import load_effective_roles

        policy = policy or await load_effective_roles(user_id)
        if policy.home_tenant_id == DEFAULT_TENANT_ID or policy.is_identity_admin:
            return False
        return await is_tenant_admin(user_id, policy.home_tenant_id)

    @classmethod
    async def get_roles_web_menu(
        cls,
        user: User,
        *,
        is_department_admin: bool = False,
        role_ids: Iterable[int] | None = None,
        policy=None,
    ) -> (list[int] | str, list[str]):
        """Resolve role key(s) and web_menu.

        - AC-13: multi-role web_menu is the **union** of each role's WEB_MENU entries.
        - Department and home-tenant admins get the admin parent and system menu;
          ordinary role IDs and business grants stay unchanged.
        - ``system_config`` is only granted via verified organizational administration; it is
          stripped for other users even if legacy role_access rows exist.
        """
        from bisheng.role.application.effective_roles import load_effective_roles

        policy = policy or await load_effective_roles(user.user_id)
        resolved_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
        role = ""
        non_admin_role_ids = []
        for role_id in resolved_role_ids:
            if role_id == AdminRole:
                role = "admin"
            else:
                non_admin_role_ids.append(role_id)
        if role != "admin":
            role = non_admin_role_ids
            from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope

            web_menu = list(policy.web_menu)
            with tenant_execution_scope(policy.home_tenant_id), strict_tenant_filter():
                personal_menu = await UserMenuAccessService.list_effective_menu_grants(
                    policy.home_tenant_id, user.user_id
                )
            # Only role assignments can grant personal skill uploads.
            web_menu = list(set(web_menu) | (set(personal_menu) - {UPLOAD, UPLOAD_OFF}))
            tenant_admin = await cls.is_home_tenant_admin(user.user_id, policy=policy)
            if is_department_admin or tenant_admin:
                web_menu = list(set(web_menu) | set(_ORGANIZATION_ADMIN_WEB_MENU_SYSTEM))
                if tenant_admin:
                    # Verified home-tenant administration includes application
                    # creation; ordinary role IDs and resource grants stay intact.
                    web_menu = list(
                        set(web_menu)
                        | {
                            "build",
                            WebMenuResource.CREATE_APP.value,
                            WebMenuResource.PLUGIN_WORKBENCH.value,
                            WebMenuResource.PLUGIN_WORKBENCH_CLOUD.value,
                        }
                    )
            else:
                web_menu = [m for m in web_menu if m not in ("system_config", "sys")]
            web_menu = _effective_web_menu_strip_orphans(web_menu)
        else:
            # AC-14: admin returns all WebMenuResource values (including deprecated for compat)
            web_menu = [one.value for one in WebMenuResource]
        return role, web_menu

    @classmethod
    async def effective_workbench_admin_flags(
        cls,
        user: User,
        *,
        role_ids: Iterable[int] | None = None,
        is_department_admin: bool | None = None,
        policy=None,
    ) -> tuple[bool, bool]:
        """Effective (has_workbench, has_admin_console) after orphan strip and dept-admin merge."""
        from bisheng.role.application.effective_roles import load_effective_roles

        policy = policy or await load_effective_roles(user.user_id)
        resolved_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
        if AdminRole in resolved_role_ids:
            return True, True
        if is_department_admin is None:
            is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(user.user_id))
        _, web_menu = await cls.get_roles_web_menu(
            user,
            is_department_admin=is_department_admin,
            role_ids=resolved_role_ids,
            policy=policy,
        )
        wm = set(web_menu)
        has_wb = bool(wm & _WEB_MENU_WORKBENCH_ALL)
        has_adm = bool(wm & _WEB_MENU_ADMIN_ALL)
        return has_wb, has_adm

    @classmethod
    async def user_has_workbench_or_admin_effective_menu(
        cls,
        user: User,
        *,
        role_ids: Iterable[int] | None = None,
        is_department_admin: bool | None = None,
    ) -> bool:
        """True if effective web_menu grants workbench or admin-console area (incl. parent-only keys)."""
        has_wb, has_adm = await cls.effective_workbench_admin_flags(
            user,
            role_ids=role_ids,
            is_department_admin=is_department_admin,
        )
        return has_wb or has_adm

    @classmethod
    def default_web_entry(cls, has_workbench: bool, has_admin_console: bool, *, prefer_workbench: bool = False) -> str:
        """First app after login: ``platform`` (管理后台) or ``workspace`` (工作台).

        Super admins / department admins with both areas land on 管理后台. Regular
        users (``prefer_workbench=True``) with workbench access land on 工作台 even
        when their role also grants admin-console menus, so they aren't dropped
        straight into the console on login (they can still open it manually if
        their menus permit).
        """
        if prefer_workbench and has_workbench:
            return "workspace"
        if has_admin_console:
            return "platform"
        if has_workbench:
            return "workspace"
        return "platform"

    @classmethod
    async def user_entry_payload_for_read(
        cls,
        user: User,
        *,
        role_ids: Iterable[int] | None = None,
        is_department_admin: bool | None = None,
        policy=None,
    ) -> dict:
        from bisheng.role.application.effective_roles import load_effective_roles

        policy = policy or await load_effective_roles(user.user_id)
        resolved_role_ids = ([AdminRole] if policy.is_identity_admin else []) + list(policy.role_ids)
        is_super = AdminRole in resolved_role_ids
        if not is_super and is_department_admin is None:
            is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(user.user_id))
        hw, ha = await cls.effective_workbench_admin_flags(
            user,
            role_ids=resolved_role_ids,
            policy=policy,
            is_department_admin=is_department_admin,
        )
        # Regular users (without organizational administration) prefer 工作台
        # when they have workbench access — even if their role also carries
        # admin-console menus (e.g. legacy default roles) — so login doesn't drop
        # them into 管理后台. `and` short-circuits the dept-admin FGA call for supers.
        prefer_workbench = (
            not is_super and not is_department_admin and not await cls.is_home_tenant_admin(user.user_id, policy=policy)
        )
        return {
            "has_workbench": hw,
            "has_admin_console": ha,
            "default_entry": cls.default_web_entry(hw, ha, prefer_workbench=prefer_workbench),
        }

    @classmethod
    async def compute_menu_approval_modes(
        cls,
        user: User,
        *,
        role_ids: Iterable[int] | None = None,
        policy=None,
    ) -> tuple[bool, bool]:
        """Per-area "show unauthorized menus (apply)" flags: ``(workbench, admin)``.

        True when any assigned (non-super-admin) role enables the corresponding
        scope. The scoped keys ``menu_approval_mode_workbench`` /
        ``menu_approval_mode_admin`` supersede the legacy global
        ``menu_approval_mode``; reads fall back to the legacy key so existing
        roles keep their current behavior until re-saved.
        """
        from bisheng.role.application.effective_roles import load_effective_roles

        policy = policy or await load_effective_roles(user.user_id)
        roles = policy.roles

        def _truthy(v: object) -> bool:
            return v is True or v == 1 or str(v).lower() in ("true", "1")

        workbench = admin = False
        for r in roles or []:
            qc = r.quota_config or {}
            legacy = qc.get("menu_approval_mode")
            workbench = workbench or _truthy(qc.get("menu_approval_mode_workbench", legacy))
            admin = admin or _truthy(qc.get("menu_approval_mode_admin", legacy))
            if workbench and admin:
                break
        return workbench, admin

    @classmethod
    async def compute_menu_approval_mode(cls, user: User) -> bool:
        """Legacy union flag (workbench OR admin), kept for back-compat callers."""
        workbench, admin = await cls.compute_menu_approval_modes(user)
        return workbench or admin

    @classmethod
    async def compute_menu_approval_mode_for_menu(cls, user: User, menu_key: str) -> bool:
        """Effective approval flag for the scope ``menu_key`` belongs to.

        Admin-area menus resolve to the admin scope; everything else (workbench
        menus) resolves to the workbench scope. This keeps a user from applying
        for an admin menu when only the workbench scope is enabled.
        """
        if menu_key.strip() in {UPLOAD, UPLOAD_OFF}:
            return False
        workbench, admin = await cls.compute_menu_approval_modes(user)
        return admin if menu_key in _WEB_MENU_ADMIN_ALL else workbench

    @classmethod
    async def effective_web_menu_contains(cls, user_id: int, menu_key: str) -> bool:
        """Whether the user's effective web_menu (after dept-admin merge) includes ``menu_key``."""
        db_user = await UserDao.aget_user(user_id)
        if not db_user:
            return False
        is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(user_id))
        _, web_menu = await cls.get_roles_web_menu(db_user, is_department_admin=is_department_admin)
        return menu_key in set(web_menu)

    @classmethod
    async def assert_effective_web_menu_contains(cls, user_id: int, menu_key: str) -> None:
        """Raise if user's effective web_menu (after dept-admin merge) does not include ``menu_key``."""
        if not await cls.effective_web_menu_contains(user_id, menu_key):
            raise UnAuthorizedError.http_exception()
