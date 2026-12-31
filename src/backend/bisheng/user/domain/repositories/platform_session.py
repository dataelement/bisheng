"""Serialized state transitions. The owning user row is the login serialization guard."""

from sqlmodel import select, update

from bisheng.core.context.tenant import bypass_tenant_filter, strict_tenant_filter
from bisheng.user.domain.models.platform_session import PlatformRefreshToken, PlatformSession, PlatformWebTicket


class PlatformSessionRepository:
    def __init__(self, db):
        self.db = db

    def get(self, sid, *, lock=False):
        with bypass_tenant_filter():
            query = select(PlatformSession).where(PlatformSession.session_id == sid)
            if lock:
                query = query.with_for_update().execution_options(populate_existing=True)
            return self.db.exec(query).first()

    def refresh(self, digest, *, lock=False):
        with bypass_tenant_filter():
            query = (
                select(PlatformRefreshToken)
                .where(PlatformRefreshToken.token_hash == digest)
                .execution_options(populate_existing=True)
            )
            return self.db.exec(query.with_for_update() if lock else query).first()

    def generation(self, sid, generation, *, lock=True):
        with bypass_tenant_filter():
            query = (
                select(PlatformRefreshToken)
                .where(PlatformRefreshToken.session_id == sid, PlatformRefreshToken.generation == generation)
                .execution_options(populate_existing=True)
            )
            return self.db.exec(query.with_for_update() if lock else query).first()

    def extend_active_refresh(self, session):
        # The session is locked. A conditional write takes the refresh lock
        # without loading any historical generations into the ORM.
        with bypass_tenant_filter():
            self.db.exec(
                update(PlatformRefreshToken)
                .where(
                    PlatformRefreshToken.tenant_id == session.tenant_id,
                    PlatformRefreshToken.session_id == session.session_id,
                    PlatformRefreshToken.state == "ACTIVE",
                )
                .values(expires_at=session.expires_at)
                .execution_options(synchronize_session=False)
            )

    def active_login_roots(self, user_id, tenant_id, client_id):
        # The caller has locked and verified this login identity. A management
        # tenant selected in another tab must not change which logins it replaces.
        with bypass_tenant_filter():
            return self.db.exec(
                select(PlatformSession)
                .where(
                    PlatformSession.user_id == user_id,
                    PlatformSession.tenant_id == tenant_id,
                    PlatformSession.client_id == client_id,
                    PlatformSession.parent_session_id.is_(None),
                    PlatformSession.state == "ACTIVE",
                )
                .order_by(PlatformSession.session_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()

    def sessions(self, user_id):
        with bypass_tenant_filter():
            return self.db.exec(
                select(PlatformSession)
                .where(PlatformSession.user_id == user_id)
                .order_by(PlatformSession.session_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()

    @strict_tenant_filter()
    def desktop_sessions(self, user_id, *, cursor=None, limit=20):
        query = select(PlatformSession).where(
            PlatformSession.user_id == user_id,
            PlatformSession.client_id == "bisheng-desktop",
            PlatformSession.parent_session_id.is_(None),
        )
        if cursor:
            query = query.where(PlatformSession.session_id > cursor)
        return self.db.exec(query.order_by(PlatformSession.session_id).limit(limit + 1)).all()

    def identity(self, user_id, tenant_id, *, lock=False):
        from bisheng.database.models.tenant import Tenant, UserTenant
        from bisheng.user.domain.models.user import User

        with bypass_tenant_filter():
            if not lock:
                rows = self.db.exec(
                    select(User, Tenant, UserTenant)
                    .select_from(User)
                    .outerjoin(Tenant, Tenant.id == tenant_id)
                    .outerjoin(
                        UserTenant,
                        (UserTenant.user_id == User.user_id)
                        & (UserTenant.is_active == 1)
                        & (UserTenant.status == "active"),
                    )
                    .where(User.user_id == user_id)
                    .execution_options(populate_existing=True)
                ).all()
                if len(rows) != 1:
                    return None
                user, tenant, membership = rows[0]
                memberships = [membership] if membership is not None else []
            else:
                q = select(User).where(User.user_id == user_id)
                user = self.db.exec(q.with_for_update().execution_options(populate_existing=True)).first()
                tenant = self.db.exec(
                    select(Tenant)
                    .where(Tenant.id == tenant_id)
                    .with_for_update(read=True)
                    .execution_options(populate_existing=True)
                ).first()
                memberships = self.db.exec(
                    select(UserTenant)
                    .where(UserTenant.user_id == user_id, UserTenant.is_active == 1, UserTenant.status == "active")
                    .with_for_update()
                    .execution_options(populate_existing=True)
                ).all()
            if (
                not user
                or user.delete
                or not tenant
                or tenant.status != "active"
                or len(memberships) != 1
                or memberships[0].tenant_id != tenant_id
            ):
                return None
            return {
                "id": user.user_id,
                "user_name": user.user_name,
                "token_version": user.token_version,
                "tenant_id": tenant_id,
                "tenant_name": tenant.tenant_name,
            }

    def ticket(self, digest):
        with bypass_tenant_filter():
            return self.db.exec(
                select(PlatformWebTicket)
                .where(PlatformWebTicket.token_hash == digest)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).first()

    def cleanup_tickets(self, now, *, limit):
        with bypass_tenant_filter():
            expired = self.db.exec(
                select(PlatformWebTicket)
                .where(PlatformWebTicket.expires_at <= now)
                .order_by(PlatformWebTicket.expires_at, PlatformWebTicket.token_hash)
                .limit(limit)
                .with_for_update()
            ).all()
            for row in expired:
                self.db.delete(row)

    def add(self, row):
        self.db.add(row)

    def flush(self):
        self.db.flush()
