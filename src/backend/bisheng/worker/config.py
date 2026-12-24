import socket

from celery.schedules import crontab

from bisheng.common.services.config_service import settings
from bisheng.core.config.celery_redis import build_celery_redis_config

_celery_redis_config = build_celery_redis_config(settings.celery_redis_url)

broker_url = _celery_redis_config["broker_url"]
broker_transport_options = _celery_redis_config.get("broker_transport_options", {})

task_serializer = "json"
result_serializer = "json"
accept_content = ["json"]
timezone = "Asia/Shanghai"
enable_utc = False
# Approval async tasks (outbox execution / retry) intentionally have NO route here,
# so they fall through to Celery's default `celery` queue. The `workflow_celery`
# queue is reserved for workflow DAG execution only.
task_routes = {**settings.celery_task.task_routers}
task_routes.setdefault("bisheng.worker.knowledge.space_delete.*", {"queue": "knowledge_celery"})
task_routes.setdefault("bisheng.worker.knowledge.processing_jobs.*", {"queue": "knowledge_celery"})
# Selfcheck needs a queue every deployment consumes (min_worker / default worker).
task_routes.setdefault("bisheng.worker.selfcheck.*", {"queue": "celery"})
# redisHealth check interval, unit sec
redis_backend_health_check_interval = 5

beat_schedule = dict(settings.celery_task.beat_schedule)
beat_schedule.setdefault("workstation-library", {"task": "workstation.sync_library", "schedule": 60.0})
beat_schedule.setdefault(
    "assistant-workspace-cleanup", {"task": "assistant.workspace.dispatch_cleanup", "schedule": 60.0}
)
beat_schedule.setdefault(
    "selfcheck-beat-heartbeat",
    # Beat evaluates this module and sends these kwargs, so the heartbeat names beat's own host,
    # not the host of the worker that consumes the task.
    {
        "task": "bisheng.worker.selfcheck.write_beat_heartbeat",
        "schedule": 30.0,
        "kwargs": {"hostname": socket.gethostname()},
    },
)
beat_schedule.setdefault(
    "knowledge-space-delete-recovery",
    {"task": "bisheng.worker.knowledge.space_delete.dispatch_pending_deletes", "schedule": 60.0},
)
beat_schedule.setdefault(
    "knowledge-processing-recovery",
    {"task": "bisheng.worker.knowledge.processing_jobs.dispatch_pending_processing_jobs", "schedule": 60.0},
)
if getattr(getattr(settings, "client_usage_telemetry", None), "enabled", False) is True:
    for _usage_job in ("sync_model_calls", "sync_client_activity", "sync_active_intervals"):
        beat_schedule.setdefault(
            f"client-usage-{_usage_job}",
            {"task": f"bisheng.worker.telemetry.client_usage.{_usage_job}", "schedule": crontab(hour=0, minute=30)},
        )
beat_schedule.setdefault(
    "dsh-content-safety-projection",
    {"task": "dsh.scan_content_safety", "schedule": settings.dsh.audit_state_scan_interval_seconds},
)
beat_schedule.setdefault(
    "dsh-audit-tree-preparation",
    {"task": "dsh.scan_audit_trees", "schedule": settings.dsh.audit_state_scan_interval_seconds},
)
beat_schedule.setdefault(
    "dsh-model-audit-inspection",
    {"task": "dsh.scan_model_audit", "schedule": settings.dsh.audit_state_scan_interval_seconds},
)
beat_schedule.setdefault("dsh-usage-projection", {"task": "dsh.dispatch_usage", "schedule": 2.0})
beat_schedule.setdefault("dsh-quota-recovery", {"task": "dsh.recover_quota", "schedule": 1.0})
beat_schedule.setdefault("dsh-usage-inspection", {"task": "dsh.scan_usage", "schedule": 60.0})
beat_schedule.setdefault("dsh-work-files-cleanup", {"task": "dsh.cleanup_work_files", "schedule": 300.0})
beat_schedule.setdefault("dsh-operation-recovery", {"task": "dsh.scan_operations", "schedule": 5.0})
beat_schedule.setdefault(
    "privacy-audit-retention", {"task": "bisheng.worker.privacy.purge", "schedule": crontab(hour=2, minute=30)}
)
