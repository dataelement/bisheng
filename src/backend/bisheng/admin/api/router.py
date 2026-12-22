"""Platform administration and tenant scope routes."""

from fastapi import APIRouter

from bisheng.admin.api.endpoints.request_scope import router as request_scope_router
from bisheng.admin.api.endpoints.statistic_log import router as statistic_log_router
from bisheng.admin.api.endpoints.tenant_scope import router as tenant_scope_router

router = APIRouter(tags=["Admin"])
router.include_router(tenant_scope_router)

router.include_router(request_scope_router)
router.include_router(statistic_log_router)
