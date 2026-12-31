"""Tenant-local navigation and application reads; no role or sharing expansion."""

from contextlib import asynccontextmanager

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from bisheng.common.errcode.workstation import NavigationConflictError
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.app import App
from bisheng.database.models.tenant import Tenant
from bisheng.workstation.domain.models.navigation import Navigation

APP_KINDS = {"hosted": "app", "external": "external"}


async def tenant_name(session, tid):
    return (await session.exec(select(Tenant.tenant_name).where(Tenant.id == tid))).first()


async def catalog(tenant_id, q, kind, page, page_size):
    with tenant_execution_scope(tenant_id):
        async with get_async_db_session() as session:
            clauses = [
                App.tenant_id == tenant_id,
                App.state == "online",
                col(App.kind).in_([APP_KINDS[kind]] if kind else list(APP_KINDS.values())),
            ]
            if q:
                clauses.append(col(App.name).contains(q, autoescape=True))
            total = (await session.exec(select(func.count()).select_from(App).where(*clauses))).one()
            rows = (
                await session.exec(
                    select(App)
                    .where(*clauses)
                    .order_by(App.name, App.id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            return {
                "total": total,
                "list": [
                    {
                        "id": a.id,
                        "name": a.name,
                        "icon": a.logo or "",
                        "kind": "external" if a.kind == "external" else "hosted",
                        "online": True,
                    }
                    for a in rows
                ],
            }


async def _load(session, tid, lock):
    with tenant_execution_scope(tid):
        stmt = select(Navigation).where(Navigation.tenant_id == tid)
        return (await session.exec(stmt.with_for_update() if lock else stmt)).first()


@asynccontextmanager
async def snapshot(tid, *, write=False, preview_parent=False):
    with tenant_execution_scope(tid):
        async with get_async_db_session() as session:
            current = await _load(session, tid, write)
            current = current or Navigation(tenant_id=tid)
            parent = None
            if tid != DEFAULT_TENANT_ID and (preview_parent or current.published is None):
                parent = await _load(session, DEFAULT_TENANT_ID, write)
            yield session, current, parent


async def apps(session, tid, entries, *, lock=False):
    ids = sorted({e["id"] for e in entries if e["kind"] != "builtin"})
    if not ids:
        return {}
    stmt = (
        select(App)
        .where(
            App.tenant_id == tid,
            col(App.id).in_(ids),
            col(App.kind).in_(list(APP_KINDS.values())),
            App.state != "deleted",
        )
        .order_by(App.id)
    )
    rows = (await session.exec(stmt.with_for_update() if lock else stmt)).all()
    return {a.id: a for a in rows}


async def save(session, current, *, draft, published, publish):
    values = {
        "revision": current.revision + 1,
        "draft": draft,
        "published": published,
        "published_revision": current.published_revision + int(publish),
    }
    if current not in session:
        tid = current.tenant_id
        session.add(Navigation(tenant_id=tid, **values))
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            if await _load(session, tid, False):
                raise NavigationConflictError() from exc
            raise
    else:
        stmt = (
            update(Navigation)
            .where(Navigation.tenant_id == current.tenant_id, Navigation.revision == current.revision)
            .values(**values)
        )
        result = await session.exec(apply_strict_tenant_filter(stmt, Navigation.tenant_id))
        if result.rowcount != 1:
            raise NavigationConflictError()
    await session.commit()
