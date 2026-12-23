from contextlib import asynccontextmanager

from sqlmodel import select

from bisheng.app_runtime.domain.models.external_app import ExternalAppLink
from bisheng.common.errcode.app_factory import AppNotFoundError
from bisheng.core.database import get_async_db_session
from bisheng.database.models.app import App


@asynccontextmanager
async def external_app(app_id: str, tenant_id: int, *, write=False):
    async with get_async_db_session() as session:
        query = (
            select(App, ExternalAppLink)
            .join(ExternalAppLink, ExternalAppLink.app_id == App.id)
            .where(
                App.id == app_id,
                App.kind == "external",
                App.tenant_id == tenant_id,
                ExternalAppLink.tenant_id == tenant_id,
                App.state != "deleted",
            )
        )
        if write:
            query = query.with_for_update()
        pair = (await session.exec(query)).first()
        if not pair:
            raise AppNotFoundError()
        yield pair
        if write:
            await session.commit()


async def pending_app_ids(ids):
    async with get_async_db_session() as session:
        query = select(ExternalAppLink.app_id).where(
            ExternalAppLink.app_id.in_(ids), ExternalAppLink.pending_release_id.is_not(None)
        )
        return set((await session.exec(query)).all())


async def remove_orphan_link(session, app_id: str) -> None:
    link = await session.get(ExternalAppLink, app_id)
    if link is not None:
        await session.delete(link)
