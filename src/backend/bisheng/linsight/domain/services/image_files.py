"""Run-local image bindings shared by daily chat, research and Open API tasks."""

from hashlib import sha256
from pathlib import PurePosixPath

from loguru import logger

from bisheng.linsight.domain.services import file_events
from bisheng.tool.domain.services.image_runtime import (
    ImageSession,
    ImageSource,
    image_filename,
    needs_image,
    output_name,
    unclear_selection,
)


def _read_original(backend, item):
    rel = str(item.get("raw_workspace_path") or "").lstrip("/")
    if (
        not rel.startswith("uploads/")
        or ".." in PurePosixPath(rel).parts
        or "\\" in rel
        or not image_filename(rel)
        or not item.get("image_content_hash")
    ):
        raise ValueError
    data = backend._minio_get_sync(rel)
    if not data or sha256(data).hexdigest() != item["image_content_hash"]:
        raise ValueError
    return data


def _publish(backend, operation, images):
    files = []
    try:
        for index, (data, mime) in enumerate(images, 1):
            name = output_name(operation, index, mime)
            path = f"output/{name}"
            backend._minio_put_sync(path, data)
            files.append({"file_name": name, "size": len(data)})
            # Research's final_files and the code interpreter use this run's local mirror.
            backend._cache_write(path, data)
    except Exception:
        for file in files:
            path = "output/" + file["file_name"]
            try:
                backend._cache_path(path).unlink(missing_ok=True)
                backend.minio.remove_object_sync(bucket_name=backend._bucket(), object_name=backend._object_key(path))
            except Exception:
                logger.warning("image rollback failed operation={}", operation)
        raise
    for file in files:
        backend.notify_output_file("output/" + file["file_name"], file["size"], file_events.SOURCE_WRITE)
    return files


def workspace_session(backend, entries, *, user_id, tenant_id, scope, intake=None, text=""):
    sources = []
    for index, entry in enumerate(entries):
        name = (
            entry.get("original_filename")
            or entry.get("file_name")
            or entry.get("filename")
            or entry.get("name")
            or PurePosixPath(str(entry.get("filepath") or "").split("?")[0]).name
        )
        if not image_filename(name):
            continue

        def read(i=index, item=entry):
            return _read_original(backend, intake.stored_entry(i) if intake else item)

        sources.append(
            ImageSource(
                name,
                read,
                str(entry.get("file_id") or index),
                "工作区" if entry.get("workspace_file_id") else "本轮附件",
            )
        )
    return ImageSession(
        user_id=user_id,
        tenant_id=tenant_id,
        scope=scope,
        inputs=sources,
        before_read=intake.wait if intake else None,
        publish=lambda operation, images: _publish(backend, operation, images),
        required=bool(sources) or needs_image(text),
        unavailable=unclear_selection(text, len(sources)),
    )
