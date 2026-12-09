"""Helpers shared by the IAM self-check items (F001 T015)."""

import functools

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.database.models.department import DepartmentDao
from bisheng.selfcheck.domain.models.run import SelfcheckRunDao
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.user.domain.models.user import UserDao

FGA_DOWN = "OpenFGA 权限服务连不上, 请让运维检查 openfga 容器是否在运行, 以及 config.yaml 的 openfga 配置"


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
                return Outcome("fail", f"平台返回错误 [{e.code}] {e.message}")

        return check(id, tier, **kwargs)(wrapper)

    return decorator


async def run_admin(ctx) -> UserPayload:
    """The super administrator who started this run; admin-only steps act as them."""
    run = await SelfcheckRunDao.aget(ctx.run_id)
    user = await UserDao.aget_user(run.started_by)
    return await UserPayload.init_login_user(user.user_id, user.user_name)


async def web_menu(user_id: int) -> tuple[object, list[str]]:
    """Role key(s) and menus, computed like GET /api/v1/user/info."""
    user = await UserDao.aget_user(user_id)
    login = await UserPayload.init_login_user(user.user_id, user.user_name)
    is_department_admin = bool(await DepartmentDao.aget_user_admin_departments(user_id))
    return await UserPayload.get_roles_web_menu(
        user, is_department_admin=is_department_admin, role_ids=login.user_role, policy=login._role_policy
    )


def require_bot(ctx) -> UserPayload:
    if ctx.bot is None:
        raise Failed("自检账号 selfcheck_bot 不可用, 无法执行需要账号的检查")
    return ctx.bot
