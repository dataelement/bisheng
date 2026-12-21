from datetime import datetime
from typing import ClassVar, Optional

from pydantic import field_validator
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    UniqueConstraint,
    and_,
    func,
    or_,
    text,
    update,
)
from sqlalchemy.orm import selectinload
from sqlmodel import Field, Relationship, col, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.common.subject_search import escape_like
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT
from bisheng.database.constants import AdminRole, DefaultRole
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.group import Group
from bisheng.database.models.role import Role
from bisheng.database.models.tenant import UserTenant
from bisheng.database.models.user_group import UserGroup
from bisheng.user.domain.models.user_role import UserRole


class UserBase(SQLModelSerializable):
    user_name: str = Field(index=True, max_length=128)
    email: str | None = Field(default=None, index=True, max_length=255)
    phone_number: str | None = Field(default=None, index=True, max_length=64)
    dept_id: str | None = Field(default=None, index=True, max_length=128)
    remark: str | None = Field(default=None, index=False, max_length=512)
    avatar: str | None = Field(default=None, index=False, max_length=512)
    source: str = Field(
        default="local",
        sa_column=Column(
            String(32),
            nullable=False,
            server_default=text("'local'"),
            comment="Source: local/feishu/wecom/dingtalk/generic_api",
        ),
    )
    external_id: str | None = Field(
        default=None,
        sa_column=Column(
            String(255),
            nullable=True,
            comment="External employee ID for sync",
        ),
    )
    delete: int = Field(default=0, index=False)
    disable_source: str | None = Field(
        default=None,
        sa_column=Column(
            String(32),
            nullable=True,
            index=True,
            comment="Set when delete=1 was forced by org sync/SSO; blocks non-super re-enable",
        ),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, index=True, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )

    @field_validator("user_name")
    @classmethod
    def validate_str(cls, v):
        # dict_keys(['description', 'name', 'id', 'data'])
        if not v:
            raise ValueError("Nickname cannot be empty.")
        return v


class User(UserBase, table=True):
    user_id: int | None = Field(default=None, primary_key=True)
    password: str = Field(index=False, max_length=255, exclude=True)
    password_update_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
        description="Password Last Modified",
    )
    # v2.5.1 F012: JWT invalidation counter — incremented whenever the user's
    # leaf tenant changes (via UserTenantSyncService). The value is embedded in
    # issued JWTs; middleware compares against the current DB value and rejects
    # stale tokens with 401.
    token_version: int = Field(
        default=0,
        sa_column=Column(
            "token_version",
            Integer,
            nullable=False,
            server_default=text("0"),
            comment="v2.5.1 F012: JWT invalidation counter; +1 on leaf tenant change",
        ),
    )
    # Every row here is a natural person. Service accounts live in their own
    # ``service_account`` table (F053 design K15 / K17), so there is no
    # principal-type column: the vibe-era ``user_type`` was dropped by the
    # ``vibe_drop_user_user_type`` revision.

    # F062: increment in the owning user transaction before publishing a profile snapshot.
    dsh_profile_version: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default=text("0")),
    )

    # F011: legacy identities retain the database's original account comparison.
    account_rule_version: int = Field(
        default=0, exclude=True, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )
    account_match_key: str = Field(
        default="legacy", exclude=True, sa_column=Column(String(64), nullable=False, server_default=text("'legacy'"))
    )
    nickname_customized: bool = Field(
        default=False, exclude=True, sa_column=Column(Boolean, nullable=False, server_default=text("0"))
    )
    legacy_sso_name: str | None = Field(
        default=None, exclude=True, sa_column=Column(String(128), nullable=True, index=True)
    )
    # F001: set only on accounts the platform creates for itself ('selfcheck' for
    # selfcheck_bot), so a real user with the same name is never reused (AC-26).
    system_purpose: str | None = Field(default=None, exclude=True, sa_column=Column(String(32), nullable=True))

    # DefinitiongroupsAndrolesQuery Relationships for
    groups: list["Group"] = Relationship(link_model=UserGroup)
    roles: list["Role"] = Relationship(link_model=UserRole)

    departments: list["Department"] = Relationship(link_model=UserDepartment)

    __tablename__ = "user"
    __table_args__ = (
        UniqueConstraint("source", "external_id", "account_match_key", name="uk_user_source_account_match"),
        Index("ix_user_external_id_search", "external_id"),
    )


class UserRead(UserBase):
    user_id: int | None = None
    role: str | None = None  # admin；非超管时由服务端序列化（见 /user/info）
    access_token: str | None = None
    web_menu: list[str] | None = None
    # Legacy union flag (workbench OR admin), kept for back-compat clients.
    menu_approval_mode: bool | None = None
    # Per-area "show unauthorized menus (apply)" flags. The workbench flag gates
    # the client workspace tabs; the admin flag gates the platform admin menus
    # and the client's 管理后台 entrance. Optional so older clients ignore them.
    menu_approval_mode_workbench: bool | None = None
    menu_approval_mode_admin: bool | None = None
    admin_groups: list[int] | None = None  # Managed User GroupsIDVertical
    # PRD 3.2.2 用户组管理入口：超管 / 部门管理员
    can_manage_user_groups: bool | None = None
    is_department_admin: bool | None = None
    # Multi-tenant fields (F012)
    requires_tenant_selection: bool | None = None
    tenants: list[dict] | None = None
    tenant_id: int | None = None
    tenant_name: str | None = None
    # Tenant-tree admin UI flags. Optional so older clients ignore them.
    is_global_super: bool | None = None
    is_child_admin: bool | None = None
    leaf_tenant_id: int | None = None
    leaf_tenant_name: str | None = None
    # Effective WEB_MENU area flags (v2.5 entry routing). Optional for older clients.
    has_workbench: bool | None = None
    has_admin_console: bool | None = None
    # ``platform`` | ``workspace`` — both areas open → platform (管理后台).
    default_entry: str | None = None


class UserQuery(UserBase):
    pass


class UserLogin(UserBase):
    user_name: str = Field(max_length=255)
    password: str

    captcha_key: str | None = None
    captcha: str | None = None


class UserCreate(UserBase):
    external_id: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default="")
    captcha_key: str | None = None
    captcha: str | None = None
    default_groupid: int | None = Field(default=None)
    default_roleid: int | None = Field(default=None)


class UserUpdate(SQLModelSerializable):
    user_id: int
    avatar: str | None = None
    delete: int | None = 0


class UserDao(UserBase):
    @classmethod
    def get_user(cls, user_id: int) -> User | None:
        with get_sync_db_session() as session:
            statement = select(User).where(User.user_id == user_id)
            return session.exec(statement).first()

    @classmethod
    async def aget_user(cls, user_id: int) -> User | None:
        async with get_async_db_session() as session:
            statement = select(User).where(User.user_id == user_id)
            result = await session.exec(statement)
            return result.first()

    @classmethod
    def get_user_by_ids(cls, user_ids: list[int]) -> list[User] | None:
        with get_sync_db_session() as session:
            statement = select(User).where(User.user_id.in_(user_ids))
            return session.exec(statement).all()

    @classmethod
    async def aget_user_by_ids(cls, user_ids: list[int]) -> list[User] | None:
        async with get_async_db_session() as session:
            statement = select(User).where(User.user_id.in_(user_ids))
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_user_by_username(cls, username: str) -> User | None:
        with get_sync_db_session() as session:
            statement = select(User).where(User.user_name == username)
            return session.exec(statement).first()

    @classmethod
    async def aget_user_by_username(cls, username: str) -> User | None:
        async with get_async_db_session() as session:
            statement = select(User).where(User.user_name == username)
            result = await session.exec(statement)
            return result.first()

    @classmethod
    async def aget_users_by_username(cls, username: str) -> list[User]:
        """同名用户可能多条；用于重名校验等。"""
        async with get_async_db_session() as session:
            statement = select(User).where(User.user_name == username)
            result = await session.exec(statement)
            return list(result.all())

    @classmethod
    async def aget_login_candidates_by_account(cls, account: str) -> list[User]:
        """Compatibility adapter; the repository preserves each rule version."""
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        rows = await run_in_threadpool(AccountIdentityRepository.login_candidates, account or "")
        return [user for user in rows if user.delete == 0]

    @classmethod
    async def aexists_disabled_login_account(cls, account: str) -> bool:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        rows = await run_in_threadpool(AccountIdentityRepository.login_candidates, account or "")
        return any(user.delete == 1 for user in rows)

    @classmethod
    async def aget_user_for_login(cls, account: str) -> User | None:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository
        from bisheng.user.domain.rules.identity import resolve_login_candidates

        return resolve_login_candidates(await run_in_threadpool(AccountIdentityRepository.login_candidates, account))

    @classmethod
    def update_user(cls, user: User) -> User:
        with get_sync_db_session() as session:
            session.add(user)
            session.commit()
            session.refresh(user)
            return user

    @classmethod
    async def aupdate_user(cls, user: User) -> User:
        async with get_async_db_session() as session:
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    @classmethod
    def _filter_users_statement(cls, statement, user_ids: list[int], keyword: str = None):
        """Shared base of ``/user/list`` and its consumers.

        People pickers need no service-account exclusion here: service accounts
        are not rows of this table (F053 design K15 / K17).
        """
        if user_ids:
            statement = statement.where(User.user_id.in_(user_ids))
        if keyword:
            pattern = f"%{escape_like(keyword)}%"
            statement = statement.where(
                or_(User.user_name.like(pattern, escape="/"), User.external_id.like(pattern, escape="/"))
            )
        return statement.order_by(User.user_id.desc())

    @classmethod
    def filter_users(cls, user_ids: list[int], keyword: str = None, page: int = 0, limit: int = 0) -> (list[User], int):
        statement = select(User)
        statement = cls._filter_users_statement(statement, user_ids, keyword)
        count_statement = select(func.count(User.user_id))
        count_statement = cls._filter_users_statement(count_statement, user_ids, keyword)
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(User.user_id.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all(), session.scalar(count_statement)

    @classmethod
    async def afilter_users(cls, user_ids: list[int], keyword: str = None, page: int = 0, limit: int = 0) -> list[User]:
        statement = select(User)
        statement = cls._filter_users_statement(statement, user_ids, keyword)
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(User.user_id.desc())
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_unique_user_by_name(cls, user_name: str) -> User | None:
        from bisheng.common.errcode.user import AmbiguousAccountError

        with get_sync_db_session() as session:
            statement = select(User).where(User.user_name == user_name)
            users = session.exec(statement).all()
            if len(users) > 1:
                raise AmbiguousAccountError()
            return users[0] if users else None

    @classmethod
    def search_user_by_name(cls, user_name: str) -> list[User] | None:
        with get_sync_db_session() as session:
            statement = select(User).where(User.user_name.like(f"%{user_name}%"))
            return session.exec(statement).all()

    @classmethod
    def create_user(cls, db_user: User) -> User:
        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return AccountIdentityRepository.create(db_user, exact=db_user.source == "local", role_ids=[], group_ids=[])

    @classmethod
    async def add_user_and_default_role(cls, user: User) -> User:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return await run_in_threadpool(
            AccountIdentityRepository.create, user, exact=False, role_ids=[DefaultRole], group_ids=[]
        )

    @classmethod
    async def add_user_and_configured_default_auth(
        cls, user: User, default_groupid: int | None = None, default_roleid: int | None = None
    ) -> User:
        """
        Add SSO users with a configured role and, optionally, a configured group.

        Users are no longer forced into a default user group: a group binding is
        created only when ``default_groupid`` is explicitly configured.
        """
        role_id = default_roleid or DefaultRole

        async with get_async_db_session() as session:
            if default_groupid is not None:
                group_result = await session.exec(select(Group).where(Group.id == default_groupid))
                if not group_result.first():
                    raise ValueError("Configured default_groupid does not exist")

            role_result = await session.exec(select(Role).where(Role.id == role_id))
            role = role_result.first()
            if not role:
                raise ValueError("Configured default_roleid does not exist")
            # When a group is explicitly configured, the configured role must belong
            # to it. Without a configured group there is no group binding to validate.
            if default_groupid is not None and role.group_id != default_groupid:
                raise ValueError("Configured default_roleid does not belong to default_groupid")

        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return await run_in_threadpool(
            AccountIdentityRepository.create,
            user,
            exact=False,
            role_ids=[role_id],
            group_ids=[default_groupid] if default_groupid is not None else [],
        )

    @classmethod
    async def add_user_and_admin_role(cls, user: User) -> User:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return await run_in_threadpool(
            AccountIdentityRepository.create, user, exact=False, role_ids=[AdminRole], group_ids=[]
        )

    @classmethod
    def add_user_with_groups_and_roles(cls, user: User, group_ids: list[int], role_ids: list[int]) -> User:
        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return AccountIdentityRepository.create(
            user, exact=user.source == "local", group_ids=group_ids, role_ids=role_ids
        )

    @classmethod
    def get_all_users(cls, page: int = 0, limit: int = 0) -> list[User]:
        """
        Pagination Get All Users
        """
        statement = select(User)
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def get_user_with_group_role(
        cls,
        *,
        start_time: datetime = None,
        end_time: datetime = None,
        user_ids: list[int] = None,
        page: int = 0,
        page_size: int = 0,
    ) -> list[User]:
        statement = select(User)
        if start_time and end_time:
            statement = statement.where(User.create_time >= start_time, User.create_time < end_time)
        if page and page_size:
            statement = statement.offset((page - 1) * page_size).limit(page_size)
        if user_ids:
            statement = statement.where(col(User.user_id).in_(user_ids))
        statement = statement.order_by(User.user_id)
        statement = statement.options(
            selectinload(User.groups),  # type: ignore
            selectinload(User.roles),  # type: ignore
            selectinload(User.departments),  # type: ignore
        )
        with get_sync_db_session() as session:
            users = session.exec(statement).all()

        return users

    @classmethod
    def get_first_user(cls) -> User | None:
        statement = select(User).order_by(col(User.user_id).asc()).limit(1)
        with get_sync_db_session() as session:
            return session.exec(statement).first()

    @classmethod
    async def aget_by_source_external_id(cls, source: str, external_id: str) -> Optional["User"]:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository
        from bisheng.user.domain.rules.identity import resolve_external_candidates

        return resolve_external_candidates(
            await run_in_threadpool(AccountIdentityRepository.find_external, external_id, source=source)
        )

    @classmethod
    async def aget_by_external_id(cls, external_id: str) -> Optional["User"]:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository
        from bisheng.user.domain.rules.identity import resolve_external_candidates

        return resolve_external_candidates(
            await run_in_threadpool(AccountIdentityRepository.find_external, external_id)
        )

    @classmethod
    async def aget_users_by_external_id(cls, external_id: str) -> list["User"]:
        from starlette.concurrency import run_in_threadpool

        from bisheng.user.domain.repositories.account_identity_repository import AccountIdentityRepository

        return await run_in_threadpool(AccountIdentityRepository.find_external, external_id)

    # ---------------------------------------------------------------
    # v2.5.1 F012: token_version helpers
    # ---------------------------------------------------------------
    TOKEN_VERSION_CACHE_KEY: ClassVar[str] = "user:{user_id}:token_version"
    TOKEN_VERSION_CACHE_TTL: ClassVar[int] = 300  # seconds

    @classmethod
    async def aget_token_version(cls, user_id: int) -> int:
        """Return the user's current token_version, preferring the Redis cache.

        Cache miss falls back to a single DB read and repopulates the cache.
        Redis infra failure is fail-open — we fall back to DB so login and
        request flows are never blocked by cache infrastructure outages.
        """
        from bisheng.core.cache.redis_manager import get_redis_client

        cache_key = cls.TOKEN_VERSION_CACHE_KEY.format(user_id=user_id)
        try:
            redis = await get_redis_client()
            cached = await redis.aget(cache_key)
            if cached is not None:
                return int(cached)
        except Exception:
            # Redis unavailable — continue to DB read.
            pass

        async with get_async_db_session() as session:
            result = await session.exec(select(User.token_version).where(User.user_id == user_id))
            row = result.first()
            if row is None:
                return 0
            version = int(row)

        try:
            redis = await get_redis_client()
            await redis.aset(cache_key, version, expiration=cls.TOKEN_VERSION_CACHE_TTL)
        except Exception:
            pass
        return version

    @classmethod
    async def aincrement_token_version(cls, user_id: int) -> int:
        """Atomically bump token_version via SQL and invalidate the Redis cache.

        Returns the new token_version. We use an atomic UPDATE (token_version +
        1) to avoid a read-modify-write race; we then re-read to return the
        new value so callers can embed it in a freshly issued JWT.
        """
        from bisheng.core.cache.redis_manager import get_redis_client

        async with get_async_db_session() as session:
            await session.exec(update(User).where(User.user_id == user_id).values(token_version=User.token_version + 1))
            await session.commit()

            result = await session.exec(select(User.token_version).where(User.user_id == user_id))
            row = result.first()
            new_version = int(row) if row is not None else 0

        cache_key = cls.TOKEN_VERSION_CACHE_KEY.format(user_id=user_id)
        try:
            redis = await get_redis_client()
            # Refresh (not just DEL) so the immediate-next aget_token_version
            # hits cache — saves a DB round-trip on the login critical path.
            await redis.aset(cache_key, new_version, expiration=cls.TOKEN_VERSION_CACHE_TTL)
        except Exception:
            pass
        return new_version

    @classmethod
    async def alist_users_after_id(cls, last_user_id: int = 0, limit: int = 500) -> list["User"]:
        """Keyset page active users for large cross-tenant maintenance scans."""
        async with get_async_db_session() as session:
            statement = (
                select(User)
                .where(
                    User.delete == 0,
                    User.user_id > last_user_id,
                )
                .order_by(User.user_id.asc())
                .limit(limit)
            )
            result = await session.exec(statement)
            return list(result.all())

    @classmethod
    async def aget_by_source(cls, source: str, tenant_id: int) -> list["User"]:
        """Get all users from a given source within a tenant (for reconcile)."""
        async with get_async_db_session() as session:
            statement = (
                select(User)
                .distinct()
                .outerjoin(
                    UserTenant,
                    User.user_id == UserTenant.user_id,
                )
                .outerjoin(
                    UserDepartment,
                    User.user_id == UserDepartment.user_id,
                )
                .outerjoin(
                    Department,
                    UserDepartment.department_id == Department.id,
                )
                .where(
                    User.source == source,
                    or_(
                        UserTenant.tenant_id == tenant_id,
                        Department.tenant_id == tenant_id,
                    ),
                )
            )
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def aget_by_source_or_local_external_ids(
        cls,
        source: str,
        tenant_id: int,
        external_ids: list[str],
    ) -> list["User"]:
        """Get provider users plus local rows claimable by external_id.

        Org sync can adopt local accounts when the upstream employee ID matches
        ``user.external_id``. Loading only ``source == provider`` prevents the
        reconciler's local-conflict branch from ever seeing those rows.
        """
        clean_external_ids = []
        for ext in external_ids or []:
            if ext is None:
                continue
            ext = str(ext).strip()
            if ext:
                clean_external_ids.append(ext)
        clean_external_ids = list(dict.fromkeys(clean_external_ids))
        tenant_scope = or_(
            UserTenant.tenant_id == tenant_id,
            Department.tenant_id == tenant_id,
        )
        source_clause = and_(User.source == source, tenant_scope)
        if clean_external_ids:
            source_clause = or_(
                source_clause,
                and_(
                    User.source == source,
                    User.external_id.in_(clean_external_ids),
                ),
                and_(
                    User.source == "local",
                    User.external_id.in_(clean_external_ids),
                    tenant_scope,
                ),
            )
        async with get_async_db_session() as session:
            statement = (
                select(User)
                .distinct()
                .outerjoin(
                    UserTenant,
                    User.user_id == UserTenant.user_id,
                )
                .outerjoin(
                    UserDepartment,
                    User.user_id == UserDepartment.user_id,
                )
                .outerjoin(
                    Department,
                    UserDepartment.department_id == Department.id,
                )
                .where(
                    source_clause,
                )
            )
            result = await session.exec(statement)
            return result.all()
