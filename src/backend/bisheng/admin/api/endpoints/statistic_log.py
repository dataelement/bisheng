"""Platform-only download of the current statistics log."""

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from bisheng.admin.domain.services.statistic_log import open_statistic_log, read_snapshot
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.request_scope import RequestScope, request_scope

router = APIRouter(prefix="/admin")


@router.get("/statistic-log")
@request_scope(RequestScope.PLATFORM)
def download_statistic_log(request: Request, user: UserPayload = Depends(UserPayload.get_login_user)):
    if not user.is_global_super:
        raise UnAuthorizedError.http_exception()
    if request.query_params:
        raise HTTPException(status_code=400, detail="This download takes no parameters")
    stream, size = open_statistic_log()
    return StreamingResponse(
        read_snapshot(stream, size),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="statistic.log"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(stream.close),
    )
