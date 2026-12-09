"""F016 tenant credit settings and the price summary of user-selectable models."""

from fastapi import APIRouter, Depends

from bisheng.api.services.audit_log import AuditLogService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.database.models.audit_log import EventType, ObjectType
from bisheng.dsh.api.endpoints.admin import TenantId
from bisheng.dsh.api.endpoints.admin import get_model_management as get_management
from bisheng.dsh.domain.schemas.pricing import CreditSettingInput
from bisheng.dsh.domain.services.pricing import admin_model_pricing, credit_settings_view, save_credit_settings
from bisheng.dsh.domain.services.profile import profile_scope

router = APIRouter(prefix="/dsh")
admin_user = UserPayload.get_tenant_admin_user


@router.get("/admin/credit-settings")
async def credit_settings(user=Depends(admin_user), service=Depends(get_management), tenant_id: TenantId = None):
    _, tenant = await service.authorize(user.user_id, tenant_id or get_current_tenant_id())
    with profile_scope(tenant):
        return resp_200(data=await credit_settings_view())


@router.put("/admin/credit-settings")
async def update_credit_settings(
    body: CreditSettingInput,
    user=Depends(admin_user),
    service=Depends(get_management),
    tenant_id: TenantId = None,
):
    target_tenant_id = tenant_id or get_current_tenant_id()
    _, tenant = await service.authorize(user.user_id, target_tenant_id)
    with profile_scope(tenant):
        data = await save_credit_settings(user.user_id, body)
    AuditLogService.record(
        operator_id=user.user_id,
        operator_name=user.user_name,
        system_id="system",
        event_type=EventType.UPDATE_CREDIT_SETTINGS.value,
        object_type=ObjectType.NONE.value,
        note=(
            f"来源=积分设置；租户={target_tenant_id}；币种={body.currency}；积分价值={body.credit_value}；"
            f"汇率={body.usd_cny_rate}；基准模型={body.base_model_id}；结果=成功"
        ),
    )
    return resp_200(data=data)


@router.get("/admin/model-pricing")
async def model_pricing(user=Depends(admin_user), service=Depends(get_management), tenant_id: TenantId = None):
    _, tenant = await service.authorize(user.user_id, tenant_id or get_current_tenant_id())
    with profile_scope(tenant):
        return resp_200(data=await admin_model_pricing())
