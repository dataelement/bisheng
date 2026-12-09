"""System self-check runs, reports, browser results and groups (F001 T013b). Global super admin only."""

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, WebSocket

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.selfcheck import SelfcheckNotSuperAdminError
from bisheng.common.schemas.api import resp_200
from bisheng.selfcheck.domain.schemas.run_schema import BrowserResultBody, StartRunBody
from bisheng.selfcheck.domain.services.run_service import SelfcheckRunService

router = APIRouter()


async def get_global_super(user: UserPayload = Depends(UserPayload.get_login_user)) -> UserPayload:
    if not user.is_global_super:
        raise SelfcheckNotSuperAdminError()
    return user


def _browser_origin(request: Request) -> str:
    """The address the admin's browser used, for the report link in the finish message."""
    origin = request.headers.get("origin") or ""
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.path not in ("", "/"):
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def _page_origin(request: Request) -> str:
    """scheme://host the admin's browser shows, for the "network_entry" group detection.

    Browsers omit Origin on same-origin GET requests, so fall back to the Referer (the scope page URL).
    """
    for value in (request.headers.get("origin"), request.headers.get("referer")):
        parts = urlsplit(value or "")
        if parts.scheme in ("http", "https") and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return ""


def _entry(request: Request) -> dict:
    """How the admin's request reached the backend; INF-034 and INF-038 judge it on the worker."""
    from bisheng.user.domain.services.platform_origin import browser_origin_allowed, public_origin

    try:
        origin, allowed, error = public_origin(request), browser_origin_allowed(request), None
    except Exception as e:
        origin, allowed, error = None, False, type(e).__name__
    return {"origin": request.headers.get("origin"), "public_origin": origin, "origin_allowed": allowed, "error": error}


@router.post("/runs")
async def start_run(body: StartRunBody, request: Request, user: UserPayload = Depends(get_global_super)):
    run = await SelfcheckRunService.start(user, body.groups, _browser_origin(request), _entry(request))
    return resp_200({"run_id": run.id, "run_no": run.run_no, "status": run.status})


@router.get("/runs")
async def list_runs(user: UserPayload = Depends(get_global_super)):
    return resp_200(await SelfcheckRunService.list_runs())


@router.get("/runs/{run_id}")
async def get_run(run_id: int, user: UserPayload = Depends(get_global_super)):
    return resp_200(await SelfcheckRunService.get_run(run_id))


@router.get("/runs/{run_id}/report")
async def get_report(run_id: int, user: UserPayload = Depends(get_global_super)):
    return resp_200(await SelfcheckRunService.get_report(run_id))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: int, user: UserPayload = Depends(get_global_super)):
    return resp_200(await SelfcheckRunService.cancel(run_id))


@router.post("/runs/{run_id}/browser-results")
async def post_browser_result(run_id: int, body: BrowserResultBody, user: UserPayload = Depends(get_global_super)):
    accepted = await SelfcheckRunService.record_browser_result(run_id, body.item_id, body.status, body.reason)
    return resp_200({"accepted": accepted})


@router.get("/groups")
async def list_groups(request: Request, user: UserPayload = Depends(get_global_super)):
    return resp_200(await SelfcheckRunService.groups(_page_origin(request)))


@router.websocket("/ws-ping")
async def ws_ping(websocket: WebSocket, user: UserPayload = Depends(UserPayload.get_login_user_from_ws)):
    """The browser opens this through /api/ and /workspace/api/ to prove the proxy upgrades WebSocket."""
    if not user.is_global_super:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    await websocket.send_json({"type": "pong"})
    await websocket.close()
