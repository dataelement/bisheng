"""Start the required self-check items, wait for the result and print the failures.

Run inside a backend container (or src/backend with the service's config environment):
    python scripts/run_selfcheck.py
    python scripts/run_selfcheck.py --report-only
    python scripts/run_selfcheck.py --base-url http://192.168.106.116:3001

The run is a normal self-check run: the worker executes it, it creates and removes temporary
data, and the report is also in the admin console. The starter is an enabled super
administrator and gets the usual in-app message.

Exit codes: 0 every required item passed; 1 some did not (0 with --report-only);
2 the run did not start or did not finish, also with --report-only.
"""

# ruff: noqa: RUF001  # the report is Chinese text

import argparse
import asyncio
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A run cut off by a redeployment blocks new runs for 5 minutes, until its heartbeat is stale.
BUSY_WAIT = 7 * 60
POLL = 10
OK_STATUSES = ("pass", "disabled")


class NotRunError(Exception):
    """The self-check gave no result."""


async def find_admin(user_name: str | None):
    """The named super administrator, or the enabled one with the lowest id."""
    from bisheng.common.errcode.user import UserForbiddenError
    from bisheng.selfcheck.domain.services.bot_account import web_identity
    from bisheng.user.domain.models.user import UserDao
    from bisheng.user.domain.models.user_role import AdminRole, UserRoleDao

    if user_name:
        user = await UserDao.aget_user_by_username(user_name)
        ids = [user.user_id] if user else []
    else:
        ids = sorted({row.user_id for row in await UserRoleDao.aget_roles_user([AdminRole])})
    for user_id in ids:
        try:
            admin = await web_identity(user_id)
        except UserForbiddenError:
            continue
        if admin.is_global_super:
            return admin
    raise NotRunError("找不到启用中的超级管理员" + (f"：{user_name}" if user_name else ""))


def report_link(run_id: int, base_url: str) -> str:
    """The report page; only the path when the admin console's address is not given."""
    from bisheng.selfcheck.domain.services.run_service import REPORT_PATH

    return base_url.rstrip("/") + REPORT_PATH.format(run_id=run_id)


async def start(admin, base_url: str) -> int:
    from bisheng.common.errcode.selfcheck import SelfcheckRunInProgressError
    from bisheng.selfcheck.domain.services.run_service import SelfcheckRunService

    deadline = time.monotonic() + BUSY_WAIT
    while True:
        try:
            return (await SelfcheckRunService.start(admin, [], base_url.rstrip("/"))).id
        except SelfcheckRunInProgressError:
            if time.monotonic() > deadline:
                raise NotRunError("另一次自检一直没有结束，这次没有启动") from None
            print("另一次自检正在运行，等待它结束", flush=True)
            await asyncio.sleep(POLL)


async def wait(run_id: int, timeout: float) -> dict:
    from bisheng.selfcheck.domain.services.run_service import SelfcheckRunService

    deadline = time.monotonic() + timeout
    shown = -1
    while True:
        run = await SelfcheckRunService.get_run(run_id)
        if run["status"] != "running":
            break
        if run["done"] // 20 != shown:
            shown = run["done"] // 20
            print(f"已完成 {run['done']}/{run['total']}", flush=True)
        if time.monotonic() > deadline:
            await SelfcheckRunService.cancel(run_id)
            raise NotRunError(f"超过 {timeout / 60:g} 分钟还没有完成，已请求取消")
        await asyncio.sleep(POLL)
    report = await SelfcheckRunService.get_report(run_id)
    if run["status"] != "succeeded":
        raise NotRunError(f"自检没有正常结束（{run['status']}）：{report['error'] or '没有记录原因'}")
    return report


def print_report(report: dict) -> bool:
    """Print what needs attention; True when every required item passed."""
    entries = [*report["failures"], *(item for group in report["domains"] for item in group["items"])]
    # Browser items need an open progress page, so an unattended run never has them.
    unchecked = [e for e in entries if e["status"] == "unchecked"]
    bad = [e for e in entries if e["status"] not in (*OK_STATUSES, "unchecked")]
    passed = sum(e["status"] == "pass" for e in entries)
    print(f"\n自检 {report['run']['run_no']}：通过 {passed} 项，未通过 {len(bad)} 项，未检查 {len(unchecked)} 项")
    labels = {"fail": "失败", "ops": "需要运维处理", "skip": "跳过", "not_run": "没有执行"}
    for e in bad:
        print(f"\n[{labels.get(e['status'], e['status'])}] {e['id']} {e['name']}（影响用例 {'、'.join(e['cases'])}）")
        print(f"  原因：{e['reason']}")
        if e["status"] in ("fail", "ops"):
            print(f"  处理：{e['fix_hint']}")
    if unchecked:
        print("\n以下项要在浏览器里检查，请在管理端「系统自检」页面运行一次并保持页面打开：")
        for e in unchecked:
            print(f"  {e['id']} {e['name']}")
    if report["retained"]:
        print(f"\n保留了 {len(report['retained'])} 条无法删除的记录，明细和原因见管理端的自检报告。")
    return not bad


def silence_logs() -> None:
    """Keep the platform's own log lines out of the report; the worker logs the run itself."""
    from loguru import logger

    # Importing the worker configures logging, so import it before removing the handlers.
    import bisheng.worker.main  # noqa: F401

    logger.remove()


async def run(args) -> int:
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.manager import close_app_context, initialize_app_context
    from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope

    silence_logs()
    await initialize_app_context(config=settings, instance_role="script")
    try:
        with tenant_execution_scope(DEFAULT_TENANT_ID):
            run_id = await start(await find_admin(args.user), args.base_url)
            link = report_link(run_id, args.base_url)
            print(f"自检已启动，报告：{link}", flush=True)
            report = await wait(run_id, args.timeout * 60)
        ok = print_report(report)
        print(f"\n报告：{link}")
        return 0 if ok or args.report_only else 1
    finally:
        await close_app_context()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", help="login name of the super administrator who starts the run")
    parser.add_argument("--timeout", type=float, default=30, help="minutes to wait for the result (default 30)")
    parser.add_argument(
        "--base-url", default="", help="admin console address for the report link, e.g. http://host:3001"
    )
    parser.add_argument("--report-only", action="store_true", help="exit 0 when required items fail")
    try:
        return asyncio.run(run(parser.parse_args()))
    except Exception as exc:
        # Exit 1 would read as "checked and failed"; nothing was checked here.
        if not isinstance(exc, NotRunError):
            traceback.print_exc()
        print(f"自检没有得出结果：{exc or type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
