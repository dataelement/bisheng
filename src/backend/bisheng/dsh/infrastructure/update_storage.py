"""Dedicated private bucket. Never generate browser object paths or public links."""

import base64
import hashlib
import os
from collections.abc import Generator
from pathlib import Path

from loguru import logger
from minio.error import S3Error

from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync

DEFAULT_BUCKET = "bisheng-desktop-updates"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode("ascii")


class UpdateStorage:
    def __init__(self, *, create=False):
        storage = get_minio_storage_sync()
        self.client = storage.minio_client_sync
        self.bucket = os.getenv("BISHENG_UPDATE_BUCKET", DEFAULT_BUCKET)
        if self.bucket in {storage.bucket, storage.tmp_bucket}:
            raise RuntimeError("Desktop updates require a separate private bucket")
        if create and not self.client.bucket_exists(self.bucket):
            try:
                self.client.make_bucket(self.bucket)
            except S3Error as exc:
                if exc.code != "BucketAlreadyOwnedByYou":
                    raise
        try:
            self.client.get_bucket_policy(self.bucket)
        except S3Error as exc:
            if exc.code != "NoSuchBucketPolicy":
                raise
        else:
            raise RuntimeError("Desktop updates require a private bucket without a bucket policy")

    def upload(self, prefix: str, directory: Path, names: set[str]) -> dict:
        files = {}
        try:
            for name in names:
                path = directory / name
                files[name] = {"size": path.stat().st_size, "sha512": digest(path)}
                self.client.fput_object(self.bucket, prefix + name, str(path))
        except Exception:
            self.remove(prefix, files)
            raise
        return files

    def remove(self, prefix: str, files: dict):
        for name in files:
            for attempt in range(2):
                try:
                    self.client.remove_object(self.bucket, prefix + name)
                    break
                except Exception:
                    # Retry only the failed key. Cleanup must not undo a committed draft deletion.
                    if attempt:
                        logger.exception("Cannot remove unreferenced desktop update object {}", prefix + name)

    def verify(self, key: str, metadata: dict):
        for _ in self.verified_chunks(key, metadata):
            pass

    def verified_chunks(self, key: str, metadata: dict) -> Generator[bytes, None, None]:
        """Never deliver a complete file until length and digest have both matched."""
        sha = hashlib.sha512()
        size = 0
        response = self.client.get_object(self.bucket, key)
        try:
            for chunk in response.stream(256 * 1024):
                size += len(chunk)
                if size > metadata["size"]:
                    raise OSError("Oversized desktop update object")
                sha.update(chunk)
                if size < metadata["size"]:
                    yield chunk
                else:
                    last = chunk
            if not size or size != metadata["size"] or base64.b64encode(sha.digest()).decode() != metadata["sha512"]:
                raise OSError("Desktop update integrity check failed")
            yield last
        finally:
            try:
                response.close()
            finally:
                response.release_conn()
