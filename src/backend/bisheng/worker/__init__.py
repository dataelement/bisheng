# register tasks
# ruff: noqa: F401 - importing task modules is the Celery registration mechanism.
from bisheng.worker.admin_scope.tasks import admin_scope_cleanup
from bisheng.worker.app_publish.tasks import run_publish_pipeline
from bisheng.worker.approval.tasks import execute_approval_outbox, retry_approval_outbox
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
from bisheng.worker.knowledge.qa import copy_qa_knowledge_celery, insert_qa_celery, rebuild_qa_knowledge_celery
from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_celery, rebuild_knowledge_file_chunk
from bisheng.worker.knowledge.scheduler import (
    reconcile_file_scheduler_task,
    trigger_dispatch_task,
)
from bisheng.worker.knowledge.space_delete import dispatch_pending_deletes, purge_space_delete
from bisheng.worker.knowledge.stale_projection_reconciler import (
    reconcile_stale_parent_projections as reconcile_stale_parent_projections,
)
from bisheng.worker.kunlian_integration.tasks import redis_v1_tick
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
from bisheng.worker.runtime_audit.tasks import runtime_audit_export, runtime_audit_reconcile
from bisheng.worker.sso_sync.tasks import dispatch_sync, recover_projection, sync_directory
from bisheng.worker.telemetry.mid_table import (
    sync_mid_app_increment,
    sync_mid_knowledge_increment,
    sync_mid_user_increment,
    sync_mid_user_interact_dtl,
)
from bisheng.worker.tenant_reconcile.tasks import reconcile_user_tenant_assignments
from bisheng.worker.test.test import add
from bisheng.worker.workflow.kunlian_runtime import run as run_kunlian_workflow
from bisheng.worker.workflow.kunlian_snapshot import (
    deliver_workflow_snapshot,
    reconcile_workflow_snapshots,
)
from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, stop_workflow

register_dsh_tasks(bisheng_celery)

__all__ = [
    "add",
    "admin_scope_cleanup",
    "cleanup_succeeded_failed_tuples",
    "continue_workflow",
    "copy_qa_knowledge_celery",
    "deliver_workflow_snapshot",
    "dispatch_information_article_poll",
    "dispatch_information_subscription_reconcile",
    "dispatch_personal_skill_orphan_sweep",
    "dispatch_sync",
    "execute_approval_outbox",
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
    "reconcile_workflow_snapshots",
    "recover_projection",
    "redis_v1_tick",
    "retry_approval_outbox",
    "retry_failed_tuples",
    "retry_knowledge_file_celery",
    "stop_workflow",
    "sweep_personal_skill_orphans",
    "sync_directory",
    "sync_information_articles",
    "sync_mid_app_increment",
    "sync_mid_knowledge_increment",
    "sync_mid_user_increment",
    "sync_mid_user_interact_dtl",
    "trigger_dispatch_task",
]
