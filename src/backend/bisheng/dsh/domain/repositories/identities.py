"""Read existing natural-person user and active tenant records without caching."""

from loguru import logger
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError
from bisheng.dsh.domain.schemas.identity import IdentityRecord


async def read_mobile_app_used(tenant_id: str, user_id: str) -> bool | None:
    """Only completed native logins count, including expired and revoked sessions."""
    from bisheng.core.context.tenant import strict_tenant_filter
    from bisheng.core.database import get_async_db_session
    from bisheng.dsh.domain.models.mobile_session import DshMobileSession
    from bisheng.user.domain.models.platform_session import PlatformSession

    tenant, user = int(tenant_id), int(user_id)
    try:
        with strict_tenant_filter():
            async with get_async_db_session() as session:
                native = select(PlatformSession.user_id).where(
                    PlatformSession.tenant_id == tenant,
                    PlatformSession.user_id == user,
                    PlatformSession.client_id == "bisheng-mobile",
                    PlatformSession.delivery_state == "BOUND",
                )
                if (await session.exec(native.limit(1))).first() is not None:
                    return True
                legacy = select(DshMobileSession.user_id).where(
                    DshMobileSession.tenant_id == tenant, DshMobileSession.user_id == user
                )
                return (await session.exec(legacy.limit(1))).first() is not None
    except (SQLAlchemyError, TimeoutError) as error:
        # The guide is optional. A failed lookup must never become a first-use recommendation.
        logger.warning("Mobile app usage unavailable error_type={}", type(error).__name__)
        return None


class CurrentIdentityRecords:
    async def get_model_administrator(self, tenant_id: str, user_id: str) -> IdentityRecord | None:
        """Read an already-qualified operator; never use this for DSH seat/session admission."""
        from bisheng.database.models.tenant import TenantDao, UserTenantDao
        from bisheng.user.domain.models.user import UserDao

        try:
            user = await UserDao.aget_user(int(user_id))
            membership = await UserTenantDao.aget_active_user_tenant(int(user_id))
            if user is None or membership is None:
                return None
            tenant = await TenantDao.aget_by_id(int(tenant_id))
            home = (
                tenant if str(membership.tenant_id) == tenant_id else await TenantDao.aget_by_id(membership.tenant_id)
            )
            return IdentityRecord(
                tenant_id=tenant_id,
                user_id=str(user.user_id),
                username=user.user_name or "",
                display_name=getattr(user, "display_name", None),
                tenant_name=tenant.tenant_name if tenant else None,
                profile_version=user.dsh_profile_version,
                active=user.delete == 0,
                tenant_active=bool(
                    tenant
                    and tenant.status == "active"
                    and home
                    and home.status == "active"
                    and membership.status == "active"
                ),
                natural_person=True,
            )
        except SQLAlchemyError:
            raise DshAuthorizationUnavailableError() from None

    async def get(self, tenant_id: str, user_id: str) -> IdentityRecord | None:
        from bisheng.core.context.tenant import bypass_tenant_filter
        from bisheng.database.models.tenant import TenantDao, UserTenantDao
        from bisheng.user.domain.models.user import UserDao

        try:
            user = await UserDao.aget_user(int(user_id))
            if user is None:
                return None
            membership = await UserTenantDao.aget_active_user_tenant(int(user_id))
            if membership is None or str(membership.tenant_id) != tenant_id:
                # 切租户或新租户管理员在目标租户拥有 UserTenant 行但非主部门叶子，按目标租户补查成员关系
                with bypass_tenant_filter():
                    membership = await UserTenantDao.aget_user_tenant(int(user_id), int(tenant_id))
                if membership is None:
                    return None
            tenant = await TenantDao.aget_by_id(int(tenant_id))
            return IdentityRecord(
                tenant_id=tenant_id,
                user_id=str(user.user_id),
                username=user.user_name or "",
                display_name=getattr(user, "display_name", None),
                tenant_name=tenant.tenant_name if tenant else None,
                profile_version=user.dsh_profile_version,
                active=user.delete == 0,
                tenant_active=bool(tenant and tenant.status == "active" and membership.status == "active"),
                # Service accounts live in their own credential domain, never in this user lookup.
                natural_person=True,
                external_id=user.external_id,
            )
        except SQLAlchemyError:
            raise DshAuthorizationUnavailableError() from None
