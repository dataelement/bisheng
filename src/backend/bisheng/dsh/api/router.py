"""F062 router composition; endpoint modules own the dedicated auth policies."""

from bisheng.common.request_scope import RequestScope as S
from bisheng.common.request_scope import ScopedAPIRouter as APIRouter
from bisheng.common.request_scope import scope_overrides
from bisheng.dsh.api.endpoints import updates
from bisheng.dsh.api.endpoints.admin import router as admin_router
from bisheng.dsh.api.endpoints.apps import router as apps_router
from bisheng.dsh.api.endpoints.capabilities import router as capability_router
from bisheng.dsh.api.endpoints.content_safety_events import router as content_safety_router
from bisheng.dsh.api.endpoints.credit_pricing import router as credit_pricing_router
from bisheng.dsh.api.endpoints.default_model import router as default_model_router
from bisheng.dsh.api.endpoints.identity import router as identity_router
from bisheng.dsh.api.endpoints.local_auth import router as local_auth_router
from bisheng.dsh.api.endpoints.mobile import router as mobile_router
from bisheng.dsh.api.endpoints.model_audit_admin import router as model_audit_router
from bisheng.dsh.api.endpoints.model_audit_feedback import router as model_audit_feedback_router
from bisheng.dsh.api.endpoints.model_audit_policy import router as model_audit_policy_router
from bisheng.dsh.api.endpoints.model_audit_title import router as model_audit_title_router
from bisheng.dsh.api.endpoints.models import router as model_router
from bisheng.dsh.api.endpoints.self_service import router as self_router
from bisheng.dsh.api.endpoints.settings import router as settings_router
from bisheng.dsh.api.endpoints.skills import router as skill_center_router
from bisheng.dsh.api.endpoints.tool_pricing import router as tool_pricing_router
from bisheng.dsh.api.endpoints.tools import router as tool_router
from bisheng.dsh.api.endpoints.unified_policy import router as unified_policy_router
from bisheng.dsh.api.endpoints.usage_analytics import router as usage_analytics_router
from bisheng.dsh.api.endpoints.usage_telemetry import router as usage_telemetry_router
from bisheng.dsh.api.endpoints.web_session import router as web_session_router
from bisheng.dsh.api.endpoints.work import router as work_router
from bisheng.dsh.api.endpoints.work_files import router as work_files_router
from bisheng.dsh.api.endpoints.workbench_cloud import router as workbench_cloud_router

scope_overrides(unified_policy_router, S.IDENTITY, "personal_credits")
# Desktop login discovers launch/download settings before any session exists.
scope_overrides(settings_router, S.PUBLIC, "browser_config")
router = APIRouter()
router.include_router(skill_center_router, request_scope=S.CREDENTIAL)
router.include_router(local_auth_router, request_scope=S.CREDENTIAL)
router.include_router(capability_router, request_scope=S.CREDENTIAL)
router.include_router(work_router, request_scope=S.CREDENTIAL)
router.include_router(work_files_router, request_scope=S.TENANT)
router.include_router(unified_policy_router, request_scope=S.TENANT)
router.include_router(credit_pricing_router, request_scope=S.TENANT)
router.include_router(tool_pricing_router, request_scope=S.TENANT)
router.include_router(web_session_router, request_scope=S.CREDENTIAL)
router.include_router(content_safety_router, request_scope=S.CREDENTIAL)
router.include_router(usage_telemetry_router, request_scope=S.CREDENTIAL)
router.include_router(usage_analytics_router, request_scope=S.TENANT)

compatibility_router = APIRouter(prefix="/api")
compatibility_router.include_router(local_auth_router, request_scope=S.CREDENTIAL)
router.include_router(self_router, request_scope=S.IDENTITY)
router.include_router(identity_router, request_scope=S.CREDENTIAL)
router.include_router(model_router, request_scope=S.CREDENTIAL)
# Browser session or Desktop token; the endpoint resolves either.
router.include_router(default_model_router, request_scope=S.CREDENTIAL)
router.include_router(admin_router, request_scope=S.TENANT)
router.include_router(settings_router, request_scope=S.PLATFORM)
router.include_router(updates.admin, request_scope=S.TENANT)
router.include_router(updates.browser, request_scope=S.IDENTITY)
router.include_router(updates.desktop, request_scope=S.CREDENTIAL)
router.include_router(model_audit_router, request_scope=S.TENANT)
router.include_router(model_audit_policy_router, request_scope=S.CREDENTIAL)
router.include_router(model_audit_title_router, request_scope=S.CREDENTIAL)
router.include_router(model_audit_feedback_router, request_scope=S.CREDENTIAL)
router.include_router(tool_router, request_scope=S.CREDENTIAL)
router.include_router(mobile_router, request_scope=S.CREDENTIAL)
router.include_router(apps_router, request_scope=S.CREDENTIAL)
router.include_router(workbench_cloud_router, request_scope=S.CREDENTIAL)
