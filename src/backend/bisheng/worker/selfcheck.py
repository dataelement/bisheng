"""Selfcheck plumbing for Celery: the run task, beat heartbeat and per-node probes (F001 decisions 3, 4, 5).

Deployment-level: the run task executes in the root tenant; the heartbeat and probes use no tenant.
"""

import os
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx
from celery.worker.control import control_command

from bisheng.core.cache.redis_manager import get_redis_client_sync
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery

BEAT_HEARTBEAT_KEY = "beat:heartbeat"
BEAT_HEARTBEAT_INTERVAL = 30.0
# Three missed beats: tolerates one late tick without flapping.
BEAT_STALE_SECONDS = BEAT_HEARTBEAT_INTERVAL * 3
DATA_DIR = "/app/data"
SHARED_MARKER = os.path.join(DATA_DIR, "selfcheck_shared_marker")
REACH_URLS_KEY_PREFIX = "selfcheck:reach_urls:"
REACH_TIMEOUT = 3.0
# A ping waits this long after the last reply. shortcut: in a multi-node setup a node busy for
# longer than this is not probed; upgrade by reading node names from a heartbeat registry.
PING_TIMEOUT = 5.0
# Worker node names from the last full broadcast; only a hint for the setup guide's quick checks.
KNOWN_NODES_KEY = "selfcheck:worker_nodes"
KNOWN_NODES_TTL = 24 * 3600


@bisheng_celery.task(name="bisheng.worker.selfcheck.execute_selfcheck_run", ignore_result=True)
def execute_selfcheck_run(run_id: int, report_url: str = "") -> None:
    """One self-check run as one long task on the ``celery`` queue (decision 3)."""
    from bisheng.selfcheck.domain.services.run_service import SelfcheckRunService

    # task_prerun already restored tenant 1 from the header; pin it so a missing header cannot change scope.
    with tenant_execution_scope(DEFAULT_TENANT_ID):
        run_async_task(lambda: SelfcheckRunService.execute(run_id, report_url))


@bisheng_celery.task(name="bisheng.worker.selfcheck.write_beat_heartbeat", ignore_result=True)
def write_beat_heartbeat(hostname: str = "", now: float | None = None) -> None:
    """Record that beat is alive; keep the last other hostname to spot a second beat.

    ``hostname`` is the beat process's own host. Beat puts it into the schedule entry
    (``worker/config.py``), because any worker node can consume this task. An empty value
    (a message scheduled before the upgrade) means the host is unknown.
    """
    now = time.time() if now is None else now
    hostname = hostname or None
    redis_client = get_redis_client_sync()
    last = redis_client.get(BEAT_HEARTBEAT_KEY) or {}
    if hostname and last.get("hostname") and last["hostname"] != hostname:
        previous = {"ts": last["ts"], "hostname": last["hostname"]}
    else:
        previous = last.get("previous")
    redis_client.set(BEAT_HEARTBEAT_KEY, {"ts": now, "hostname": hostname, "previous": previous}, expiration=3600)


def read_beat_heartbeat(now: float | None = None) -> dict:
    """Judge beat liveness: alive if the latest write is fresh, multiple if another host also wrote recently."""
    now = time.time() if now is None else now
    value = get_redis_client_sync().get(BEAT_HEARTBEAT_KEY)
    if not value:
        return {"alive": False, "age": None, "hostname": None, "multiple": False, "hostnames": []}
    age = now - value["ts"]
    hostname = value.get("hostname")
    previous = value.get("previous")
    multiple = bool(hostname and previous) and now - previous["ts"] <= BEAT_STALE_SECONDS
    return {
        "alive": age <= BEAT_STALE_SECONDS,
        "age": age,
        "hostname": hostname,
        "multiple": multiple,
        "hostnames": [hostname, previous["hostname"]] if multiple else [h for h in (hostname,) if h],
    }


def _probe_data_dir_writable() -> str:
    path = os.path.join(DATA_DIR, f".selfcheck_{socket.gethostname()}_{uuid.uuid4().hex}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("selfcheck")
    os.remove(path)
    return f"{DATA_DIR} writable"


def _probe_redis() -> str:
    get_redis_client_sync().connection.ping()
    return "redis reachable"


def _probe_data_dir_shared() -> str:
    """Return what this node reads from the marker another node wrote (INF-039)."""
    with open(SHARED_MARKER, encoding="utf-8") as f:
        return f.read()


def _reach(url: str) -> str | None:
    try:
        httpx.get(url, timeout=REACH_TIMEOUT)
        return None
    except Exception as e:
        return f"{url} ({type(e).__name__})"


def reach_urls_key(token: str) -> str:
    """One key per INF-030 call, so two concurrent calls do not read or delete each other's list."""
    return REACH_URLS_KEY_PREFIX + token


def _probe_external_reach(token: str = "") -> str:
    """Open each address the check stored in Redis; any HTTP answer counts as reachable (INF-030)."""
    if not token:
        raise ValueError("missing token: the address list key is unknown")
    urls = get_redis_client_sync().get(reach_urls_key(token)) or []
    # Parallel with a short timeout: this runs on the worker's consumer thread.
    with ThreadPoolExecutor(max_workers=8) as pool:
        failed = [f for f in pool.map(_reach, urls) if f]
    if failed:
        raise ConnectionError("访问不到: " + ", ".join(failed))
    return f"{len(urls)} 个地址可达"


def _probe_libreoffice() -> str:
    from bisheng.knowledge.rag.pipeline.loader.utils.libreoffice_converter import get_libreoffice_path

    path = get_libreoffice_path()
    if not path:
        raise FileNotFoundError("LibreOffice (soffice) is not installed")
    out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30, check=True)
    return out.stdout.strip()[:100]


def _probe_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise FileNotFoundError("ffmpeg is not installed")
    return path


# item_id -> probe run on the local node; return a detail string, raise on failure.
# A probe that needs per-call data takes a ``token`` (see TOKEN_PROBES).
NODE_PROBES: dict[str, Callable[..., str]] = {
    "data_dir_writable": _probe_data_dir_writable,
    "redis_ping": _probe_redis,
    "data_dir_shared": _probe_data_dir_shared,
    "external_reach": _probe_external_reach,
    "libreoffice": _probe_libreoffice,
    "ffmpeg": _probe_ffmpeg,
}
TOKEN_PROBES = {"external_reach"}


def run_node_probe(item_id: str, token: str = "") -> dict:
    probe = NODE_PROBES.get(item_id)
    if probe is None:
        return {"ok": False, "detail": f"unknown probe: {item_id}"}
    try:
        return {"ok": True, "detail": probe(token) if item_id in TOKEN_PROBES else probe()}
    except Exception as e:
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"}


def selfcheck_probe(state, item_id: str, token: str = "") -> dict:
    """Run a selfcheck probe on this worker node."""
    return run_node_probe(item_id, token)


# Registered without rebinding the name, so unit tests (celery stubbed) still call the real function.
control_command(args=[("item_id", str), ("token", str)], signature="<item_id> [token]")(selfcheck_probe)


def known_nodes() -> list[str]:
    """Worker node names the last full broadcast found (empty if none was recorded)."""
    return list(get_redis_client_sync().get(KNOWN_NODES_KEY) or [])


def remember_nodes(names) -> None:
    if names:
        get_redis_client_sync().set(KNOWN_NODES_KEY, sorted(names), expiration=KNOWN_NODES_TTL)


def broadcast_probe(item_id: str, timeout: float = 5.0, token: str = "", names: list[str] | None = None) -> dict:
    """Run ``item_id`` on every Celery worker node; any node failure fails the whole check.

    Without ``limit`` a broadcast only returns after ``timeout`` seconds with no reply, and replies to
    concurrent broadcasts restart that wait. So find the nodes first and stop once they all replied.
    """
    control = bisheng_celery.control
    deadline = time.monotonic() + timeout
    # ``names`` given (setup guide): skip the ping, which always waits its full timeout.
    names = list(names or [])
    # A node runs control commands one at a time, so another probe can keep it silent for a while.
    while not names and time.monotonic() < deadline:
        names = sorted({node for reply in control.ping(timeout=PING_TIMEOUT) or [] for node in reply})
        remember_nodes(names)
    if not names:
        return {"ok": False, "nodes": {}, "failed_nodes": [], "detail": "no worker node replied"}
    replies = control.broadcast(
        "selfcheck_probe",
        arguments={"item_id": item_id, **({"token": token} if token else {})},
        reply=True,
        timeout=max(deadline - time.monotonic(), 1.0),
        destination=names,
        limit=len(names),
    )
    nodes = {node: result for reply in replies or [] for node, result in reply.items()}
    for node in names:
        nodes.setdefault(node, {"ok": False, "detail": f"no reply within {timeout:g}s"})
    failed = sorted(node for node, result in nodes.items() if not result.get("ok"))
    if failed:
        detail = "; ".join(f"{node}: {nodes[node].get('detail')}" for node in failed)
    else:
        detail = f"{len(nodes)} node(s) passed"
    return {"ok": not failed, "nodes": nodes, "failed_nodes": failed, "detail": detail}
