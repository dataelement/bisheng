from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1.schemas import resp_200
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.database.models.audit_log import EventType, ObjectType, SystemId
from bisheng.department.domain.services.audit_dept_scope import DeptSelection

router = APIRouter(prefix="/audit", tags=["AuditLog"])


def _record_export(
    login_user: UserPayload,
    event_type: EventType,
    count: int,
    start: datetime | None,
    end: datetime | None,
    filters: dict,
) -> None:
    """F027: one audit row per export; the note lists the filters that were set."""
    parts = [f"时间 {start or ''}~{end or ''}"] if start or end else []
    parts += [
        f"{k}={','.join(map(str, v)) if isinstance(v, list) else v}"
        for k, v in filters.items()
        if v not in (None, "", [])
    ]
    AuditLogService.record(
        operator_id=login_user.user_id,
        operator_name=login_user.user_name,
        system_id=SystemId.SYSTEM.value,
        event_type=event_type.value,
        object_type=ObjectType.NONE.value,
        note=f"筛选={', '.join(parts) or '无'};条数={count};结果=成功",
    )


@router.get("")
async def get_audit_logs(
    *,
    group_ids: list[str] | None = Query(default=[], description="GroupingidVertical"),
    operator_ids: list[int] | None = Query(default=[], description="WhoidVertical"),
    start_time: datetime | None = Query(default=None, description="Start when"),
    end_time: datetime | None = Query(default=None, description="End time"),
    system_id: str | None = Query(default=None, description="Module Item"),
    event_type: str | None = Query(default=None, description="Operation behaviors"),
    target_app_id: str | None = Query(default=None, description="F056: only rows about this hosted application"),
    tenant_id: int | None = Query(
        default=None, description="F056: narrow to one tenant (global super only; others must match their own)"
    ),
    dept_ids: list[int] | None = Query(default=[], description="F003: department.id of the organisation filter"),
    include_descendants: bool = Query(default=True, description="F003: expand selected departments to sub-departments"),
    include_none: bool = Query(default=False, description="F003: rows whose operator had no department"),
    include_unrecorded: bool = Query(default=False, description="F003: rows written before the snapshot existed"),
    note: str | None = Query(default=None, max_length=200, description="Substring of the remark"),
    page: int | None = Query(default=0, description="Page"),
    limit: int | None = Query(default=0, description="Listings Per Page"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    group_ids = [one for one in group_ids if one]
    operator_ids = [one for one in operator_ids if one]
    return await AuditLogService.get_audit_log(
        login_user,
        group_ids,
        operator_ids,
        start_time,
        end_time,
        system_id,
        event_type,
        page,
        limit,
        target_app_id=target_app_id or None,
        tenant_id=tenant_id,
        dept_selection=DeptSelection.of(dept_ids, include_descendants, include_none, include_unrecorded),
        note=note,
    )


@router.get("/apps")
async def search_audit_apps(
    *,
    keyword: str | None = Query(default="", description="Name or slug substring"),
    limit: int = Query(default=20, ge=1, le=50),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Options for the audit page's object-application selector (F056 AC-28).

    Deleted applications are included so their events stay reachable.
    """
    return resp_200(data=await AuditLogService.search_audit_apps(login_user, keyword or "", limit))


@router.get("/export/data")
async def export_audit_logs(
    *,
    group_ids: list[str] | None = Query(default=[], description="GroupingidVertical"),
    operator_ids: list[int] | None = Query(default=[], description="WhoidVertical"),
    start_time: datetime | None = Query(default=None, description="Start when"),
    end_time: datetime | None = Query(default=None, description="End time"),
    system_id: str | None = Query(default=None, description="Module Item"),
    event_type: str | None = Query(default=None, description="Operation behaviors"),
    target_app_id: str | None = Query(default=None),
    tenant_id: int | None = Query(default=None),
    dept_ids: list[int] | None = Query(default=[], description="F003: department.id of the organisation filter"),
    include_descendants: bool = Query(default=True, description="F003: expand selected departments to sub-departments"),
    include_none: bool = Query(default=False, description="F003: rows whose operator had no department"),
    include_unrecorded: bool = Query(default=False, description="F003: rows written before the snapshot existed"),
    note: str | None = Query(default=None, max_length=200, description="Substring of the remark"),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Rows for the system-audit export (F056 AC-32) — same filters, same
    tenant / role boundary as the list. ``total`` is the query's full count so
    the caller can tell when the capped ``data`` is incomplete.
    """
    group_ids = [one for one in group_ids if one]
    operator_ids = [one for one in operator_ids if one]
    rows, total = await AuditLogService.export_audit_log(
        login_user,
        group_ids,
        operator_ids,
        start_time,
        end_time,
        system_id,
        event_type,
        target_app_id=target_app_id or None,
        tenant_id=tenant_id,
        dept_selection=DeptSelection.of(dept_ids, include_descendants, include_none, include_unrecorded),
        note=note,
    )
    _record_export(
        login_user,
        EventType.EXPORT_AUDIT_LOG,
        len(rows),
        start_time,
        end_time,
        {
            "操作人": operator_ids,
            "用户组": group_ids,
            "模块": system_id,
            "行为": event_type,
            "应用": target_app_id,
            "租户": tenant_id,
            "部门": dept_ids,
            "备注包含": note,
        },
    )
    return resp_200(data={"data": rows, "total": total})


@router.get("/scope")
async def get_audit_scope(*, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Tenant and departments the caller is allowed to read on the audit page."""
    return resp_200(data=await AuditLogService.get_audit_scope(login_user))


@router.get("/departments")
async def get_audit_departments(
    *,
    parent_id: int | None = Query(default=None, description="Children of this department; omit for the top level"),
    keyword: str | None = Query(default=None, description="Name / dept_id / external_id substring; ignores parent_id"),
    tenant_id: int | None = Query(default=None, description="Same rule as GET /audit"),
    limit: int = Query(default=50, ge=1, le=200),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """F003: organisation candidates for the audit tabs, within the caller's audit scope."""
    return resp_200(
        data=await AuditLogService.get_audit_departments(
            login_user, parent_id=parent_id, keyword=keyword, tenant_id=tenant_id, limit=limit
        )
    )


@router.get("/operators")
async def get_all_operators(*, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """
    Get all users who have acted on a resource under a group
    """
    return resp_200(data=await AuditLogService.get_all_operators(login_user))


@router.get("/session")
async def get_session_list(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    flow_ids: list[str] | None = Query(default=[], description="ApplicationsidVertical"),
    user_ids: list[int] | None = Query(default=[], description="UsersidVertical"),
    group_ids: list[int] | None = Query(default=[], description="User GroupsidVertical"),
    start_date: datetime | None = Query(default=None, description="Start when"),
    end_date: datetime | None = Query(default=None, description="End time"),
    feedback: str | None = Query(default=None, description="like LikedislikeUnlikecopiedCopy:"),
    sensitive_status: int | None = Query(default=None, description="Sensitive word review status"),
    dept_ids: list[int] | None = Query(default=[], description="F003: department.id of the organisation filter"),
    include_descendants: bool = Query(default=True, description="F003: expand selected departments to sub-departments"),
    include_none: bool = Query(default=False, description="F003: rows whose operator had no department"),
    include_unrecorded: bool = Query(default=False, description="F003: rows written before the snapshot existed"),
    usage_type: Literal["daily", "assistant", "workflow", "task"] | None = Query(
        default=None, description="F003: daily | assistant | workflow | task"
    ),
    page: int | None = Query(default=1, description="Page"),
    page_size: int | None = Query(default=10, description="Listings Per Page"),
):
    """Filter all session lists"""
    data, total = await AuditLogService.get_session_list(
        login_user,
        flow_ids,
        user_ids,
        group_ids,
        start_date,
        end_date,
        feedback,
        sensitive_status,
        page,
        page_size,
        dept_selection=DeptSelection.of(dept_ids, include_descendants, include_none, include_unrecorded),
        usage_type=usage_type,
    )
    return resp_200(data={"data": data, "total": total})


@router.get("/session/export/data")
async def get_session_messages(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    flow_ids: list[str] | None = Query(default=[], description="ApplicationsidVertical"),
    user_ids: list[int] | None = Query(default=[], description="UsersidVertical"),
    group_ids: list[int] | None = Query(default=[], description="User GroupsidVertical"),
    start_date: datetime | None = Query(default=None, description="Start when"),
    end_date: datetime | None = Query(default=None, description="End time"),
    feedback: str | None = Query(default=None, description="like LikedislikeUnlikecopiedCopy:"),
    sensitive_status: int | None = Query(default=None, description="Sensitive word review status"),
    dept_ids: list[int] | None = Query(default=[], description="F003: department.id of the organisation filter"),
    include_descendants: bool = Query(default=True, description="F003: expand selected departments to sub-departments"),
    include_none: bool = Query(default=False, description="F003: rows whose operator had no department"),
    include_unrecorded: bool = Query(default=False, description="F003: rows written before the snapshot existed"),
    usage_type: Literal["daily", "assistant", "workflow", "task"] | None = Query(
        default=None, description="F003: daily | assistant | workflow | task"
    ),
):
    """Export data for a list of session details"""
    result = await AuditLogService.get_session_messages(
        login_user,
        flow_ids,
        user_ids,
        group_ids,
        start_date,
        end_date,
        feedback,
        sensitive_status,
        dept_selection=DeptSelection.of(dept_ids, include_descendants, include_none, include_unrecorded),
        usage_type=usage_type,
    )
    _record_export(
        login_user,
        EventType.EXPORT_SESSION_LOG,
        len(result),
        start_date,
        end_date,
        {
            "应用": flow_ids,
            "用户": user_ids,
            "用户组": group_ids,
            "反馈": feedback,
            "审核状态": sensitive_status,
            "部门": dept_ids,
            "类型": usage_type,
        },
    )
    return resp_200(data={"data": result})


@router.get("/session/users")
async def get_session_users(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    keyword: str | None = Query(default=None, description="User name substring"),
    limit: int = Query(default=50, ge=1, le=200),
):
    """F003: user candidates of the application-usage tab, within the caller's audit scope."""
    return resp_200(data=await AuditLogService.get_session_users(login_user, keyword, limit))
