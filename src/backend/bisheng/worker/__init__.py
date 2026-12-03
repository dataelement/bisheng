# ruff: noqa: F401
# register tasks
from bisheng.open_endpoints.worker.filelib_sync_worker import (
    fanout_automotive_sheet_intro_sync,
    run_automotive_sheet_intro_sync,
)
from bisheng.worker.admin_scope.tasks import admin_scope_cleanup
from bisheng.worker.approval.notification_tasks import (
    consume_approval_notification,
    dispatch_approval_notifications,
)
from bisheng.worker.approval.tasks import execute_approval_outbox, retry_approval_outbox
from bisheng.worker.information.article import sync_information_article
from bisheng.worker.knowledge.abnormal_auto_delete import (
    auto_delete_abnormal_files,
    fanout_abnormal_auto_delete,
)
from bisheng.worker.knowledge.auto_publish_worker import (
    auto_publish_file_celery,
)
from bisheng.worker.knowledge.background_jobs import drain_knowledge_background_jobs
from bisheng.worker.knowledge.document_projection import (
    process_document_projection,
    rebuild_document_content,
    scan_document_projections,
)
from bisheng.worker.knowledge.favorite_notification import (
    send_favorite_change_notifications,
)
from bisheng.worker.knowledge.file_migration import (
    execute_knowledge_migration,
    preflight_knowledge_migration,
    reconcile_knowledge_migrations,
)
from bisheng.worker.knowledge.file_worker import (
    file_copy_celery,
    parse_knowledge_file_celery,
    retry_knowledge_file_celery,
)
from bisheng.worker.knowledge.fulltext_engagement import (
    rebuild_knowledge_fulltext_engagement,
    reconcile_knowledge_fulltext_engagement,
    sync_knowledge_fulltext_engagement,
)
from bisheng.worker.knowledge.fulltext_index import (
    consume_knowledge_fulltext_outbox,
    dispatch_knowledge_fulltext_outbox,
    repair_knowledge_fulltext_source,
)
from bisheng.worker.knowledge.fulltext_reconcile import (
    rebuild_fulltext_projection,
    reparse_fulltext_file,
    resume_fulltext_reconcile,
    start_fulltext_reconcile,
)
from bisheng.worker.knowledge.pdf_artifact_worker import (
    generate_knowledge_file_pdf_celery,
)
from bisheng.worker.knowledge.portal_hot_search import (
    fanout_portal_hot_search_rebuild,
    rebuild_portal_hot_search_snapshot_celery,
)
from bisheng.worker.knowledge.portal_recommendation import (
    fanout_portal_recommendation_maintenance,
    invalidate_department_users_celery,
    purge_expired_searches_celery,
    rebuild_shared_pools_celery,
    rebuild_user_interest_celery,
    reconcile_full_celery,
    reconcile_incremental_celery,
    refresh_projection_batch_celery,
)
from bisheng.worker.knowledge.qa import copy_qa_knowledge_celery, insert_qa_celery, rebuild_qa_knowledge_celery
from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_celery, rebuild_knowledge_file_chunk
from bisheng.worker.knowledge.recycle_bin import purge_expired_recycle_items_celery
from bisheng.worker.knowledge.shared_storage_reconcile import (
    fanout_shared_storage_reconcile,
    reconcile_tenant_shared_storage,
)
from bisheng.worker.knowledge.space_init_worker import (
    grant_knowledge_space_scope_permissions,
    init_knowledge_space_indices,
)
from bisheng.worker.knowledge.space_migrate_worker import space_migrate_celery
from bisheng.worker.knowledge.upload_batch_similarity import reconcile_upload_batch_similarity
from bisheng.worker.message.tasks import push_single_wechat_message, scan_wechat_message_push_outbox
from bisheng.worker.org_sync.reconcile_tasks import (
    reconcile_all_organizations,
    report_ts_conflicts_daily_escalation,
    report_ts_conflicts_weekly,
)
from bisheng.worker.org_sync.tasks import check_org_sync_schedules, execute_org_sync
from bisheng.worker.permission.department_transfer_cleanup import (
    process_event,
    scan_due_events,
)
from bisheng.worker.permission.retry_failed_tuples import retry_failed_tuples
from bisheng.worker.points.tasks import (
    drain_points_sync_outbox,
    process_points_award_event,
    reconcile_point_balances,
    refresh_points_rank_snapshots,
    run_monthly_admin_rewards,
)
from bisheng.worker.portal_course.tasks import (
    process_portal_course_media_cleanup,
    scan_portal_course_media_cleanup,
)
from bisheng.worker.qa_expert.tasks import expire_publish_requests
from bisheng.worker.telemetry.belonging_backfill import backfill_belonging_organization_names
from bisheng.worker.telemetry.derived_mid_table import (
    sync_mid_active_user,
    sync_mid_doc_parse_dtl,
    sync_mid_knowledge_file_increment,
    sync_mid_model_call_dtl,
    sync_mid_session_run_dtl,
    sync_mid_sessions_increment,
    sync_mid_tool_call_dtl,
)
from bisheng.worker.telemetry.mid_table import (
    backfill_mid_user_daily_participation_fact,
    sync_mid_app_increment,
    sync_mid_knowledge_increment,
    sync_mid_knowledge_space_content_stat,
    sync_mid_user_daily_participation_fact,
    sync_mid_user_increment,
    sync_mid_user_interact_dtl,
    sync_pending_knowledge_space_content_events,
    sync_pending_knowledge_space_content_stat,
)
from bisheng.worker.telemetry.realtime_dashboard import (
    sync_mid_realtime_qa_question_fact,
)
from bisheng.worker.tenant_reconcile.tasks import reconcile_user_tenant_assignments
from bisheng.worker.test.test import add
from bisheng.worker.workflow.tasks import continue_workflow, execute_workflow, stop_workflow
