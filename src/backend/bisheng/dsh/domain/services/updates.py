"""Desktop releases: tenant and edition scoped policies and immutable artefacts."""

import asyncio
import os
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, Literal
from urllib.parse import quote
from uuid import uuid4

from anyio import CancelScope, to_thread
from loguru import logger
from pydantic import Field

from bisheng.common.errcode.dsh import (
    DshInvalidRequestError,
    DshOperationConflictError,
    DshUpdateMissingError,
    DshUpdateUnavailableError,
)
from bisheng.dsh.domain.repositories.settings import DshSettingsRepository
from bisheng.dsh.domain.schemas.contracts import DshContract
from bisheng.dsh.domain.services.update_archive import MAX_SIZE, extract_release
from bisheng.dsh.infrastructure.update_storage import UpdateStorage

TARGETS = (("windows", "x64"), ("macos", "arm64"), ("macos", "x64"))
Source = Literal["local", "official"]


class UpdatePolicy(DshContract):
    revision: str
    source: Source
    auto_check: bool


class PublishRequest(DshContract):
    revision: str
    previous_id: str | None


class Release(DshContract):
    id: str
    tenant_id: str
    name: str
    version: str
    platform: str
    arch: str
    size: int
    note: str
    installer: str
    upgrade: str
    blockmap: str | None
    manifest: str
    files: dict
    status: Literal["draft", "published", "history"] = "draft"
    created_at: str
    published_at: str | None = None

    @property
    def target(self):
        return self.platform, self.arch

    def summary(self):
        link = f"/api/v1/dsh/updates/latest/{self.platform}/{self.arch}/download"
        return {
            **self.model_dump(exclude={"files", "tenant_id"}),
            "download_url": link if self.status == "published" else None,
        }

    def feed(self, edition: str, *, latest: bool):
        path = (f"../archive/{self.version}/" if latest else "") + quote(self.upgrade)
        file = self.files[self.upgrade]
        return {
            "version": self.version,
            "edition": edition,
            "releaseDate": self.published_at,
            "releaseNotes": self.note,
            "path": path,
            "sha512": file["sha512"],
            "files": [{"url": path, **file}],
        }


class Catalog(DshContract):
    source: Source | None = None
    auto_check: bool = False
    revision: str = "0"
    releases: list[Release] = Field(default_factory=list)

    def require_revision(self, revision: str):
        if self.revision != revision:
            conflict("更新策略已变化。请刷新后重新确认")

    def pending_publish(self, tenant, release_id, request):
        self.require_revision(request.revision)
        if self.source != "local":
            conflict("请先切换到内网更新再发布")
        draft = self.find(tenant, release_id)
        current = self.check(tenant, draft.target, draft.version, release_id)
        if (current.id if current else None) != request.previous_id:
            conflict("当前版本已变化。请刷新后重新确认")
        return draft, current

    def owned(self, tenant):
        return [r for r in self.releases if r.tenant_id == str(tenant)]

    def available(self, tenant, target):
        if self.source != "local":
            raise DshUpdateMissingError()
        return [r for r in self.owned(tenant) if r.target == target and r.status != "draft"]

    def find(self, tenant, release_id):
        for r in self.owned(tenant):
            if r.id == release_id and r.status == "draft":
                return r
        raise DshUpdateMissingError()

    def check(self, tenant, target, version, release_id=None):
        current = None
        for r in self.owned(tenant):
            if r.target != target:
                continue
            if r.id != release_id and r.version == version:
                conflict(f"版本 {version} 已存在")
            if r.status == "published":
                current = r
                if tuple(map(int, version.split("."))) <= tuple(map(int, r.version.split("."))):
                    conflict(f"版本必须高于当前版本 {r.version}")
        return current


def conflict(message):
    error = DshOperationConflictError()
    error.Msg = message
    raise error


async def storage_call(fn, *args):
    try:
        return await to_thread.run_sync(fn, *args)
    except Exception as exc:
        logger.exception("Desktop release storage operation failed")
        raise DshUpdateUnavailableError() from exc


class UpdateService:
    def __init__(self):
        self.edition = os.getenv("BISHENG_UPDATE_EDITION", "standard")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", self.edition):
            raise RuntimeError("Invalid BISHENG_UPDATE_EDITION")

    def repository(self, tenant):
        return DshSettingsRepository(f"dsh_updates_{int(tenant)}_{self.edition}")

    def prefix(self, release):
        return f"{release.tenant_id}/{self.edition}/{release.id}/"

    async def read(self, tenant):
        value = await self.repository(tenant).read()
        return Catalog.model_validate_json(value) if value is not None else Catalog()

    @asynccontextmanager
    async def edit(self, tenant):
        async with self.repository(tenant).locked(Catalog().model_dump_json()) as row:
            catalog = Catalog.model_validate_json(row.value)
            yield catalog
            row.value = catalog.model_dump_json()

    def summary(self, catalog, tenant):
        return {
            "source": catalog.source,
            "revision": catalog.revision,
            "auto_check": catalog.auto_check,
            "update_edition": self.edition,
            "releases": [r.summary() for r in catalog.owned(tenant)],
        }

    async def configure(self, tenant, policy):
        async with self.edit(tenant) as catalog:
            catalog.require_revision(policy.revision)
            if (catalog.source, catalog.auto_check) != (policy.source, policy.auto_check):
                catalog.revision = uuid4().hex
            catalog.source, catalog.auto_check = policy.source, policy.auto_check
        return catalog

    async def browser(self, tenant=None):
        if tenant is None:
            return {"download_url": None}
        catalog = await self.read(tenant)
        if catalog.source is None:
            # Only standard installations may inherit the legacy public download link.
            return {} if self.edition == "standard" else {"download_url": None}
        targets = TARGETS if self.edition == "standard" else ()
        if catalog.source == "local":
            targets = sorted({r.target for r in catalog.owned(tenant) if r.status == "published"})
        return {
            "update_source": catalog.source,
            "update_edition": self.edition,
            "update_targets": [{"platform": p, "arch": a} for p, a in targets],
            "download_url": None,
        }

    async def upload(self, tenant, file: BinaryIO, name: str, size: int, note: str):
        if not size or size > MAX_SIZE or len(note) > 500:
            raise DshInvalidRequestError()
        if not name.lower().endswith(".zip") or "/" in name or "\\" in name or len(name) > 255 or not note.strip():
            raise DshInvalidRequestError()
        with TemporaryDirectory() as temp:
            dest = Path(temp)
            try:
                info = await to_thread.run_sync(extract_release, file, dest, self.edition)
            except ValueError as exc:
                error = DshInvalidRequestError()
                error.Msg = str(exc)
                raise error from exc
            info.pop("sha512", None)
            info.update(name=name, size=size)
            target = info["platform"], info["arch"]
            if target not in TARGETS:
                raise DshInvalidRequestError()
            (await self.read(tenant)).check(tenant, target, info["version"])
            info["note"] = note.strip()
            release = Release(
                **info, files={}, id=uuid4().hex, tenant_id=str(tenant), created_at=datetime.now(UTC).isoformat()
            )
            prefix = self.prefix(release)
            names = {release.installer, release.upgrade, release.manifest}
            if release.blockmap:
                names.add(release.blockmap)
            worker = asyncio.create_task(storage_call(lambda: UpdateStorage(create=True).upload(prefix, dest, names)))
            inserted = False
            try:
                release.files = await asyncio.shield(worker)
                async with self.edit(tenant) as catalog:
                    catalog.check(tenant, target, release.version)
                    catalog.releases.insert(0, release)
                    inserted = True
            except (Exception, asyncio.CancelledError):
                with CancelScope(shield=True):
                    # Task.cancel() cannot stop a thread. Keep its input files until the last PUT finishes.
                    while not worker.done():
                        try:
                            await asyncio.wait({worker})
                        except asyncio.CancelledError:
                            continue
                    # The storage layer already compensates its own partial writes.
                    if not worker.cancelled() and worker.exception() is None:
                        release.files = worker.result()
                        await self._cleanup_failed_upload(tenant, release, inserted)
                raise
            return release.summary()

    async def _cleanup_failed_upload(self, tenant, release, inserted):
        prefix = self.prefix(release)
        try:
            if inserted:
                # A lost COMMIT reply is ambiguous. Wait for the writer in a fresh transaction.
                value = await self.repository(tenant).read(for_update=True)
                if value is not None:
                    catalog = Catalog.model_validate_json(value)
                    if any(r.id == release.id for r in catalog.owned(tenant)):
                        return
            await to_thread.run_sync(lambda: UpdateStorage().remove(prefix, release.files))
        except Exception:
            # Preserve the original upload error and retain objects if ownership cannot be established.
            logger.exception("Reconcile desktop upload against the catalog before cleanup prefix={}", prefix)

    async def delete(self, tenant, release_id):
        async with self.edit(tenant) as catalog:
            draft = catalog.find(tenant, release_id)
            catalog.releases.remove(draft)
        await storage_call(lambda: UpdateStorage().remove(self.prefix(draft), draft.files))

    async def publish(self, tenant, release_id, request: PublishRequest):
        snapshot, _ = (await self.read(tenant)).pending_publish(tenant, release_id, request)

        def verify():
            storage = UpdateStorage()
            for name, metadata in snapshot.files.items():
                storage.verify(self.prefix(snapshot) + name, metadata)

        await storage_call(verify)
        async with self.edit(tenant) as catalog:
            # Verification can take minutes. Recheck all preconditions under the database lock.
            draft, current = catalog.pending_publish(tenant, release_id, request)
            if current:
                current.status = "history"
            draft.status = "published"
            draft.published_at = datetime.now(UTC).isoformat()
        return draft.summary()

    async def open_download(self, release, filename):
        if filename not in release.files:
            raise DshUpdateMissingError()

        def open_stream():
            chunks = UpdateStorage().verified_chunks(self.prefix(release) + filename, release.files[filename])
            # Fail missing/unreadable objects before sending HTTP 200.
            return next(chunks), chunks

        return await storage_call(open_stream)
