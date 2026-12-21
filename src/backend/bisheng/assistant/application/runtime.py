"""Authorized runtime context, upload and file ports for transport adapters."""

import asyncio
import mimetypes
from contextlib import nullcontext
from datetime import UTC, timedelta
from hashlib import sha256
from threading import Lock
from urllib.parse import quote
from uuid import uuid4

import jwt

from bisheng.assistant.domain.repositories.assistant_repository import AssistantRepository
from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest, ContextReceipt, RunContext
from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.chat_session.domain.services.session_read_authorization import require_session_read
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.assistant import AssistantWorkspaceUnavailableError
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.permission.application.business_authorization import require_business_action


class InvalidFileRange(ValueError):
    def __init__(self, size):
        super().__init__("Invalid byte range")
        self.size = size


class AssistantRuntimeApplication:
    def __init__(self, *, workspace=None, signing_key=None, maximum_bytes=None):
        self.workspace = workspace or WorkspaceService()
        self.repository = self.workspace.repository
        self._signing_key, self.maximum_bytes = signing_key, maximum_bytes

    @property
    def signing_key(self):
        if self._signing_key is None:
            from bisheng.user.domain.services.jwt_secret import resolve_jwt_secret

            self._signing_key = resolve_jwt_secret()
        return self._signing_key

    async def _target(self, request, actor, *, public=False):
        if bool(request.assistant_id) == bool(request.workflow_id):
            raise AssistantWorkspaceUnavailableError()
        async with self.workspace.sessions() as session:
            if request.workflow_id:
                from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

                row = await WorkflowVersionRepository.aget_root(session, request.workflow_id, get_current_tenant_id())
                kind = "workflow"
                if not request.node_id:
                    raise AssistantWorkspaceUnavailableError()
            else:
                row = await AssistantRepository().aget(session, request.assistant_id)
                kind = "assistant"
            if row is None or row.is_delete:
                raise AssistantWorkspaceUnavailableError()
            if public:
                from bisheng.public_endpoints.application.access_context import get_current_public_api_principal

                principal = get_current_public_api_principal()
                if (
                    principal is None
                    or principal.resource_type != kind
                    or principal.resource_id != row.id
                    or principal.tenant_id != row.tenant_id
                ):
                    raise AssistantWorkspaceUnavailableError()
            else:
                await require_business_action(
                    actor, resource_type=kind, resource_id=row.id, action="edit" if request.debug else "visible"
                )
            return row

    @staticmethod
    def subject(actor):
        if not isinstance(actor, UserPayload):
            raise AssistantWorkspaceUnavailableError()
        return SessionSubject.natural_person(tenant_id=get_current_tenant_id(), user_id=actor.user_id)

    @staticmethod
    def _nonce_key(nonce):
        if not isinstance(nonce, str) or not nonce or len(nonce) > 256:
            raise AssistantWorkspaceUnavailableError()
        return sha256(nonce.encode()).hexdigest()

    async def create_context(self, request, actor, *, public_subject=None, guest_nonce=None):
        target = await self._target(request, actor, public=public_subject is not None)
        if public_subject is not None and request.debug:
            raise AssistantWorkspaceUnavailableError()
        subject = public_subject or self.subject(actor)
        external = self._nonce_key(guest_nonce) if public_subject is not None else ""
        workflow = bool(request.workflow_id)
        chat_id = request.chat_id
        if chat_id:
            async with self.workspace.sessions() as session:
                if not await self.repository.aparent_exists(session, chat_id):
                    chat_id = None
        channel = (
            ("workflow_debug" if workflow else "assistant_debug")
            if request.debug
            else (
                "workflow_chat"
                if workflow
                else "assistant_public_chat"
                if public_subject is not None
                else "assistant_chat"
            )
        )
        context = RunContext(
            source_channel=channel,
            execution_tenant_id=get_current_tenant_id(),
            source_tenant_id=target.tenant_id,
            subject=subject,
            app_id=target.id,
            chat_id=chat_id,
            node_id=request.node_id,
            context_id=uuid4().hex,
            debug_owner_id=actor.user_id if request.debug else None,
            external_subject_key=external,
        )
        row = await self.workspace.prepare_context(context)
        expires = self.workspace.clock() + timedelta(minutes=30)
        receipt = None
        if public_subject is not None:
            receipt = jwt.encode(
                {
                    "purpose": "assistant-upload",
                    "context_id": row.id,
                    "tenant_id": row.tenant_id,
                    "app_id": row.owner_id,
                    "nonce": external,
                    "exp": int(expires.replace(tzinfo=UTC).timestamp()),
                },
                self.signing_key,
                algorithm="HS256",
            )
        return ContextReceipt(
            context_id=row.id, expires_at=expires.replace(tzinfo=UTC).isoformat(), upload_receipt=receipt
        )

    async def verify_guest(self, context_id, receipt, nonce, subject):
        try:
            data = jwt.decode(
                receipt,
                self.signing_key,
                algorithms=["HS256"],
                options={"require": ["exp", "purpose", "context_id", "tenant_id", "app_id", "nonce"]},
            )
        except jwt.PyJWTError as exc:
            raise AssistantWorkspaceUnavailableError() from exc
        if (
            data.get("purpose") != "assistant-upload"
            or data.get("context_id") != context_id
            or data.get("tenant_id") != subject.tenant_id
            or data.get("app_id") != subject.resource_id
            or data.get("nonce") != self._nonce_key(nonce)
        ):
            raise AssistantWorkspaceUnavailableError()
        return await self._context(context_id, None, public_subject=subject, guest_nonce=nonce)

    def _assert_open(self, row):
        now = self.workspace.clock()
        if row is None or row.state != "open" or row.mode == "ephemeral":
            raise AssistantWorkspaceUnavailableError()
        if row.mode == "debug" and now - row.last_seen_at >= timedelta(seconds=120):
            raise AssistantWorkspaceUnavailableError()
        if row.mode == "persistent" and not row.chat_id and now - row.last_seen_at >= timedelta(minutes=30):
            raise AssistantWorkspaceUnavailableError()

    async def _context(self, context_id, actor, *, public_subject=None, guest_nonce=None):
        async with self.workspace.sessions() as session:
            row = await self.repository.aget_workspace(session, context_id)
            self._assert_open(row)
            subject = public_subject or self.subject(actor)
            external = self._nonce_key(guest_nonce) if public_subject is not None else ""
            if (
                row.subject_type != subject.subject_type
                or row.subject_id != subject.subject_id
                or row.external_subject_key != external
                or (row.mode == "debug" and row.debug_owner_id != actor.user_id)
            ):
                raise AssistantWorkspaceUnavailableError()
            if public_subject is not None and (row.owner_type != "assistant" or row.owner_id != subject.resource_id):
                raise AssistantWorkspaceUnavailableError()
            await self.repository.alock_parent(session, row)
            session.expunge(row)
            return row

    @staticmethod
    def _context_from_row(row, *, source_tenant_id, subject):
        workflow = row.owner_type == "workflow"
        channel = (
            ("workflow_debug" if workflow else "assistant_debug")
            if row.mode == "debug"
            else (
                "workflow_chat"
                if workflow
                else "assistant_public_chat"
                if subject.subject_type == "public_v3"
                else "assistant_chat"
            )
        )
        return RunContext(
            source_channel=channel,
            execution_tenant_id=row.tenant_id,
            source_tenant_id=source_tenant_id,
            subject=subject,
            app_id=row.owner_id,
            chat_id=row.chat_id,
            node_id=row.node_id,
            context_id=row.id,
            debug_owner_id=row.debug_owner_id,
            external_subject_key=row.external_subject_key,
        )

    async def touch(self, context_id, actor, *, public_subject=None, guest_nonce=None):
        row = await self._context(context_id, actor, public_subject=public_subject, guest_nonce=guest_nonce)
        await self._target(
            ContextCreateRequest(
                assistant_id=row.owner_id if row.owner_type == "assistant" else None,
                workflow_id=row.owner_id if row.owner_type == "workflow" else None,
                node_id=row.node_id,
                debug=row.mode == "debug",
            ),
            actor,
            public=public_subject is not None,
        )
        async with self.workspace.sessions() as session, session.begin():
            await self.repository.atouch(session, row.id, self.workspace.clock())
        return {"context_id": row.id}

    async def close_chat(self, chat_id):
        await self.workspace.close_chat(chat_id)

    async def maintain_tenant(self, tenant_id):
        self.repository.tenant(tenant_id)
        return await self.workspace.maintain_tenant()

    async def maintenance_tenants(self, *, after=0):
        from bisheng.assistant.domain.repositories.runtime_maintenance_repository import RuntimeMaintenanceRepository

        async with self.workspace.sessions() as session:
            return await RuntimeMaintenanceRepository().atenant_ids(session, after=after)

    async def close_context(self, context_id, actor, *, public_subject=None, guest_nonce=None):
        row = await self._context(context_id, actor, public_subject=public_subject, guest_nonce=guest_nonce)
        if row.mode == "persistent" and row.chat_id:
            raise AssistantWorkspaceUnavailableError()
        await self.workspace.close(row.id)

    async def upload(self, context_id, filename, data, actor, *, public_subject=None, guest_nonce=None):
        row = await self._context(context_id, actor, public_subject=public_subject, guest_nonce=guest_nonce)
        from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest

        target = await self._target(
            ContextCreateRequest(
                assistant_id=row.owner_id if row.owner_type == "assistant" else None,
                workflow_id=row.owner_id if row.owner_type == "workflow" else None,
                node_id=row.node_id,
                debug=row.mode == "debug",
            ),
            actor,
            public=public_subject is not None,
        )
        context = self._context_from_row(
            row, source_tenant_id=target.tenant_id, subject=public_subject or self.subject(actor)
        )
        run = await self.workspace.begin(context)
        backend = None

        async def renew():
            while True:
                await asyncio.sleep(30)
                await self.workspace.renew(run)

        renewal = asyncio.create_task(renew())
        try:
            backend = await self.workspace.backend(run)
            maximum = (
                self.maximum_bytes
                if self.maximum_bytes is not None
                else await AttachmentService.current_maximum_bytes()
            )
            metadata = await asyncio.to_thread(
                AttachmentService(backend, maximum_bytes=maximum).add_bytes, filename, data
            )
            if renewal.done():
                await renewal
            published = await self.workspace.publish(run, backend)
            result = self._metadata(
                next(item for item in published if item.relative_path == metadata["workspace_path"])
            )
            result["attachment_id"] = metadata["file_id"]
            return result
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            await self.workspace.finish(run)
            if backend is not None:
                backend.cleanup()

    @staticmethod
    def _metadata(file):
        return {
            "file_id": file.id,
            "file_name": file.filename,
            "file_url": f"/api/v1/assistant/runtime/files/{file.id}",
            "content_hash": file.content_hash,
            "size": file.size,
            "warning": file.warning,
        }

    async def _authorize_file(self, session, file_id, actor, *, open_subject=None, workflow_id=None):
        file = await self.repository.aget_file(session, file_id)
        if file is None:
            raise AssistantWorkspaceUnavailableError()
        row = await self.repository.aget_workspace(session, file.workspace_id)
        self._assert_open(row)
        parent = await self.repository.alock_parent(session, row)
        row = await self.repository.aget_workspace(session, row.id, lock=True)
        self._assert_open(row)
        file = await self.repository.aget_file(session, file_id)
        if open_subject is not None:
            if (
                row.mode != "persistent"
                or row.owner_type != "workflow"
                or row.owner_id != workflow_id
                or parent is None
                or not open_subject.matches(parent)
            ):
                raise AssistantWorkspaceUnavailableError()
        else:
            from bisheng.open_api.application.access_context import get_current_open_api_principal
            from bisheng.public_endpoints.application.access_context import get_current_public_api_principal

            if (
                get_current_open_api_principal() is not None
                or get_current_public_api_principal() is not None
                or not isinstance(actor, UserPayload)
            ):
                raise AssistantWorkspaceUnavailableError()
            if row.mode == "debug":
                if row.debug_owner_id != actor.user_id or row.subject_type != "user" or row.subject_id != actor.user_id:
                    raise AssistantWorkspaceUnavailableError()
                await self._target(
                    ContextCreateRequest(
                        assistant_id=row.owner_id if row.owner_type == "assistant" else None,
                        workflow_id=row.owner_id if row.owner_type == "workflow" else None,
                        node_id=row.node_id,
                        debug=True,
                    ),
                    actor,
                )
            elif parent is not None:
                try:
                    await require_session_read(parent, actor)
                except BaseErrorCode as exc:
                    raise AssistantWorkspaceUnavailableError() from exc
            elif row.subject_type != "user" or row.subject_id != actor.user_id:
                raise AssistantWorkspaceUnavailableError()
            else:
                await self._target(
                    ContextCreateRequest(
                        assistant_id=row.owner_id if row.owner_type == "assistant" else None,
                        workflow_id=row.owner_id if row.owner_type == "workflow" else None,
                        node_id=row.node_id,
                    ),
                    actor,
                )
        return file

    async def file_metadata(self, file_id, actor):
        async with self.workspace.sessions() as session, session.begin():
            file = await self._authorize_file(session, file_id, actor)
            return self._metadata(file)

    async def selections(self, request, actor, *, skills=False, version_id=None):
        target = await self._target(request.model_copy(update={"debug": True}), actor)
        async with self.workspace.sessions() as session:
            selected_model = getattr(target, "model_name", "")
            if request.workflow_id:
                from bisheng.workflow.domain.repositories.workflow_version_repository import WorkflowVersionRepository

                target = await WorkflowVersionRepository.aget_root(session, target.id, get_current_tenant_id())
                versions = await WorkflowVersionRepository.alist_versions(session, target)
                version = (
                    next((item for item in versions if item.id == version_id), None)
                    if version_id
                    else max(versions, key=lambda item: item.id)
                    if versions
                    else None
                )
                node = (
                    next(
                        (
                            item
                            for item in (version.data or {}).get("nodes", [])
                            if item.get("data", {}).get("id", item.get("id")) == request.node_id
                        ),
                        None,
                    )
                    if version
                    else None
                )
                parameters = {
                    item["key"]: item.get("value")
                    for group in (node or {}).get("data", {}).get("group_params", [])
                    for item in group.get("params", [])
                }
                selected_model = parameters.get("model_id", "")
            if skills:
                from bisheng.assistant.domain.services.skill_binding_service import SkillBindingService
                from bisheng.linsight.application.assistant_skill_contracts import SkillBindingSummary
                from bisheng.linsight.application.assistant_skills import AssistantSkillsPort

                selected = (
                    parameters.get("skill_bindings", [])
                    if request.workflow_id
                    else [item.model_dump() for item in await SkillBindingService().load(session, target.id)]
                )
                return {
                    "candidates": [item.model_dump() for item in await AssistantSkillsPort().candidates(actor)],
                    "selected": [
                        item.model_dump()
                        for item in await AssistantSkillsPort().binding_states(
                            [SkillBindingSummary.model_validate(item) for item in selected],
                            source_tenant_id=target.tenant_id,
                        )
                    ],
                }
            from bisheng.dsh.domain.services.model_catalog import visible_workbench_models
            from bisheng.llm.application.model_selection import read_models
            from bisheng.resource_reference.application.contracts import TargetKey

            candidates = await visible_workbench_models(actor.user_id)
            choices = [
                {
                    "id": item.id,
                    "name": item.displayName or item.name,
                    "provider_name": item.provider_name,
                    "provider_id": item.provider_id,
                    "visual": item.visual,
                }
                for item in candidates
            ]
            current = None
            if selected_model:
                selected = str(selected_model)
                model = (
                    (await read_models(session, [selected])).get(TargetKey("model", selected))
                    if selected.isdigit()
                    else None
                )
                name = next((item["name"] for item in choices if item["id"] == selected), None) or (
                    model.display_name if model is not None else selected
                )
                if model is not None and not any(item["id"] == selected for item in choices):
                    from bisheng.llm.domain.services import LLMService

                    configuration, _, _ = await LLMService.aget_workbench_llm_with_meta(target.tenant_id)
                    configured = next((item for item in configuration.models or [] if str(item.id) == selected), None)
                    if configured is not None:
                        name = configured.displayName or configured.name or name
                current = {
                    "id": selected,
                    "name": name,
                    "valid": model is not None and model.online and model.model_type == "llm",
                    "online": bool(model and model.online),
                    "visible": any(item["id"] == selected for item in choices),
                }
            return {"candidates": choices, "current": current}

    @staticmethod
    def byte_range(header, size):
        if not header:
            return 0, size - 1
        try:
            if not header.startswith("bytes=") or "," in header:
                raise ValueError
            first, last = header[6:].split("-", 1)
            if not first:
                count = int(last)
                if count <= 0:
                    raise ValueError
                first, last = max(0, size - count), size - 1
            else:
                first, last = int(first), min(int(last), size - 1) if last else size - 1
            if first < 0 or first > last or first >= size:
                raise ValueError
            return first, last
        except (ValueError, TypeError) as exc:
            raise InvalidFileRange(size) from exc

    async def open_file(self, file_id, actor, *, range_header=None, open_subject=None, workflow_id=None):
        lease = None
        try:
            async with self.workspace.sessions() as session, session.begin():
                file = await self._authorize_file(
                    session, file_id, actor, open_subject=open_subject, workflow_id=workflow_id
                )
                start, end = self.byte_range(range_header, file.size)
                # Register while holding the current pointer lock, before a newer
                # version can make this object eligible for cleanup.
                lease = (
                    self.workspace.store.leases.hold(file.object_key)
                    if hasattr(self.workspace.store, "leases")
                    else nullcontext()
                )
                registration = asyncio.create_task(asyncio.to_thread(lease.__enter__))
                try:
                    await asyncio.shield(registration)
                except asyncio.CancelledError:
                    # A thread cannot be cancelled: join its registration before
                    # releasing, so a late Redis write cannot resurrect a lease.
                    await registration
                    raise
                key, filename, digest, size = file.object_key, file.filename, file.content_hash, file.size
        except BaseException:
            if lease is not None:
                await asyncio.to_thread(lease.__exit__, None, None, None)
            raise
        released, release_lock = False, Lock()

        def close():
            nonlocal released
            with release_lock:
                if released:
                    return
                released = True
                lease.__exit__(None, None, None)

        def stream():
            try:
                if hasattr(self.workspace.store, "stream"):
                    yield from self.workspace.store.stream(key, offset=start, length=end - start + 1)
                else:
                    yield self.workspace.store.get(key)[start : end + 1]
            finally:
                close()

        headers = {
            "Cache-Control": "private, no-store",
            "ETag": '"' + digest + '"',
            "Accept-Ranges": "bytes",
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename),
            "Content-Length": str(max(0, end - start + 1)),
            "X-Content-Type-Options": "nosniff",
        }
        if range_header:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return {
            "iterator": stream(),
            "close": close,
            "headers": headers,
            "status_code": 206 if range_header else 200,
            "media_type": mimetypes.guess_type(filename)[0] or "application/octet-stream",
        }
