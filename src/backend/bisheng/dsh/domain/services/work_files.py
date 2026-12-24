"""Personal Work files. Object transfers never hold a database lock."""

import asyncio
import hashlib
import json
import secrets
import time
from tempfile import SpooledTemporaryFile
from uuid import uuid4

from fastapi import HTTPException
from loguru import logger

from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.dsh.domain.schemas.work_files import Source, Upload

RESERVATION_SECONDS = 300
TRANSFER_SECONDS = 86400
COPY_RECHECK_SECONDS = 3600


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
        "source_version": version.source_version,
        "session_id": file.session_id,
        "desktop_id": file.desktop_id,
        "version_id": version.version_id,
        "filename": version.filename,
        "size": version.size,
        "sha256": version.sha256,
        "expires_at": str(file.expires_at),
    }


# Only these codes cross the desktop trust boundary. Never persist arbitrary RPC text.
MOBILE_FAILURES = {
    "not_found": 404,
    "offline": 503,
    "timeout": 504,
    "busy": 429,
    "source_changed": 409,
    "version_conflict": 409,
    "source_unavailable": 404,
    "permission_denied": 403,
    "personal_quota": 413,
    "tenant_quota": 413,
    "file_too_large": 413,
    "unavailable": 503,
}


def relay_failure(response):
    if response is None:
        return "unavailable"
    if response.status in (401, 403):
        return "permission_denied"
    body = response.body
    if isinstance(body, str) and len(body) <= 1024:
        try:
            body = json.loads(body)
        except (ValueError, RecursionError):
            return "unavailable"
    code = body.get("error") if isinstance(body, dict) else None
    return code if isinstance(code, str) and code in MOBILE_FAILURES else "unavailable"


def mobile_result(result):
    if result["status"] == "failed":
        code = result.get("code", "unavailable")
        raise HTTPException(MOBILE_FAILURES[code], {"error": "Work file request failed", "code": code})
    return result


def receipt(task, *, now=None):
    # An accepted approval request is committed on the wire, but still needs polling.
    status = "committed" if task.state == "approving" else task.state
    # Project expiry without consuming the cleanup job that owns the version and quota.
    if (
        task.action == "upload"
        and status in ("waiting", "reserved", "writing")
        and now is not None
        and task.deadline <= now
    ):
        status = "expired"
    result = {"task_id": task.task_id, "status": status}
    if status == "failed" and task.action == "upload" and task.result in MOBILE_FAILURES:
        result["code"] = task.result
    if status == "committed":
        result.update(json.loads(task.result))
        result.pop("_approval_id", None)
    if status in ("reserved", "writing", "committed") and task.grant_hash and task.upload_hash:
        result["grant_verified"] = True
    return result


def complete(task, data):
    task.state = "approving" if data.get("pending_approval") else "committed"
    task.result = json.dumps(data)
    return receipt(task)


def space_receipt(file):
    return {"file_id": file.id, "processing_status": file.status, "pending_approval": False}


async def refresh_copy(rows, task, now, *, dispatch_failed=False):
    """Reconcile only with a durable receipt, never by matching filenames."""
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileStatus

    data = json.loads(task.result or "{}")
    if task.state == "copying":
        if task.deadline > now:
            return
        # New writers must persist registered_id in the file transaction. Old
        # writers lack this guarantee and cannot be safely retried on a timeout.
        if data.get("attempt") and not data.get("registered_id"):
            task.state, task.target, task.result = "expired", None, None
            return
        task.state = "reconcile"
    if task.state == "reconcile" and data.get("registered_id"):
        ready = data.get("ready") is True
        row = await rows.space_file(
            data["registered_id"], data["space_id"], data["parent_id"], task.user_id, lock=ready
        )
        # Never dispatch a bare reservation or replay an uncertain broker ACK.
        # A completed, authorized copy can be retried in SPACE using the same file.
        if row and ready and row.status == KnowledgeFileStatus.WAITING.value and task.deadline <= now:
            row.status = KnowledgeFileStatus.FAILED.value if dispatch_failed else KnowledgeFileStatus.TIMEOUT.value
        if row and (ready or row.status not in (None, KnowledgeFileStatus.WAITING.value)):
            complete(task, space_receipt(row))
        return
    if not data.get("pending_approval") or task.state not in ("committed", "approving", "finalizing", "reconcile"):
        return

    task.deadline = min(task.deadline, now + COPY_RECHECK_SECONDS)
    # Older single-file receipts encoded -(approval_id * 1000 + 1).
    approval_id = data.get("_approval_id")
    legacy_id = data.get("file_id")
    if approval_id is None and type(legacy_id) is int and legacy_id < 0 and (-legacy_id) % 1000 == 1:
        approval_id = (-legacy_id) // 1000
    if type(approval_id) is not int or not 0 < approval_id < 2**63:
        task.state = "reconcile"
        return
    row = await rows.approval(approval_id, task.user_id)
    if not row or digest(task.file_id, task.version_id, row.space_id, row.parent_folder_id) != task.fingerprint:
        task.state = "reconcile"
    elif row.status == "pending_review":
        task.state = "approving"
    elif row.status in ("rejected", "sensitive_rejected", "withdrawn", "cancelled"):
        task.state, task.target = "rejected", None
    elif row.status == "approved":
        task.state = "finalizing"
    elif row.status == "finalized":
        ids = (row.payload_json or {}).get("finalized_file_ids")
        task.state = "reconcile"
        if isinstance(ids, list) and len(ids) == 1 and type(ids[0]) is int and ids[0] > 0:
            file = await rows.space_file(ids[0], row.space_id, row.parent_folder_id, task.user_id)
            if file:
                complete(task, space_receipt(file))
    else:
        task.state = "reconcile"


class WorkFileService:
    def __init__(self, repo, objects, *, tenant_limit, account=None, clock=time.time):
        self.repo = repo
        self.objects = objects
        self.tenant_limit = tenant_limit
        self.account = account
        self.now = lambda: int(clock())

    def operation(self, request_id):
        return digest(self.repo.tenant_id, self.repo.user_id, request_id)

    async def task(self, task_id):
        async with self.repo.transaction() as rows:
            task = await rows.one(WorkTask, task_id=task_id)
            require(task, 404)
            if task.action != "copy":
                return receipt(task, now=self.now())
        async with self.repo.transaction() as rows:
            task = await rows.one(WorkTask, task_id=task_id, lock=True)
            require(task, 404)
            await refresh_copy(rows, task, self.now())
            return receipt(task)

    async def list_files(self, after, limit):
        async with self.repo.transaction() as rows:
            entries = await rows.visible(self.now(), after, limit + 1)
            return {
                "items": [metadata(*pair) for pair in entries[:limit]],
                "next_cursor": entries[limit - 1][0].file_id if len(entries) > limit else None,
            }

    async def current(self, rows, file_id, version_id=None, *, lock=False):
        file = await rows.one(WorkFile, file_id=file_id, lock=lock)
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
        # A slow signer must not hold a lock while removal or another upload waits.
        async with self.repo.transaction() as rows:
            file, version = await self.current(rows, file_id, version_id)
            now = self.now()
            ttl = min(300, file.expires_at - now)
            require(ttl > 0, 410)
            key = version.object_key
        url = await self.objects.sign(key, ttl)
        # Serialize issuance with replacement/removal. Never expose a stale URL.
        async with self.repo.transaction() as rows:
            file, version = await self.current(rows, file_id, version_id, lock=True)
            require(self.now() < now + ttl and key == version.object_key, 410)
            return {**metadata(file, version), "url": url, "expires_at": str(now + ttl)}

    async def mobile(self, source: Source, relay):
        task_id = self.operation(source.request_id)
        fingerprint = digest(source.model_dump())
        grant = secrets.token_urlsafe(32)
        async with self.repo.transaction(write=True) as rows:
            task = await rows.one(WorkTask, task_id=task_id)
            if task:
                require(task.action == "upload" and task.fingerprint == fingerprint)
                return mobile_result(receipt(task, now=self.now()))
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
            response = await relay(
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
        except TimeoutError:
            failure = "timeout"
        except ConnectionError:
            failure = "unavailable"
        else:
            failure = relay_failure(response)

        async with self.repo.transaction() as rows:
            task = await rows.one(WorkTask, task_id=task_id, lock=True)
            now = self.now()
            if task.state == "waiting" and task.deadline > now:
                task.state, task.result = "failed", failure
            result = receipt(task, now=now)
        # Raise only after committing the failure so retries see the same decision.
        return mobile_result(result)

    async def personal_limit(self):
        from bisheng.role.domain.services.quota_service import QuotaService

        require(
            self.account
            and self.account.tenant_id == self.repo.tenant_id
            and self.account.user_id == self.repo.user_id,
            403,
        )
        return await QuotaService.get_knowledge_space_upload_limit_bytes(self.account, role_only=True)

    async def reserve(self, upload: Upload):
        from bisheng.common.errcode.tenant_quota import TenantStorageQuotaExceededError
        from bisheng.role.domain.repositories.storage import check_storage, lock_storage

        check_upload_limit(upload.size <= 100 * 1024**2, "file_too_large")
        task_id = self.operation(upload.request_id)
        fingerprint = digest(upload.model_dump())
        source = digest(upload.desktop_id, upload.session_id, upload.source_id)
        personal_limit = await self.personal_limit()
        async with self.repo.transaction() as rows:
            chain = await lock_storage(rows.db, self.repo.tenant_id)
            now = self.now()
            await rows.expire_unused(now)
            task = await rows.one(WorkTask, task_id=task_id, lock=True)
            if task and task.upload_hash:
                require(task.upload_hash == fingerprint)
                require(task.state == "committed" or (task.state in ("reserved", "writing") and task.deadline > now))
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
            task.deadline = now + RESERVATION_SECONDS
            task.state = "reserved"
            task.expected_version = upload.expected_version
            file = await rows.one(WorkFile, active_source=source, lock=True)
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
                    current.source_version = upload.source_version
                    task.version_id = current.version_id
                    return complete(task, {"file_id": file.file_id, "version_id": current.version_id})
            total, _, active = await rows.usage(now)
            require(active < 2, 429)
            try:
                violation = await check_storage(rows.db, chain, self.repo.user_id, personal_limit, upload.size, now)
            except TenantStorageQuotaExceededError:
                violation = "tenant_quota"
            if violation:
                check_upload_limit(False, violation)
            # Physical Work prefix safety ceiling remains independent of the member's shared quota.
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
        from bisheng.role.domain.repositories.storage import lock_storage

        async with self.repo.transaction() as rows:
            # The last second of a reservation cannot be released by another quota check mid-claim.
            await lock_storage(rows.db, self.repo.tenant_id)
            task = await rows.one(WorkTask, lock=True, task_id=task_id, action="upload")
            require(task, 404)
            if task.state == "committed":
                return receipt(task)
            require(task.state == "reserved" and task.deadline > self.now())
            version = await rows.one(WorkVersion, version_id=task.version_id, state="reserved")
            require(version)
            task.state = version.state = "writing"
            deadline = task.deadline = self.now() + TRANSFER_SECONDS
            key, size, expected = version.object_key, version.size, version.sha256
        put_started = False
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
                remaining = deadline - self.now()
                require(remaining > 0)
                put_started = True
                async with asyncio.timeout(remaining):
                    await self.objects.put(key, stream, size)
            async with self.repo.transaction() as rows:
                task = await rows.one(WorkTask, lock=True, task_id=task_id)
                now = self.now()
                require(task.state == "writing" and task.deadline > now)
                file = await rows.one(WorkFile, file_id=task.file_id, lock=True)
                require(file.active_source and file.current_version == task.expected_version)
                if file.current_version:
                    _, old = await self.current(rows, file.file_id)
                    old.state, old.delete_after = "garbage", now
                version = await rows.one(WorkVersion, version_id=task.version_id, state="writing")
                require(version)
                file.state = version.state = "ready"
                version.committed_at = now
                file.current_version = version.version_id
                file.expires_at = now + 30 * 86400
                return complete(task, {"file_id": file.file_id, "version_id": version.version_id})
        except BaseException:
            async with self.repo.transaction() as rows:
                task = await rows.one(WorkTask, lock=True, task_id=task_id)
                if task.state == "writing":
                    task.state = "failed"
                    version = await rows.one(WorkVersion, version_id=task.version_id)
                    version.state, version.delete_after = "garbage", self.now()
                elif task.state == "expired" and put_started:
                    # An earlier delete may have missed this write. Its delayed acknowledgement
                    # must not consume the new cleanup request for this immutable key.
                    version = await rows.one(WorkVersion, version_id=task.version_id)
                    version.state, version.delete_after = "late_garbage", self.now()
            raise

    async def retire(self, rows, file, state):
        old = await rows.one(WorkVersion, version_id=file.current_version)
        old.state, old.delete_after = "garbage", self.now()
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
            file, _ = await self.current(rows, file_id, version_id, lock=True)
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
            active = await rows.one(WorkTask, action="copy", target=target, lock=True)
            if active:
                await refresh_copy(rows, active, self.now())
            if previous:
                require(previous.state not in ("rejected", "expired"))
            if active and active.target:
                require(active.state in ("committed", "approving"))
                cached = receipt(active)
                if not cached["pending_approval"]:
                    require(
                        await rows.space_file(cached["file_id"], body.space_id, body.parent_id, active.user_id), 410
                    )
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
            attempt = uuid4().hex
            marker = json.dumps({"attempt": attempt, "space_id": body.space_id, "parent_id": body.parent_id})
            task.result = marker

        registered_id = None

        async def registered(session, ident):
            nonlocal registered_id
            require(await self.repo.register_copy(session, task_id, marker, ident, self.now()))
            registered_id = ident

        async def ready(ident):
            # Called only after the object write and permission projection succeeded.
            async with self.repo.transaction() as rows:
                task = await rows.one(WorkTask, task_id=task_id, lock=True)
                require(owns_attempt(task) and task.deadline > self.now())
                saved = json.loads(task.result)
                require(registered_id == ident == saved.get("registered_id"))
                task.result = json.dumps({**saved, "ready": True})

        def owns_attempt(current):
            return current.state == "copying" and json.loads(current.result or "{}").get("attempt") == attempt

        async def guard():
            await authorize()
            # Registration accepts an immutable staged snapshot. Later guards still
            # validate the destination, but no longer depend on the Work original.
            if registered_id is None:
                async with self.repo.transaction() as rows:
                    await self.current(rows, file_id, body.version_id)

        # The normal space pipeline stages its own object and enforces approval,
        # file type and quota. Never give the caller a raw personal object URL.
        previous_guard = space._upload_execution_guard

        async def check():
            if previous_guard:
                await previous_guard()
            await guard()

        previous_hook = getattr(space, "_upload_registration_hook", None)
        previous_ready = getattr(space, "_upload_ready_hook", None)
        space._upload_registration_hook = registered
        space._upload_ready_hook = ready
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
            async with self.repo.transaction() as rows:
                task = await rows.one(WorkTask, task_id=task_id, lock=True)
                if task.state == "committed":
                    # The worker may already have recovered this exact registration.
                    cached = receipt(task)
                    require(task.target == target and cached.get("file_id") == created.id)
                    return cached
                if task.state == "reconcile":
                    saved = json.loads(task.result or "{}")
                    require(
                        task.target == target
                        and saved.get("attempt") == attempt
                        and saved.get("registered_id") == created.id
                    )
                else:
                    require(owns_attempt(task))
                data = space_receipt(created)
                if getattr(created, "is_pending_approval", False):
                    task.deadline = self.now() + COPY_RECHECK_SECONDS
                    data.update(pending_approval=True, _approval_id=getattr(created, "approval_request_id", None))
                return complete(task, data)
        except BaseException:
            # Retry only before registration or after acknowledged compensation.
            uncertain = submitted and getattr(space, "upload_may_have_written", True)
            async with self.repo.transaction() as rows:
                task = await rows.one(WorkTask, task_id=task_id, lock=True)
                if owns_attempt(task):
                    task.state = "reconcile" if uncertain else "failed"
                    if uncertain and json.loads(task.result).get("ready"):
                        if not getattr(space, "upload_dispatched", False):
                            task.deadline = self.now()
                        await refresh_copy(rows, task, self.now(), dispatch_failed=True)
                    elif uncertain:
                        task.deadline = self.now() + COPY_RECHECK_SECONDS
                    else:
                        task.target = task.result = None
            raise
        finally:
            space._upload_execution_guard = previous_guard
            space._upload_registration_hook = previous_hook
            space._upload_ready_hook = previous_ready


async def clean_tenant(repo, objects, clock=time.time, *, metadata_retention_days=30):
    """Bounded worker-only reclamation. Only acknowledge an actual object delete."""
    async with repo.transaction() as rows:
        now = int(clock())
        files, tasks = await rows.due(now)
        discarded = {file.current_version: file.user_id for file in files}
        for file in files:
            file.state = "expired"
            file.active_source = None
        for task in tasks:
            if task.action == "copy":
                await refresh_copy(rows, task, now)
                if task.state in ("approving", "reconcile", "finalizing"):
                    # Leave room for other overdue tasks even when evidence never arrives.
                    task.deadline = now + COPY_RECHECK_SECONDS
                continue
            if task.version_id:
                discarded[task.version_id] = task.user_id
            task.state = "expired"
        await rows.discard_versions(discarded, now)
        for file in await rows.abandoned_uploads():
            file.state, file.active_source, file.expires_at = "expired", None, now

    failures = []
    slots = asyncio.Semaphore(8)

    async def remove(key):
        async with slots:
            try:
                async with asyncio.timeout(10):
                    await objects.remove(key)
                return True
            except Exception as exc:
                # Never include object keys or provider response bodies in Celery logs.
                failures.append(RuntimeError(type(exc).__name__))
                return False

    started = time.monotonic()
    for _ in range(4):
        async with repo.transaction() as rows:
            garbage = await rows.claim_garbage(int(clock()), limit=100)
        outcomes = await asyncio.gather(*(remove(key) for _, key, _ in garbage))
        succeeded = {}
        for (version_id, _, expected_state), deleted in zip(garbage, outcomes, strict=True):
            if deleted:
                succeeded.setdefault(expected_state, []).append(version_id)
        if succeeded:
            async with repo.transaction() as rows:
                for state, versions in succeeded.items():
                    await rows.acknowledge_deletes(state, versions, int(clock()))
        if len(garbage) < 100 or time.monotonic() - started > 120:
            break

    async with repo.transaction() as rows:
        await rows.prune_metadata(now - metadata_retention_days * 86400, limit=400)
    if failures:
        logger.warning("Work cleanup deferred {} objects in tenant {}", len(failures), repo.tenant_id)
        raise ExceptionGroup("Work file cleanup incomplete", failures)
