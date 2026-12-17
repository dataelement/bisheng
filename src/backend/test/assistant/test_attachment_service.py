# ruff: noqa: F811, RUF001
"""Original bytes, bounded inline views and per-file failures (AC-56..64)."""

import pytest

from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.common.errcode.assistant import (
    AssistantAttachmentInvalidError,
    AssistantAttachmentTooLargeError,
    AssistantAttachmentTypeError,
)
from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError
from test.assistant.test_executor_bridge import backend  # noqa: F401


async def test_intake_keeps_complete_original_and_truncates_only_inline(backend):
    async def parse(data, name, user_id):
        return data.decode()

    service = AttachmentService(backend, parser=parse, maximum_bytes=100000)
    files = [service.add_bytes(f"file{i}.txt", (str(i) * 6000).encode()) for i in range(5)]
    view = await service.read(files, user_id=7, supports_vision=False)
    assert [len(text) for text in view.inline_texts] == [4000, 4000, 4000, 3000]
    assert sum(map(len, view.inline_texts)) == 15000
    assert backend._materialize(files[0]["workspace_path"]) == b"0" * 6000
    assert view.images == []


async def test_parse_failure_is_local_to_one_file(backend):
    async def parse(data, name, user_id):
        if name == "broken.pdf":
            raise ValueError("parser internals")
        return "readable"

    service = AttachmentService(backend, parser=parse)
    files = [service.add_bytes("broken.pdf", b"bad"), service.add_bytes("ok.txt", b"ok")]
    view = await service.read(files, user_id=7, supports_vision=False)
    assert view.warnings == ["broken.pdf 文件无法读取，已跳过"]
    assert "readable" in view.file_context
    assert "parser internals" not in str(view)
    assert backend._materialize(files[0]["workspace_path"]) == b"bad"


@pytest.mark.parametrize("visual", [True, False, None])
async def test_image_policy_follows_declared_capability(backend, visual):
    async def parse(data, name, user_id):
        return "OCR"

    service = AttachmentService(backend, parser=parse)
    file = service.add_bytes("image.bmp", b"BMimage")
    view = await service.read([file], user_id=7, supports_vision=visual)
    assert bool(view.images) is (visual is True)
    assert ("OCR" in view.file_context) is (visual is not True)


@pytest.mark.parametrize("extension", ["gif", "webp"])
async def test_unsupported_image_ocr_reports_which_format(backend, extension):
    async def parse(data, name, user_id):
        raise KnowledgeFileNotSupportedError()

    service = AttachmentService(backend, parser=parse)
    file = service.add_bytes(f"original.{extension}", b"original")
    view = await service.read([file], user_id=7, supports_vision=False)
    assert view.warnings == [f"original.{extension}：当前解析器不支持提取 {extension.upper()} 图片中的文字。"]
    assert backend._materialize(file["workspace_path"]) == b"original"
    assert (await service.read([file], user_id=7, supports_vision=True)).warnings == []


def test_upload_checks_type_size_and_current_lease(backend):
    service = AttachmentService(backend, maximum_bytes=4)
    with pytest.raises(AssistantAttachmentTypeError):
        service.add_bytes("movie.mp4", b"a")
    with pytest.raises(AssistantAttachmentTooLargeError) as rejected:
        service.add_bytes("file.txt", b"12345")
    assert rejected.value.kwargs["maximum_bytes"] == 4
    backend.check_live = lambda: (_ for _ in ()).throw(RuntimeError("closed"))
    with pytest.raises(RuntimeError, match="closed"):
        service.add_bytes("file.txt", b"1234")


def test_unverified_paths_cannot_be_read_as_input(backend):
    service = AttachmentService(backend)
    with pytest.raises(AssistantAttachmentInvalidError):
        service.validate_file({"file_id": "other", "workspace_path": "uploads/someone/file.txt"})
