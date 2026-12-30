"""Short-lived Work uploads and results scoped to the authenticated host user."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

from fastapi import HTTPException

from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.tool.domain.services.image_runtime import ImageSession, ImageSource, digest, output_name
from bisheng_langchain.gpts.tools.image_generation.tool import (
    IMAGE_TOOL_KEYS,
    MAX_INPUT_BYTES,
    MAX_INPUT_COUNT,
    MAX_INPUT_TOTAL,
    ImageGenerationError,
    image_mime,
)

_TTL = 86400


class WorkImages:
    def __init__(self, capabilities):
        self.capabilities = capabilities
        self.user = capabilities.user
        self.owner = digest(self.user.tenant_id, self.user.user_id)
        if not self.user.tenant_id or self.user.tenant_id != get_current_tenant_id():
            raise HTTPException(403, "Work session unavailable")

    async def _authorize(self, tool_id):
        tools, _ = await self.capabilities._tool_access()
        tool = tools.get(tool_id)
        if not tool or tool.is_preset != 1 or tool.tool_key not in IMAGE_TOOL_KEYS:
            raise HTTPException(403, "Image tool unavailable")
        if self.capabilities._named_tools(tools).get("image_generation") != [tool_id]:
            raise HTTPException(409, "Image tool name is ambiguous")

    def _key(self, operation_id):
        if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
            raise HTTPException(400, "Invalid image operation")
        if self.owner != digest(self.user.tenant_id, self.user.user_id):
            raise HTTPException(403, "Work session unavailable")
        return f"image:work:{self.owner}:{operation_id}"

    async def _load(self, operation_id):
        raw = await (await get_redis_client()).async_connection.get(self._key(operation_id))
        if not raw:
            raise HTTPException(404, "Image operation unavailable")
        record = json.loads(raw)
        await self._authorize(record["tool_id"])
        return record

    def _session(self, operation_id, record):
        prefix = f"work/images/{self.owner}/{operation_id}/"
        storage = get_minio_storage_sync()

        def publish(operation, images):
            files = []
            for i, (data, mime) in enumerate(images, 1):
                name = output_name(operation, i, mime)
                storage.put_object_tmp_sync(prefix + name, data, content_type=mime)
                files.append(
                    {
                        "file_name": name,
                        "file_id": digest(operation, name)[:32],
                        "size": len(data),
                        "mime": mime,
                        "content_hash": hashlib.sha256(data).hexdigest(),
                    }
                )
            return files

        sources = [
            ImageSource(
                f"图 {index}",
                lambda key=key: storage.get_object_sync(bucket_name=storage.tmp_bucket, object_name=prefix + key),
                key,
                "Work",
                key,
            )
            for index, key in enumerate(record["inputs"], 1)
        ]
        return ImageSession(
            user_id=self.user.user_id,
            tenant_id=self.user.tenant_id,
            scope=f"work:{operation_id}",
            inputs=sources,
            publish=publish,
            required=bool(sources),
        )

    async def _create(self, operation_id, record):
        redis = (await get_redis_client()).async_connection
        key = self._key(operation_id)
        if not await redis.set(key, json.dumps(record), ex=_TTL, nx=True):
            if json.loads(await redis.get(key) or "{}") != record:
                raise HTTPException(409, "Image operation has a different selection")
        return self._session(operation_id, record)

    async def upload(self, operation_id, tool_id, files):
        self._key(operation_id)
        await self._authorize(tool_id)
        if not 1 <= len(files) <= MAX_INPUT_COUNT:
            raise HTTPException(422, "Select one or more images within the limit")
        inputs, total = [], 0
        storage = get_minio_storage_sync()
        for file in files:
            data = await file.read(MAX_INPUT_BYTES + 1)
            total += len(data)
            if len(data) > MAX_INPUT_BYTES or total > MAX_INPUT_TOTAL:
                raise HTTPException(413, "Image selection is too large")
            try:
                mime = await asyncio.to_thread(image_mime, data)
            except ImageGenerationError as exc:
                raise HTTPException(422, str(exc)) from None
            key = hashlib.sha256(data).hexdigest()
            await asyncio.to_thread(
                storage.put_object_tmp_sync, f"work/images/{self.owner}/{operation_id}/{key}", data, content_type=mime
            )
            inputs.append(key)
        session = await self._create(operation_id, {"tool_id": tool_id, "inputs": inputs})
        redis = (await get_redis_client()).async_connection
        await redis.set(f"image:ref:{self.owner}:{session.refs[0]}", operation_id, ex=_TTL)
        return {"operation_id": operation_id, "image_refs": session.refs}

    async def bind(self, tool_id, refs, operation_id=None):
        if refs is None and operation_id:
            await self._authorize(tool_id)
            return await self._create(operation_id, {"tool_id": tool_id, "inputs": []}), operation_id
        if not refs or not re.fullmatch(r"img_[0-9a-f]{24}", refs[0]):
            raise HTTPException(422, "Select reference images in Work and retry")
        redis = (await get_redis_client()).async_connection
        saved = await redis.get(f"image:ref:{self.owner}:{refs[0]}")
        saved = saved.decode() if isinstance(saved, bytes) else saved
        if not saved or (operation_id is not None and saved != operation_id):
            raise HTTPException(404, "Image selection unavailable")
        record = await self._load(saved)
        session = self._session(saved, record)
        if record["tool_id"] != tool_id or refs != session.refs:
            raise HTTPException(403, "Invalid image selection or order")
        return session, saved

    async def status(self, operation_id):
        record = await self._load(operation_id)
        session = self._session(operation_id, record)
        redis = (await get_redis_client()).async_connection
        raw = await redis.get("image:operation:" + session.operation_id(record["tool_id"]))
        result = json.loads(raw) if raw else {}
        return {
            "operation_id": operation_id,
            "status": result.get("status", "not_submitted"),
            "files": result.get("files", []),
        }

    async def download(self, operation_id, file_id):
        status = await self.status(operation_id)
        file = next((item for item in status["files"] if item["file_id"] == file_id), None)
        if not file or status["status"] != "saved":
            raise HTTPException(404, "Image unavailable")
        storage = get_minio_storage_sync()
        key = f"work/images/{self.owner}/{operation_id}/{file['file_name']}"
        data = await asyncio.to_thread(storage.get_object_sync, bucket_name=storage.tmp_bucket, object_name=key)
        if not data or hashlib.sha256(data).hexdigest() != file["content_hash"]:
            raise HTTPException(404, "Image unavailable")
        return data, file["mime"]
