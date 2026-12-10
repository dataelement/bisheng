# register tasks
from bisheng.worker.admin_scope.tasks import admin_scope_cleanup
from bisheng.worker.approval.decision_delivery_tasks import (
    coordinate_approval_decision_delivery as coordinate_approval_decision_delivery,
)
from bisheng.worker.approval.decision_delivery_tasks import (
    deliver_approval_decision as deliver_approval_decision,
)
from bisheng.worker.approval.tasks import execute_approval_outbox, retry_approval_outbox
from bisheng.worker.department.projection_recovery import (
    recover_department_projection as recover_department_projection,
)
from bisheng.worker.department.projection_recovery import (
    recover_department_projections as recover_department_projections,
)
from bisheng.worker.information.article import (
    dispatch_information_article_poll as dispatch_information_article_poll,
)
from bisheng.worker.information.article import (
    sync_information_articles as sync_information_articles,
)
from bisheng.worker.information.knowledge_delivery import (
    deliver_information_articles_to_config as deliver_information_articles_to_config,
)
from bisheng.worker.information.knowledge_delivery import (
    route_new_information_articles as route_new_information_articles,
)
from bisheng.worker.information.reconcile import (
    dispatch_information_subscription_reconcile as dispatch_information_subscription_reconcile,
)
from bisheng.worker.information.reconcile import (
    reconcile_information_subscriptions as reconcile_information_subscriptions,
)
from bisheng.worker.knowledge.file_change_tasks import (
    cleanup_all_file_change_residue as cleanup_all_file_change_residue,
)
from bisheng.worker.knowledge.file_change_tasks import (
    compensate_all_file_change_execution_steps as compensate_all_file_change_execution_steps,
)
from bisheng.worker.knowledge.file_change_tasks import (
    reconcile_all_file_change_approvers as reconcile_all_file_change_approvers,
)
from bisheng.worker.knowledge.file_change_tasks import (
    watchdog_all_file_change_executions as watchdog_all_file_change_executions,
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
from bisheng.worker.knowledge.recycle_tasks import (
    process_space_recycle_entry as process_space_recycle_entry,
    sweep_expired_space_recycle as sweep_expired_space_recycle,
    sweep_pending_space_recycle as sweep_pending_space_recycle,
)
from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_celery, rebuild_knowledge_file_chunk
from bisheng.worker.knowledge.scheduler import (
    reconcile_file_scheduler_task,
    trigger_dispatch_task,
)
from bisheng.worker.knowledge.space_admin_reconcile import reconcile_department_space_admins
from bisheng.worker.knowledge.stale_projection_reconciler import (
    reconcile_stale_parent_projections as reconcile_stale_parent_projections,
)
from bisheng.worker.permission.resource_user_invite_tasks import (
    execute_resource_user_invite as execute_resource_user_invite,
)
from bisheng.worker.permission.retry_failed_tuples import (
    cleanup_succeeded_failed_tuples,
    retry_failed_tuples,
)
from bisheng.worker.telemetry.mid_table import (
    sync_mid_app_increment,
    sync_mid_knowledge_increment,
    sync_mid_user_increment,
    sync_mid_user_interact_dtl,
)
from bisheng.worker.tenant_reconcile.tasks import reconcile_user_tenant_assignments
from bisheng.worker.test.test import add
from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, stop_workflow
