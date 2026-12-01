from fastapi import APIRouter, Depends, Response

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.workstation.domain.services.procurement_center_access import can_access_procurement_center

router = APIRouter(prefix="/zhgyl/procurement-center", tags=["Procurement center"])


@router.get("/access")
async def procurement_center_access(
    response: Response,
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data={"allowed": await can_access_procurement_center(user.user_id)})


@router.get("/authorize", status_code=204, include_in_schema=False)
async def authorize_procurement_center(
    user: UserPayload = Depends(UserPayload.get_login_user),
) -> Response:
    if not await can_access_procurement_center(user.user_id):
        # The proxy checks the HTTP status. BISHENG's exception handler returns
        # business errors in JSON with a 200 status.
        return Response(status_code=403, headers={"Cache-Control": "no-store"})
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
