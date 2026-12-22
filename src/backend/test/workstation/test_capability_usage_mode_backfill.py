"""F006 upgrade backfill (T105): frozen pre-F006 resolution, write rules, resume and idempotence.

Golden values: every ``expected`` below was produced by running cb79c2eb0c's
``WorkStationService.get_daily_chat_config`` on the same rows (one-off comparison,
2026-12-17) and is asserted against the frozen copy ``plan_tenant``.
"""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, event, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.permission import PermissionPublishNotReadyError, PermissionServiceUnavailableError
from bisheng.common.models.config import Config
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import manager as db_manager
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.linsight.domain.models.linsight_skill import LinsightSkill
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType
from bisheng.user.domain.models.user import User
from bisheng.workstation.domain.models.tenant_workstation_config import TenantWorkstationConfig
from bisheng.workstation.domain.services import capability_usage_mode_backfill as backfill
from bisheng.workstation.domain.services.workstation_service import WorkStationService

ROOT, CHILD = 1, 2
PAST = datetime(2026, 1, 1)
# Tool ids per tenant: web search, code interpreter, tianyancha x2, API x2.
IDS = {ROOT: {"web": 101, "code": 102, "tyc1": 103, "tyc2": 104, "api1": 105, "api2": 106}, CHILD: {}}
GROUPS = {ROOT: {"web": 11, "code": 12, "tyc": 13, "api": 14}}
IDS[CHILD] = {name: tool_id + 100 for name, tool_id in IDS[ROOT].items()}
GROUPS[CHILD] = {name: group_id + 10 for name, group_id in GROUPS[ROOT].items()}
_KEYS = {"web": "web_search", "code": "bisheng_code_interpreter", "tyc1": "tyc_a", "tyc2": "tyc_b"}


class _Locks:
    """Locks that always hold, with an optional limit on renewals to simulate an interruption."""

    def __init__(self, renewals=None):
        self.renewals = renewals

    def __call__(self, tenant_id):
        locks = self

        class _Lock:
            async def acquire(self):
                return True

            async def renew(self):
                if locks.renewals is None:
                    return True
                locks.renewals -= 1
                return locks.renewals >= 0

            async def release(self):
                return None

        return _Lock()


TABLES = [Tenant, UserTenant, User, Config, TenantWorkstationConfig, GptsTools, GptsToolsType, LinsightSkill]


@pytest.fixture
async def db(tmp_path, monkeypatch):
    # F006_TEST_MYSQL_URL (an empty disposable f006_* database) runs this whole file on MySQL instead.
    mysql = os.getenv("F006_TEST_MYSQL_URL")
    if mysql:
        sync_engine = create_engine(mysql)
        async_engine = create_async_engine(make_url(mysql).set(drivername="mysql+aiomysql"))
    else:
        path = tmp_path / "backfill.db"
        sync_engine = create_engine(f"sqlite:///{path}")
        async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    for model in TABLES:
        model.__table__.create(sync_engine)
    try:
        yield seed_database(sync_engine, async_engine, monkeypatch)
    finally:
        await async_engine.dispose()
        if mysql:
            for model in reversed(TABLES):
                model.__table__.drop(sync_engine)
        sync_engine.dispose()


def seed_database(sync_engine, async_engine, monkeypatch):
    """Point the app at these engines, stub BatchCheck, and seed tenants 1/2 with groups and tools."""

    class _Manager:
        @asynccontextmanager
        async def async_session(self):
            async with AsyncSession(async_engine, expire_on_commit=False) as session:
                yield session

        @contextmanager
        def create_session(self):
            with Session(sync_engine) as session:
                yield session

    monkeypatch.setattr(db_manager, "get_database_connection", AsyncMock(return_value=_Manager()))
    monkeypatch.setattr(db_manager, "sync_get_database_connection", lambda: _Manager())
    monkeypatch.setattr(backfill, "_DONE_TENANTS", set())
    monkeypatch.setattr(WorkStationService, "_multi_tenant_enabled", classmethod(lambda cls: True))
    monkeypatch.setattr(WorkStationService, "acopy_root_builtin_tools_to_tenant", AsyncMock())
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", AsyncMock(return_value=False))
    grants: dict[tuple[int, str], set[int]] = {}
    calls: list[tuple[int, str]] = []
    broken: dict[int, str] = {}

    async def batch_check(user, *, resource_type, resource_ids, actions):
        calls.append((user.user_id, resource_type))
        if user.user_id in broken:
            # relation_api wraps the department-context error around the original (as on 114).
            cause = PermissionPublishNotReadyError(msg=broken[user.user_id])
            raise PermissionServiceUnavailableError(exception=cause) from cause
        allowed = grants.get((user.user_id, resource_type))
        return {
            str(i): frozenset({"visible"}) if allowed is None or int(i) in allowed else frozenset()
            for i in resource_ids
        }

    monkeypatch.setattr(
        "bisheng.permission.application.business_authorization.batch_check_business_actions", batch_check
    )
    with Session(sync_engine) as session, bypass_tenant_filter():
        for tenant_id in (ROOT, CHILD):
            session.add(
                Tenant(id=tenant_id, tenant_code=f"t{tenant_id}", tenant_name=f"t{tenant_id}", create_time=PAST)
            )
            names = {"web": "联网搜索", "code": "代码执行器", "tyc": "天眼查", "api": "API"}
            for name, group_id in GROUPS[tenant_id].items():
                session.add(
                    GptsToolsType(
                        id=group_id, name=names[name], is_preset=0 if name == "api" else 1, tenant_id=tenant_id
                    )
                )
            for name, tool_id in IDS[tenant_id].items():
                group = GROUPS[tenant_id][name.rstrip("12")]
                key = _KEYS.get(name, f"api_{tenant_id}_{name}")
                session.add(
                    GptsTools(
                        id=tool_id, name=name, desc="", tool_key=key, type=group, is_preset=1, tenant_id=tenant_id
                    )
                )
        session.commit()
    return SimpleNamespace(sync=sync_engine, engine=async_engine, grants=grants, calls=calls, broken=broken)


def _add(db, *rows):
    with Session(db.sync) as session, bypass_tenant_filter():
        session.add_all(rows)
        session.commit()


def _config(db, tenant_id, payload):
    _add(db, TenantWorkstationConfig(tenant_id=tenant_id, key="workstation", value=json.dumps(payload)))


def _user(db, user_id, *, tenant=None, delete=0, join=PAST):
    rows = [User(user_id=user_id, user_name=f"u{user_id}", password="x", delete=delete)]
    if tenant:
        rows.append(
            UserTenant(user_id=user_id, tenant_id=tenant, is_active=1, is_default=1, status="active", join_time=join)
        )
    _add(db, *rows)


def _records(db):
    with Session(db.sync) as session:
        return {key: value for key, value in session.exec(select(Config.key, Config.value)) if key.startswith("user-")}


def _marker(db, tenant_id):
    with Session(db.sync) as session:
        return json.loads(session.exec(select(Config.value).where(Config.key == backfill.marker_key(tenant_id))).one())


def _modes(plan):
    return {group["id"]: (group["mode"], group["children"]) for group in plan.report()["groups"]}


def _group(tenant_id, name, *, mode="optional", default=False, auto=False, children=()):
    return {
        "id": GROUPS[tenant_id][name],
        "name": name,
        "default_checked": default,
        "auto_enabled": auto,
        "children": [{"id": IDS[tenant_id][c], "tool_key": _KEYS.get(c, f"api_{tenant_id}_{c}")} for c in children],
    }


# --- frozen resolution: the four stored states (AC-09, AC-10) ---------------------------------------


async def test_state_1_no_config_checks_web_search_and_code_interpreter(db):
    plan = await backfill.plan_tenant(ROOT)
    g = GROUPS[ROOT]
    assert plan.source_state == "none"
    assert _modes(plan) == {g["web"]: ("default", [IDS[ROOT]["web"]]), g["code"]: ("default", [IDS[ROOT]["code"]])}
    assert plan.write_groups() == {}


@pytest.mark.parametrize(
    "web_search, expected",
    [(None, "default"), ({"enabled": True, "prompt": ""}, "default"), ({"enabled": False, "prompt": ""}, "optional")],
)
async def test_state_2_null_tools_follow_the_web_search_switch(db, web_search, expected):
    _config(db, ROOT, {"tools": None, "webSearch": web_search})
    plan = await backfill.plan_tenant(ROOT)
    assert plan.source_state == "null"
    assert _modes(plan) == {GROUPS[ROOT]["web"]: (expected, [IDS[ROOT]["web"]])}
    assert plan.clean_tool_ids == set(IDS[ROOT].values()) - {IDS[ROOT]["web"]}


async def test_state_3_empty_list_sets_the_web_search_mode_but_lists_nothing(db):
    _config(db, ROOT, {"tools": [], "webSearch": {"enabled": False, "prompt": ""}})
    plan = await backfill.plan_tenant(ROOT)
    assert plan.source_state == "empty"
    assert _modes(plan) == {GROUPS[ROOT]["web"]: ("optional", [])}
    assert plan.write_groups() == {}
    assert plan.clean_tool_ids == set(IDS[ROOT].values())


async def test_state_4_list_maps_each_group_and_its_children(db):
    _config(
        db,
        ROOT,
        {
            "tools": [
                _group(ROOT, "api", children=["api1"]),
                _group(ROOT, "tyc", default=True, children=["tyc1"]),
                _group(ROOT, "code", auto=True, children=["code"]),
                _group(ROOT, "tyc", children=["tyc2"]),
            ]
        },
    )
    plan = await backfill.plan_tenant(ROOT)
    g, t = GROUPS[ROOT], IDS[ROOT]
    assert plan.source_state == "list"
    assert _modes(plan) == {
        g["code"]: ("auto", [t["code"]]),
        g["tyc"]: ("default", [t["tyc1"], t["tyc2"]]),
        g["api"]: ("optional", [t["api1"]]),
    }
    assert plan.write_groups() == {g["api"]: {t["api1"]}}
    # Opt-in groups: tools outside the list lose a stale "true"; default/auto groups keep theirs.
    assert plan.clean_tool_ids == {t["web"], t["api2"]}


async def test_beta1_flat_leaves_are_grouped_by_type(db):
    t, g = IDS[ROOT], GROUPS[ROOT]
    _config(
        db,
        ROOT,
        {
            "tools": [
                {"id": t["tyc1"], "type_id": g["tyc"], "tool_key": "tyc_a", "default_checked": False},
                {"id": t["tyc2"], "type_id": g["tyc"], "tool_key": "tyc_b", "default_checked": True},
                {"id": t["api1"], "type_id": g["api"], "tool_key": "api_1_api1"},
            ]
        },
    )
    plan = await backfill.plan_tenant(ROOT)
    assert _modes(plan) == {g["tyc"]: ("default", [t["tyc1"], t["tyc2"]]), g["api"]: ("optional", [t["api1"]])}


async def test_inherited_child_maps_root_list_onto_its_own_copies(db):
    _config(db, ROOT, {"tools": [_group(ROOT, "tyc", children=["tyc1"]), _group(ROOT, "api", children=["api1"])]})
    plan = await backfill.plan_tenant(CHILD)
    assert plan.inherited
    # Builtin leaves land on the child's copy by tool_key; root's API tool has no copy (AC-13).
    assert _modes(plan) == {GROUPS[CHILD]["tyc"]: ("optional", [IDS[CHILD]["tyc1"]])}
    assert [row["reason"] for row in plan.skipped] == ["tool_missing"]


async def test_child_own_config_skips_a_root_shared_group(db):
    _config(
        db,
        CHILD,
        {"tools": [_group(CHILD, "api", children=["api1"]), _group(ROOT, "api", default=True, children=["api2"])]},
    )
    plan = await backfill.plan_tenant(CHILD)
    assert not plan.inherited
    assert _modes(plan) == {GROUPS[CHILD]["api"]: ("optional", [IDS[CHILD]["api1"]])}
    assert [row["reason"] for row in plan.skipped] == ["shared"]


# --- write rules (AC-11, AC-12, decision 13) ---------------------------------------------------------


async def _seed_root_upgrade(db):
    t = IDS[ROOT]
    _config(
        db,
        ROOT,
        {"tools": [_group(ROOT, "api", children=["api1"]), _group(ROOT, "tyc", default=True, children=["tyc1"])]},
    )
    _user(db, 10, tenant=ROOT)  # active in root
    _user(db, 11)  # no active row: runs as root
    _user(db, 12, tenant=CHILD)  # belongs to the child
    _user(db, 13, tenant=ROOT, delete=1)  # disabled user
    _add(
        db,
        Config(key=f"user-tool-availability:1:10:{t['api1']}", value="false"),
        Config(key=f"user-tool-availability:1:11:{t['api2']}", value="true"),
        Config(key=f"user-tool-availability:1:10:{t['tyc2']}", value="true"),
        LinsightSkill(
            id=1,
            tenant_id=ROOT,
            name="s1",
            display_name="s1",
            description="",
            object_path="",
            content_hash="",
            default_checked=True,
        ),
        LinsightSkill(
            id=2,
            tenant_id=ROOT,
            name="s2",
            display_name="s2",
            description="",
            object_path="",
            content_hash="",
            enabled=False,
        ),
        LinsightSkill(
            id=3,
            tenant_id=ROOT,
            name="s3",
            display_name="s3",
            description="",
            object_path="",
            content_hash="",
            auto_enabled=True,
        ),
        LinsightSkill(
            id=4,
            tenant_id=ROOT,
            name="s4",
            display_name="s4",
            description="",
            object_path="",
            content_hash="",
            owner_user_id=10,
            source="personal",
        ),
    )
    with Session(db.sync) as session:
        session.exec(update(Config).values(update_time=PAST))
        session.commit()
    db.grants[(13, "tool")] = set()


async def test_apply_writes_the_rules_of_decision_13(db):
    await _seed_root_upgrade(db)
    t, g = IDS[ROOT], GROUPS[ROOT]
    result = await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    assert result["rows"][0]["state"] == "done"
    assert _records(db) == {
        # kept: the user's own "false", a "true" in a default-checked group
        f"user-tool-availability:1:10:{t['api1']}": "false",
        f"user-tool-availability:1:10:{t['tyc2']}": "true",
        # B1 removed user 11's stale "true" for api2; B2 wrote the listed opt-in tool
        f"user-tool-availability:1:11:{t['api1']}": "true",
        # enterprise skills incl. the disabled one; not the auto-enabled or personal skill
        **{f"user-skill-availability:1:{user}:{skill}": "true" for user in (10, 11, 13) for skill in (1, 2)},
    }
    with Session(db.sync) as session, bypass_tenant_filter():
        flags = {row.id: (row.default_checked, row.auto_enabled) for row in session.exec(select(GptsToolsType)).all()}
        skills = {row.id: bool(row.default_checked) for row in session.exec(select(LinsightSkill)).all()}
    assert flags[g["tyc"]] == (1, 0) and flags[g["api"]] == (0, 0) and flags[g["web"]] == (0, 0)
    assert skills == {1: False, 2: False, 3: False, 4: False}
    marker = _marker(db, ROOT)
    assert marker["phase"] == "done" and marker["prior_skill_default_checked"] == [1]
    assert marker["user_id_ceiling"] == 13


async def test_records_written_after_started_at_are_kept(db):
    await _seed_root_upgrade(db)
    t = IDS[ROOT]
    locks = _Locks(renewals=0)
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=locks)
    assert _marker(db, ROOT)["phase"] == "modes"
    # During the window a user turns api2 on under the new meaning.
    _add(db, Config(key=f"user-tool-availability:1:10:{t['api2']}", value="true"))
    with Session(db.sync) as session:
        session.exec(
            update(Config).where(Config.key.endswith(f":10:{t['api2']}")).values(update_time=datetime(2099, 1, 1))
        )
        session.commit()
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    records = _records(db)
    assert records[f"user-tool-availability:1:10:{t['api2']}"] == "true"
    assert f"user-tool-availability:1:11:{t['api2']}" not in records


async def test_child_users_who_joined_after_started_at_are_not_written(db, monkeypatch):
    _config(db, CHILD, {"tools": [_group(CHILD, "api", children=["api1"])]})
    _user(db, 20, tenant=CHILD)
    _user(db, 21, tenant=CHILD, join=datetime(2099, 1, 1))
    _user(db, 22, tenant=ROOT)
    await backfill.abackfill(apply=True, tenant_id=CHILD, lock_factory=_Locks())
    assert _records(db) == {f"user-tool-availability:2:20:{IDS[CHILD]['api1']}": "true"}
    WorkStationService.acopy_root_builtin_tools_to_tenant.assert_awaited_once_with(CHILD)


# --- idempotence, resume, overlap, new tenants (AC-14) ----------------------------------------------


def _count_writes(db):
    statements = []

    def listen(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            statements.append(statement)

    event.listen(db.engine.sync_engine, "before_cursor_execute", listen)
    return statements, lambda: event.remove(db.engine.sync_engine, "before_cursor_execute", listen)


async def test_a_done_tenant_is_not_written_again(db):
    await _seed_root_upgrade(db)
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    backfill._DONE_TENANTS.clear()
    writes, stop = _count_writes(db)
    try:
        result = await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    finally:
        stop()
    assert result["rows"] == [{"tenant_id": ROOT, "state": "already_done"}]
    assert writes == []


async def test_an_interrupted_run_resumes_from_last_user_id(db, monkeypatch):
    await _seed_root_upgrade(db)
    monkeypatch.setattr(backfill, "USER_BATCH", 1)
    # renewals: phase B1, then one B2 batch, then the lock is lost.
    result = await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks(renewals=2))
    assert result["rows"][0]["state"] == "stopped" and result["pending"] == [ROOT]
    assert _marker(db, ROOT)["last_user_id"] == 10
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    marker = _marker(db, ROOT)
    assert marker["phase"] == "done" and marker["last_user_id"] == 13 and marker["stats"]["users"] == 3


async def test_an_overlapping_executor_cannot_move_the_marker_back(db):
    await _seed_root_upgrade(db)
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks(renewals=1))
    stale = _marker(db, ROOT)
    assert stale["phase"] == "cleaned"
    await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    async with db_manager.get_database_connection.return_value.async_session() as session:
        assert await backfill._advance(session, ROOT, stale, {"last_user_id": 0}) is None
    assert _marker(db, ROOT)["phase"] == "done"
    assert (
        backfill.may_advance({"phase": "cleaned", "last_user_id": 5}, {"phase": "cleaned", "last_user_id": 3}) is False
    )
    assert backfill.may_advance({"phase": "done"}, {"phase": "modes"}) is False


async def test_a_tenant_created_during_the_run_is_skipped(db):
    _add(db, Tenant(id=3, tenant_code="t3", tenant_name="t3", create_time=datetime(2099, 1, 1)))
    result = await backfill.abackfill(apply=True, lock_factory=_Locks())
    states = {row["tenant_id"]: row["state"] for row in result["rows"]}
    assert states == {ROOT: "done", CHILD: "done", 3: "skipped_new"}
    assert [row["tenant_id"] for row in result["rows"]] == [ROOT, CHILD, 3]


async def test_fresh_marker_is_done_and_kept(db):
    assert await backfill.mark_tenant_usage_modes_fresh(CHILD) is True
    assert await backfill.mark_tenant_usage_modes_fresh(CHILD) is False
    assert _marker(db, CHILD)["phase"] == "done"
    backfill._DONE_TENANTS.clear()
    assert await backfill.read_marker_phase(CHILD) == "done"
    assert backfill.read_marker_phase_sync(ROOT) is None


async def test_preview_writes_nothing(db):
    await _seed_root_upgrade(db)
    writes, stop = _count_writes(db)
    try:
        result = await backfill.abackfill(apply=False, tenant_id=ROOT, lock_factory=_Locks())
    finally:
        stop()
    assert writes == []
    users = result["rows"][0]["users"]
    assert users == {"candidates": 3, "tool_ids": [IDS[ROOT]["api1"]], "skill_ids": [1, 2], "true_records_to_delete": 1}
    assert result["pending"] == [ROOT]


async def test_fresh_tool_group_modes_match_the_seed(db):
    from bisheng.common.init_data import read_from_conf

    types = {row["id"]: row for row in json.loads(read_from_conf("../database/data/t_gpts_tools_type.json"))}
    tools = json.loads(read_from_conf("../database/data/t_gpts_tools.json"))
    seeded = {}
    for tool in tools:
        row = types.get(tool.get("type"))
        if row and (row.get("auto_enabled") or row.get("default_checked")):
            seeded[tool["tool_key"]] = "auto" if row.get("auto_enabled") else "default"
    assert seeded == backfill.FRESH_TOOL_GROUP_MODES


# --- scale (scripts/AGENTS.md §10) --------------------------------------------------------------------


def _count_statements(db):
    statements = []

    def listen(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(db.engine.sync_engine, "before_cursor_execute", listen)
    return statements, lambda: event.remove(db.engine.sync_engine, "before_cursor_execute", listen)


async def _measure(db, users: int, first_id: int) -> tuple[int, int, int]:
    """(SQL statements, BatchCheck calls) of a full run over ``users`` new root users, then SQL of a rerun."""
    with Session(db.sync) as session:
        session.exec(Config.__table__.delete())
        session.commit()
    _add(db, *(User(user_id=first_id + i, user_name=f"n{first_id + i}", password="x") for i in range(users)))
    db.calls.clear()
    backfill._DONE_TENANTS.clear()
    statements, stop = _count_statements(db)
    try:
        await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
        first, checks = len(statements), len(db.calls)
        backfill._DONE_TENANTS.clear()
        statements.clear()
        await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
        rerun = len(statements)
    finally:
        stop()
    return first, checks, rerun


async def test_cost_grows_per_batch_and_a_rerun_is_constant(db, monkeypatch):
    monkeypatch.setattr(backfill, "USER_BATCH", 10)
    _config(
        db, ROOT, {"tools": [_group(ROOT, "api", children=["api1", "api2"]), _group(ROOT, "tyc", children=["tyc1"])]}
    )
    _add(
        db,
        LinsightSkill(
            id=1, tenant_id=ROOT, name="s1", display_name="s1", description="", object_path="", content_hash=""
        ),
    )
    sql_n, checks_n, rerun_n = await _measure(db, 10, 1000)
    sql_2n, checks_2n, rerun_2n = await _measure(db, 10, 2000)  # 20 users now: one more batch
    sql_4n, checks_4n, _ = await _measure(db, 20, 3000)  # 40 users: two more batches
    per_batch = sql_2n - sql_n
    assert per_batch <= 7  # users page, existing keys, savepoint + insert + release, marker lock + update
    assert sql_4n - sql_2n == 2 * per_batch
    # Two BatchChecks per user, whatever the number of groups and skills.
    assert (checks_n, checks_2n, checks_4n) == (20, 40, 80)
    assert rerun_n == rerun_2n <= 3


# --- script and startup task (T107) ------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv, result, code",
    [
        ([], {"rows": [{"state": "preview"}], "pending": [1]}, 0),
        (["--apply"], {"rows": [{"state": "done"}], "pending": []}, 0),
        (["--apply"], {"rows": [{"state": "stopped"}], "pending": [2]}, 2),
        (["--apply"], {"rows": [{"state": "permission_not_ready"}], "pending": [2]}, 3),
    ],
)
async def test_script_exit_codes(monkeypatch, capsys, argv, result, code):
    from scripts import backfill_capability_usage_modes as script

    run = AsyncMock(return_value=result)
    monkeypatch.setattr(script.backfill, "abackfill", run)
    assert await script.run(script.parse_args(argv)) == code
    run.assert_awaited_once_with(apply="--apply" in argv, tenant_id=None)
    assert json.loads(capsys.readouterr().out)["rows"] == result["rows"]


@pytest.mark.parametrize("pending, code", [([], 0), ([3], 2)])
async def test_script_verify(monkeypatch, capsys, pending, code):
    from scripts import backfill_capability_usage_modes as script

    monkeypatch.setattr(script.backfill, "averify", AsyncMock(return_value={"pending": pending, "rows": []}))
    assert await script.run(script.parse_args(["--verify", "--tenant-id", "3"])) == code
    script.backfill.averify.assert_awaited_once_with(3)


async def test_verify_reports_tenants_without_a_done_marker(db):
    await backfill.mark_tenant_usage_modes_fresh(ROOT)
    assert (await backfill.averify())["pending"] == [CHILD]


async def test_a_cancelled_run_releases_the_lock(db, monkeypatch):
    import asyncio

    started, released = asyncio.Event(), []

    async def hang(tenant_id, *, lock):
        started.set()
        await asyncio.Event().wait()

    class _Lock:
        async def acquire(self):
            return True

        async def release(self):
            released.append(True)

    monkeypatch.setattr(backfill, "apply_tenant", hang)
    task = asyncio.create_task(backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=lambda tid: _Lock()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released == [True]


async def test_redis_lock_renews_and_releases_only_its_own_token():
    import fakeredis

    redis = SimpleNamespace(async_connection=fakeredis.FakeAsyncRedis())
    first, second = backfill.RedisTenantLock(redis, ROOT), backfill.RedisTenantLock(redis, ROOT)
    assert await first.acquire() and not await second.acquire()
    assert await first.renew() and not await second.renew()
    await second.release()
    assert await redis.async_connection.get(first.key) == first.token.encode()
    await first.release()
    assert await second.acquire()


def test_every_tenant_creation_path_marks_the_tenant_fresh_before_copying_tools():
    """T108: a new tenant must never be mistaken for an upgraded one (decision 30)."""
    import pathlib

    root = pathlib.Path(backfill.__file__).resolve().parents[3]
    callers = {}
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "acopy_root_builtin_tools_to_tenant(" in text:
            callers[path.relative_to(root).as_posix()] = text
    # Creation paths mark first; the others copy into a tenant that already exists.
    creation = {"tenant/domain/services/tenant_service.py", "tenant/domain/services/tenant_mount_service.py"}
    existing = {
        "workstation/domain/services/workstation_service.py",  # lazy copy for a tenant without its own copy
        "workstation/domain/services/capability_usage_mode_backfill.py",  # the backfill itself
        "common/init_data.py",  # startup repair of existing child tenants
    }
    assert set(callers) == creation | existing
    for name in creation:
        text = callers[name]
        assert text.index("mark_tenant_usage_modes_fresh(") < text.index("acopy_root_builtin_tools_to_tenant(")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "inherited", "expected"),
    [
        (None, False, (set(), set())),
        (
            json.dumps(
                {
                    "tools": [
                        {"id": 6, "auto_enabled": True, "children": [{"id": 6, "tool_key": "bisheng_code_interpreter"}]}
                    ]
                }
            ),
            False,
            (set(), {"bisheng_code_interpreter"}),
        ),
        (json.dumps({"tools": [{"id": 3, "auto_enabled": True, "children": [{"id": 31}]}]}), False, ({31}, set())),
        (json.dumps({"tools": [{"id": 3, "auto_enabled": True, "children": [{"id": 31}]}]}), True, (set(), set())),
        (
            json.dumps({"tools": [{"id": 3, "default_checked": True, "children": [{"id": 31, "tool_key": "x"}]}]}),
            False,
            (set(), set()),
        ),
    ],
)
async def test_legacy_auto_tool_refs(monkeypatch, value, inherited, expected):
    from bisheng.workstation.domain.services import capability_usage_mode_backfill as backfill
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    monkeypatch.setattr(
        WorkStationService, "_aresolve_tenant_config", AsyncMock(return_value=(value, inherited, None, None))
    )
    assert await backfill.alegacy_auto_tool_refs() == expected


async def test_a_user_with_a_broken_department_context_is_skipped_not_the_tenant(db):
    await _seed_root_upgrade(db)
    db.broken[11] = "Department permission facts are not current"
    result = await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    assert result["rows"][0]["state"] == "done"
    records = _records(db)
    assert not any(key.startswith("user-skill-availability:1:11:") for key in records)
    assert "user-skill-availability:1:13:1" in records
    assert _marker(db, ROOT)["stats"]["skipped_users"] == [11]


async def test_a_permission_runtime_that_is_not_ready_still_stops_the_tenant(db):
    await _seed_root_upgrade(db)
    db.broken[11] = "Permission catalog or resource scope is not ready for writes"
    result = await backfill.abackfill(apply=True, tenant_id=ROOT, lock_factory=_Locks())
    assert result["rows"][0]["state"] != "done"
    assert _marker(db, ROOT)["phase"] != "done"
