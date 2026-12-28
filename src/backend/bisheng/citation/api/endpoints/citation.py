from fastapi import APIRouter, Depends, HTTPException, Request, Response

from bisheng.api.v1.schemas import resp_200
from bisheng.citation.api.dependencies import ShareLink, get_citation_resolve_service, get_optional_share_link
from bisheng.citation.domain.schemas.citation_schema import (
    ResolveCitationRequest,
    WorkPreviewRequest,
    WorkRedeemRequest,
)
from bisheng.citation.domain.services.citation_resolve_service import CitationResolveService
from bisheng.citation.domain.services.work_citations import WorkCitations, redeem
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.exceptions.auth import JWTDecodeError
from bisheng.user.domain.services.auth import AuthJwt

router = APIRouter()


async def get_optional_login_user(auth_jwt: AuthJwt = Depends()) -> UserPayload | None:
    try:
        return await UserPayload.get_login_user(auth_jwt)
    except JWTDecodeError:
        return None


@router.post("/resolve")
async def resolve_citations(
    req: ResolveCitationRequest,
    request: Request,
    response: Response,
    login_user: UserPayload | None = Depends(get_optional_login_user),
    share_link: ShareLink | None = Depends(get_optional_share_link),
    service: CitationResolveService = Depends(get_citation_resolve_service),
):
    if req.workItems is not None or any(cid.startswith("work_") for cid in req.citationIds):
        scope = require_work_scope(login_user, request, response)
        if share_link is not None:
            raise HTTPException(403, "Private source")
        selections = req.workItems or []
        wanted = {s.citationId: s.itemIds for s in selections}
        if (
            not wanted
            or len(wanted) != len(selections)
            or len(wanted) != len(req.citationIds)
            or set(wanted) != set(req.citationIds)
            or sum(map(len, wanted.values())) > 128
            or any(len(ids) != len(set(ids)) or any(not i or len(i) > 256 for i in ids) for ids in wanted.values())
        ):
            raise HTTPException(422, "Invalid Work source selection")
        return resp_200(await scope.resolve(wanted))
    # Returns both the resolved items and, for every id that did not resolve,
    # why — so the reader can be shown "no permission" or "source gone" instead
    # of one vague failure for both. `items` keeps its shape and order.
    return resp_200(await service.resolve_citations_with_reasons(req.citationIds, login_user, share_link))


def require_work_scope(user, request, response):
    response.headers["Cache-Control"] = "no-store"
    scope = WorkCitations.from_headers(user, request.headers)
    if not scope or "share-token" in request.headers:
        raise HTTPException(403, "Private source")
    return scope


@router.post("/work-preview")
async def issue_work_preview(
    req: WorkPreviewRequest,
    request: Request,
    response: Response,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    scope = require_work_scope(login_user, request, response)
    return resp_200(await scope.issue(req.citationId, req.itemId))


@router.post("/work-preview/redeem")
async def redeem_work_preview(
    req: WorkRedeemRequest,
    request: Request,
    response: Response,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    response.headers["Cache-Control"] = "no-store"
    if "share-token" in request.headers:
        raise HTTPException(403, "Private source")
    return resp_200(await redeem(login_user, req.ticket))


@router.get("/{citation_id}")
async def get_citation_detail(
    citation_id: str,
    login_user: UserPayload | None = Depends(get_optional_login_user),
    share_link: ShareLink | None = Depends(get_optional_share_link),
    service: CitationResolveService = Depends(get_citation_resolve_service),
):
    if citation_id.startswith("work_"):
        raise HTTPException(403, "Private source")
    item = await service.resolve_citation(citation_id, login_user, share_link)
    return resp_200(item)
