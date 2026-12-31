"""Enterprise default layout, kept separate from application and menu grants."""

from loguru import logger

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.role import RolePolicyUnavailableError
from bisheng.common.errcode.workstation import (
    NavigationAppUnavailableError,
    NavigationConflictError,
    NavigationInvalidError,
)
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id, tenant_execution_scope
from bisheng.database.models.department import DepartmentDao
from bisheng.permission.application.business_authorization import batch_check_business_visible
from bisheng.user.domain.models.user import UserDao
from bisheng.user.domain.services.auth import LoginUser
from bisheng.workstation.domain.repositories import navigation as repo
from bisheng.workstation.domain.schemas.navigation import Entry
from bisheng.workstation.domain.services.workstation_service import WorkStationService

BUILTINS = ("knowledge_space", "subscription", "apps", "capabilities", "square")


def target():
    tid = get_current_tenant_id()
    if not tid:
        raise UnAuthorizedError()
    return tid


def _inherited_layout(parent):
    if parent and parent.published is not None:
        return [e for e in parent.published if e["kind"] == "builtin"]
    return [
        Entry(id=key, kind="builtin", group="more" if key in ("capabilities", "square") else "sidebar").model_dump()
        for key in BUILTINS
    ]


def _layout(current, parent):
    return current.published if current.published is not None else _inherited_layout(parent)


def _revision(current, parent, *, staff=False):
    version = current.published_revision if staff else current.revision
    return f"{current.tenant_id}:{version}:{parent.published_revision if parent else 0}"


def _app(entry, apps):
    app = apps.get(entry["id"])
    return app if app and app.kind == repo.APP_KINDS.get(entry["kind"]) else None


def _preview(entries, apps, names):
    result = []
    for row in entries:
        if row["kind"] == "builtin":
            result.append(dict(row, name=names[row["id"]]) if row["id"] in names else row)
        else:
            app = _app(row, apps)
            result.append(
                dict(
                    row,
                    name=app.name if app else "",
                    logo=app.logo or "" if app else "",
                    online=bool(app and app.state == "online"),
                )
            )
    return result


async def _validate(session, tid, entries, existing):
    builtins = [e["id"] for e in entries if e["kind"] == "builtin"]
    ids = [e["id"] for e in entries if e["kind"] != "builtin"]
    if sorted(builtins) != sorted(BUILTINS) or len(set(ids)) != len(ids):
        raise NavigationInvalidError()
    previous = {(e["kind"], e["id"]) for e in existing}
    new = [e for e in entries if e["kind"] != "builtin" and (e["kind"], e["id"]) not in previous]
    apps = await repo.apps(session, tid, new, lock=True)
    for row in new:
        app = _app(row, apps)
        if not app or app.state != "online":
            raise NavigationAppUnavailableError()


async def admin(user, action="read", body=None):
    """The router requires get_tenant_admin_user; bind all writes to that verified management scope."""
    tid = target()
    names = await WorkStationService.get_navigation_names() if action == "read" else {}
    async with repo.snapshot(tid, write=action != "read", preview_parent=True) as (session, current, parent):
        published = _layout(current, parent)
        draft = current.draft
        revision = _revision(current, parent)
        if action == "read":
            apps = await repo.apps(session, tid, published + (draft or []))
            return {
                "tenant_id": tid,
                "tenant_name": await repo.tenant_name(session, tid),
                "inherit_preview": _preview(_inherited_layout(parent), {}, names) if tid != DEFAULT_TENANT_ID else None,
                "revision": revision,
                "inherited": tid != DEFAULT_TENANT_ID and current.published is None,
                "published": _preview(published, apps, names),
                "draft": _preview(draft, apps, names) if draft is not None else None,
            }
        if body.revision != revision:
            raise NavigationConflictError()
        saved = current.published
        if action == "draft":
            # Let admins remove stale draft apps one by one. Publishing still checks
            # every app that is new relative to the live layout.
            existing = published + (draft or [])
            draft = [e.model_dump() for e in body.entries]
            await _validate(session, tid, draft, existing)
        elif action == "publish" and draft is not None:
            await _validate(session, tid, draft, published)
            saved, draft = draft, None
        elif action == "discard":
            draft = None
        elif action == "inherit" and tid != DEFAULT_TENANT_ID:
            saved, draft = None, None
        else:
            raise NavigationInvalidError()
        await repo.save(session, current, draft=draft, published=saved, publish=action in ("publish", "inherit"))
    logger.info(
        "Navigation tenant={} actor={} action={} source_revision={} result=saved", tid, user.user_id, action, revision
    )
    return await admin(user)


async def employee_entries(user, entries, apps, menu, apply):
    visible = await batch_check_business_visible(
        user, resource_type="app", resource_ids=[app.id for app in apps.values() if app.state == "online"]
    )
    out = []
    for row in entries:
        if row["group"] == "hidden":
            continue
        if row["kind"] == "builtin":
            if row["id"] in menu:
                out.append(dict(row, access="granted"))
            elif apply:
                out.append(dict(row, access="apply"))
            continue
        app = _app(row, apps)
        if not app or app.state != "online" or not visible.get(app.id):
            continue
        item = dict(row, access="granted", label=row["label"] or app.name, icon=row["icon"] or app.logo or "")
        if row["kind"] == "hosted":
            item["slug"] = app.slug
        out.append(item)
    return out


async def employee(user):
    policy = user._role_policy
    if policy is None or policy.user_id != user.user_id:
        raise RolePolicyUnavailableError()
    tid = policy.home_tenant_id
    with tenant_execution_scope(tid):
        db_user = await UserDao.aget_user(user.user_id)
        if not db_user:
            raise UnAuthorizedError()
        departments = await DepartmentDao.aget_user_admin_departments(user.user_id)
        _, menu = await LoginUser.get_roles_web_menu(db_user, policy=policy, is_department_admin=bool(departments))
        apply, _ = await LoginUser.compute_menu_approval_modes(db_user, policy=policy)
        async with repo.snapshot(tid) as (session, current, parent):
            revision = _revision(current, parent, staff=True)
            rows = [e for e in _layout(current, parent) if e["group"] != "hidden"]
            apps = await repo.apps(session, tid, rows)
        entries = await employee_entries(user, rows, apps, set(menu), apply)
    return {
        "tenant_id": tid,
        "user_id": user.user_id,
        "revision": revision,
        "entries": entries,
        "web_menu": sorted(menu),
        "menu_approval_mode_workbench": apply,
    }


async def candidates(q, kind, page, page_size):
    return await repo.catalog(target(), q, kind, page, page_size)
