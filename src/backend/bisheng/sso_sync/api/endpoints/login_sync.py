"""F014 ``POST /api/v1/internal/sso/login-sync`` endpoint."""

from fastapi import APIRouter, Depends, Request

from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.sso_sync.domain.constants import DEFAULT_SSO_SYNC_SOURCE
from bisheng.sso_sync.domain.schemas.payloads import (
    LoginSyncRequest,
    LoginSyncResponse,
    WorkBuddyLoginRequest,
)
from bisheng.sso_sync.domain.services.hmac_auth import verify_hmac
from bisheng.sso_sync.domain.services.login_sync_service import (
    LoginSyncService,
)
from bisheng.sso_sync.domain.services.org_sync_log_writer import (
    OrgSyncLogBuffer,
    flush_log,
)
from bisheng.utils import get_request_ip

router = APIRouter(tags=['SSO Sync'])


@router.post(
    '/internal/sso/login-sync',
    response_model=UnifiedResponseModel[LoginSyncResponse],
    summary='Gateway SSO login sync (HMAC-signed)',
)
async def login_sync(
    payload: LoginSyncRequest,
    request: Request,
    _: None = Depends(verify_hmac),
):
    """HMAC-signed login callback from the Gateway. Upserts user + primary/
    secondary departments, derives the leaf tenant via F012 sync, and
    returns a freshly signed JWT.
    """
    result = await LoginSyncService.execute(
        payload,
        request_ip=get_request_ip(request),
        row_source=payload.source or DEFAULT_SSO_SYNC_SOURCE,
    )
    # Best-effort per-request audit row. ``skip_org_sync_log`` is used when
    # Gateway calls ``gateway_wecom_org_sync`` which flushes a single row.
    if payload.auto_register and not payload.skip_org_sync_log:
        buffer = OrgSyncLogBuffer()
        buffer.member_updated += 1
        await flush_log(buffer, trigger_type='sso_realtime')
    return resp_200(result)


@router.post(
    '/internal/sso/login-sync/existing',
    response_model=UnifiedResponseModel[LoginSyncResponse],
    summary='WorkBuddy login for existing WeCom users only',
)
async def login_existing(
    payload: WorkBuddyLoginRequest,
    request: Request,
    _: None = Depends(verify_hmac),
):
    # A distinct signed path prevents older servers from ignoring auto_register.
    return await login_sync(payload, request, _)
