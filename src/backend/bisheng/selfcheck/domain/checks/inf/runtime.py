"""INF checks on processes: OpenFGA, Celery workers and beat, Linsight, sandbox and side services (F001 T014).

Per-node items (INF-030, INF-039) go through ``broadcast_probe`` so every worker node answers
(AC-39). The Linsight worker is not a Celery process; its own Redis heartbeat stands in for it.
"""

# ruff: noqa: RUF001  # reasons are Chinese text for administrators

import asyncio
import os
import re
import socket
import uuid
from datetime import datetime
from itertools import pairwise
from urllib.parse import urlsplit

import httpx

from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.database import get_async_db_session
from bisheng.selfcheck.domain.checks.inf._text import error_text
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.worker import selfcheck as worker_selfcheck

BASE_QUEUES = ("knowledge_celery", "workflow_celery", "celery")
INSPECT_TIMEOUT = 10
LINSIGHT_HEARTBEAT = "linsight:node:heartbeat:*"
LINSIGHT_QUEUE = "linsight:queue"
LINSIGHT_SAMPLE_GAP = 3.0
BACKLOG_SAMPLES = 3
BACKLOG_GAP = 30.0
PROBE_TIMEOUT = 10.0
MAX_REACH_URLS = 30
FGA_ROLES = ("api", "celery", "linsight")


@check(
    "INF-001",
    "probe",
    # INF-014 is left out: when no sandbox is used it is "disabled", which would mark this item disabled too.
    needs=("INF-004", "INF-005", "INF-006", "INF-007", "INF-008", "INF-009", "INF-011", "INF-012", "INF-013"),
)
async def services_up(ctx):
    # Every component has its own check; the executor skips this item when any of them fails.
    return None


# ---- OpenFGA -----------------------------------------------------------------------


async def _fga_state() -> tuple[bool, dict]:
    from bisheng.core.context.manager import app_context
    from bisheng.core.openfga.manager import aget_fga_client

    client = await aget_fga_client()
    healthy = client is not None and await client.health()
    return healthy, app_context.get_context("openfga").readiness()


@check("INF-009", "probe", needs=("INF-004",))
async def openfga_ready(ctx):
    if not settings.openfga.enabled:
        return Outcome("disabled", "配置文件里没有启用权限服务（openfga.enabled 为 false）")
    try:
        healthy, readiness = await _fga_state()
    except Exception as e:
        return Outcome("fail", f"连不上权限服务（{error_text(e)}）。")
    problems = []
    if not healthy:
        problems.append("没有通过健康检查")
    if not readiness.get("ready"):
        problems.append(f"还没有准备好（{readiness.get('error') or '原因未知'}）")
    if not readiness.get("store_id") or not readiness.get("model_id"):
        problems.append("权限数据或授权模型还没有初始化")
    if readiness.get("migration_required"):
        problems.append("授权模型需要升级到新版本")
    if problems:
        return Outcome("fail", "权限服务" + "；".join(problems) + "。")
    return None


@check("INF-010", "probe", needs=("INF-005", "INF-009"))
async def permission_heartbeats(ctx):
    from bisheng.core.openfga.runtime_heartbeat import list_runtime_heartbeats

    if not settings.openfga.enabled:
        return Outcome("disabled", "配置文件里没有启用权限服务（openfga.enabled 为 false）")
    rows = await list_runtime_heartbeats()
    ready = [row for row in rows if row.ready]
    missing = [role for role in FGA_ROLES if not any(row.role == role for row in ready)]
    names = {"api": "平台接口服务", "celery": "后台进程", "linsight": "深度研究后台进程"}
    if missing:
        return Outcome("fail", f"这些进程没有接上权限服务: {'、'.join(names[r] for r in missing)}。")
    checksums = {row.model_checksum for row in ready}
    if len(checksums) > 1:
        detail = "、".join(
            f"{names.get(row.role, row.role)}（{row.instance_id}）用 {row.model_checksum[:8]}" for row in ready
        )
        return Outcome("fail", f"各进程用的授权模型版本不一致: {detail}。")
    return Outcome(
        "pass", "已接上权限服务: " + "、".join(f"{names.get(row.role, row.role)}（{row.instance_id}）" for row in ready)
    )


# ---- Celery ------------------------------------------------------------------------


def _inspect(quick: bool = False) -> tuple[dict, dict]:
    """(nodes that answered, ``active_queues`` of each node) from one broadcast.

    A broadcast waits the full timeout unless ``limit`` replies arrive first, so one
    ``active_queues`` call replaces ``ping`` + ``active_queues``: a node that reports its queues
    is online. With ``quick``, stop after as many replies as the last full broadcast had nodes.
    """
    from bisheng.worker.main import bisheng_celery

    known = worker_selfcheck.known_nodes() if quick else []
    control = bisheng_celery.control
    queues = control.inspect(timeout=INSPECT_TIMEOUT, limit=len(known) or None).active_queues() or {}
    if not known:
        worker_selfcheck.remember_nodes(queues)
    return {node: {"ok": "pong"} for node in queues}, queues


def _missing_queues(queues: dict) -> list[str]:
    return [queue for queue in _required_queues() if queue not in _consumed(queues)]


def _required_queues() -> list[str]:
    from bisheng.worker.main import bisheng_celery

    routed = [route["queue"] for route in (bisheng_celery.conf.task_routes or {}).values() if route.get("queue")]
    return list(dict.fromkeys([*BASE_QUEUES, *routed]))


def _consumed(queues_by_node: dict) -> set[str]:
    return {queue["name"] for queues in queues_by_node.values() for queue in queues}


# Celery queue -> the kind of work it carries (queues in entrypoint.sh and worker/config.py).
_QUEUE_ROLES = {
    "knowledge_celery": "知识库处理",
    "ocr_celery": "扫描件识别",
    "workflow_celery": "工作流",
    "celery": "通用任务",
}


def _queue_label(queue: str) -> str:
    role = _QUEUE_ROLES.get(queue)
    return f"{role}（队列 {queue}）" if role else f"队列 {queue}"


@check("INF-011", "probe", needs=("INF-005",), timeout=40)
async def workers_online(ctx):
    pongs, queues = await asyncio.to_thread(_inspect, ctx.quick)
    if ctx.quick and (not pongs or _missing_queues(queues)):
        # The quick answer can miss a node that joined since the last full broadcast.
        pongs, queues = await asyncio.to_thread(_inspect)
    if not pongs:
        return Outcome("fail", "没有任何后台进程应答。")
    missing = _missing_queues(queues)
    if missing:
        return Outcome("fail", f"这些任务没有后台进程处理: {'、'.join(map(_queue_label, missing))}。")
    hosts = {node.partition("@")[2] for node in pongs}
    labels = "、".join(_worker_label(node, hosts) for node in sorted(pongs))
    return Outcome("pass", f"{len(pongs)} 个后台进程在线: {labels}")


@check("INF-033", "probe", level="可选", group="deployment", needs=("INF-011",), timeout=40)
async def ocr_queue_consumer(ctx):
    conf = settings.knowledge_file_worker
    if not conf.ocr_queue_enabled:
        return Outcome("disabled", "没有开启独立的扫描件识别队列（knowledge_file_worker.ocr_queue_enabled）")
    _, queues = await asyncio.to_thread(_inspect)
    if conf.ocr_queue not in _consumed(queues):
        return Outcome("fail", f"开启了独立的扫描件识别队列 {conf.ocr_queue}，但没有后台进程处理它。")
    return None


@check("INF-012", "probe", needs=("INF-011",))
async def beat_alive(ctx):
    beat = await asyncio.to_thread(worker_selfcheck.read_beat_heartbeat)
    if beat["age"] is None:
        # Right after an upgrade or restart the first heartbeat (every 30 s) may not be written yet.
        return Outcome(
            "fail",
            "定时任务服务还没有上报过心跳。刚升级或重启的，请等 1 分钟后重新检查；"
            "超过 1 分钟仍然这样，说明定时任务服务没有运行。",
        )
    if not beat["alive"]:
        return Outcome(
            "fail",
            f"定时任务服务没有运行，最近一次心跳在 {int(beat['age'])} 秒前。",
        )
    if not beat["hostname"]:
        # The heartbeat came from a schedule entry without the beat host (scheduled before the upgrade).
        return Outcome("pass", "定时任务服务在运行（还没有上报所在主机）")
    return Outcome("pass", f"定时任务服务在主机 {beat['hostname']} 上运行", node=beat["hostname"])


@check("INF-022", "probe", level="可选", group="deployment", needs=("INF-012",))
async def single_beat(ctx):
    beat = await asyncio.to_thread(worker_selfcheck.read_beat_heartbeat)
    if beat["multiple"]:
        return Outcome(
            "fail",
            f"有 {len(beat['hostnames'])} 个定时任务服务同时在运行，主机是 {'、'.join(beat['hostnames'])}。"
            "定时任务会被重复执行。",
            node=",".join(beat["hostnames"]),
        )
    return None


def _queue_lengths(queues: list[str]) -> dict[str, int]:
    from bisheng.worker.main import bisheng_celery

    with bisheng_celery.connection_for_read() as conn:
        client = conn.default_channel.client
        return {queue: int(client.llen(queue)) for queue in queues}


@check("INF-041", "probe", needs=("INF-011",), timeout=BACKLOG_GAP * BACKLOG_SAMPLES + 30)
async def queues_drain(ctx):
    queues = _required_queues()
    if settings.knowledge_file_worker.ocr_queue_enabled:
        queues.append(settings.knowledge_file_worker.ocr_queue)
    samples = []
    for i in range(BACKLOG_SAMPLES):
        if i:
            await asyncio.sleep(BACKLOG_GAP)
        samples.append(await asyncio.to_thread(_queue_lengths, queues))
    growing = [
        f"{_QUEUE_ROLES.get(q, q)}（队列 {q}，排队数 {' → '.join(str(s[q]) for s in samples)}）"
        for q in queues
        if samples[-1][q] > 0 and all(a[q] < b[q] for a, b in pairwise(samples))
    ]
    if growing:
        return Outcome("fail", f"这些任务一直在积压: {'、'.join(growing)}。后台进程在线，但处理得慢或卡住了。")
    return None


# ---- Linsight ------------------------------------------------------------------------


async def _linsight_nodes() -> list[str]:
    redis = await get_redis_client()
    keys = [key async for key in redis.async_connection.scan_iter(match=LINSIGHT_HEARTBEAT)]
    return sorted(k.decode() if isinstance(k, bytes) else str(k) for k in keys)


async def _linsight_queue_size() -> int:
    redis = await get_redis_client()
    return int(await redis.allen(LINSIGHT_QUEUE))


@check("INF-013", "probe", needs=("INF-005",))
async def linsight_alive(ctx):
    first = await _linsight_nodes()
    sizes = [await _linsight_queue_size()]
    if first and sizes[0] == 0:
        # Nothing queued: a growing backlog cannot show, so skip the 6 s of sampling.
        nodes = [key.rsplit(":", 1)[-1] for key in first]
        return Outcome("pass", f"{len(nodes)} 个深度研究后台进程在线", node=",".join(nodes))
    for _ in range(2):
        await asyncio.sleep(LINSIGHT_SAMPLE_GAP)
        sizes.append(await _linsight_queue_size())
    second = await _linsight_nodes() if first else []
    if not first or not second:
        return Outcome("fail", "深度研究后台进程没有上报心跳，它可能没有运行。")
    if sizes[-1] > 0 and sizes[0] < sizes[1] < sizes[2]:
        return Outcome(
            "fail", f"排队的深度研究任务越来越多（{' → '.join(map(str, sizes))}），深度研究后台进程可能卡住了。"
        )
    nodes = [key.rsplit(":", 1)[-1] for key in second]
    return Outcome("pass", f"{len(nodes)} 个深度研究后台进程在线", node=",".join(nodes))


# ---- Sandbox ---------------------------------------------------------------------------


async def _code_interpreter_type() -> str:
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool = await GptsToolsDao.aget_tool_by_tool_key(tool_key="bisheng_code_interpreter")
    if tool is None:
        return "local"
    tool_type = await GptsToolsDao.aget_one_tool_type(tool_type_id=tool.type)
    return ToolExecutor.parse_preset_extra(tool, tool_type).get("type") or "local"


@check("INF-014", "probe")
async def sandbox_ready(ctx):
    from bisheng.tool.domain.services.sandbox_conf_service import SandboxConfService

    conf = await asyncio.to_thread(SandboxConfService.get)
    # Saved page settings first, the way the page's test button probes them; else the deployment ones.
    result = await SandboxConfService.test(conf["endpoints"], conf["token"]) if conf["endpoints"] else None
    if result is None:
        result = await SandboxConfService.test([], "")
    if not result["results"]:
        if await _code_interpreter_type() == "container":
            return Outcome("fail", "代码执行器的执行方式是沙箱运行，但没有填写沙箱服务地址。")
        return Outcome("disabled", "没有配置沙箱，代码不在沙箱里执行")
    text = {"unreachable": "连不上", "token_rejected": "令牌不对", "busy": "会话已满"}
    failed = [f"{r['url']} {text.get(r['status'], r['status'])}" for r in result["results"] if r["status"] != "ok"]
    if failed:
        return Outcome("fail", f"沙箱不可用: {'、'.join(failed)}。")
    return None


# ---- per-node probes (AC-39) -------------------------------------------------------------


def _origin(url: str) -> str | None:
    try:
        parts = urlsplit(str(url).strip())
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return f"{parts.scheme}://{parts.hostname}{port}"


async def _external_urls() -> dict[str, list[str]]:
    """Model provider, document parser and subscription origins (no credentials), each with what uses it."""
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.llm.domain.models.llm_server import LLMDao

    candidates: list[tuple[str, str]] = []
    with bypass_tenant_filter():
        servers = await LLMDao.aget_all_server()
    for server in servers:
        for key, value in (server.config or {}).items():
            if isinstance(value, str) and any(word in key.lower() for word in ("url", "base", "endpoint", "host")):
                candidates.append((value, f"模型服务「{server.name}」"))
    knowledge = await settings.async_get_knowledge()
    candidates += [
        (knowledge.etl4lm.url, "文档解析 etl4lm"),
        (knowledge.mineru.url, "文档解析 MinerU"),
        (knowledge.mineru_v4.api_url, "文档解析 MinerU"),
        (knowledge.paddle_ocr.url, "文档解析 PaddleOCR"),
        ((await settings.aget_intelligence_center_conf()).base_url, "信息服务"),
    ]
    users: dict[str, list[str]] = {}
    for value, user in candidates:
        if value and (origin := _origin(value)) and (origin in users or len(users) < MAX_REACH_URLS):
            users.setdefault(origin, [])
            if user not in users[origin]:
                users[origin].append(user)
    return users


# Celery node name prefix (``-n <prefix>@%h`` in entrypoint.sh) -> what that process does.
_WORKER_ROLES = {
    "knowledge": "知识库处理",
    "knowledge_ocr": "扫描件识别",
    "workflow": "工作流",
    "celery": "通用任务",
    "default": "通用任务",
    "min_worker": "合并部署的后台进程",
}


def _worker_label(node: str, hosts: set[str]) -> str:
    prefix, _, host = node.partition("@")
    role = _WORKER_ROLES.get(prefix, prefix)
    return f"{role}({host})" if len(hosts) > 1 else role


def _node_detail(detail: str) -> str:
    """What a node said, in words; addresses it could not reach are named by ``_unreachable_text``."""
    if match := re.fullmatch(r"no reply within ([\d.]+)s", detail):
        return f"{match.group(1)} 秒内没有应答"
    if detail.startswith("unknown probe"):
        return "版本较旧，不支持这项检查"
    return detail


def _unreachable_text(urls: dict[str, list[str]], result: dict) -> str:
    """One line per address: who uses it and which background processes cannot open it."""
    hosts = {node.partition("@")[2] for node in result["nodes"]}
    lines, unexplained = [], []
    for node in result["failed_nodes"]:
        detail = str(result["nodes"][node].get("detail") or "")
        if not any(f"{url} (" in detail for url in urls):
            unexplained.append(f"后台进程「{_worker_label(node, hosts)}」{_node_detail(detail)}")
    for url, users in urls.items():
        nodes = [n for n in result["failed_nodes"] if f"{url} (" in str(result["nodes"][n].get("detail") or "")]
        if nodes:
            procs = "、".join(_worker_label(n, hosts) for n in nodes)
            lines.append(f"{url}（{'、'.join(users)}在用）: 后台进程「{procs}」连不上")
    return "；".join(lines + unexplained)


@check("INF-030", "probe", needs=("INF-011",), timeout=40)
async def workers_reach_services(ctx):
    urls = await _external_urls()
    if not urls:
        return Outcome("pass", "没有配置需要访问的模型服务或文档解析服务地址")
    # One key per call: the setup guide's step 1 and a self-check run can run this at the same time.
    token = uuid.uuid4().hex
    key = worker_selfcheck.reach_urls_key(token)
    redis = await get_redis_client()
    await redis.aset(key, list(urls), expiration=300)
    try:
        names = await asyncio.to_thread(worker_selfcheck.known_nodes) if ctx.quick else None
        result = await asyncio.to_thread(
            worker_selfcheck.broadcast_probe, "external_reach", PROBE_TIMEOUT, token, names
        )
    finally:
        await redis.adelete(key)
    if not result["nodes"]:
        return Outcome("fail", "没有任何后台进程应答。")
    if result["failed_nodes"]:
        return Outcome(
            "fail",
            f"{_unreachable_text(urls, result)}。",
            node=",".join(result["failed_nodes"]),
        )
    return Outcome("pass", f"{len(result['nodes'])} 个后台进程都能访问 {len(urls)} 个外部地址")


def _write_marker(content: str) -> None:
    with open(worker_selfcheck.SHARED_MARKER, "w", encoding="utf-8") as f:
        f.write(content)


def _delete_marker() -> None:
    if os.path.exists(worker_selfcheck.SHARED_MARKER):
        os.remove(worker_selfcheck.SHARED_MARKER)


async def _remove_marker() -> None:
    await asyncio.to_thread(_delete_marker)


@check("INF-039", "smoke", level="可选", group="deployment", needs=("INF-011",))
async def data_dir_shared(ctx):
    writer = socket.gethostname()
    try:
        await asyncio.to_thread(_write_marker, ctx.run_no)
    except Exception as e:
        return Outcome(
            "fail", f"主机 {writer} 不能在 {worker_selfcheck.DATA_DIR} 里写文件（{error_text(e)}）。", node=writer
        )
    ctx.register_cleanup("data_file", worker_selfcheck.SHARED_MARKER, _remove_marker)
    result = await asyncio.to_thread(worker_selfcheck.broadcast_probe, "data_dir_shared", PROBE_TIMEOUT)
    if not result["nodes"]:
        return Outcome("fail", "没有任何后台进程应答。")
    differ = sorted(
        node for node, reply in result["nodes"].items() if not reply.get("ok") or reply.get("detail") != ctx.run_no
    )
    if differ:
        hosts = {writer, *(node.partition("@")[2] for node in result["nodes"])}
        return Outcome(
            "fail",
            f"主机 {writer} 在 {worker_selfcheck.DATA_DIR} 里写的文件，"
            f"这些后台进程读不到: {'、'.join(_worker_label(node, hosts) for node in differ)}。",
            node=",".join(differ),
        )
    return Outcome("pass", f"{len(result['nodes'])} 个后台进程读到的是同一份 {worker_selfcheck.DATA_DIR}")


# ---- optional services ------------------------------------------------------------------


@check("INF-017", "probe", level="可选", group="pro", needs=("INF-004",))
async def gateway_license(ctx):
    from bisheng.commercial_license.domain.mappers import compute_display_state
    from bisheng.commercial_license.domain.repositories.license_info_repository import LicenseInfoRepository

    if not (await settings.aget_system_login_method()).bisheng_pro:
        return Outcome("disabled", "不是商业版部署")
    async with get_async_db_session() as session:
        row = await LicenseInfoRepository(session).get_by_code("gateway")
    if row is None:
        return Outcome("fail", "网关从来没有上报过许可信息。")
    if compute_display_state(row.expire_date, row.days_remaining, datetime.now().date()) == "expired":
        return Outcome("fail", f"商业版许可已经过期，到期日是 {row.expire_date}。")
    return Outcome(
        "pass", f"商业版许可到期日 {row.expire_date or '未知'}，网关最近一次上报在 {row.checked_at or '未知'}"
    )


@check("INF-018", "probe", level="可选", group="integration")
async def app_runtime_ready(ctx):
    from bisheng.app_runtime.domain.services.orchestrator_client import orchestrator_client

    if not settings.app_runtime.enabled:
        return Outcome("disabled", "没有开启托管应用的运行环境（app_runtime.enabled）")
    status = await orchestrator_client.runtime_status()
    failed = [item.get("name") for item in status.get("preflight", []) if not item.get("ok")]
    if not status.get("backend_available") or failed:
        detail = (
            "运行容器的服务不可用"
            if not status.get("backend_available")
            else f"这些启动前检查没通过: {'、'.join(map(str, failed))}"
        )
        return Outcome("fail", f"托管应用的运行环境没有就绪，{detail}。")
    return None


async def _sft_endpoints() -> list[str]:
    from sqlalchemy import select

    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.finetune.domain.models.server import Server

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            rows = (await session.execute(select(Server.sft_endpoint).where(Server.sft_endpoint != ""))).all()
    return list(dict.fromkeys(row[0].rstrip("/") for row in rows if row[0]))


@check("INF-019", "probe", level="可选", group="extra_components")
async def finetune_server(ctx):
    endpoints = await _sft_endpoints()
    if not endpoints:
        return Outcome("disabled", "没有登记模型微调服务地址")
    failed = []
    async with httpx.AsyncClient(timeout=5) as client:
        for endpoint in endpoints:
            url = endpoint if "://" in endpoint else f"http://{endpoint}"
            try:
                response = await client.get(f"{url}/health")
            except Exception as e:
                failed.append(f"{endpoint}（{error_text(e)}）")
                continue
            if response.status_code >= 500:
                failed.append(f"{endpoint}（HTTP {response.status_code}）")
    if failed:
        return Outcome("fail", f"模型微调服务连不上: {'、'.join(failed)}。")
    return None


async def _office_url() -> str:
    env = await settings.aget_from_db("env")
    return str((env or {}).get("office_url") or await settings.aget_from_db("office_url") or "").strip()


@check("INF-036", "probe", level="可选", group="extra_components")
async def onlyoffice_ready(ctx):
    url = await _office_url()
    if not url:
        return Outcome("disabled", "没有配置 OnlyOffice 地址（office_url）")
    if "://IP" in url:
        return Outcome("fail", f"OnlyOffice 地址 office_url 还是默认占位 {url}。")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"{url.rstrip('/')}/healthcheck")
    except Exception as e:
        return Outcome(
            "ops",
            f"平台服务器访问不到 OnlyOffice 地址 {url}（{error_text(e)}），无法确认它是否可用。"
            "请在浏览器里打开这个地址，能打开就说明可用。",
        )
    if response.text.strip().lower() != "true":
        return Outcome("fail", f"OnlyOffice 能连上，但它的健康检查没有通过（HTTP {response.status_code}）。")
    return None
