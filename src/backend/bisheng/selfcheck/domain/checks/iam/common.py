"""Helpers shared by the IAM self-check items (F001 T015)."""

import functools

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.database.models.department import DepartmentDao
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.user.domain.models.user import UserDao

FGA_DOWN = (
    "平台连不上权限服务（OpenFGA），这一项没法检查。"  # noqa: RUF001
    "请运维确认 openfga 容器在运行、配置文件 config.yaml 里的 openfga 地址正确。"
)
# Menu keys as the menus are named in the admin UI (approvalPage.menuKeyLabel).
MENU_NAMES = {
    "workstation": "工作台",
    "admin": "管理后台",
    "build": "应用构建",
    "create_app": "新建应用",
    "knowledge": "知识管理",
    "knowledge_space": "知识空间",
    "model": "模型管理",
    "tool": "工具管理",
    "mcp": "MCP 服务",
    "channel": "频道管理",
    "evaluation": "模型评测",
    "dataset": "数据集管理",
    "mark_task": "标注任务",
    "board": "数据看板",
    "home": "首页",
    "apps": "应用中心",
    "subscription": "订阅",
    "linsight_task_mode": "深度研究",
}


class Failed(Exception):
    """Stop a check with a plain-language reason (and the step that failed)."""

    def __init__(self, reason: str, step: str | None = None):
        super().__init__(reason)
        self.reason, self.step = reason, step


def iam_check(id: str, tier: str, **kwargs):
    """``@check`` that turns ``Failed`` and platform error codes into a readable failure."""

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(ctx):
            try:
                return await fn(ctx)
            except Failed as e:
                return Outcome("fail", e.reason, failed_step=e.step)
            except PermissionServiceUnavailableError:
                return Outcome("fail", FGA_DOWN)
            except BaseErrorCode as e:
                return Outcome("fail", f"平台返回错误: {e.message}（错误码 {e.code}）")  # noqa: RUF001

        return check(id, tier, **kwargs)(wrapper)

    return decorator


async def run_admin(ctx) -> UserPayload:
    """The super administrator who started this run; admin-only steps act as them."""
    from bisheng.selfcheck.domain.services.bot_account import starter_identity

    return await starter_identity(ctx.run_id)


async def web_menu(user_id: int) -> tuple[object, list[str]]:
    """Role key(s) and menus, computed like GET /api/v1/user/info."""
    user = await UserDao.aget_user(user_id)
    login = await UserPayload.init_login_user(user.user_id, user.user_name)
    is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(user_id))
    return await UserPayload.get_roles_web_menu(
        user, is_department_admin=is_department_admin, role_ids=login.user_role, policy=login._role_policy
    )


def menu_names(keys) -> str:
    return "、".join(f"「{MENU_NAMES.get(key, key)}」" for key in keys)


async def user_names(user_ids: list[int]) -> str:
    """Account names for display; an id stays the label when the lookup fails."""
    try:
        users = await UserDao.aget_user_by_ids(list(user_ids)) or []
        names = {u.user_id: u.user_name for u in users}
    except Exception:
        names = {}
    return "、".join(names.get(uid) or f"用户编号 {uid}" for uid in user_ids)


def require_bot(ctx) -> UserPayload:
    if ctx.bot is None:
        raise Failed("自检账号（selfcheck_bot）不可用，这一项要用它操作，所以没有检查。")  # noqa: RUF001
    return ctx.bot
