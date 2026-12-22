"""F043: handing out a fresh link for a conversation attachment.

Links issued at upload time expire, so the client asks for a new one when it
renders. The object name must only ever come from what the server has stored
for that conversation -- an endpoint that signed whatever object name the
caller passed would hand out the entire bucket.

See features/v2.6.0/043-chat-file-permanent-storage/design.md §3 decision 3.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from bisheng.chat_session.domain.chat import ChatSessionService

OWNER_ID = 7
STRANGER_ID = 99


@pytest.fixture(autouse=True)
def not_found_response(monkeypatch):
    monkeypatch.setattr(
        "bisheng.chat_session.domain.chat.NotFoundError",
        SimpleNamespace(
            http_exception=lambda: HTTPException(status_code=404),
        ),
    )


def _user(user_id):
    user = MagicMock()
    user.user_id = user_id
    user.tenant_id = 1
    return user


def _message(files):
    return SimpleNamespace(files=json.dumps(files))


@pytest.fixture
def storage():
    client = MagicMock()
    client.get_share_link = AsyncMock(return_value="/bisheng/chat/7/abc.png?sig=fresh")
    with patch("bisheng.chat_session.domain.chat.get_minio_storage", AsyncMock(return_value=client)):
        yield client


@pytest.fixture
def conversation():
    """A conversation owned by OWNER_ID holding one attachment."""
    session = SimpleNamespace(
        chat_id="c1",
        user_id=OWNER_ID,
        tenant_id=1,
        api_subject_type=None,
        is_delete=False,
    )
    files = [{"file_id": "f1", "filename": "a.png", "object_name": "chat/7/abc.png"}]
    with (
        patch(
            "bisheng.chat_session.domain.chat.MessageSessionDao.async_get_one",
            AsyncMock(return_value=session),
        ),
        patch(
            "bisheng.chat_session.domain.chat.WorkflowFileRepository.attachment_messages",
            AsyncMock(return_value=[_message(files)]),
        ),
    ):
        yield session


class TestResolveAttachmentUrl:
    async def test_owner_gets_a_fresh_link(self, storage, conversation):
        url = await ChatSessionService.resolve_attachment_url("c1", "f1", _user(OWNER_ID))

        assert url == "/bisheng/chat/7/abc.png?sig=fresh"
        # Signed for the object the server recorded, nothing else.
        assert storage.get_share_link.await_args.args[0] == "chat/7/abc.png"

    async def test_someone_else_is_refused(self, storage, conversation):
        # AC-04 — owning an attachment never grants access to another conversation.
        with pytest.raises(HTTPException):
            await ChatSessionService.resolve_attachment_url("c1", "f1", _user(STRANGER_ID))

        storage.get_share_link.assert_not_awaited()

    async def test_unknown_file_id_is_refused(self, storage, conversation):
        with pytest.raises(HTTPException):
            await ChatSessionService.resolve_attachment_url("c1", "nope", _user(OWNER_ID))

        storage.get_share_link.assert_not_awaited()

    async def test_attachment_without_object_name_is_refused(self, storage):
        # Messages written before this feature carry no object name; they must
        # read as "gone", not fall back to guessing at some other object.
        session = SimpleNamespace(
            chat_id="c1",
            user_id=OWNER_ID,
            tenant_id=1,
            api_subject_type=None,
            is_delete=False,
        )
        legacy = [{"file_id": "f1", "filename": "a.png", "filepath": "/bisheng-tmp/a.png"}]
        with (
            patch(
                "bisheng.chat_session.domain.chat.MessageSessionDao.async_get_one",
                AsyncMock(return_value=session),
            ),
            patch(
                "bisheng.chat_session.domain.chat.WorkflowFileRepository.attachment_messages",
                AsyncMock(return_value=[_message(legacy)]),
            ),
            pytest.raises(HTTPException),
        ):
            await ChatSessionService.resolve_attachment_url("c1", "f1", _user(OWNER_ID))

        storage.get_share_link.assert_not_awaited()

    async def test_missing_conversation_is_refused(self, storage):
        with (
            patch(
                "bisheng.chat_session.domain.chat.MessageSessionDao.async_get_one",
                AsyncMock(return_value=None),
            ),
            pytest.raises(HTTPException),
        ):
            await ChatSessionService.resolve_attachment_url("nope", "f1", _user(OWNER_ID))

        storage.get_share_link.assert_not_awaited()


@pytest.mark.parametrize(
    "key",
    [
        "original/sample.pdf",
        "chat/70/file.pdf",
        "chat/7/../file",
        "chat/7/%2e%2e/a",
        "chat/2/7/answers/run/file",
        "chat/7/8/answers/run/file",
        ["malformed"],
    ],
)
async def test_stored_foreign_reference_is_neither_signed_nor_removed(key, storage, conversation):
    rows = [_message([{"file_id": "bad", "object_name": key}, {"file_id": "ok", "object_name": "chat/7/a.pdf"}])]
    storage.remove_object = AsyncMock()
    with patch(
        "bisheng.chat_session.domain.chat.WorkflowFileRepository.attachment_messages", AsyncMock(return_value=rows)
    ):
        with pytest.raises(HTTPException) as exc:
            await ChatSessionService.resolve_attachment_url("c1", "bad", _user(OWNER_ID))
        assert exc.value.status_code == 404
        storage.get_share_link.assert_not_awaited()
        await ChatSessionService._remove_attachments("c1")
        storage.remove_object.assert_awaited_once_with(object_name="chat/7/a.pdf")


def test_service_account_attachment_is_scoped_to_end_user():
    from bisheng.chat_session.domain.session_subject import SessionSubject

    subject = SessionSubject.service_account(
        tenant_id=1, service_account_id=22, resource_owner_user_id=7, external_user_id="a"
    )
    owner = subject.stamp(SimpleNamespace())
    key = f"chat/{subject.storage_partition}/answers/run/a.pdf"
    assert ChatSessionService.owns_attachment_key(key, owner)
    assert not ChatSessionService.owns_attachment_key("chat/7/a.pdf", owner)
    owner.external_user_id = "b"
    assert not ChatSessionService.owns_attachment_key(key, owner)


def test_public_attachment_is_scoped_to_resource():
    from bisheng.chat_session.domain.session_subject import SessionSubject

    subject = SessionSubject.public_v3(tenant_id=1, operator_user_id=7, resource_id="first")
    owner = subject.stamp(SimpleNamespace())
    key = f"chat/{subject.storage_partition}/a.pdf"
    assert ChatSessionService.owns_attachment_key(key, owner)
    assert not ChatSessionService.owns_attachment_key("chat/7/a.pdf", owner)
    owner.flow_id = "second"
    assert not ChatSessionService.owns_attachment_key(key, owner)
