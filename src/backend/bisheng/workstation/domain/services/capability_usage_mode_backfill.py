"""F006 upgrade backfill: move tool usage modes from the workbench config onto tool groups.

Before F006 the usage mode of a tool lived in the workbench ``tools`` list and a
personal switch without a record meant "on". After F006 the mode is two columns
on ``t_gpts_tools_type`` and a missing record means "decided by the mode". Per
tenant, once (design decisions 9-13):

- phase A (one transaction): write the groups' modes from the frozen pre-F006
  resolution of the ``tools`` list, clear enterprise skills' ``default_checked``,
  insert the marker ``capability-usage-modes:{T}`` with ``phase="modes"``;
- phase B1: delete ``"true"`` tool records that the new meaning would turn on
  although the tool was not in the list (written before ``started_at``);
- phase B2: per batch of users, write ``"true"`` for listed tools of opt-in
  groups and enterprise skills the user may see and never switched off.

Until the marker reads ``done`` readers keep the old meaning. Runs at API
startup (``main.lifespan``) and as ``scripts/backfill_capability_usage_modes.py``.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from bisheng.common.errcode.permission import PermissionPublishNotReadyError, PermissionServiceUnavailableError
from bisheng.common.models.config import Config, ConfigKeyEnum
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, bypass_tenant_filter, current_tenant_id
from bisheng.core.database import get_async_db_session, get_sync_db_session

LOG = "capability usage modes backfill"
MARKER_PREFIX = "capability-usage-modes:"
LOCK_PREFIX = "capability-usage-modes-backfill:"
LOCK_TTL = 1800
USER_BATCH = 200
INIT_WAIT_SECONDS = 600
# New-install defaults, keyed by a tool inside the group; the seed JSON (ids 6 and 16) must agree (decision 15).
FRESH_TOOL_GROUP_MODES = {"bisheng_code_interpreter": "auto", "web_search": "default"}
_LEGACY_DEFAULT_TOOL_KEYS = ("web_search", "bisheng_code_interpreter")
_PHASES = ("modes", "cleaned", "done")
_RANK = {"optional": 0, "default": 1, "auto": 2}

_RENEW_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
_RELEASE_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


# --- marker ---------------------------------------------------------------------------------------


def marker_key(tenant_id: int) -> str:
    return f"{MARKER_PREFIX}{tenant_id}"


def _load(value: str | None) -> dict | None:
    if not value:
        return None
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        logger.warning("{}: unreadable marker value {!r}", LOG, value)
        return None
    return data if isinstance(data, dict) else None


def _dump(marker: dict) -> str:
    return json.dumps(marker, ensure_ascii=True, sort_keys=True)


def _stamp(value) -> str:
    return _as_datetime(value).strftime("%Y-%m-%d %H:%M:%S")


def _as_datetime(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def may_advance(old: dict, new: dict) -> bool:
    """A marker only moves forward: phase by ``modes -> cleaned -> done``, ``last_user_id`` never decreases."""
    old_phase, new_phase = _PHASES.index(old.get("phase")), _PHASES.index(new.get("phase"))
    return new_phase > old_phase or (
        new_phase == old_phase and int(new.get("last_user_id") or 0) >= int(old.get("last_user_id") or 0)
    )


# ``done`` is terminal, so caching it per process is multi-node safe (decision 3).
_DONE_TENANTS: set[int] = set()


def _phase_of(tenant_id: int, value: str | None) -> str | None:
    phase = (_load(value) or {}).get("phase")
    if phase == "done":
        _DONE_TENANTS.add(tenant_id)
    return phase


async def read_marker_phase(tenant_id: int) -> str | None:
    """``None`` (no marker), ``"modes"``, ``"cleaned"`` or ``"done"``."""
    if tenant_id in _DONE_TENANTS:
        return "done"
    async with get_async_db_session() as session:
        value = (await session.exec(select(Config.value).where(Config.key == marker_key(tenant_id)))).first()
    return _phase_of(tenant_id, value)


def read_marker_phase_sync(tenant_id: int) -> str | None:
    if tenant_id in _DONE_TENANTS:
        return "done"
    with get_sync_db_session() as session:
        value = session.exec(select(Config.value).where(Config.key == marker_key(tenant_id))).first()
    return _phase_of(tenant_id, value)


async def mark_tenant_usage_modes_fresh(tenant_id: int) -> bool:
    """New install or new tenant: the defaults already have the new meaning, nothing to migrate (decision 12).

    Call before ``acopy_root_builtin_tools_to_tenant``; an existing marker is kept."""
    key = marker_key(tenant_id)
    async with get_async_db_session() as session:
        if (await session.exec(select(Config.id).where(Config.key == key))).first() is not None:
            return False
        stamp = (await session.exec(select(func.current_timestamp()))).one()
        session.add(Config(key=key, value=_dump({"phase": "done", "source_state": "fresh", "at": _stamp(stamp)})))
        try:
            await session.commit()
        except IntegrityError:
            # Another node wrote the marker first; the row is what matters.
            await session.rollback()
            return False
    _DONE_TENANTS.add(tenant_id)
    return True


# --- frozen pre-F006 resolution (decision 11) -----------------------------------------------------


def legacy_entries(value: str | None) -> tuple[str, list[dict]]:
    """Tool part of cb79c2eb0c ``parse_config`` / ``_abuild_default_daily_config``, frozen.

    Returns ``(source_state, entries)``; each entry is ``{"mode", "in_list", "refs": [(tool_id, tool_key)]}``.
    ``in_list`` is False only for state ③, where the web search mode follows the switch but the old
    composer listed no tool."""
    if not value:
        return "none", [
            {"mode": "default", "in_list": True, "refs": [(None, key)]} for key in _LEGACY_DEFAULT_TOOL_KEYS
        ]
    raw = json.loads(value)
    raw = raw if isinstance(raw, dict) else {}
    web_search = raw.get("webSearch")
    web_mode = "optional" if isinstance(web_search, dict) and not web_search.get("enabled") else "default"
    tools = raw.get("tools")
    if tools is None:
        return "null", [{"mode": web_mode, "in_list": True, "refs": [(None, "web_search")]}]
    if not tools:
        return "empty", [{"mode": web_mode, "in_list": False, "refs": [(None, "web_search")]}]
    items = [item for item in tools if isinstance(item, dict)]
    if any("tool_key" in item for item in items):
        # beta1 flat leaves: grouped by ``type_id``; one default-checked leaf checks the group.
        grouped: dict[Any, dict] = {}
        for item in items:
            entry = grouped.setdefault(
                item.get("type_id") or item.get("id"), {"mode": "optional", "in_list": True, "refs": []}
            )
            if item.get("default_checked"):
                entry["mode"] = "default"
            entry["refs"].append((item.get("id"), item.get("tool_key")))
        return "list", list(grouped.values())
    entries = []
    for group in items:
        mode = "auto" if group.get("auto_enabled") else "default" if group.get("default_checked") else "optional"
        refs = [
            (child.get("id"), child.get("tool_key")) for child in group.get("children") or [] if isinstance(child, dict)
        ]
        entries.append({"mode": mode, "in_list": True, "refs": refs})
    return "list", entries


async def alegacy_auto_tool_refs() -> tuple[set[int], set[str]]:
    """``(tool ids, tool keys)`` that the current tenant's pre-F006 config set to auto-enabled.

    An inherited config carries root ids, so only keys count there (as in the old projection)."""
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    value, inherited, _, _ = await WorkStationService._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
    _, entries = legacy_entries(value)
    ids: set[int] = set()
    keys: set[str] = set()
    for entry in entries:
        if entry["mode"] != "auto":
            continue
        for tool_id, tool_key in entry["refs"]:
            if tool_key:
                keys.add(tool_key)
            elif tool_id and not inherited:
                ids.add(int(tool_id))
    return ids, keys


@dataclass
class TenantPlan:
    tenant_id: int
    source_state: str
    inherited: bool
    modes: dict[int, str] = field(default_factory=dict)  # owned group id -> mode (absent = optional)
    children: dict[int, set[int]] = field(default_factory=dict)  # owned group id -> listed tool ids
    group_names: dict[int, str] = field(default_factory=dict)
    skipped: list[dict] = field(default_factory=list)
    clean_tool_ids: set[int] = field(default_factory=set)  # B1
    skill_ids: list[int] = field(default_factory=list)  # B2

    def mode(self, group_id: int) -> str:
        return self.modes.get(group_id, "optional")

    def write_groups(self) -> dict[int, set[int]]:
        """Opt-in groups with listed tools: their tools get ``"true"`` for users who may see the group."""
        return {gid: ids for gid, ids in self.children.items() if ids and self.mode(gid) == "optional"}

    def report(self) -> dict:
        return {
            "tenant_id": self.tenant_id,
            "source_state": self.source_state,
            "inherited": self.inherited,
            "groups": [
                {
                    "id": gid,
                    "name": self.group_names.get(gid, ""),
                    "mode": self.mode(gid),
                    "children": sorted(self.children.get(gid, ())),
                }
                for gid in sorted(set(self.modes) | set(self.children))
            ],
            "skipped": self.skipped,
            "clean_tool_ids": sorted(self.clean_tool_ids),
            "skill_ids": self.skill_ids,
        }


@contextmanager
def _tenant_scope(tenant_id: int):
    token = current_tenant_id.set(tenant_id)
    try:
        yield
    finally:
        current_tenant_id.reset(token)


def _multi_tenant() -> bool:
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    return WorkStationService._multi_tenant_enabled()


async def plan_tenant(tenant_id: int) -> TenantPlan:
    """Read-only: what phase A/B would write for ``tenant_id`` (preview and apply share it)."""
    from bisheng.linsight.domain.models.linsight_skill import LinsightSkill
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    # Explicit tenant predicates below; the bypass keeps another tenant's shared row visible for the report.
    with _tenant_scope(tenant_id), bypass_tenant_filter():
        value, inherited, _, _ = await WorkStationService._aresolve_tenant_config(ConfigKeyEnum.WORKSTATION)
        state, entries = legacy_entries(value)
        plan = TenantPlan(tenant_id=tenant_id, source_state=state, inherited=bool(inherited))
        refs = [ref for entry in entries for ref in entry["refs"]]
        async with get_async_db_session() as session:
            ids = sorted({int(tool_id) for tool_id, _ in refs if tool_id})
            by_id = {}
            if ids:
                statement = select(GptsTools).where(col(GptsTools.id).in_(ids), GptsTools.is_delete == 0)
                if inherited:
                    # The inherited list carries root ids; the old projection hydrated their keys from root.
                    statement = statement.where(GptsTools.tenant_id == DEFAULT_TENANT_ID)
                by_id = {row.id: row for row in (await session.exec(statement)).all()}

            def key_of(tool_id, tool_key):
                row = by_id.get(int(tool_id)) if tool_id else None
                return row.tool_key if inherited and row is not None else tool_key

            keys = sorted({key for key in (key_of(*ref) for ref in refs) if key})
            by_key = {}
            if keys:
                rows = await session.exec(
                    select(GptsTools).where(
                        col(GptsTools.tool_key).in_(keys),
                        GptsTools.tenant_id == tenant_id,
                        GptsTools.is_delete == 0,
                    )
                )
                by_key = {row.tool_key: row for row in rows.all()}

            def leaf_of(tool_id, tool_key):
                if tool_id and not inherited:
                    return by_id.get(int(tool_id))
                return by_key.get(key_of(tool_id, tool_key))

            leaves = [[leaf_of(*ref) for ref in entry["refs"]] for entry in entries]
            group_ids = sorted({leaf.type for row in leaves for leaf in row if leaf is not None and leaf.type})
            groups = {}
            if group_ids:
                rows = await session.exec(
                    select(GptsToolsType).where(col(GptsToolsType.id).in_(group_ids), GptsToolsType.is_delete == 0)
                )
                groups = {row.id: row for row in rows.all()}
            for entry, entry_leaves in zip(entries, leaves, strict=True):
                for ref, leaf in zip(entry["refs"], entry_leaves, strict=True):
                    group = groups.get(leaf.type) if leaf is not None else None
                    reason = (
                        "tool_missing"
                        if leaf is None
                        else "group_missing"
                        if group is None
                        else "shared"
                        if leaf.tenant_id != tenant_id or group.tenant_id != tenant_id
                        else None
                    )
                    if reason:
                        # Root-shared groups follow the root tenant's list only (AC-13).
                        plan.skipped.append({"tool_id": ref[0], "tool_key": ref[1], "reason": reason})
                        continue
                    plan.group_names[group.id] = group.name
                    if _RANK[entry["mode"]] > _RANK[plan.mode(group.id)]:
                        plan.modes[group.id] = entry["mode"]
                    plan.modes.setdefault(group.id, entry["mode"])
                    if entry["in_list"]:
                        plan.children.setdefault(group.id, set()).add(leaf.id)

            tools = (
                await session.exec(
                    select(GptsTools.id, GptsTools.type).where(
                        GptsTools.tenant_id == tenant_id, GptsTools.is_delete == 0
                    )
                )
            ).all()
            plan.clean_tool_ids = {
                tool_id
                for tool_id, group_id in tools
                if plan.mode(group_id) == "optional" and tool_id not in plan.children.get(group_id, ())
            }
            plan.skill_ids = sorted(
                (
                    await session.exec(
                        select(LinsightSkill.id).where(
                            LinsightSkill.tenant_id == tenant_id,
                            LinsightSkill.owner_user_id == 0,
                            LinsightSkill.source != "personal",
                            LinsightSkill.auto_enabled == 0,
                        )
                    )
                ).all()
            )
    return plan


# --- users ----------------------------------------------------------------------------------------


def _users_statement(tenant_id: int, started_at: datetime, ceiling: int):
    """Users that existed when phase A ran (decision 13); ``user.delete`` is not filtered."""
    from bisheng.database.models.tenant import UserTenant
    from bisheng.user.domain.models.user import User

    if not _multi_tenant():
        return select(User.user_id).where(User.user_id <= ceiling), User.user_id
    if tenant_id == DEFAULT_TENANT_ID:
        active = select(UserTenant.id).where(UserTenant.user_id == User.user_id, UserTenant.is_active == 1)
        # Users without an active row run as root at request time (user_deps.py).
        statement = select(User.user_id).where(
            User.user_id <= ceiling,
            or_(active.where(UserTenant.tenant_id == DEFAULT_TENANT_ID).exists(), ~active.exists()),
        )
        return statement, User.user_id
    statement = (
        select(UserTenant.user_id)
        .where(
            UserTenant.tenant_id == tenant_id,
            UserTenant.is_active == 1,
            UserTenant.join_time <= started_at,
            UserTenant.user_id <= ceiling,
        )
        .distinct()
    )
    return statement, UserTenant.user_id


async def _next_users(session, tenant_id: int, marker: dict) -> list[int]:
    statement, column = _users_statement(tenant_id, _as_datetime(marker["started_at"]), int(marker["user_id_ceiling"]))
    statement = statement.where(column > int(marker.get("last_user_id") or 0)).order_by(column).limit(USER_BATCH)
    with bypass_tenant_filter():
        return [int(row) for row in (await session.exec(statement)).all()]


async def _count_users(session, tenant_id: int, started_at: datetime, ceiling: int) -> int:
    statement, _ = _users_statement(tenant_id, started_at, ceiling)
    with bypass_tenant_filter():
        return int((await session.exec(select(func.count()).select_from(statement.subquery()))).one())


def _is_user_department_fault(exc: Exception) -> bool:
    """The department-context errors of ``DepartmentPermissionContextService.load``: they concern one
    user's departments. ``relation_api`` re-raises them as ``PermissionServiceUnavailableError`` around
    the original; ``str()`` gives the original message. Any other error means the permission runtime
    itself is not ready."""
    return str(exc).startswith("Department ")


async def _visible(user, resource_type: str, ids) -> set[int]:
    from bisheng.permission.application.business_authorization import batch_check_business_actions

    ids = sorted(ids)
    if not ids:
        return set()
    actions = await batch_check_business_actions(
        user, resource_type=resource_type, resource_ids=ids, actions=("visible",)
    )
    return {int(key) for key, granted in actions.items() if "visible" in granted}


async def _actor(user_id: int, tenant_id: int):
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.utils.http_middleware import _check_is_global_super

    # Same construction as UserSkillsService.records.
    return UserPayload(
        user_id=user_id,
        user_name="",
        user_role=[],
        tenant_id=tenant_id,
        is_global_super=await _check_is_global_super(user_id),
    )


# --- phases ---------------------------------------------------------------------------------------


async def _locked_marker(session, tenant_id: int):
    row = (await session.exec(select(Config).where(Config.key == marker_key(tenant_id)).with_for_update())).first()
    return row, _load(row.value if row else None)


async def _phase_a(plan: TenantPlan) -> dict | None:
    from bisheng.linsight.domain.models.linsight_skill import LinsightSkillDao
    from bisheng.tool.domain.repositories.tool_usage_mode import ToolUsageModeRepository
    from bisheng.user.domain.models.user import User

    async with get_async_db_session() as session:
        started_at = (await session.exec(select(func.current_timestamp()))).one()
        with bypass_tenant_filter():
            ceiling = (await session.exec(select(func.max(User.user_id)))).one() or 0
        await ToolUsageModeRepository.abulk_set(session, plan.modes)
        prior = await LinsightSkillDao.aclear_default_checked_for_tenant(session)
        counts = {mode: sum(1 for value in plan.modes.values() if value == mode) for mode in _RANK}
        marker = {
            "phase": "modes",
            "started_at": _stamp(started_at),
            "user_id_ceiling": int(ceiling),
            "last_user_id": 0,
            "source_state": plan.source_state,
            "stats": {"groups": counts},
            "prior_skill_default_checked": prior,
            "at": _stamp(started_at),
        }
        session.add(Config(key=marker_key(plan.tenant_id), value=_dump(marker)))
        try:
            await session.commit()
        except IntegrityError:
            # Another executor committed phase A first; its marker wins and nothing of ours is kept.
            await session.rollback()
            return None
    logger.info("{}: tenant={} phase A done state={} groups={}", LOG, plan.tenant_id, plan.source_state, counts)
    return marker


async def _advance(session, tenant_id: int, expected: dict, update: dict) -> dict | None:
    """Write ``expected + update`` if the locked marker still equals ``expected``; else roll back."""
    row, current = await _locked_marker(session, tenant_id)
    new = {**expected, **update}
    if row is None or current != expected or not may_advance(current, new):
        await session.rollback()
        logger.warning("{}: tenant={} marker moved by another executor; stopping", LOG, tenant_id)
        return None
    row.value = _dump(new)
    session.add(row)
    await session.commit()
    return new


async def _phase_b1(plan: TenantPlan, marker: dict) -> dict | None:
    from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository

    async with get_async_db_session() as session:
        deleted = await UserToolAvailabilityRepository().adelete_true_where(
            session, plan.clean_tool_ids, _as_datetime(marker["started_at"]), int(marker["user_id_ceiling"])
        )
        stats = {**marker.get("stats", {}), "deleted_true": deleted}
        stamp = (await session.exec(select(func.current_timestamp()))).one()
        new = await _advance(session, plan.tenant_id, marker, {"phase": "cleaned", "stats": stats, "at": _stamp(stamp)})
    if new:
        logger.info("{}: tenant={} phase B1 deleted {} record(s)", LOG, plan.tenant_id, deleted)
    return new


async def _phase_b2(plan: TenantPlan, marker: dict, lock) -> dict | None:
    from bisheng.linsight.domain.services.user_skills import SkillAvailabilityRepository
    from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository

    tools, skills = UserToolAvailabilityRepository(), SkillAvailabilityRepository()
    groups = plan.write_groups()
    while groups or plan.skill_ids:
        if not await lock.renew():
            logger.warning("{}: tenant={} lost the lock; stopping", LOG, plan.tenant_id)
            return None
        async with get_async_db_session() as session:
            users = await _next_users(session, plan.tenant_id, marker)
        if not users:
            break
        values: dict[str, str] = {}
        skipped_users: list[int] = []
        for user_id in users:
            # Outside the transaction: BatchCheck resolves every resource (decision 10).
            actor = await _actor(user_id, plan.tenant_id)
            try:
                visible_groups = await _visible(actor, "tool", groups)
                visible_skills = await _visible(actor, "linsight_skill", plan.skill_ids)
            except (PermissionPublishNotReadyError, PermissionServiceUnavailableError) as exc:
                if not _is_user_department_fault(exc):
                    raise
                # This user's own department context is broken (e.g. only archived departments): every
                # permission check fails for them today too. Skip the user, not the whole tenant.
                logger.warning("{}: tenant={} user={} skipped: {}", LOG, plan.tenant_id, user_id, exc)
                skipped_users.append(user_id)
                continue
            for group_id in visible_groups:
                values.update({f"{tools.prefix(user_id)}{tool_id}": "true" for tool_id in groups[group_id]})
            for skill_id in visible_skills:
                values[f"{skills.prefix(user_id)}{skill_id}"] = "true"
        async with get_async_db_session() as session:
            prefixes = [repo.prefix(user_id) for user_id in users for repo in (tools, skills)]
            existing = await UserToolAvailabilityRepository.existing_keys(session, prefixes)
            written = await UserToolAvailabilityRepository.ainsert_missing(
                session, {key: value for key, value in values.items() if key not in existing}
            )
            stats = dict(marker.get("stats", {}))
            stats["users"] = int(stats.get("users", 0)) + len(users)
            stats["written_true"] = int(stats.get("written_true", 0)) + written
            if skipped_users:
                stats["skipped_users"] = [*stats.get("skipped_users", []), *skipped_users][-200:]
            marker = await _advance(session, plan.tenant_id, marker, {"last_user_id": users[-1], "stats": stats})
        if marker is None:
            return None
    async with get_async_db_session() as session:
        stamp = (await session.exec(select(func.current_timestamp()))).one()
        marker = await _advance(session, plan.tenant_id, marker, {"phase": "done", "at": _stamp(stamp)})
    if marker:
        _DONE_TENANTS.add(plan.tenant_id)
        logger.info("{}: tenant={} done stats={}", LOG, plan.tenant_id, marker.get("stats"))
    return marker


async def _read_marker(tenant_id: int) -> dict | None:
    async with get_async_db_session() as session:
        return _load((await session.exec(select(Config.value).where(Config.key == marker_key(tenant_id)))).first())


async def apply_tenant(tenant_id: int, *, lock) -> dict:
    """Run the remaining phases for one tenant; resumes from the marker. ``lock`` must already be held."""
    marker = await _read_marker(tenant_id)
    if marker and marker.get("phase") == "done":
        return {"tenant_id": tenant_id, "state": "already_done"}
    if tenant_id != DEFAULT_TENANT_ID and _multi_tenant():
        from bisheng.workstation.domain.services.workstation_service import WorkStationService

        # The old reads copied missing builtin tools lazily; the frozen resolution needs them by tool_key.
        with _tenant_scope(tenant_id):
            await WorkStationService.acopy_root_builtin_tools_to_tenant(tenant_id)
    plan = await plan_tenant(tenant_id)
    with _tenant_scope(tenant_id):
        if marker is None:
            marker = await _phase_a(plan) or await _read_marker(tenant_id)
        if marker and marker["phase"] == "modes" and await lock.renew():
            marker = await _phase_b1(plan, marker)
        if marker and marker["phase"] == "cleaned":
            marker = await _phase_b2(plan, marker, lock)
    final = await _read_marker(tenant_id) or {}
    return {
        "tenant_id": tenant_id,
        "state": "done" if final.get("phase") == "done" else "stopped",
        "phase": final.get("phase"),
        "report": plan.report(),
        "stats": final.get("stats"),
    }


async def preview_tenant(tenant_id: int) -> dict:
    from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository
    from bisheng.user.domain.models.user import User

    plan = await plan_tenant(tenant_id)
    marker = await _read_marker(tenant_id)
    with _tenant_scope(tenant_id):
        async with get_async_db_session() as session:
            if marker is None:
                started_at = _as_datetime((await session.exec(select(func.current_timestamp()))).one())
                with bypass_tenant_filter():
                    ceiling = (await session.exec(select(func.max(User.user_id)))).one() or 0
            else:
                started_at, ceiling = _as_datetime(marker["started_at"]), int(marker["user_id_ceiling"])
            candidates = await _count_users(session, tenant_id, started_at, ceiling)
            to_delete = await UserToolAvailabilityRepository().adelete_true_where(
                session, plan.clean_tool_ids, started_at, ceiling, apply=False
            )
            await session.rollback()
    return {
        "tenant_id": tenant_id,
        "state": "preview",
        "phase": (marker or {}).get("phase"),
        "report": plan.report(),
        # Records to write depend on BatchCheck per user, which only ``--apply`` runs.
        "users": {
            "candidates": candidates,
            "tool_ids": sorted({tid for ids in plan.write_groups().values() for tid in ids}),
            "skill_ids": plan.skill_ids,
            "true_records_to_delete": to_delete,
        },
    }


# --- orchestration --------------------------------------------------------------------------------


class RedisTenantLock:
    """``capability-usage-modes-backfill:{T}``; renewed per batch, released by token (decision 9)."""

    def __init__(self, redis, tenant_id: int):
        self.connection = redis.async_connection
        self.key = f"{LOCK_PREFIX}{tenant_id}"
        self.token = uuid.uuid4().hex

    async def acquire(self) -> bool:
        return bool(await self.connection.set(self.key, self.token, nx=True, ex=LOCK_TTL))

    async def renew(self) -> bool:
        return int(await self.connection.eval(_RENEW_LUA, 1, self.key, self.token, LOCK_TTL)) == 1

    async def release(self) -> None:
        await self.connection.eval(_RELEASE_LUA, 1, self.key, self.token)


async def _tenants(tenant_id: int | None) -> list[tuple[int, Any]]:
    from bisheng.database.models.tenant import Tenant

    # Every tenant, any status: a disabled or archived tenant that comes back must not need a migration.
    statement = select(Tenant.id, Tenant.create_time)
    if tenant_id is not None:
        statement = statement.where(Tenant.id == tenant_id)
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()
    return sorted(((int(tid), created) for tid, created in rows), key=lambda row: (row[0] != DEFAULT_TENANT_ID, row[0]))


async def abackfill(*, apply: bool = True, tenant_id: int | None = None, lock_factory=None) -> dict:
    """Preview or apply every tenant (root first). Never raises for one tenant's failure."""
    from bisheng.common.errcode.permission import PermissionPublishNotReadyError

    if lock_factory is None:
        from bisheng.core.cache.redis_manager import get_redis_client

        redis = await get_redis_client()

        def lock_factory(tid):
            return RedisTenantLock(redis, tid)

    async with get_async_db_session() as session:
        run_started = _as_datetime((await session.exec(select(func.current_timestamp()))).one())
    rows: list[dict] = []
    root_failed = False
    for tid, created in await _tenants(tenant_id):
        phase = await read_marker_phase(tid)
        if phase == "done":
            rows.append({"tenant_id": tid, "state": "already_done"})
            continue
        if root_failed:
            rows.append({"tenant_id": tid, "state": "skipped_root_pending"})
            continue
        if phase is None and created is not None and _as_datetime(created) >= run_started:
            # Created during this run: the creation path writes its own marker (decision 12).
            rows.append({"tenant_id": tid, "state": "skipped_new"})
            continue
        try:
            if not apply:
                rows.append(await preview_tenant(tid))
                continue
            lock = lock_factory(tid)
            if not await lock.acquire():
                logger.warning("{}: tenant={} is locked by another executor; skipped", LOG, tid)
                rows.append({"tenant_id": tid, "state": "locked"})
                continue
            try:
                rows.append(await apply_tenant(tid, lock=lock))
            finally:
                await lock.release()
        except PermissionPublishNotReadyError:
            logger.warning("{}: tenant={} permission runtime not ready; resumes on the next run", LOG, tid)
            rows.append({"tenant_id": tid, "state": "permission_not_ready"})
        except Exception as error:
            logger.exception("{}: tenant={} failed", LOG, tid)
            rows.append({"tenant_id": tid, "state": "error", "reason": str(error)})
        if tid == DEFAULT_TENANT_ID and apply and await read_marker_phase(tid) is None:
            # Children inherit root's list; without root's phase A this run leaves them alone.
            root_failed = True
    pending = [row["tenant_id"] for row in rows if row["state"] not in ("already_done", "done", "skipped_new")]
    return {"apply": apply, "tenants": len(rows), "pending": pending, "rows": rows}


async def averify(tenant_id: int | None = None) -> dict:
    """Every tenant must have a ``done`` marker."""
    rows = []
    for tid, _ in await _tenants(tenant_id):
        rows.append({"tenant_id": tid, "phase": await read_marker_phase(tid)})
    return {"pending": [row["tenant_id"] for row in rows if row["phase"] != "done"], "rows": rows}


async def run_startup_backfill() -> None:
    """Background task of the API lifespan; cancelled on shutdown (the lock is released in ``finally``)."""
    from bisheng.core.cache.redis_manager import get_redis_client

    redis = await get_redis_client()
    for _ in range(INIT_WAIT_SECONDS // 2):
        # A fresh multi-node install: wait for the node seeding the root marker (decision 9).
        if not await redis.async_connection.exists("init_default_data"):
            break
        await asyncio.sleep(2)
    else:
        logger.warning("{}: init_default_data still running after {}s; continuing", LOG, INIT_WAIT_SECONDS)
    result = await abackfill(apply=True)
    if result["pending"]:
        logger.warning("{}: tenants not done: {}", LOG, result["pending"])
    else:
        logger.info("{}: all {} tenant(s) done", LOG, result["tenants"])
