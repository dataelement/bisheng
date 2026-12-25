# ruff: noqa: F401 - importing task modules is the Celery registration mechanism.
# register tasks
from bisheng.worker.app_publish.tasks import run_publish_pipeline
from bisheng.worker.approval.tasks import execute_approval_outbox, retry_approval_outbox
from bisheng.worker.assistant.workspace_cleanup import cleanup_workspace_tenant, dispatch_workspace_cleanup
from bisheng.worker.commercial_license.tasks import refresh_etl_license

# DSH tasks register without performing network IO; startup owns approved runtimes.
from bisheng.worker.dsh.registry import register_dsh_tasks
from bisheng.worker.information.article import dispatch_information_article_poll, sync_information_articles
from bisheng.worker.information.knowledge_delivery import (
    deliver_information_articles_to_config,
    route_new_information_articles,
)
from bisheng.worker.information.reconcile import (
    dispatch_information_subscription_reconcile,
    reconcile_information_subscriptions,
)
from bisheng.worker.knowledge.file_worker import (
    file_copy_celery,
    parse_knowledge_file_celery,
    retry_knowledge_file_celery,
)
from bisheng.worker.knowledge.knowledge_chat_history_retention import (
    rehome_knowledge_chat_sessions as rehome_knowledge_chat_sessions,
)
from bisheng.worker.knowledge.move_worker import migrate_file_vectors
from bisheng.worker.knowledge.processing_jobs import dispatch_pending_processing_jobs, execute_processing_job
from bisheng.worker.knowledge.qa import copy_qa_knowledge_celery, insert_qa_celery, rebuild_qa_knowledge_celery
from bisheng.worker.knowledge.rebuild_cleanup import cleanup_superseded_collections
from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_celery, rebuild_knowledge_file_chunk
from bisheng.worker.knowledge.scheduler import (
    reconcile_file_scheduler_task,
    trigger_dispatch_task,
)
from bisheng.worker.knowledge.space_delete import dispatch_pending_deletes, purge_space_delete
from bisheng.worker.knowledge.stale_projection_reconciler import (
    reconcile_stale_parent_projections as reconcile_stale_parent_projections,
)
from bisheng.worker.library import project_delivery, sync_library
from bisheng.worker.linsight.personal_skill_sweep import (
    dispatch_personal_skill_orphan_sweep,
    sweep_personal_skill_orphans,
)
from bisheng.worker.main import bisheng_celery
from bisheng.worker.memory.tasks import (
    cleanup_memory_turns,
    consolidate_memory_user,
    flush_memory_metrics,
    reconcile_memory,
    scan_memory_sessions,
)
from bisheng.worker.permission.retry_failed_tuples import (
    cleanup_succeeded_failed_tuples,
    retry_failed_tuples,
)
from bisheng.worker.privacy import purge as purge_privacy_audit
from bisheng.worker.resource_reference import sync_reference_root
from bisheng.worker.runtime_audit.tasks import runtime_audit_export, runtime_audit_reconcile
from bisheng.worker.selfcheck import execute_selfcheck_run, selfcheck_probe, write_beat_heartbeat
from bisheng.worker.telemetry.client_usage import sync_active_intervals, sync_client_activity, sync_model_calls
from bisheng.worker.telemetry.mid_table import (
    sync_mid_app_increment,
    sync_mid_knowledge_increment,
    sync_mid_user_increment,
    sync_mid_user_interact_dtl,
)
from bisheng.worker.tenant_reconcile.tasks import reconcile_user_tenant_assignments
from bisheng.worker.test.test import add
from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, stop_workflow

register_dsh_tasks(bisheng_celery)

__all__ = [
    "add",
    "cleanup_succeeded_failed_tuples",
    "cleanup_superseded_collections",
    "continue_workflow",
    "copy_qa_knowledge_celery",
    "dispatch_information_article_poll",
    "dispatch_information_subscription_reconcile",
    "dispatch_pending_processing_jobs",
    "dispatch_personal_skill_orphan_sweep",
    "execute_approval_outbox",
    "execute_processing_job",
    "execute_workflow",
    "file_copy_celery",
    "insert_qa_celery",
    "migrate_file_vectors",
    "parse_knowledge_file_celery",
    "rebuild_knowledge_celery",
    "rebuild_knowledge_file_chunk",
    "rebuild_qa_knowledge_celery",
    "reconcile_file_scheduler_task",
    "reconcile_information_subscriptions",
    "reconcile_user_tenant_assignments",
    "retry_approval_outbox",
    "retry_failed_tuples",
    "retry_knowledge_file_celery",
    "stop_workflow",
    "sweep_personal_skill_orphans",
    "sync_active_intervals",
    "sync_client_activity",
    "sync_information_articles",
    "sync_mid_app_increment",
    "sync_mid_knowledge_increment",
    "sync_mid_user_increment",
    "sync_mid_user_interact_dtl",
    "sync_model_calls",
    "trigger_dispatch_task",
]
