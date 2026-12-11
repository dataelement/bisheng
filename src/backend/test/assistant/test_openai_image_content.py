# ruff: noqa: F811
"""Standard OpenAI image blocks preserve their order and share the upload policy."""

from unittest.mock import AsyncMock

import pytest

from bisheng.assistant.domain.services.attachment_service import AttachmentService
from test.assistant.test_executor_bridge import backend  # noqa: F401


async def test_base64_and_remote_images_are_staged_without_forwarding_credentials(backend):
    service = AttachmentService(backend)
    download = AsyncMock(return_value=(b"remote", "remote.png"))
    text, files = await service.openai_content(
        [
            {"type": "text", "text": "first"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,aGVsbG8="}},
            {"type": "text", "text": "last"},
            {"type": "image_url", "image_url": {"url": "https://example.org/image.png"}},
        ],
        download=download,
    )
    assert text == "first\n[attachment: image.png]\nlast\n[attachment: remote.png]"
    assert [backend._materialize(file["workspace_path"]) for file in files] == [b"hello", b"remote"]
    download.assert_awaited_once_with("https://example.org/image.png")


async def test_invalid_base64_and_private_local_reference_are_rejected(backend):
    from bisheng.common.errcode.assistant import AssistantAttachmentInvalidError

    service = AttachmentService(backend)
    for url in ("data:image/png;base64,!!!", "file:///etc/passwd", "/tmp/picture.png"):
        with pytest.raises(AssistantAttachmentInvalidError):
            await service.openai_content([{"type": "image_url", "image_url": {"url": url}}])
