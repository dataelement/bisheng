# ruff: noqa: RUF001
"""Helpers shared by the APP (应用构建与发布) checks."""

import json
from pathlib import Path

from starlette.requests import Request

import bisheng

DATA_DIR = Path(bisheng.__file__).parent / "database" / "data"

# Ids of what this run created, keyed by run id: later checks reuse the assistant/workflow of APP-013/APP-015.
_STATE: dict[int, dict] = {}


def run_state(ctx) -> dict:
    return _STATE.setdefault(ctx.run_id, {})


def drop_state(run_id: int, *keys: str) -> None:
    state = _STATE.get(run_id, {})
    for key in keys:
        state.pop(key, None)
    if not state:
        _STATE.pop(run_id, None)


def fake_request() -> Request:
    """Services take a Request only for the audit-log client IP; the self-check has none."""
    return Request({"type": "http", "headers": [], "client": None})


def seed_json(name: str) -> list[dict]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


async def active_tenant_ids() -> list[int]:
    from bisheng.database.models.tenant import TenantDao

    return sorted(await TenantDao.aget_active_ids() or {1})


async def run_starter(ctx):
    """The global super admin who started the run, for read-only admin queries."""
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.selfcheck.domain.models.run import SelfcheckRunDao
    from bisheng.user.domain.models.user import UserDao

    run = await SelfcheckRunDao.aget(ctx.run_id)
    user = await UserDao.aget_user(run.started_by)
    return await UserPayload.init_login_user(user.user_id, user.user_name)


async def bot_payload():
    """The self-check account as a payload, or None. Used by sweepers, which run before the bot is enabled."""
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
    from bisheng.selfcheck.domain.services.bot_account import _find_bot

    try:
        bot = await _find_bot()
    except SelfcheckBotNameTakenError:
        return None
    if bot is None:
        return None
    return UserPayload(user_id=bot.user_id, user_name=bot.user_name, user_role=[], tenant_id=1)


def missing_bot(ctx):
    from bisheng.selfcheck.domain.registry import Outcome

    return None if ctx.bot is not None else Outcome("fail", "自检账号不可用，无法执行这一项")
