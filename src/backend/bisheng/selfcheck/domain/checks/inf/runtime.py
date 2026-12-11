"""INF checks on processes: OpenFGA, Celery workers and beat, Linsight, sandbox and side services (F001 T014).

Per-node items (INF-030, INF-039) go through ``broadcast_probe`` so every worker node answers
(AC-39). The Linsight worker is not a Celery process; its own Redis heartbeat stands in for it.
"""

# ruff: noqa: RUF001  # reasons are Chinese text for administrators

import asyncio
import os
import socket
import uuid
from datetime import datetime
from itertools import pairwise
from urllib.parse import urlsplit

import httpx

from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.database import get_async_db_session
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


def _err(e: Exception) -> str:
    return type(e).__name__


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
        return Outcome("disabled", "权限服务未启用（openfga.enabled=false）")
    try:
        healthy, readiness = await _fga_state()
    except Exception as e:
        return Outcome("fail", f"连不上权限服务（{_err(e)}）。请检查 openfga.api_url 和 openfga 容器。")
    problems = []
    if not healthy:
        problems.append("健康检查不通过")
    if not readiness.get("ready"):
        problems.append(f"未就绪（{readiness.get('error') or '原因未知'}）")
    if not readiness.get("store_id") or not readiness.get("model_id"):
        problems.append("Store 或授权模型没有初始化")
    if readiness.get("migration_required"):
        problems.append("授权模型需要迁移")
    if problems:
        return Outcome("fail", "权限服务" + "；".join(problems) + "。请检查 openfga、openfga-migrate 容器日志。")
    return None


@check("INF-010", "probe", needs=("INF-005", "INF-009"))
async def permission_heartbeats(ctx):
    from bisheng.core.openfga.runtime_heartbeat import list_runtime_heartbeats

    if not settings.openfga.enabled:
        return Outcome("disabled", "权限服务未启用（openfga.enabled=false）")
    rows = await list_runtime_heartbeats()
    ready = [row for row in rows if row.ready]
    missing = [role for role in FGA_ROLES if not any(row.role == role for row in ready)]
    names = {"api": "API", "celery": "Celery worker", "linsight": "深度研究 worker"}
    if missing:
        return Outcome(
            "fail", f"这些进程没有接上权限服务: {', '.join(names[r] for r in missing)}。请查看其启动日志并重启。"
        )
    checksums = {row.model_checksum for row in ready}
    if len(checksums) > 1:
        detail = ", ".join(f"{row.role}/{row.instance_id}={row.model_checksum[:8]}" for row in ready)
        return Outcome("fail", f"各进程用的授权模型不一致: {detail}。请重启版本落后的进程。")
    return Outcome("pass", "；".join(f"{row.role}: {row.instance_id}" for row in ready))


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


@check("INF-011", "probe", needs=("INF-005",), timeout=40)
async def workers_online(ctx):
    pongs, queues = await asyncio.to_thread(_inspect, ctx.quick)
    if ctx.quick and (not pongs or _missing_queues(queues)):
        # The quick answer can miss a node that joined since the last full broadcast.
        pongs, queues = await asyncio.to_thread(_inspect)
    if not pongs:
        return Outcome("fail", "没有任何 Celery worker 应答。请检查 backend_worker 容器或 worker 进程。")
    missing = _missing_queues(queues)
    if missing:
        return Outcome("fail", f"这些队列没有 worker 在消费: {', '.join(missing)}。请启动对应的 worker。")
    return Outcome("pass", f"{len(pongs)} 个 worker 节点在线: {', '.join(sorted(pongs))}")


@check("INF-033", "probe", level="可选", group="deployment", needs=("INF-011",), timeout=40)
async def ocr_queue_consumer(ctx):
    conf = settings.knowledge_file_worker
    if not conf.ocr_queue_enabled:
        return Outcome("disabled", "没有开启独立 OCR 队列（knowledge_file_worker.ocr_queue_enabled）")
    _, queues = await asyncio.to_thread(_inspect)
    if conf.ocr_queue not in _consumed(queues):
        return Outcome(
            "fail",
            f"开启了独立 OCR 队列 {conf.ocr_queue}，但没有 worker 消费。请用 knowledge_ocr 模式启动一个 worker。",
        )
    return None


@check("INF-012", "probe", needs=("INF-011",))
async def beat_alive(ctx):
    beat = await asyncio.to_thread(worker_selfcheck.read_beat_heartbeat)
    if beat["age"] is None:
        # Right after an upgrade or restart the first heartbeat (every 30 s) may not be written yet.
        return Outcome(
            "fail",
            "定时任务服务还没有写过心跳：刚升级或重启的请等 1 分钟后重新检查；"
            "超过 1 分钟仍然没有，说明 beat 没有运行，请确认部署里有一个 celery beat 进程。",
        )
    if not beat["alive"]:
        return Outcome(
            "fail",
            f"定时调度（celery beat）没有运行，最近一次心跳在 {int(beat['age'])} 秒前。请确认部署里有一个 beat 进程。",
        )
    if not beat["hostname"]:
        # The heartbeat came from a schedule entry without the beat host (scheduled before the upgrade).
        return Outcome("pass", "beat 在运行（暂未上报所在主机）")
    return Outcome("pass", f"beat 在 {beat['hostname']} 上运行", node=beat["hostname"])


@check("INF-022", "probe", level="可选", group="deployment", needs=("INF-012",))
async def single_beat(ctx):
    beat = await asyncio.to_thread(worker_selfcheck.read_beat_heartbeat)
    if beat["multiple"]:
        return Outcome(
            "fail",
            f"发现多个 beat 在运行: {', '.join(beat['hostnames'])}。定时任务会重复执行，请只保留一个。",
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
        f"{q}（{' → '.join(str(s[q]) for s in samples)}）"
        for q in queues
        if samples[-1][q] > 0 and all(a[q] < b[q] for a, b in pairwise(samples))
    ]
    if growing:
        return Outcome(
            "fail", f"这些队列一直在积压: {', '.join(growing)}。worker 在线但消费慢或卡住，请检查 worker 并发。"
        )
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
        return Outcome("pass", f"{len(nodes)} 个深度研究节点在线", node=",".join(nodes))
    for _ in range(2):
        await asyncio.sleep(LINSIGHT_SAMPLE_GAP)
        sizes.append(await _linsight_queue_size())
    second = await _linsight_nodes() if first else []
    if not first or not second:
        return Outcome("fail", "深度研究 worker 没有心跳（linsight:node:heartbeat:*）。请检查 linsight worker 进程。")
    if sizes[-1] > 0 and sizes[0] < sizes[1] < sizes[2]:
        return Outcome("fail", f"深度研究任务排队在增长（{' → '.join(map(str, sizes))}），worker 可能卡住。")
    nodes = [key.rsplit(":", 1)[-1] for key in second]
    return Outcome("pass", f"{len(nodes)} 个深度研究节点在线", node=",".join(nodes))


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
            return Outcome("fail", "代码执行方式是沙箱，但没有配置 runner 地址。请在「工具 → 沙箱配置」填写地址。")
        return Outcome("disabled", "没有配置沙箱 runner，代码执行不走沙箱")
    text = {"unreachable": "连不上", "token_rejected": "令牌不对", "busy": "会话已满"}
    failed = [f"{r['url']} {text.get(r['status'], r['status'])}" for r in result["results"] if r["status"] != "ok"]
    if failed:
        return Outcome("fail", f"沙箱 runner 不可用: {', '.join(failed)}。请检查沙箱配置的地址和 SANDBOX_TOKEN。")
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
    "knowledge_ocr": "OCR",
    "workflow": "工作流",
    "celery": "通用任务",
    "default": "通用任务",
    "min_worker": "合并部署的后台进程",
}


def _worker_label(node: str, hosts: set[str]) -> str:
    prefix, _, host = node.partition("@")
    role = _WORKER_ROLES.get(prefix, prefix)
    return f"{role}({host})" if len(hosts) > 1 else role


def _unreachable_text(urls: dict[str, list[str]], result: dict) -> str:
    """One line per address: who uses it and which background processes cannot open it."""
    hosts = {node.partition("@")[2] for node in result["nodes"]}
    lines, unexplained = [], []
    for node in result["failed_nodes"]:
        detail = str(result["nodes"][node].get("detail") or "")
        if not any(f"{url} (" in detail for url in urls):
            unexplained.append(f"{_worker_label(node, hosts)}: {detail}")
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
        return Outcome("pass", "没有配置外部模型或解析服务地址")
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
        return Outcome("fail", "没有 worker 节点应答。")
    if result["failed_nodes"]:
        return Outcome(
            "fail",
            f"{_unreachable_text(urls, result)}。",
            node=",".join(result["failed_nodes"]),
        )
    return Outcome("pass", f"{len(result['nodes'])} 个 worker 节点都能访问 {len(urls)} 个外部地址")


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
        return Outcome("fail", f"{writer} 不能写 {worker_selfcheck.DATA_DIR}（{_err(e)}）。", node=writer)
    ctx.register_cleanup("data_file", worker_selfcheck.SHARED_MARKER, _remove_marker)
    result = await asyncio.to_thread(worker_selfcheck.broadcast_probe, "data_dir_shared", PROBE_TIMEOUT)
    if not result["nodes"]:
        return Outcome("fail", "没有 worker 节点应答。")
    differ = sorted(
        node for node, reply in result["nodes"].items() if not reply.get("ok") or reply.get("detail") != ctx.run_no
    )
    if differ:
        return Outcome(
            "fail",
            f"{writer} 写入 {worker_selfcheck.DATA_DIR} 的文件，这些节点读不到: {', '.join(differ)}。"
            "请把各节点的 /app/data 挂到同一份共享存储。",
            node=",".join(differ),
        )
    return Outcome("pass", f"{len(result['nodes'])} 个 worker 节点读到同一份 {worker_selfcheck.DATA_DIR}")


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
        return Outcome("fail", "网关从没上报过许可。请检查 gateway 容器和 BISHENG_GATEWAY_LICENSE_FILE。")
    if compute_display_state(row.expire_date, row.days_remaining, datetime.now().date()) == "expired":
        return Outcome("fail", f"网关许可已过期（到期日 {row.expire_date}）。请更换许可文件。")
    return Outcome("pass", f"网关许可到期日 {row.expire_date or '未知'}，最近上报 {row.checked_at or '未知'}")


@check("INF-018", "probe", level="可选", group="integration")
async def app_runtime_ready(ctx):
    from bisheng.app_runtime.domain.services.orchestrator_client import orchestrator_client

    if not settings.app_runtime.enabled:
        return Outcome("disabled", "没有开启应用托管运行层（app_runtime.enabled）")
    status = await orchestrator_client.runtime_status()
    failed = [item.get("name") for item in status.get("preflight", []) if not item.get("ok")]
    if not status.get("backend_available") or failed:
        detail = "容器后端不可用" if not status.get("backend_available") else f"预检不通过: {', '.join(failed)}"
        return Outcome(
            "fail", f"应用托管运行层未就绪，{detail}。请检查 runtime-manager、app-proxy、egress-proxy 容器。"
        )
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
                failed.append(f"{endpoint}（{_err(e)}）")
                continue
            if response.status_code >= 500:
                failed.append(f"{endpoint}（HTTP {response.status_code}）")
    if failed:
        return Outcome("fail", f"模型微调服务连不上: {', '.join(failed)}。请检查登记的地址和 ft_server 容器。")
    return None


async def _office_url() -> str:
    env = await settings.aget_from_db("env")
    return str((env or {}).get("office_url") or await settings.aget_from_db("office_url") or "").strip()


@check("INF-036", "probe", level="可选", group="extra_components")
async def onlyoffice_ready(ctx):
    url = await _office_url()
    if not url:
        return Outcome("disabled", "没有配置 office_url")
    if "://IP" in url:
        return Outcome("fail", f"office_url 仍是默认占位 {url}。请在系统设置里改成浏览器能访问的 OnlyOffice 地址。")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"{url.rstrip('/')}/healthcheck")
    except Exception as e:
        return Outcome(
            "ops",
            f"服务端访问不到 office_url={url}（{_err(e)}），无法从服务端验证。请在浏览器打开该地址确认能访问。",
        )
    if response.text.strip().lower() != "true":
        return Outcome("fail", f"OnlyOffice 健康检查没有返回 true（HTTP {response.status_code}）。")
    return None
