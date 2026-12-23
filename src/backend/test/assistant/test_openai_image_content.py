# ruff: noqa: F811
"""Standard OpenAI image blocks preserve their order and share the upload policy."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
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


@pytest.mark.parametrize("enabled", [False, True])
async def test_assistant_runtime_uses_effective_model_capability(runtime_db, runtime_context, monkeypatch, enabled):
    from bisheng import core
    from bisheng.api.services.assistant_agent import AssistantAgent
    from bisheng.dsh.domain.services import vision
    from bisheng.llm.domain.services.llm import LLMService

    agent = AssistantAgent(
        SimpleNamespace(
            id=runtime_context.app_id, model_name="", tenant_id=runtime_context.source_tenant_id, prompt="",
            data_source_config=None,
        ),
        "",
        invoke_user_id=7,
    )
    agent.runtime_context = runtime_context
    agent.llm = SimpleNamespace(model_id=42)
    monkeypatch.setattr(core.database, "get_async_db_session", runtime_db.sessions)
    monkeypatch.setattr(
        LLMService,
        "aget_workbench_llm_with_meta",
        AsyncMock(return_value=(SimpleNamespace(models=[SimpleNamespace(id="42", visual=not enabled)]), False, False)),
    )
    read = AsyncMock(return_value=vision.VisionSetting(vision=enabled))
    monkeypatch.setattr(vision, "read_vision", read)
    execute = AsyncMock(return_value=SimpleNamespace(messages=[], files=[], warnings=[]))
    monkeypatch.setattr(AssistantRuntimeService, "execute", execute)

    await agent._invoke_runtime([])

    read.assert_awaited_once_with(42)
    assert execute.await_args.kwargs["supports_vision"] is enabled
