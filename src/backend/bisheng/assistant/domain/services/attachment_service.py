# ruff: noqa: RUF001
"""Authorized originals and parsed views in the same private assistant workspace."""

import asyncio
import base64
import binascii
import mimetypes
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from bisheng.common.errcode.assistant import (
    AssistantAttachmentInvalidError,
    AssistantAttachmentTooLargeError,
    AssistantAttachmentTypeError,
)
from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError
from bisheng.workstation.domain.services.direct_attachments import (
    AttachmentIntake,
    AttachmentView,
    WorkspaceAttachmentSource,
    WorkspaceNames,
)

DOCUMENT_TYPES = frozenset("pdf doc docx ppt pptx xls xlsx txt md html wps dps et".split())
IMAGE_TYPES = frozenset("png jpg jpeg webp gif bmp".split())


@dataclass
class AssistantAttachmentView(AttachmentView):
    warnings: list[str] = field(default_factory=list)
    inline_texts: list[str] = field(default_factory=list)


class AssistantAttachmentSource(WorkspaceAttachmentSource):
    inline_prefix = True
    image_types = IMAGE_TYPES

    def __init__(self, service, *, supports_vision):
        super().__init__(inline_chars=4000, inline_total_chars=15000)
        self.service = service
        self.supports_vision = supports_vision is True
        self.parsed = {}
        self.warnings = []

    def plan_names(self, files, originals=()):
        return [
            WorkspaceNames(
                path="/" + (file["workspace_path"] if index in originals else self._parsed_path(file)),
                raw=file["workspace_path"],
            )
            for index, file in enumerate(files)
        ]

    @staticmethod
    def _parsed_path(file):
        return f"uploads/{file['file_id']}/parsed/{Path(file['file_name']).stem}.md"

    async def ready(self, ctx, file):
        return True

    async def visual(self, ctx):
        return self.supports_vision

    async def image_data_url(self, ctx, file):
        self.service.validate_file(file)
        data = await asyncio.to_thread(self.service.backend._materialize, file["workspace_path"])
        mime = mimetypes.guess_type(file["file_name"])[0] or "image/png"
        return f"data:{mime};base64,{base64.b64encode(data).decode()}"

    async def store_image(self, ctx, file, used_names):
        self.service.validate_file(file)
        self.service.backend.check_live()
        return {
            "file_id": file["file_id"],
            "original_filename": file["file_name"],
            "workspace_path": "/" + file["workspace_path"],
            "valid": True,
            "ingest_mode": "passthrough",
        }

    async def ingest(self, ctx, file, used_names):
        self.service.validate_file(file)
        try:
            data = await asyncio.to_thread(self.service.backend._materialize, file["workspace_path"])
            text = await self.service.parser(data, file["file_name"], ctx.user_id)
            self.service.backend.check_live()
            path = self._parsed_path(file)
            await asyncio.to_thread(self.service.backend.put_file, path, text.encode(), role="parsed", trusted=True)
            self.parsed[file["file_id"]] = text
            return {
                "file_id": file["file_id"],
                "original_filename": file["file_name"],
                "workspace_path": "/" + path,
                "valid": True,
                "line_count": 0,
            }
        except asyncio.CancelledError:
            raise
        except Exception as error:
            name = file["file_name"]
            extension = Path(name).suffix.lower()
            if isinstance(error, KnowledgeFileNotSupportedError) and extension in {".gif", ".webp"}:
                self.warnings.append(f"{name}：当前解析器不支持提取 {extension[1:].upper()} 图片中的文字。")
            else:
                self.warnings.append(f"{name} 文件无法读取，已跳过")
            return {
                "file_id": file["file_id"],
                "original_filename": file["file_name"],
                "valid": False,
                "parsing_status": "failed",
            }

    async def text(self, ctx, entry):
        return self.parsed.get(entry["file_id"])


class AttachmentService:
    def __init__(self, backend, *, parser=None, maximum_bytes=50 * 1024 * 1024):
        self.backend = backend
        self.parser = parser or self._parse
        self.maximum_bytes = maximum_bytes

    @staticmethod
    async def current_maximum_bytes():
        from bisheng.common.services.config_service import settings

        env = (await settings.aget_all_config()).get("env") or {}
        try:
            value = float(env.get("uploaded_files_maximum_size", 50))
            return int(value * 1024 * 1024) if value > 0 else 50 * 1024 * 1024
        except (ValueError, TypeError):
            return 50 * 1024 * 1024

    def add_bytes(self, name, data):
        name = Path(str(name).replace("\\", "/")).name
        if not name or len(name) > 255 or name.rsplit(".", 1)[-1].lower() not in DOCUMENT_TYPES | IMAGE_TYPES:
            raise AssistantAttachmentTypeError()
        if len(data) > self.maximum_bytes:
            raise AssistantAttachmentTooLargeError(
                maximum_bytes=self.maximum_bytes, limit_mb=f"{self.maximum_bytes / (1024 * 1024):g}"
            )
        file_id = uuid4().hex
        path = f"uploads/{file_id}/{name}"
        record = self.backend.put_file(path, data, role="input", trusted=True)
        return {
            "file_id": file_id,
            "file_name": name,
            "filename": name,
            "workspace_path": path,
            "content_hash": record.content_hash,
            "size": record.size,
        }

    def validate_file(self, file):
        identifier = str(file.get("file_id") or "")
        path = file.get("workspace_path", "")
        record = self.backend.writes.get(path) or self.backend.committed.get(path)
        if (
            not re.fullmatch(r"[a-f0-9]{32}", identifier)
            or not path.startswith(f"uploads/{identifier}/")
            or record is None
            or record.role != "input"
        ):
            raise AssistantAttachmentInvalidError()
        self.backend.check_live()

    async def read(self, files, *, user_id, supports_vision, emit_frame=None, has_code_interpreter=False):
        for file in files:
            self.validate_file(file)
        source = AssistantAttachmentSource(self, supports_vision=supports_vision)

        async def no_frame(status, extra):
            return None

        ctx = SimpleNamespace(
            run_id=self.backend.run.run_id, conversation_id=self.backend.run.workspace_id, user_id=user_id
        )
        intake = AttachmentIntake(ctx, files, source, emit_frame or no_frame, has_code_interpreter=has_code_interpreter)
        try:
            await intake.start()
            await intake.wait()
            view = await intake.first_view()
            budget, inline = 15000, []
            for file in files:
                text = source.parsed.get(file["file_id"], "")[: min(4000, budget)]
                if text:
                    inline.append(text)
                    budget -= len(text)
            return AssistantAttachmentView(view.listing, view.file_context, view.images, source.warnings, inline)
        finally:
            await intake.close()

    @staticmethod
    async def _parse(data, name, user_id):
        if name.rsplit(".", 1)[-1].lower() in {"txt", "md", "html"}:
            return data.decode("utf-8-sig", errors="replace")
        from bisheng.knowledge.rag.temp_file_pipeline import TempFilePipeline

        # Same loader and chunk policy as the existing attachment parser. Keep
        # its original locally only for this parse; durable bytes already live
        # in the workspace, so no second temporary MinIO publication is needed.
        with tempfile.TemporaryDirectory(prefix="bisheng-assistant-parse-") as directory:
            source = Path(directory) / name
            await asyncio.to_thread(source.write_bytes, data)
            pipeline = TempFilePipeline(
                invoke_user_id=user_id,
                local_file_path=str(source),
                file_name=name,
            )
            result = await pipeline.arun()
            return "\n".join(doc.page_content for doc in result.documents)

    async def openai_content(self, content, *, download=None):
        if isinstance(content, str):
            return content, []
        text, files = [], []
        for block in content:
            if block.get("type") == "text":
                text.append(str(block.get("text", "")))
                continue
            if block.get("type") != "image_url":
                raise AssistantAttachmentTypeError()
            url = block.get("image_url", {}).get("url", "")
            if url.startswith("data:"):
                match = re.fullmatch(r"data:image/(png|jpeg|jpg|gif|webp|bmp);base64,(.*)", url, re.S)
                if not match or len(match.group(2)) > (self.maximum_bytes + 2) // 3 * 4:
                    raise AssistantAttachmentInvalidError()
                try:
                    raw = base64.b64decode(match.group(2), validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise AssistantAttachmentInvalidError() from exc
                name = "image." + match.group(1)
            elif url.startswith(("https://", "http://")):
                raw, name = await (download or self._download_image)(url)
            else:
                raise AssistantAttachmentInvalidError()
            if name.rsplit(".", 1)[-1].lower() not in IMAGE_TYPES:
                raise AssistantAttachmentTypeError()
            files.append(await asyncio.to_thread(self.add_bytes, name, raw))
            text.append(f"[attachment: {name}]")
        return "\n".join(text), files

    async def _download_image(self, url):
        from urllib.parse import unquote, urlparse

        from bisheng.core.external.safe_download import BoundedDownload, public_stream

        def read():
            with public_stream(url) as response:
                data = b"".join(BoundedDownload(response, max_bytes=self.maximum_bytes).iter_content(65536))
                return data, Path(unquote(urlparse(url).path)).name or "image.png"

        return await asyncio.to_thread(read)
