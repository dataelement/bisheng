"""Platform administration, authenticated browser downloads and desktop-only feeds."""

from itertools import chain
from urllib.parse import quote

import yaml
from anyio import CancelScope, to_thread
from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.dsh import DshUpdateMissingError
from bisheng.common.request_scope import RequestScope, get_admitted_request_scope
from bisheng.common.schemas.api import resp_200
from bisheng.dsh.api.dependencies import desktop_principal, get_settings
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.domain.services.updates import TARGETS, PublishRequest, UpdatePolicy, UpdateService

admin = APIRouter(prefix="/dsh/admin/updates", route_class=DshRoute, dependencies=[Depends(get_settings)])
browser = APIRouter(prefix="/dsh/updates", route_class=DshRoute, dependencies=[Depends(get_settings)])
desktop = APIRouter(prefix="/dsh", route_class=DshRoute)
service = Depends(UpdateService)


def managed_tenant(request: Request, user=Depends(UserPayload.get_admin_user)) -> int:
    scope = get_admitted_request_scope()
    if not scope or scope.kind != RequestScope.TENANT or scope.user_id != user.user_id or not scope.is_super:
        raise HTTPException(403, "Global administrator required")
    # Shared-link credentials must never substitute for a management target.
    if request.headers.get("share-token"):
        raise HTTPException(403, "Management session required")
    return scope.tenant_id


administrator = Depends(managed_tenant)
principal = Depends(desktop_principal)
FEED = "/updates/feed/{platform}/{arch}"


@admin.get("")
async def list_updates(tenant=administrator, updates=service):
    return resp_200(data=updates.summary(await updates.read(tenant), tenant))


@admin.put("")
async def save_updates(body: UpdatePolicy, tenant=administrator, updates=service):
    return resp_200(data=updates.summary(await updates.configure(tenant, body), tenant))


@admin.post("/releases")
async def upload_release(file: UploadFile, note: str = Form(...), tenant=administrator, updates=service):
    return resp_200(data=await updates.upload(tenant, file.file, file.filename or "", file.size, note))


@admin.post("/releases/{release_id}/publish")
async def publish_release(release_id: str, body: PublishRequest, tenant=administrator, updates=service):
    return resp_200(data=await updates.publish(tenant, release_id, body))


@admin.delete("/releases/{release_id}")
async def delete_release(release_id: str, tenant=administrator, updates=service):
    await updates.delete(tenant, release_id)
    return resp_200()


@desktop.get("/update-settings")
async def update_settings(
    platform: str, arch: str, version: str, edition: str = "standard", user=principal, updates=service
):
    catalog = await updates.read(user.tenant_id)
    if (
        edition != updates.edition
        or (platform, arch) not in TARGETS
        or (edition != "standard" and catalog.source == "official")
    ):
        raise DshUpdateMissingError()
    path = f"api/v1/dsh/updates/feed/{platform}/{arch}/" if catalog.source == "local" else None
    return resp_200(
        data={
            "source": catalog.source,
            "auto_check": catalog.auto_check,
            "edition": edition,
            "revision": catalog.revision,
            "feed_path": path,
        }
    )


class VerifiedDownload(StreamingResponse):
    """Read off the event loop. A failed check truncates the declared HTTP body."""

    def __init__(self, first, chunks, filename, size):
        self.chunks = chunks
        super().__init__(
            chain((first,), chunks),
            media_type="application/octet-stream",
            headers={
                "Content-Length": str(size),
                "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename, safe='')}",
                "Cache-Control": "private, no-store",
                "X-Accel-Buffering": "no",
            },
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Also release the prefetched object if the client left before the first send.
            with CancelScope(shield=True):
                await to_thread.run_sync(self.chunks.close)


async def download(updates, release, filename):
    first, chunks = await updates.open_download(release, filename)
    return VerifiedDownload(first, chunks, filename, release.files[filename]["size"])


async def current(updates, user, platform, arch):
    for release in (await updates.read(user.tenant_id)).available(user.tenant_id, (platform, arch)):
        if release.status == "published":
            return release
    raise DshUpdateMissingError()


@browser.get("/latest/{platform}/{arch}/download")
async def latest_installer(platform: str, arch: str, user=Depends(UserPayload.get_login_user), updates=service):
    release = await current(updates, user, platform, arch)
    return await download(updates, release, release.installer)


def manifest(release, edition, latest):
    return Response(
        yaml.safe_dump(release.feed(edition, latest=latest), allow_unicode=True), media_type="application/yaml"
    )


@desktop.get(FEED + "/latest/{filename}")
async def latest_manifest(platform: str, arch: str, filename: str, user=principal, updates=service):
    release = await current(updates, user, platform, arch)
    if filename != release.manifest:
        raise DshUpdateMissingError()
    return manifest(release, updates.edition, True)


@desktop.get(FEED + "/versions.json")
async def versions(platform: str, arch: str, user=principal, updates=service):
    releases = (await updates.read(user.tenant_id)).available(user.tenant_id, (platform, arch))
    return {
        "versions": [
            {"version": r.version, "tag": f"v{r.version}", "archiveUrl": f"archive/{r.version}/"} for r in releases
        ]
    }


@desktop.get(FEED + "/archive/{version}/{filename}")
async def archive(platform: str, arch: str, version: str, filename: str, user=principal, updates=service):
    for release in (await updates.read(user.tenant_id)).available(user.tenant_id, (platform, arch)):
        if release.version == version:
            if filename == release.manifest:
                return manifest(release, updates.edition, False)
            return await download(updates, release, filename)
    raise DshUpdateMissingError()
