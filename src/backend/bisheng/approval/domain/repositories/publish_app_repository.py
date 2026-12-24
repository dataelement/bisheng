"""Hosted applications an approval branch may name (``publish_app`` condition, v3.2 F009)."""

from collections.abc import Sequence

from sqlalchemy import func
from sqlmodel import col, or_, select

from bisheng.common.subject_search import escape_like, normalize_keyword
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.database.models.app import APP_STATE_DELETED, App


class PublishAppRepository:
    # The tenant is always an explicit predicate: a global administrator manages
    # a selected tenant that differs from the ambient one.

    @staticmethod
    async def names(tenant_id: int, app_ids: Sequence[str]) -> dict[str, str]:
        """``{app_id: name}`` for this tenant's apps, deleted ones included.

        A branch that lists an app deleted later must stay editable; a deleted
        app can no longer be published, so keeping it exempts nothing.
        """
        with bypass_tenant_filter():
            async with get_async_db_session() as session:
                rows = await session.exec(
                    select(App.id, App.name).where(App.tenant_id == tenant_id, col(App.id).in_(list(app_ids)))
                )
                return {row[0]: row[1] for row in rows.all()}

    @staticmethod
    async def search(tenant_id: int, *, keyword: str, page: int, limit: int) -> tuple[list[dict], int]:
        """Selectable apps, matched by a name or slug substring."""
        filters = [App.tenant_id == tenant_id, App.state != APP_STATE_DELETED]
        keyword = normalize_keyword(keyword)
        if keyword:
            pattern = f"%{escape_like(keyword)}%"
            filters.append(or_(col(App.name).like(pattern, escape="/"), col(App.slug).like(pattern, escape="/")))
        query = (
            select(App.id, App.name, App.slug, App.kind)
            .where(*filters)
            .order_by(col(App.update_time).desc(), col(App.id).desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
        with bypass_tenant_filter():
            async with get_async_db_session() as session:
                total = (await session.exec(select(func.count(App.id)).where(*filters))).one()
                rows = (await session.exec(query)).all()
        return [{"id": row.id, "name": row.name, "slug": row.slug, "kind": row.kind} for row in rows], total
