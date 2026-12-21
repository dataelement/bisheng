"""Personal Work files. Object transfers never hold a database lock."""

import asyncio
import hashlib
import json
import secrets
import time
from tempfile import SpooledTemporaryFile
from uuid import uuid4

from fastapi import HTTPException

from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Source, Upload


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def check_upload_limit(allowed: bool, code: str):
    if not allowed:
        # Both the platform envelope and the standalone router preserve this code.
        raise HTTPException(413, {"error": "Work file upload limit exceeded", "code": code})


def require(condition, status=409):
    if not condition:
        raise HTTPException(status, "Work file operation unavailable")


def metadata(file, version):
    return {
        "file_id": file.file_id,
        "source_id": file.source_id,
        "session_id": file.session_id,
        "desktop_id": file.desktop_id,
        "version_id": version.version_id,
        "filename": version.filename,
        "size": version.size,
        "sha256": version.sha256,
        "expires_at": str(file.expires_at),
    }


def receipt(task):
    result = {"task_id": task.task_id, "status": task.state}
    if task.state == "committed":
        result.update(json.loads(task.result))
    if task.grant_hash and task.upload_hash:
        result["grant_verified"] = True
    return result


def complete(task, data):
    task.state = "committed"
    task.result = json.dumps(data)
    return receipt(task)


class WorkFileService:
    def __init__(self, repo, objects, *, tenant_limit, clock=time.time):
        self.repo = repo
        self.objects = objects
        self.tenant_limit = tenant_limit
        self.now = lambda: int(clock())

    def operation(self, request_id):
        return digest(self.repo.tenant_id, self.repo.user_id, request_id)

    async def task(self, task_id):
        async with self.repo.transaction() as rows:
            task = await rows.one(WorkTask, task_id=task_id)
            require(task, 404)
            return receipt(task)

    async def list_files(self, after, limit):
        async with self.repo.transaction() as rows:
            entries = await rows.visible(self.now(), after, limit + 1)
            return {
                "items": [metadata(*pair) for pair in entries[:limit]],
                "next_cursor": entries[limit - 1][0].file_id if len(entries) > limit else None,
            }

    async def current(self, rows, file_id, version_id=None):
        file = await rows.one(WorkFile, file_id=file_id)
        require(file, 404)
        require(file.state == "ready" and file.expires_at > self.now(), 410)
        require(version_id is None or file.current_version == version_id)
        version = await rows.one(WorkVersion, file_id=file_id, version_id=file.current_version)
        require(version and version.state == "ready", 410)
        return file, version

    async def detail(self, file_id):
        async with self.repo.transaction() as rows:
            return metadata(*await self.current(rows, file_id))

    async def download(self, file_id, version_id):
        # Serialize issuance with removal and replacement. A URL is never logged or persisted.
        async with self.repo.transaction(write=True) as rows:
            file, version = await self.current(rows, file_id, version_id)
            now = self.now()
            ttl = min(300, file.expires_at - now)
            require(ttl > 0, 410)
            url = await self.objects.sign(version.object_key, ttl)
            return {**metadata(file, version), "url": url, "expires_at": str(now + ttl)}

    async def mobile(self, source: Source, relay):
        task_id = self.operation(source.request_id)
        fingerprint = digest(source.model_dump())
        grant = secrets.token_urlsafe(32)
        async with self.repo.transaction(write=True) as rows:
            task = await rows.one(WorkTask, task_id=task_id)
            if task:
                require(task.action == "upload" and task.fingerprint == fingerprint)
                return receipt(task)
            rows.add(
                WorkTask,
                task_id=task_id,
                action="upload",
                state="waiting",
                deadline=self.now() + 60,
                fingerprint=fingerprint,
                grant_hash=digest(grant),
            )
        # Do not trust an RPC acknowledgement as a completed transfer.
        try:
            await relay(
                source.desktop_id,
                {
                    "method": "work.requestUpload",
                    "payload": {
                        "sourceId": source.source_id,
                        "sessionId": source.session_id,
                        "sourceVersion": source.source_version,
                        "requestId": source.request_id,
                        "expectedVersion": source.expected_version,
                        "confirmed": True,
                        "grant": grant,
                    },
                },
            )
        finally:
            async with self.repo.transaction(write=True) as rows:
                task = await rows.one(WorkTask, task_id=task_id)
                if task.state == "waiting":
                    task.state = "failed"
                result = receipt(task)
        require(result["status"] != "failed", 503)
        return result

    async def reserve(self, upload: Upload):
        check_upload_limit(upload.size <= 100 * 1024**2, "file_too_large")
        task_id = self.operation(upload.request_id)
        fingerprint = digest(upload.model_dump())
        source = digest(upload.desktop_id, upload.session_id, upload.source_id)
        async with self.repo.transaction(write=True) as rows:
            now = self.now()
            task = await rows.one(WorkTask, task_id=task_id)
            if task and task.upload_hash:
                require(task.upload_hash == fingerprint)
                require(task.state in ("reserved", "writing", "committed"))
                return receipt(task)
            if task:
                require(
                    task.state == "waiting"
                    and task.deadline > now
                    and task.action == "upload"
                    and upload.grant
                    and task.grant_hash == digest(upload.grant)
                    and task.fingerprint == digest(upload.model_dump(include=set(Source.model_fields))),
                    403,
                )
            else:
                require(upload.grant is None, 403)
                task = rows.add(WorkTask, task_id=task_id, action="upload", fingerprint=fingerprint)
            task.upload_hash = fingerprint
            task.deadline = now + 86400
            task.state = "reserved"
            task.expected_version = upload.expected_version
            file = await rows.one(WorkFile, active_source=source)
            if file and file.state == "ready" and file.expires_at <= now:
                await self.retire(rows, file, "expired")
                file = None
            if not file:
                require(upload.expected_version is None)
                file = rows.add(
                    WorkFile,
                    file_id=uuid4().hex,
                    active_source=source,
                    desktop_id=upload.desktop_id,
                    source_id=upload.source_id,
                    session_id=upload.session_id,
                )
            require(file.current_version == upload.expected_version)
            task.file_id = file.file_id
            if file.current_version:
                _, current = await self.current(rows, file.file_id)
                if current.sha256 == upload.sha256 and current.size == upload.size:
                    task.version_id = current.version_id
                    return complete(task, {"file_id": file.file_id, "version_id": current.version_id})
            total, personal, active = await rows.usage()
            require(active < 2, 429)
            check_upload_limit(personal + upload.size <= 1024**3, "personal_quota")
            check_upload_limit(total + upload.size <= self.tenant_limit, "tenant_quota")
            task.version_id = uuid4().hex
            rows.add(
                WorkVersion,
                version_id=task.version_id,
                file_id=file.file_id,
                created_at=now,
                filename=upload.filename,
                size=upload.size,
                sha256=upload.sha256,
                source_version=upload.source_version,
            )
            return receipt(task)

    async def content(self, task_id, chunks):
        async with self.repo.transaction(write=True) as rows:
            task = await rows.one(WorkTask, task_id=task_id, action="upload")
            require(task, 404)
            if task.state == "committed":
                return receipt(task)
            require(task.state == "reserved" and task.deadline > self.now())
            version = await rows.one(WorkVersion, version_id=task.version_id, state="reserved")
            require(version)
            task.state = version.state = "writing"
            key, size, expected = version.object_key, version.size, version.sha256
        try:
            with SpooledTemporaryFile(max_size=1024**2) as stream:
                sha = hashlib.sha256()
                received = 0
                async for chunk in chunks:
                    received += len(chunk)
                    require(received <= size, 413)
                    sha.update(chunk)
                    await asyncio.to_thread(stream.write, chunk)
                require(received == size and sha.hexdigest() == expected, 422)
                stream.seek(0)
                await self.objects.put(key, stream, size)
            async with self.repo.transaction(write=True) as rows:
                task = await rows.one(WorkTask, task_id=task_id)
                now = self.now()
                require(task.state == "writing" and task.deadline > now)
                file = await rows.one(WorkFile, file_id=task.file_id)
                require(file.active_source and file.current_version == task.expected_version)
                if file.current_version:
                    _, old = await self.current(rows, file.file_id)
                    old.state = "garbage"
                version = await rows.one(WorkVersion, version_id=task.version_id, state="writing")
                require(version)
                file.state = version.state = "ready"
                version.committed_at = now
                file.current_version = version.version_id
                file.expires_at = now + 30 * 86400
                return complete(task, {"file_id": file.file_id, "version_id": version.version_id})
        except BaseException:
            async with self.repo.transaction(write=True) as rows:
                task = await rows.one(WorkTask, task_id=task_id)
                if task.state == "writing":
                    task.state = "failed"
                    version = await rows.one(WorkVersion, version_id=task.version_id)
                    version.state = "garbage"
            raise

    async def retire(self, rows, file, state):
        old = await rows.one(WorkVersion, version_id=file.current_version)
        old.state = "garbage"
        file.state = state
        file.active_source = None

    async def remove(self, file_id, version_id, request_id):
        task_id = self.operation(request_id)
        fingerprint = digest("remove", file_id, version_id)
        async with self.repo.transaction(write=True) as rows:
            task = await rows.one(WorkTask, task_id=task_id)
            if task:
                require(task.fingerprint == fingerprint)
                return receipt(task)
            file, _ = await self.current(rows, file_id, version_id)
            await self.retire(rows, file, "removed")
            task = rows.add(WorkTask, task_id=task_id, fingerprint=fingerprint, action="remove", deadline=self.now())
            return complete(task, {"removed_at": str(self.now())})

    async def copy(self, file_id, body, space):
        from bisheng.knowledge.domain.services.preview_source_service import PreviewSource

        async def authorize():
            await space._require_container_read_permission(body.space_id, body.parent_id)
            await space._require_action(
                "folder" if body.parent_id else "knowledge_space", body.parent_id or body.space_id, "upload_file"
            )

        await authorize()
        target = digest(file_id, body.version_id, body.space_id, body.parent_id)
        task_id = self.operation(body.request_id)
        async with self.repo.transaction(write=True) as rows:
            _, version = await self.current(rows, file_id, body.version_id)
            previous = await rows.one(WorkTask, task_id=task_id)
            if previous:
                require(previous.action == "copy" and previous.fingerprint == target)
            active = await rows.one(WorkTask, action="copy", target=target)
            if active:
                require(active.state == "committed")
                cached = receipt(active)
                if not cached["pending_approval"]:
                    require(await rows.space_file_exists(cached["file_id"], body.space_id, body.parent_id), 410)
                return cached
            key, name = version.object_key, version.filename
            if previous:
                require(previous.state == "failed")
            task = previous or rows.add(
                WorkTask,
                task_id=task_id,
                action="copy",
                fingerprint=target,
                file_id=file_id,
                version_id=body.version_id,
            )
            task.target = target
            task.state = "copying"
            task.deadline = self.now() + 86400

        async def guard():
            await authorize()
            async with self.repo.transaction() as rows:
                await self.current(rows, file_id, body.version_id)

        # The normal space pipeline stages its own object and enforces approval,
        # file type and quota. Never give the caller a raw personal object URL.
        previous_guard = space._upload_execution_guard

        async def check():
            if previous_guard:
                await previous_guard()
            await guard()

        space._upload_execution_guard = check
        submitted = False
        try:
            await check()
            submitted = True
            records = await space.add_file(
                knowledge_id=body.space_id,
                parent_id=body.parent_id,
                file_path=[name],
                trusted_sources=[PreviewSource(self.objects.bucket, key, name, "", "")],
                skip_dedup=True,
            )
            require(len(records) == 1 and records[0].id, 502)
            created = records[0]
            async with self.repo.transaction(write=True) as rows:
                task = await rows.one(WorkTask, task_id=task_id)
                return complete(
                    task,
                    {
                        "file_id": created.id,
                        "processing_status": created.status,
                        # Ordinary KnowledgeFile rows lack the approval-only response field.
                        "pending_approval": getattr(created, "is_pending_approval", False),
                    },
                )
        except BaseException:
            # Retry only before registration or after acknowledged compensation.
            uncertain = submitted and getattr(space, "upload_may_have_written", True)
            async with self.repo.transaction(write=True) as rows:
                task = await rows.one(WorkTask, task_id=task_id)
                if task.state == "copying":
                    task.state = "reconcile" if uncertain else "failed"
                    if not uncertain:
                        task.target = None
            raise
        finally:
            space._upload_execution_guard = previous_guard


async def clean_tenant(repo, objects, clock=time.time):
    """Bounded worker-only reclamation. Only acknowledge an actual object delete."""
    async with repo.transaction(write=True) as rows:
        files, tasks = await rows.due(int(clock()))
        for file in files:
            await rows.discard(file.user_id, file.current_version)
            file.state = "expired"
            file.active_source = None
        for task in tasks:
            if task.version_id:
                await rows.discard(task.user_id, task.version_id)
            task.state = "expired"
        garbage = await rows.garbage()
    failures = []
    for owner, version_id, key in garbage:
        try:
            await objects.remove(key)
            async with WorkFiles(repo.tenant_id, owner, repo.sessions).transaction(write=True) as rows:
                version = await rows.one(WorkVersion, version_id=version_id, state="garbage")
                if version:
                    version.state = "deleted"
        except Exception as exc:
            # Keep its quota charged and retry on the next sweep. Finish the other deletions first.
            failures.append(exc)
    if failures:
        raise ExceptionGroup("Work file cleanup incomplete", failures)
