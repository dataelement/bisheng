from datetime import datetime, timedelta

from loguru import logger
from sqlalchemy.exc import SQLAlchemyError

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.schemas.telemetry.base_telemetry_schema import (
    UserContext,
    UserDepartmentInfo,
    UserGroupInfo,
    UserRoleInfo,
)
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.core.logger import trace_id_var
from bisheng.database.models.flow import FlowType
from bisheng.knowledge.application.telemetry_export import created_knowledge_sync
from bisheng.telemetry.domain.mid_table.app_increment import AppIncrement, AppIncrementRecord
from bisheng.telemetry.domain.mid_table.base import BaseMidTable
from bisheng.telemetry.domain.mid_table.knowledge_increment import KnowledgeIncrement, KnowledgeIncrementRecord
from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement, UserIncrementRecord
from bisheng.telemetry.domain.mid_table.user_interact import UserInteract, UserInteractRecord
from bisheng.user.application.global_user_telemetry import (
    GLOBAL_USER_STATISTICS_SCOPE,
    GLOBAL_USER_STATISTICS_TENANT_ID,
    iter_global_user_creations,
)
from bisheng.user.application.telemetry_context import UserTelemetryContextProvider
from bisheng.utils import generate_uuid
from bisheng.worker.main import bisheng_celery
from bisheng.workflow.application.telemetry_export import created_apps_sync


def get_yesterday_date_range(
    mid_table: BaseMidTable, start_date: str | None = None, end_date: str | None = None
) -> tuple[datetime | None, datetime | None]:
    if start_date is None or end_date is None:
        # default to yesterday's date
        now = datetime.now()
        yesterday = now - timedelta(days=1)
        start_date = datetime(year=yesterday.year, month=yesterday.month, day=yesterday.day, hour=0, minute=0, second=0)
        end_date = datetime(year=now.year, month=now.month, day=now.day, hour=0, minute=0, second=0)
    else:
        start_date = datetime.fromisoformat(start_date)
        end_date = datetime.fromisoformat(end_date)

    lastest_time = mid_table.get_latest_record_time_sync()
    if lastest_time:
        start_date = datetime.fromtimestamp(lastest_time) + timedelta(seconds=1)
    if end_date < start_date:
        logger.error(f"end_date {end_date} is before start_date {start_date}")
        return None, None
    return start_date, end_date


def convert_flow_type(flow_type: int) -> ApplicationTypeEnum:
    flow_type_mapping = {
        FlowType.ASSISTANT.value: ApplicationTypeEnum.ASSISTANT,
        FlowType.WORKFLOW.value: ApplicationTypeEnum.WORKFLOW,
    }
    # F054 hosted applications (flow_type 35) reach this feed and land in
    # UNKNOWN on purpose, not by oversight: giving them their own member would
    # add a value to an enum that is already written into ES documents and read
    # by downstream dashboards, which is a telemetry contract change and not
    # part of this feature. Revisit together with whoever owns those dashboards.
    return flow_type_mapping.get(flow_type, ApplicationTypeEnum.UNKNOWN)


def _cross_tenant(func):
    """Run a mid-table sync task with tenant filtering bypassed.

    These tasks aggregate metrics across *every* tenant. Beat schedules them
    once with no tenant context, so ``task_prerun`` falls back to tenant 1
    (see ``worker/tenant_context.py``); without bypassing, every DB read would
    be filtered to ``tenant_id = 1`` and non-default tenants would be silently
    dropped from the stats. Bypassing makes a single run cover all tenants.
    """
    from functools import wraps

    from bisheng.core.context.tenant import bypass_tenant_filter

    @wraps(func)
    def wrapper(*args, **kwargs):
        with bypass_tenant_filter():
            return func(*args, **kwargs)

    return wrapper


def _source_tenant(value, *, legacy_raw=False):
    if value is None and legacy_raw:
        return 1
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    return value if type(value) is int and value > 0 else None


def _source_context(tenant_id, user_id, cache):
    key = (tenant_id, user_id)
    if key not in cache:
        try:
            context = UserTelemetryContextProvider().load_sync(tenant_id, user_id)
        except (SQLAlchemyError, BaseErrorCode):
            # Source ownership is already known; optional current labels must
            # not erase an otherwise valid created-resource fact.
            logger.opt(exception=True).warning("telemetry current user labels unavailable tenant={}", tenant_id)
            context = UserContext(tenant_id=tenant_id, user_id=user_id, user_name=str(user_id))
        cache[key] = context.model_dump()
    return cache[key]


@bisheng_celery.task()
def sync_mid_user_increment(start_date: str | None = None, end_date: str | None = None):
    trace_id_var.set(f"sync_mid_user_increment_task_{generate_uuid()}")
    if (start_date is None) != (end_date is None):
        raise ValueError("Both explicit statistic dates are required")
    # The owning user application explicitly assigns this global dataset to
    # Root statistics; the ambient worker tenant never classifies its users.
    with tenant_execution_scope(GLOBAL_USER_STATISTICS_TENANT_ID), strict_tenant_filter():
        table = UserIncrement()
        if start_date is not None:
            start, end = datetime.fromisoformat(start_date), datetime.fromisoformat(end_date)
            if start.tzinfo is not None or end.tzinfo is not None or start >= end:
                raise ValueError("User statistic dates require an ordered naive range")
        else:
            end = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            latest = table.get_latest_record_time_sync()
            # Re-read the final second so late users with the same timestamp
            # are not skipped; stable user_<id> overwrites do not double count.
            start = datetime.fromtimestamp(latest) if latest is not None else end - timedelta(days=1)
        count, cache, records = 0, {}, []
        if start < end:
            for row in iter_global_user_creations(start, end):
                if (
                    type(row.get("tenant_id")) is not int
                    or row["tenant_id"] != GLOBAL_USER_STATISTICS_TENANT_ID
                    or row.get("statistics_scope") != GLOBAL_USER_STATISTICS_SCOPE
                ):
                    raise ValueError("Global user creation source escaped its statistics scope")
                context = _source_context(GLOBAL_USER_STATISTICS_TENANT_ID, row["user_id"], cache)
                context["user_name"] = row["user_name"] or str(row["user_id"])
                records.append(
                    UserIncrementRecord(
                        **context, es_id=f"user_{row['user_id']}", timestamp=int(row["create_time"].timestamp())
                    )
                )
                count += 1
                if len(records) == 1000:
                    table.insert_records_sync(records)
                    records = []
            if records:
                table.insert_records_sync(records)
        logger.info(
            "Synced global user creation statistics tenant={} records={}", GLOBAL_USER_STATISTICS_TENANT_ID, count
        )
        return {"outcome": "success", "record_count": count, "tenant_id": GLOBAL_USER_STATISTICS_TENANT_ID}


@bisheng_celery.task()
@_cross_tenant
def sync_mid_app_increment(start_date: str | None = None, end_date: str | None = None):
    trace_id_var.set(f"sync_mid_app_increment_task_{generate_uuid()}")
    mid_table = AppIncrement()
    start_date, end_date = get_yesterday_date_range(mid_table, start_date, end_date)
    if start_date is None or end_date is None:
        return
    page, page_size, skipped = 1, 1000, 0
    context_cache = {}
    while True:
        apps = created_apps_sync(start_date, end_date, page=page, page_size=page_size)
        if not apps:
            break
        page += 1
        records = []
        for app in apps:
            tenant = _source_tenant(app.get("tenant_id"))
            if tenant is None:
                skipped += 1
                continue
            records.append(
                AppIncrementRecord(
                    **_source_context(tenant, app["user_id"], context_cache),
                    es_id=f"app_{app['id']}",
                    app_id=app["id"],
                    app_name=app["name"],
                    app_type=convert_flow_type(app["flow_type"]),
                    timestamp=int(app["create_time"].timestamp()),
                )
            )
        mid_table.insert_records_sync(records)
    if skipped:
        logger.warning("mid_app_increment skipped={} reason=source_tenant_unknown", skipped)
    logger.info("Successfully synced mid_app_increment from {} to {}", start_date, end_date)


@bisheng_celery.task()
@_cross_tenant
def sync_mid_knowledge_increment(start_date: str | None = None, end_date: str | None = None):
    trace_id_var.set(f"sync_mid_knowledge_increment_task_{generate_uuid()}")
    mid_table = KnowledgeIncrement()
    start_date, end_date = get_yesterday_date_range(mid_table, start_date, end_date)
    if start_date is None or end_date is None:
        return
    page, page_size, skipped = 1, 1000, 0
    context_cache = {}
    while True:
        libraries = created_knowledge_sync(start_date, end_date, page=page, page_size=page_size)
        if not libraries:
            break
        page += 1
        records = []
        for library in libraries:
            tenant = _source_tenant(library.get("tenant_id"))
            if tenant is None:
                skipped += 1
                continue
            records.append(
                KnowledgeIncrementRecord(
                    **_source_context(tenant, library["user_id"], context_cache),
                    es_id=f"knowledge_{library['id']}",
                    knowledge_id=library["id"],
                    knowledge_name=library["name"],
                    knowledge_type=library["type"],
                    timestamp=int(library["create_time"].timestamp()),
                )
            )
        mid_table.insert_records_sync(records)
    if skipped:
        logger.warning("mid_knowledge_increment skipped={} reason=source_tenant_unknown", skipped)
    logger.info("Successfully synced mid_knowledge_increment from {} to {}", start_date, end_date)


@bisheng_celery.task()
def sync_mid_user_interact_dtl(start_date: str | None = None, end_date: str | None = None):
    # Placeholder for syncing mid_user_interact_dtl table
    trace_id_var.set(f"sync_mid_user_interact_dtl_task_{generate_uuid()}")
    logger.info("Syncing mid_user_interact_dtl table...")
    mid_table = UserInteract()
    start_date, end_date = get_yesterday_date_range(mid_table, start_date, end_date)
    if start_date is None or end_date is None:
        return

    page, page_size = 1, 1000
    while True:
        result = mid_table.get_records_by_time_range_sync(
            start_time=int(start_date.timestamp()), end_time=int(end_date.timestamp()), page=page, page_size=page_size
        )
        page += 1
        if not result:
            break
        records = []
        for record in result:
            es_id = record["_id"]
            record = record["_source"]
            tenant_id = _source_tenant(record["user_context"].get("tenant_id"), legacy_raw=True)
            if tenant_id is None:
                logger.warning("mid_user_interact_dtl skipped invalid source tenant")
                continue
            records.append(
                UserInteractRecord(
                    es_id=es_id,
                    tenant_id=tenant_id,
                    user_id=record["user_context"]["user_id"],
                    user_name=record["user_context"]["user_name"],
                    user_group_infos=[
                        UserGroupInfo(user_group_id=group["user_group_id"], user_group_name=group["user_group_name"])
                        for group in record["user_context"].get("user_group_infos", [])
                    ],
                    user_role_infos=[
                        UserRoleInfo(
                            role_id=role["role_id"], role_name=role["role_name"], group_id=role.get("group_id", 0)
                        )
                        for role in record["user_context"].get("user_role_infos", [])
                    ],
                    user_department_infos=[
                        UserDepartmentInfo(department_id=d["department_id"], department_name=d["department_name"])
                        for d in record["user_context"].get("user_department_infos", [])
                    ],
                    event_id=record["event_id"],
                    timestamp=record["timestamp"],
                    message_id=record["event_data"]["message_feedback_message_id"],
                    interact_type=record["event_data"]["message_feedback_operation_type"],
                    app_id=record["event_data"]["message_feedback_app_id"],
                    app_name=record["event_data"]["message_feedback_app_name"],
                )
            )
        mid_table.insert_records_sync(records)
    # Implement the actual logic here
    logger.info("Successfully synced mid_user_interact_dtl table.")
