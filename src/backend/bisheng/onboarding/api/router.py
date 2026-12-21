"""Setup-guide router aggregation."""

from fastapi import APIRouter

from bisheng.onboarding.api.endpoints.onboarding import router as onboarding_router

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])
router.include_router(onboarding_router)
