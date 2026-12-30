"""Only enabled after the deployment has provisioned the private prefix and quota."""

import asyncio
from datetime import timedelta

from fastapi import HTTPException


def tenant_capacity():
    from bisheng.common.services.config_service import settings

    return settings.dsh.work_files_tenant_bytes


class WorkObjects:
    def __init__(self, storage):
        self.storage = storage
        self.bucket = storage.bucket

    async def put(self, key, stream, length):
        await self.storage.put_object(object_name=key, file=stream, length=length)

    async def sign(self, key, seconds):
        # Chat downloads share this signer. Only Work originals require attachment delivery.
        headers = None
        if key.startswith("work-files/"):
            headers = {
                "response-content-disposition": "attachment",
                "response-content-type": "application/octet-stream",
            }
        link = await asyncio.to_thread(
            self.storage.share_minio_client.presigned_get_object,
            self.bucket,
            key,
            expires=timedelta(seconds=seconds),
            response_headers=headers,
        )
        return self.storage.clear_minio_share_host(link)

    async def remove(self, key):
        from minio.error import S3Error

        try:
            await self.storage.remove_object(object_name=key)
        except S3Error as exc:
            if exc.code != "NoSuchKey":
                raise


async def work_objects():
    if tenant_capacity() <= 0:
        raise HTTPException(503, {"error": "Work file storage is not configured", "code": "work_storage_disabled"})
    return await cleanup_objects()


async def cleanup_objects():
    """Storage for existing objects remains available to the worker when uploads are disabled."""
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    return WorkObjects(await get_minio_storage())
