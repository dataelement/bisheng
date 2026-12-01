"""Tenant-admin statistics adapter, independent of the model billing runtime."""

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError

from bisheng.common.dependencies.user_deps import AuthJwt, UserPayload
from bisheng.common.errcode.llm_tenant import LLMModelSharedReadonlyError
from bisheng.common.errcode.telemetry import UsageInvalidQueryError, UsageScopeDeniedError
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import resp_200
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.api.usage_body import read_usage_json
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import resolve_permission_actor
from bisheng.telemetry_search.domain.schemas.usage_analytics import UsageAnalyticsQuery

router = APIRouter(route_class=DshRoute)


async def usage_read_scope(auth_jwt: AuthJwt = Depends()) -> TelemetryReadScope:
    user = await UserPayload.get_login_user(auth_jwt)
    actor = await resolve_permission_actor(user)
    # Export narrowing is checked before the existing administrator shortcut.
    if actor.subject_type != "user" or actor.data_scope != DATA_SCOPE_ALL:
        raise UsageScopeDeniedError()
    try:
        await UserPayload.get_tenant_admin_user(auth_jwt)
    except LLMModelSharedReadonlyError:
        raise UsageScopeDeniedError() from None
    return TelemetryReadScope.from_current()


def usage_query_service():
    from bisheng.telemetry_search.application.usage_analytics import query_usage

    return query_usage


@router.post("/dsh/usage-analytics/query")
@request_scope(RequestScope.TENANT)
async def query_usage_analytics(
    request: Request, scope=Depends(usage_read_scope), service=Depends(usage_query_service)
):
    value = await read_usage_json(request, UsageInvalidQueryError)
    try:
        query = UsageAnalyticsQuery.model_validate(value)
    except (ValidationError, ValueError, RecursionError):
        raise UsageInvalidQueryError() from None
    return resp_200(data=await service(scope, query))
