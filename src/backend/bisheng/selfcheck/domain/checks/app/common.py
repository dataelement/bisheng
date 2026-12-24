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


async def tenant_names(tenant_ids) -> dict[int, str]:
    """tenant id -> tenant name for report text; the id itself when the name cannot be read."""
    from bisheng.database.models.tenant import TenantDao

    ids = sorted(set(tenant_ids))
    try:
        names = {t.id: t.tenant_name for t in await TenantDao.aget_by_ids(ids)}
    except Exception:
        names = {}
    return {tenant_id: names.get(tenant_id) or f"ID {tenant_id}" for tenant_id in ids}


async def run_starter(ctx):
    """The global super admin who started the run, for read-only admin queries."""
    from bisheng.selfcheck.domain.services.bot_account import starter_identity

    return await starter_identity(ctx.run_id)


async def bot_payload():
    """The self-check account as a payload, or None. Used by sweepers, which run before the bot is enabled."""
    from bisheng.selfcheck.domain.services.bot_account import bot_identity

    return await bot_identity(allow_disabled=True)


def error_text(exc: Exception) -> str:
    """A network or client error in words, with its message when it has one."""
    name = type(exc).__name__
    if "Timeout" in name:
        kind = "请求超时"
    elif "Connect" in name:
        kind = "连接失败"
    else:
        kind = "请求出错"
    detail = str(exc).strip()[:150]
    return f"{kind}：{detail}" if detail else kind


def missing_bot(ctx):
    from bisheng.selfcheck.domain.registry import Outcome

    return None if ctx.bot is not None else Outcome("fail", "自检账号不可用，无法执行这一项")
