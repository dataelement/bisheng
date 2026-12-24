"""F014 Gateway 单次企微组织推送：部门 + 多成员，合并一条 ``org_sync_log``。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.sso_sync.domain.constants import WECOM_SOURCE
from bisheng.sso_sync.domain.schemas.payloads import (
    DepartmentsSyncRequest,
    GatewayWecomOrgSyncRequest,
    GatewayWecomOrgSyncResult,
    LoginSyncRequest,
)
from bisheng.sso_sync.domain.services.departments_sync_service import (
    DepartmentsSyncService,
)
from bisheng.sso_sync.domain.services.hmac_auth import verify_hmac
from bisheng.sso_sync.domain.services.login_sync_service import LoginSyncService
from bisheng.sso_sync.domain.services.wecom_gateway_absent_reconcile import (
    disable_wecom_users_absent_from_import,
)
from bisheng.sso_sync.domain.services.org_sync_log_writer import (
    OrgSyncLogBuffer,
    flush_log,
)
from bisheng.utils import get_request_ip

router = APIRouter(tags=['SSO Sync'])


def _merge_member_department_ids_into_snapshot(
    departments: DepartmentsSyncRequest,
    members: list[LoginSyncRequest],
) -> DepartmentsSyncRequest:
    """Ensure primary/secondary dept ids from synced members stay in the flat snapshot.

    Defensive: empty-middle departments with no members would not appear here, but
    any dept still referenced by an included member cannot be absent-reconciled away.
    """
    refs: set[str] = set()
    for m in members:
        if m.primary_dept_external_id:
            s = str(m.primary_dept_external_id).strip()
            if s:
                refs.add(s)
        for s in m.secondary_dept_external_ids or []:
            if not s:
                continue
            t = str(s).strip()
            if t:
                refs.add(t)
    if not refs:
        return departments
    snap = list(departments.snapshot_external_ids or [])
    have = {str(x).strip() for x in snap if x is not None and str(x).strip()}
    for r in refs:
        if r not in have:
            snap.append(r)
            have.add(r)
    return departments.model_copy(update={'snapshot_external_ids': snap})


@router.post(
    '/internal/sso/gateway-wecom-org-sync',
    response_model=UnifiedResponseModel[GatewayWecomOrgSyncResult],
    summary='Gateway WeCom org push (departments + members, single org_sync_log)',
)
async def gateway_wecom_org_sync(
    payload: GatewayWecomOrgSyncRequest,
    request: Request,
    _: None = Depends(verify_hmac),
):
    """Runs :class:`DepartmentsSyncService` then each member ``LoginSyncService``
    with ``skip_org_sync_log=True``, and flushes **one** ``org_sync_log`` row
    aggregating department + member counters (end_time = wall clock end).
    """
    request_ip = get_request_ip(request)
    buffer = OrgSyncLogBuffer()

    # Honour the caller's ``full_snapshot`` flag so a Gateway pushing in
    # batches can send incremental envelopes (full_snapshot=false) for the
    # leading batches and a final authoritative envelope (full_snapshot=true
    # with full ``snapshot_external_ids`` + full ``members``) to trigger
    # department and user absent reconcile only on the last batch.
    dept_payload = _merge_member_department_ids_into_snapshot(
        payload.departments,
        payload.members,
    )
    dept_result = await DepartmentsSyncService.execute(
        dept_payload,
        request_ip=request_ip,
        row_source=WECOM_SOURCE,
    )
    buffer.dept_updated = dept_result.applied_upsert
    buffer.dept_archived = dept_result.applied_remove
    for err in dept_result.errors:
        buffer.error(
            err.get('type', 'unknown'),
            err.get('external_id', ''),
            err.get('error', ''),
        )

    member_ok = 0
    member_fail = 0
    member_errors: list[dict] = []
    members_with_leader_depts = 0
    seen_external = {
        str(m.external_user_id).strip()
        for m in payload.members
        if m.external_user_id and str(m.external_user_id).strip()
    }
    for raw in payload.members:
        # Gateway WeCom org sync is an authoritative full member snapshot.
        # Older gateway builds omitted this field when a user had no secondary
        # departments; normalize it to [] so stale WeCom secondary memberships
        # are removed instead of preserved by legacy login-sync compatibility.
        item = raw.model_copy(update={
            'secondary_dept_external_ids': raw.secondary_dept_external_ids or [],
            'skip_org_sync_log': True,
        })
        try:
            await LoginSyncService.execute(
                item, request_ip=request_ip, row_source=WECOM_SOURCE, org_batch=True,
            )
            member_ok += 1
        except Exception as e:  # noqa: BLE001 — aggregate per-user failures
            member_fail += 1
            msg = str(e)
            if len(member_errors) < 50:
                member_errors.append({
                    'external_user_id': item.external_user_id,
                    'error': msg,
                })
            buffer.error('member', item.external_user_id, msg)
        else:
            admins = item.department_admin_external_ids or []
            if admins:
                members_with_leader_depts += 1

    # PRD: 第三方同步人员不在本次导入名单中 → 已禁用 + 强退。
    # Only the authoritative batch (full_snapshot=true) carries the complete
    # member roster; incremental batches must skip this reconcile or they'd
    # disable every user not in the current chunk.
    absent_disabled = 0
    if payload.departments.full_snapshot:
        try:
            absent_disabled = await disable_wecom_users_absent_from_import(seen_external)
        except Exception as e:  # noqa: BLE001
            buffer.error('absent_reconcile', '', str(e))

    buffer.member_updated = member_ok
    buffer.warn(
        'gateway_batch_summary',
        '',
        members_sync_ok=member_ok,
        members_sync_fail=member_fail,
        members_with_leader_depts=members_with_leader_depts,
        dept_upsert_applied=dept_result.applied_upsert,
        dept_remove_applied=dept_result.applied_remove,
    )
    status = 'partial' if (
        dept_result.errors
        or dept_result.skipped_ts_conflict > 0
        or member_fail
        or buffer.errors
    ) else 'success'
    await flush_log(buffer, trigger_type='sso_realtime', status=status)

    out = GatewayWecomOrgSyncResult(
        department_result=dept_result,
        member_sync_ok=member_ok,
        member_sync_fail=member_fail,
        member_errors=member_errors,
        absent_wecom_users_disabled=absent_disabled,
    )
    return resp_200(out)
