from fastapi import APIRouter

from .endpoints.chat import router as chat_endpoints
from .endpoints.feedback import router as feedback_endpoints
from .endpoints.projects import router as project_endpoints
from .endpoints.search import router as search_endpoints
from .endpoints.session import router as session_endpoints
from .endpoints.workflow_files import router as workflow_file_endpoints

router = APIRouter(tags=["Chat"])
router.include_router(project_endpoints)
router.include_router(search_endpoints)
router.include_router(chat_endpoints)
router.include_router(workflow_file_endpoints)
router.include_router(feedback_endpoints)
router.include_router(session_endpoints, prefix="/session")
