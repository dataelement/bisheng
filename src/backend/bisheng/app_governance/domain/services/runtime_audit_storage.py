"""Private artifact bytes. No public URL or API-host filesystem dependency."""

from loguru import logger

from bisheng.core.storage.minio.minio_manager import get_minio_storage

BUCKET = "bisheng-apps"


class RuntimeAuditStorage:
    async def put(self, key, value):
        storage = await get_minio_storage()
        await storage.create_bucket(BUCKET)
        await storage.put_object(bucket_name=BUCKET, object_name=key, file=value)

    async def get(self, key):
        storage = await get_minio_storage()
        # The bucket is created on first export. Reading before that happened (or
        # after an operator removed it) is a miss, not an outage: the caller turns
        # None into "export unavailable".
        if not await storage.check_bucket_exists(BUCKET):
            return None
        return await storage.get_object(bucket_name=BUCKET, object_name=key)

    async def remove(self, key):
        storage = await get_minio_storage()
        await storage.remove_object(bucket_name=BUCKET, object_name=key)

    async def remove_prefix(self, prefix):
        """Delete every object under a server-generated job prefix.

        A missing bucket is the strongest possible proof that nothing is left to
        delete. Raising here used to abort the whole GC batch before it could mark
        the job complete, so the same rows were retried every minute and the worker
        logged a traceback forever on any deployment that never produced an export.
        """
        import asyncio

        storage = await get_minio_storage()
        client = storage.minio_client_sync
        if not await asyncio.to_thread(client.bucket_exists, BUCKET):
            logger.info("runtime audit GC: bucket {} absent, nothing to remove for {}", BUCKET, prefix)
            return
        iterator = client.list_objects(BUCKET, prefix=prefix, recursive=True)

        def next_page():
            from itertools import islice

            return list(islice(iterator, 100))

        while page := await asyncio.to_thread(next_page):
            for obj in page:
                await storage.remove_object(bucket_name=BUCKET, object_name=obj.object_name)
