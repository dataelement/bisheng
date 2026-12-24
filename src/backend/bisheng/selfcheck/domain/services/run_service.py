"""Start, read and report self-check runs, and run them on the worker (F001 design §4.1, §7, decisions 3, 6, 13).

A run is deployment-level: the API dispatches it with the root tenant in the Celery headers,
and the worker runs it inside the root tenant scope. Fields sent to the page use level, group
and domain only; how an item is checked stays internal (AC-46).
"""

import asyncio
import math
import re
from datetime import datetime

from loguru import logger

from bisheng.common.errcode.selfcheck import SelfcheckRunInProgressError, SelfcheckRunNotFoundError
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope
from bisheng.database.models.audit_log import EventType, ObjectType
from bisheng.selfcheck.domain import checklist, groups, registry
from bisheng.selfcheck.domain.models.result import SelfcheckResult, SelfcheckResultDao
from bisheng.selfcheck.domain.models.run import RUN_FAILED, RUN_RUNNING, SelfcheckRun, SelfcheckRunDao, new_run_no
from bisheng.selfcheck.domain.services import browser_probe
from bisheng.selfcheck.domain.services.cleanup import Cleanup
from bisheng.selfcheck.domain.services.run_executor import PROBE_CONCURRENCY, RESULT_STATUSES, RunExecutor

ROOT_TENANT_ID = DEFAULT_TENANT_ID
START_LOCK_KEY = "selfcheck:start:lock"
START_LOCK_TTL = 30
KEEP_RUNS = 20
# Admin page route of one report; the platform's SystemCheck page (T026) reads ``run``.
REPORT_PATH = "/system-check?run={run_id}"
FAILED = ("fail", "ops")
STATUS_TEXT = {
    "running": "进行中",
    "succeeded": "已完成",
    "cancelled": "已取消",
    "failed": "异常中止",
    "interrupted": "已中断",
}
MISSING_REASON = "自检提前结束，这一项没有执行"  # noqa: RUF001

# Credentials only; hosts and paths stay readable because the report is for diagnosis.
_SECRETS = (
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s@/]+@", re.I), r"\1***@"),
    (re.compile(r"\beyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]+"), "***"),
    (
        re.compile(
            r"\b([\w-]*?(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|authorization|credential)"
            r"[\w-]*)(['\"]?\s*[:=]\s*)(?:(?:bearer|basic)\s+)?(\"[^\"]*\"|'[^']*'|[^\s,;)}\]]+)",
            re.I,
        ),
        r"\1\2***",
    ),
    (re.compile(r"\b(bearer|basic)\s+[^\s,;)]+", re.I), r"\1 ***"),
    (re.compile(r"\b(?:sk|ak|pk)-[A-Za-z0-9_-]{8,}"), "***"),
)


def mask(value):
    """Replace credential values in text, recursively through dicts and lists (AC-37)."""
    if isinstance(value, str):
        for pattern, replacement in _SECRETS:
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, dict):
        return {key: mask(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    return value


# ---- side effects (tests replace these) -----------------------------------


async def _redis():
    from bisheng.core.cache.redis_manager import get_redis_client

    return await get_redis_client()


def _dispatch(run_id: int, report_url: str) -> None:
    from bisheng.worker.selfcheck import execute_selfcheck_run

    # Explicit header, and the publish hook reads the same root tenant from the scope.
    with tenant_execution_scope(ROOT_TENANT_ID):
        execute_selfcheck_run.apply_async(
            args=[run_id, report_url], queue="celery", headers={"tenant_id": ROOT_TENANT_ID}
        )


def _audit(**fields) -> None:
    from bisheng.api.services.audit_log import AuditLogService

    AuditLogService.record(**fields)


async def _send_inbox(user_id: int, text: str) -> None:
    from bisheng.core.database import get_async_db_session
    from bisheng.message.domain.models.inbox_message import MessageStatusEnum, MessageTypeEnum
    from bisheng.message.domain.repositories.implementations.inbox_message_read_repository_impl import (
        InboxMessageReadRepositoryImpl,
    )
    from bisheng.message.domain.repositories.implementations.inbox_message_repository_impl import (
        InboxMessageRepositoryImpl,
    )
    from bisheng.message.domain.services.message_service import MessageService

    async with get_async_db_session() as session:
        await MessageService(InboxMessageRepositoryImpl(session), InboxMessageReadRepositoryImpl(session)).send_message(
            content=[{"type": "text", "content": text}],
            sender=0,
            message_type=MessageTypeEnum.NOTIFY,
            receiver=[user_id],
            status=MessageStatusEnum.APPROVED,
        )


async def _screenshot_url(key: str | None) -> str | None:
    """Signed tmp-bucket link of a failed page check's screenshot (AC-43); None when it is gone."""
    if not key:
        return None
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    try:
        storage = await get_minio_storage()
        if not await storage.object_exists(bucket_name=storage.tmp_bucket, object_name=key):
            return None
        return await storage.get_share_link(key, bucket=storage.tmp_bucket, expire_days=1)
    except Exception:
        logger.opt(exception=True).warning("[selfcheck] screenshot link unavailable: {}", key)
        return None


async def _user_names(user_ids: list[int]) -> dict[int, str]:
    from bisheng.user.domain.models.user import UserDao

    return {user.user_id: user.user_name for user in await UserDao.aget_user_by_ids(user_ids) or []}


# ---- helpers -----------------------------------------------------------------


def _dedupe(rows: list[SelfcheckResult]) -> dict[str, SelfcheckResult]:
    """One row per item. A browser post racing the run end can leave a second ``unchecked`` row."""
    by_id: dict[str, SelfcheckResult] = {}
    for row in rows:
        if row.item_id not in by_id or by_id[row.item_id].status == "unchecked":
            by_id[row.item_id] = row
    return by_id


def _counts(by_id: dict[str, SelfcheckResult]) -> dict[str, int]:
    counts = dict.fromkeys(RESULT_STATUSES, 0)
    for row in by_id.values():
        counts[row.status] += 1
    return counts


def _scope_ids(run: SelfcheckRun) -> list[str]:
    scope = run.scope or {}
    return [*scope.get("items", []), *scope.get("browser_items", [])]


def _item_base(item_id: str) -> dict:
    item = checklist.items().get(item_id, {})
    return {
        "id": item_id,
        "name": item.get("title") or item.get("feature", item_id),
        "domain": item.get("domain", ""),
        "level": item.get("level", ""),
        "group": item.get("group"),
    }


async def _header(run: SelfcheckRun, names: dict[int, str] | None = None) -> dict:
    names = names if names is not None else await _user_names([run.started_by])
    group_names = {group["key"]: group["name"] for group in checklist.groups()}
    scope = run.scope or {}
    return {
        "id": run.id,
        "run_no": run.run_no,
        "status": run.status,
        "scope": {
            "required": scope.get("required", True),
            "groups": [{"key": key, "name": group_names.get(key, key)} for key in scope.get("groups", [])],
        },
        "started_by": {"user_id": run.started_by, "user_name": names.get(run.started_by, "")},
        "create_time": run.create_time,
        "finish_time": run.finish_time,
    }


async def _get(run_id: int) -> SelfcheckRun:
    run = await SelfcheckRunDao.aget(run_id)
    if run is None:
        raise SelfcheckRunNotFoundError()
    return run


def _resolve(group_keys: list[str]) -> tuple[list[str], list[str]]:
    """Registered checks and browser items of the scope; ops items never run."""
    registry.load_all()
    registered = {spec.id for spec in registry.all_checks()}
    scope = checklist.in_scope(group_keys)
    items = [item["id"] for item in scope if item["id"] in registered]
    browser = [item["id"] for item in scope if item["tier"] == checklist.BROWSER_TIER]
    unregistered = [
        item["id"]
        for item in scope
        if checklist.runnable(item) and item["id"] not in registered and item["id"] not in browser
    ]
    if unregistered:
        logger.warning("[selfcheck] {} items in scope have no check yet: {}", len(unregistered), unregistered)
    return items, browser


async def _trim_history() -> None:
    # shortcut: looks at the newest 120 runs; each start trims, so older ones never pile up.
    rows = await SelfcheckRunDao.alist_recent(limit=KEEP_RUNS + 100)
    await SelfcheckRunDao.adelete([run.id for run in rows[KEEP_RUNS:] if run.status != RUN_RUNNING])


# ---- service -----------------------------------------------------------------


def _est_seconds(items: list[dict]) -> int:
    """Expected run time: probes run 8 at a time, smoke and UI checks one after another."""
    probes = sum(item["est_seconds"] for item in items if item["tier"] == "probe")
    others = sum(item["est_seconds"] for item in items if item["tier"] != "probe")
    return others + math.ceil(probes / PROBE_CONCURRENCY)


class SelfcheckRunService:
    @classmethod
    async def start(cls, user, group_keys: list[str], report_url: str, entry: dict | None = None) -> SelfcheckRun:
        """Create a run and dispatch it. Raises 28201 (with the running run id) if one is in progress.

        ``entry`` is what the admin's request looked like at the entrance (origin, protocol);
        the network entry checks read it from the scope, since the worker never sees that request.
        """
        redis = await _redis()
        if not await redis.asetNx(START_LOCK_KEY, user.user_id, expiration=START_LOCK_TTL):
            running = await SelfcheckRunDao.alist_running()
            raise SelfcheckRunInProgressError(run_id=running[0].id if running else None)
        try:
            await RunExecutor(None, None).sweep_stale_runs()
            running = await SelfcheckRunDao.alist_running()
            if running:
                raise SelfcheckRunInProgressError(run_id=running[0].id)
            items, browser = _resolve(group_keys)
            run = await SelfcheckRunDao.acreate(
                SelfcheckRun(
                    run_no=new_run_no(),
                    started_by=user.user_id,
                    heartbeat_at=datetime.now(),
                    scope={
                        "required": True,
                        "groups": group_keys,
                        "items": items,
                        "browser_items": browser,
                        "entry": entry or {},
                    },
                )
            )
            await _trim_history()
        finally:
            await redis.adelete(START_LOCK_KEY)

        group_names = {group["key"]: group["name"] for group in checklist.groups()}
        scope_text = ",".join(["必备", *(group_names[key] for key in group_keys)])
        await asyncio.to_thread(
            _audit,
            operator_id=user.user_id,
            operator_name=user.user_name,
            system_id="system",
            event_type=EventType.SYSTEM_SELFCHECK.value,
            object_type=ObjectType.NONE.value,
            object_id=str(run.id),
            object_name=f"系统自检 {run.run_no}",
            note=f"范围={scope_text}；检查项={len(items) + len(browser)}；结果=已启动",  # noqa: RUF001  # audit note format
        )
        try:
            _dispatch(run.id, report_url)
        except Exception as exc:
            # Without a task the run would block new runs until its heartbeat goes stale.
            logger.exception("[selfcheck run={}] dispatch failed", run.id)
            await SelfcheckRunDao.aupdate_fields(
                run.id,
                status=RUN_FAILED,
                finish_time=datetime.now(),
                summary={"error": f"没能把自检任务交给后台进程（{exc}）"},  # noqa: RUF001
            )
            raise
        logger.info("[selfcheck run={}] started by user={} groups={}", run.id, user.user_id, group_keys)
        return run

    @classmethod
    async def list_runs(cls) -> list[dict]:
        await RunExecutor(None, None).sweep_stale_runs()
        runs = await SelfcheckRunDao.alist_recent(limit=KEEP_RUNS)
        names = await _user_names(sorted({run.started_by for run in runs})) if runs else {}
        return [{**await _header(run, names), "counts": (run.summary or {}).get("counts")} for run in runs]

    @classmethod
    async def get_run(cls, run_id: int) -> dict:
        """Progress for the page that polls every 3 seconds (AC-17). A run whose worker died shows as interrupted."""
        await RunExecutor(None, None).sweep_stale_runs()
        run = await _get(run_id)
        by_id = _dedupe(await SelfcheckResultDao.alist_by_run(run_id))
        running = set((run.summary or {}).get("running", [])) if run.status == RUN_RUNNING else set()
        items = []
        for item_id in _scope_ids(run):
            row = by_id.get(item_id)
            status = row.status if row else ("running" if item_id in running else "pending")
            items.append({**_item_base(item_id), "status": status, "reason": mask(row.reason) if row else None})
        browser = (run.scope or {}).get("browser_items", [])
        return {
            **await _header(run),
            "total": len(items),
            "done": sum(1 for item in items if item["id"] in by_id),
            "running": [_item_base(item_id) for item_id in sorted(running)],
            "items": items,
            "problems": [
                {**item, "fix_hint": checklist.items().get(item["id"], {}).get("fix_hint")}
                for item in items
                if item["status"] in FAILED
            ],
            "browser_items": [{**_item_base(item_id), "done": item_id in by_id} for item_id in browser],
            # WS-005: the page downloads this; null until the worker has uploaded it, and after the run.
            "browser_probe": {
                "object_url": await browser_probe.link(run.run_no) if run.status == RUN_RUNNING else None,
                "object_size": len(browser_probe.CONTENT),
            },
        }

    @classmethod
    async def get_report(cls, run_id: int) -> dict:
        """Report: header, counts, failures first, the rest by domain, ops hand-off, retained data (AC-32..37)."""
        run = await _get(run_id)
        by_id = _dedupe(await SelfcheckResultDao.alist_by_run(run_id))
        scope_ids = set(_scope_ids(run))
        finished = run.status != RUN_RUNNING
        entries = []
        for item_id, item in checklist.items().items():
            row = by_id.get(item_id)
            if row is None and not (finished and item_id in scope_ids):
                continue
            status = row.status if row else "not_run"
            entries.append(
                {
                    **_item_base(item_id),
                    "status": status,
                    "duration_ms": row.duration_ms if row else None,
                    "reason": mask(row.reason) if row else MISSING_REASON,
                    "failed_step": mask(row.failed_step) if row else None,
                    "screenshot_url": await _screenshot_url(row.screenshot_key) if row else None,
                    "fix_hint": item["fix_hint"],
                    "ops_key": item["ops_key"],
                    "needs_ops": status == "ops" or (status == "fail" and bool(item["ops_key"])),
                    "cases": item["cases"],
                }
            )
        counts = dict.fromkeys(RESULT_STATUSES, 0)
        for entry in entries:
            counts[entry["status"]] += 1
        failures = sorted((e for e in entries if e["status"] in FAILED), key=lambda e: e["level"] != checklist.REQUIRED)
        domains: dict[str, list] = {}
        for entry in entries:
            if entry["status"] not in FAILED:
                domains.setdefault(entry["domain"], []).append(entry)
        summary = run.summary or {}
        return {
            "run": await _header(run),
            "counts": counts,
            "failures": failures,
            "domains": [{"domain": domain, "items": items} for domain, items in domains.items()],
            "manual_checks": [
                {**_item_base(item["id"]), "fix_hint": item["fix_hint"]}
                for item in checklist.in_scope((run.scope or {}).get("groups", []))
                if not checklist.runnable(item)
            ],
            "ops_text": _ops_text(run, failures),
            "retained": mask(summary.get("retained") or []),
            "error": mask(summary.get("error")),
        }

    @classmethod
    async def cancel(cls, run_id: int) -> dict:
        await RunExecutor(None, None).sweep_stale_runs()
        run = await _get(run_id)
        if run.status == RUN_RUNNING:
            await RunExecutor.request_cancel(run_id)
            logger.info("[selfcheck run={}] cancel requested", run_id)
        return {"run_id": run_id, "status": run.status}

    @classmethod
    async def record_browser_result(cls, run_id: int, item_id: str, status: str, reason: str | None) -> bool:
        run = await _get(run_id)
        if item_id not in (run.scope or {}).get("browser_items", []):
            return False
        return await RunExecutor.record_browser_result(run_id, item_id, status, reason)

    @classmethod
    async def groups(cls, page_origin: str = "") -> dict:
        """Required checks and the 12 optional groups for the scope page (AC-16, AC-48).

        ``page_origin`` is the address the admin's browser uses; the "network_entry" detection reads it.
        """
        detected = await groups.detect_all(page_origin)
        runnable = [item for item in checklist.items().values() if checklist.runnable(item)]

        def members(items: list[dict]) -> dict:
            return {
                "item_count": len(items),
                "est_seconds": _est_seconds(items),
                "items": [_item_base(item["id"]) for item in items],
            }

        return {
            "required": members([item for item in runnable if item["level"] == checklist.REQUIRED]),
            "groups": [
                {
                    "key": group["key"],
                    "name": group["name"],
                    "intro": group["intro"],
                    **detected.get(group["key"], {"state": groups.JUDGE, "basis": None}),
                    **members([item for item in runnable if item["group"] == group["key"]]),
                }
                for group in checklist.groups()
            ],
        }

    # ---- worker side -----------------------------------------------------------

    @classmethod
    async def execute(cls, run_id: int, report_url: str) -> None:
        """Run the stored scope, then message the starter, also when the run crashed."""
        # Importing bot_account registers its leftover sweeper before RunExecutor calls sweep_stale.
        from bisheng.selfcheck.domain.services.bot_account import BotAccount

        registry.load_all()
        run = await _get(run_id)
        if run.status != RUN_RUNNING:
            logger.warning("[selfcheck run={}] status is {} before start, not executed", run_id, run.status)
            return
        scope = run.scope or {}
        if scope.get("browser_items"):
            try:
                name = await browser_probe.upload(run.run_no)
                Cleanup.register(run_id, browser_probe.KIND, name, lambda: browser_probe.remove(name))
            except Exception:
                # The page then gets no link and its download check fails, which names the problem.
                logger.exception("[selfcheck run={}] uploading the browser probe object failed", run_id)
        try:
            await RunExecutor(BotAccount, Cleanup).run(run_id, scope.get("items", []), scope.get("browser_items", []))
        finally:
            try:
                await cls.notify_finished(run_id, report_url)
            except Exception:
                # The report is in the database; a lost message does not lose the result.
                logger.exception("[selfcheck run={}] finish message failed", run_id)

    @classmethod
    async def notify_finished(cls, run_id: int, report_url: str) -> None:
        """In-app message to the starter with the counts and the report link (AC-18). No IM or email."""
        run = await _get(run_id)
        counts = _counts(_dedupe(await SelfcheckResultDao.alist_by_run(run_id)))
        text = (
            f"系统自检{STATUS_TEXT.get(run.status, run.status)}（编号 {run.run_no}）："  # noqa: RUF001
            f"通过 {counts['pass']} 项，失败 {counts['fail'] + counts['ops']} 项，"  # noqa: RUF001
            f"跳过 {counts['skip'] + counts['not_run']} 项，未启用 {counts['disabled']} 项，"  # noqa: RUF001
            f"未检查 {counts['unchecked']} 项。"
        )
        if error := (run.summary or {}).get("error"):
            text += f"原因：{mask(error)}。"  # noqa: RUF001
        path = REPORT_PATH.format(run_id=run_id)
        text += f"查看报告：{report_url}{path}" if report_url else f"在管理端打开 {path} 查看报告。"  # noqa: RUF001
        await _send_inbox(run.started_by, text)
        logger.info("[selfcheck run={}] finish message sent to user={}", run_id, run.started_by)


def _ops_text(run: SelfcheckRun, failures: list[dict]) -> str:
    """Text for "copy to ops": id, config key and fix hint of each ops failure (AC-34)."""
    lines = [
        f"{entry['id']} {entry['name']}\n配置键：{entry['ops_key'] or '无'}\n修复建议：{entry['fix_hint']}"  # noqa: RUF001
        for entry in failures
        if entry["needs_ops"]
    ]
    from bisheng.selfcheck.ui_checks.ctx import ops_note

    if note := ops_note(run.scope):
        lines.append(note)
    if not lines:
        return ""
    return f"BiSheng 系统自检 {run.run_no} 需要运维处理的问题：\n\n" + "\n\n".join(lines)  # noqa: RUF001
