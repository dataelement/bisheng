"""System self-check router aggregation."""

from fastapi import APIRouter

from bisheng.selfcheck.api.endpoints.runs import router as runs_router

router = APIRouter(prefix="/selfcheck", tags=["Selfcheck"])
router.include_router(runs_router)
