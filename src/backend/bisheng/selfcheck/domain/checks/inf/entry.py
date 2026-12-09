"""INF checks on the admin's own request through the entrance (F001 T014, INF-034, INF-038).

The worker never sees that request. ``POST /selfcheck/runs`` stores how it arrived (origin,
the public origin the backend derived, whether login would accept it) in ``run.scope.entry``.
"""

# ruff: noqa: RUF001  # reasons are Chinese text for administrators

from urllib.parse import urlsplit

from bisheng.common.services.config_service import settings
from bisheng.selfcheck.domain.models.run import SelfcheckRunDao
from bisheng.selfcheck.domain.registry import Outcome, check

NO_ENTRY = "这次检查不是从浏览器发起的，无法判断。请在管理端的自检页面重新发起。"


async def _entry(ctx) -> dict:
    run = await SelfcheckRunDao.aget(ctx.run_id)
    return ((run.scope if run else None) or {}).get("entry") or {}


@check("INF-034", "probe", level="可选", group="network_entry")
async def login_origin_accepted(ctx):
    entry = await _entry(ctx)
    if not entry.get("origin"):
        return Outcome("fail", NO_ENTRY)
    configured = settings.platform_auth.public_origin
    if not entry.get("origin_allowed"):
        derived = entry.get("public_origin") or entry.get("error") or "无"
        return Outcome(
            "fail",
            f"用当前地址 {entry['origin']} 登录会被拒绝（平台判定的对外地址是 {derived}）。"
            "请在 config.yaml 的 platform_auth.public_origin 填写用户实际访问的地址，"
            "或加入 platform_auth.allowed_browser_origins。",
        )
    if not configured:
        return Outcome("pass", "当前地址可以登录；platform_auth.public_origin 未配置，按请求头推断。")
    return None


def _cookie_problems(public_origin: str) -> list[str]:
    conf = settings.cookie_conf
    parts = urlsplit(public_origin)
    host = parts.hostname or ""
    problems = []
    if parts.scheme == "http" and conf.secure:
        problems.append("用 http 访问，但 cookie_conf.secure=true，浏览器不会保存登录 Cookie")
    domain = (conf.domain or "").lstrip(".").lower()
    if domain and host != domain and not host.endswith(f".{domain}"):
        problems.append(f"cookie_conf.domain={conf.domain} 与访问域名 {host} 不匹配")
    if (conf.samesite or "").lower() == "none" and not conf.secure:
        problems.append("cookie_conf.samesite=none 时 secure 必须为 true")
    return problems


@check("INF-038", "probe", level="可选", group="network_entry", needs=("INF-034",))
async def cookie_matches_entry(ctx):
    entry = await _entry(ctx)
    if not entry.get("public_origin"):
        return Outcome("fail", NO_ENTRY)
    problems = _cookie_problems(entry["public_origin"])
    if problems:
        return Outcome("fail", "；".join(problems) + "。请调整 config.yaml 的 cookie_conf。")
    return None
