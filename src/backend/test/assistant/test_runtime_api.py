"""Context ownership, guest receipts and stable downloads (AC-39,40,44,56,59,66)."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.assistant.application.runtime import AssistantRuntimeApplication
from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest
from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.assistant import AssistantWorkspaceUnavailableError
from test.assistant.test_workspace_service import MemoryObjects


@pytest.fixture
def application(runtime_db):
    workspace = WorkspaceService(
        sessions=runtime_db.sessions, sync_sessions=runtime_db.sync_sessions, store=MemoryObjects()
    )
    app = AssistantRuntimeApplication(workspace=workspace, signing_key="test-only-key", maximum_bytes=50)
    app._target = AsyncMock(return_value=SimpleNamespace(id="assistant-a", tenant_id=101))
    return app


def actor(number=7):
    return UserPayload(user_id=number, user_name=f"user{number}", tenant_id=101, user_role=[])


async def test_browser_routes_upload_range_and_close(application, runtime_context, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.assistant.api import runtime as transport

    app = FastAPI()
    app.include_router(transport.router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = actor
    monkeypatch.setattr(transport, "AssistantRuntimeApplication", lambda **_: application)
    monkeypatch.setattr(transport.AttachmentService, "current_maximum_bytes", AsyncMock(return_value=50))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        created = await client.post(
            "/api/v1/assistant/runtime/contexts", json={"assistant_id": "assistant-a", "debug": True}
        )
        identifier = created.json()["data"]["context_id"]
        uploaded = await client.post(
            f"/api/v1/assistant/runtime/contexts/{identifier}/attachments",
            files={"file": ("source.txt", b"original", "text/plain")},
        )
        file = uploaded.json()["data"]
        response = await client.get(file["file_url"], headers={"Range": "bytes=1-3"})
        assert response.status_code == 206 and response.content == b"rig"
        assert response.headers["content-range"] == "bytes 1-3/8"
        assert response.headers["cache-control"] == "private, no-store"
        invalid = await client.get(file["file_url"], headers={"Range": "bytes=99-100"})
        assert invalid.status_code == 416 and invalid.headers["content-range"] == "bytes */8"
        closed = await client.delete(f"/api/v1/assistant/runtime/contexts/{identifier}")
        assert closed.json()["status_code"] == 200
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await client.get(file["file_url"])


@pytest.mark.parametrize("proxy_prefix", ["", "/workspace"])
async def test_public_http_cookie_and_receipt_are_required_together(
    application, runtime_context, monkeypatch, proxy_prefix
):
    from contextlib import asynccontextmanager
    from uuid import UUID

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.public_endpoints.api.endpoints import assistant as transport

    identifier = UUID(int=302).hex
    subject = SessionSubject.public_v3(tenant_id=101, operator_user_id=7, resource_id=identifier)
    application._target.return_value = SimpleNamespace(id=identifier, tenant_id=101)

    @asynccontextmanager
    async def execution(kind, resource_id):
        assert kind == "assistant" and resource_id == identifier
        yield SimpleNamespace(operator=actor(), session_subject=subject)

    monkeypatch.setattr(transport, "public_execution", execution)
    monkeypatch.setattr(transport, "AssistantRuntimeApplication", lambda **_: application)
    monkeypatch.setattr(transport.AttachmentService, "current_maximum_bytes", AsyncMock(return_value=50))
    backend = FastAPI()
    backend.include_router(transport.router, prefix="/api/v3")
    app = FastAPI() if proxy_prefix else backend
    if proxy_prefix:
        app.mount(proxy_prefix, backend)
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        prefix = f"{proxy_prefix}/api/v3/assistant/{identifier}/contexts"
        issued = await client.post(prefix, json={"assistant_id": identifier})
        assert "HttpOnly" in issued.headers["set-cookie"] and "SameSite=strict" in issued.headers["set-cookie"]
        receipt = issued.json()["data"]
        upload = f"{prefix}/{receipt['context_id']}/attachments"
        headers = {"X-Assistant-Upload-Receipt": receipt["upload_receipt"]}
        file = {"file": ("original.txt", b"original", "text/plain")}
        assert (await client.post(upload, files=file)).status_code == 422
        response = await client.post(upload, files=file, headers=headers)
        assert response.json()["status_code"] == 200
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await application.file_metadata(response.json()["data"]["file_id"], None)
        client.cookies.clear()
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await client.post(upload, files=file, headers=headers)


async def test_revoked_edit_permission_denies_debug_file_metadata(application, runtime_context):
    receipt = await application.create_context(ContextCreateRequest(assistant_id="assistant-a", debug=True), actor())
    file = await application.upload(receipt.context_id, "a.txt", b"input", actor())
    application._target.side_effect = AssistantWorkspaceUnavailableError()
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(file["file_id"], actor())


async def test_pre_message_upload_binds_to_real_chat_and_downloads_current_bytes(application, runtime_context):
    receipt = await application.create_context(ContextCreateRequest(assistant_id="assistant-a"), actor())
    uploaded = await application.upload(receipt.context_id, "source.txt", b"original", actor())
    context = replace(runtime_context, context_id=receipt.context_id)
    run = await application.workspace.begin(context)
    backend = await application.workspace.backend(run)
    assert backend._materialize("uploads/" + uploaded["attachment_id"] + "/source.txt") == b"original"
    await application.workspace.finish(run)
    metadata = await application.file_metadata(uploaded["file_id"], actor())
    assert metadata["file_name"] == "source.txt"
    assert "object_key" not in metadata


async def test_browser_chat_hint_can_precede_parent_and_later_reuses_the_bound_workspace(
    application, runtime_context, runtime_db
):
    from sqlmodel import Session

    from bisheng.database.models.session import MessageSession

    receipt = await application.create_context(
        ContextCreateRequest(assistant_id="assistant-a", chat_id="future"), actor()
    )
    uploaded = await application.upload(receipt.context_id, "source.txt", b"original", actor())
    context = replace(runtime_context, chat_id="future", context_id=receipt.context_id, require_existing_context=True)
    metadata = await application.workspace.input_metadata(context, [uploaded])
    assert metadata[0]["file_id"] == uploaded["file_id"]
    pending = await application._context(receipt.context_id, actor())
    assert pending.chat_id is None
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.workspace.input_metadata(
            replace(context, subject=SessionSubject.natural_person(tenant_id=101, user_id=8)), [uploaded]
        )
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.workspace.begin(context)
    with Session(runtime_db.engine) as session:
        session.add(MessageSession(chat_id="future", tenant_id=101, user_id=7, flow_id="assistant-a", flow_type=5))
        session.commit()
    run = await application.workspace.begin(context)
    await application.workspace.finish(run)
    reopened = await application.create_context(
        ContextCreateRequest(assistant_id="assistant-a", chat_id="future"), actor()
    )
    assert reopened.context_id == receipt.context_id
    assert (await application.file_metadata(uploaded["file_id"], actor()))["file_name"] == "source.txt"
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.workspace.input_metadata(replace(context, chat_id="another-future"), [uploaded])
    with Session(runtime_db.engine) as session:
        parent = session.get(MessageSession, "future")
        parent.is_delete = True
        session.add(parent)
        session.commit()
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.workspace.input_metadata(context, [uploaded])


@pytest.mark.parametrize("field,value", [("is_delete", True), ("user_id", 8), ("flow_id", "another-assistant")])
async def test_pending_attachment_cannot_bind_to_an_invalid_existing_parent(
    application, runtime_context, runtime_db, field, value
):
    from sqlmodel import Session

    from bisheng.database.models.session import MessageSession

    receipt = await application.create_context(ContextCreateRequest(assistant_id="assistant-a"), actor())
    uploaded = await application.upload(receipt.context_id, "source.txt", b"original", actor())
    with Session(runtime_db.engine) as session:
        parent = session.get(MessageSession, "chat-a")
        setattr(parent, field, value)
        session.add(parent)
        session.commit()
    context = replace(runtime_context, context_id=receipt.context_id, require_existing_context=True)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.workspace.input_metadata(context, [uploaded])


async def test_debug_files_are_exact_debugger_only_even_for_collaborator(application, runtime_context):
    receipt = await application.create_context(ContextCreateRequest(assistant_id="assistant-a", debug=True), actor())
    uploaded = await application.upload(receipt.context_id, "a.txt", b"input", actor())
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(uploaded["file_id"], actor(8))
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.touch(receipt.context_id, actor(8))
    await application.close_context(receipt.context_id, actor())
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(uploaded["file_id"], actor())


async def test_deleted_parent_revokes_file_before_cleanup(application, runtime_context, runtime_db):
    from sqlmodel import Session

    from bisheng.database.models.session import MessageSession

    receipt = await application.create_context(
        ContextCreateRequest(assistant_id="assistant-a", chat_id="chat-a"), actor()
    )
    file = await application.upload(receipt.context_id, "a.txt", b"input", actor())
    with Session(runtime_db.engine) as session:
        row = session.get(MessageSession, "chat-a")
        row.is_delete = True
        session.add(row)
        session.commit()
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(file["file_id"], actor())


async def test_guest_receipt_requires_matching_nonce_and_app_subject(application, runtime_context):
    subject = SessionSubject.public_v3(tenant_id=101, operator_user_id=7, resource_id="assistant-a")
    receipt = await application.create_context(
        ContextCreateRequest(assistant_id="assistant-a"), actor(), public_subject=subject, guest_nonce="browser-one"
    )
    await application.verify_guest(receipt.context_id, receipt.upload_receipt, "browser-one", subject)
    for nonce in ("browser-two", ""):
        with pytest.raises(AssistantWorkspaceUnavailableError):
            await application.verify_guest(receipt.context_id, receipt.upload_receipt, nonce, subject)
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.verify_guest(
            receipt.context_id, receipt.upload_receipt, "browser-one", replace(subject, resource_id="another")
        )


async def test_anonymous_upload_receipt_never_grants_download(application, runtime_context):
    subject = SessionSubject.public_v3(tenant_id=101, operator_user_id=7, resource_id="assistant-a")
    receipt = await application.create_context(
        ContextCreateRequest(assistant_id="assistant-a"), actor(), public_subject=subject, guest_nonce="browser"
    )
    file = await application.upload(
        receipt.context_id, "a.txt", b"data", actor(), public_subject=subject, guest_nonce="browser"
    )
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(file["file_id"], None)
    # The compatibility operator is also not the owner of a guest's pending file.
    with pytest.raises(AssistantWorkspaceUnavailableError):
        await application.file_metadata(file["file_id"], actor())


@pytest.mark.parametrize("header,expected", [("bytes=1-3", (1, 3)), ("bytes=-2", (3, 4)), ("bytes=2-", (2, 4))])
def test_range_contract(header, expected):
    assert AssistantRuntimeApplication.byte_range(header, 5) == expected
