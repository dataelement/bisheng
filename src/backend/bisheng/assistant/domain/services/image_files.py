"""Expose only the current assistant workspace and batch's selected originals."""

from hashlib import sha256
from pathlib import PurePosixPath

from bisheng.tool.domain.services.image_runtime import (
    ImageGenerationError,
    ImageSession,
    ImageSource,
    history_request,
    image_filename,
    needs_image,
    output_name,
    unclear_selection,
)


def assistant_session(run, backend, user_id, files, text, *, missing=False):
    records = {**backend.committed, **backend.writes}
    paths = [f["workspace_path"] for f in files if image_filename(f.get("file_name"))]
    requested = history_request(text)
    if not paths and requested:
        # Only the most recent version of the requested kind. Multiple pictures
        # from the same operation need a fresh, explicit user selection.
        # Reselecting an output creates a read-only upload of the same version.
        generated = {
            (PurePosixPath(path).name, row.content_hash)
            for path, row in backend.committed.items()
            if row.role == "output" and path.startswith("output/image_")
        }
        candidates = [
            (path, row)
            for path, row in backend.committed.items()
            if row.role == requested
            and image_filename(path)
            and (requested != "input" or (PurePosixPath(path).name, row.content_hash) not in generated)
            and (requested == "input" or path.startswith("output/image_"))
        ]
        if candidates:
            # Repository order is the workspace path, not the publication time.
            latest = max(str(getattr(row, "update_time", "")) for _, row in candidates)
            # One publication may span multiple timestamp ticks. Never pick only its last file.
            runs = {
                row.last_run_id
                for _, row in candidates
                if str(getattr(row, "update_time", "")) == latest and getattr(row, "last_run_id", None)
            }
            paths = [
                path
                for path, row in candidates
                if str(getattr(row, "update_time", "")) == latest or getattr(row, "last_run_id", None) in runs
            ]
        if len(paths) != 1:
            paths, missing = [], True

    def write_outputs(images):
        written = []
        try:
            for name, data in images:
                row = backend.put_file(f"output/{name}", data)
                written.append(
                    {"file_name": name, "size": len(data), "content_hash": row.content_hash, "run": backend.run.run_id}
                )
        except Exception:
            # The workspace transaction only publishes files still in writes.
            for file in written:
                backend.writes.pop("output/" + file["file_name"], None)
            raise
        return written

    def publish(operation, images):
        return write_outputs((output_name(operation, i, mime), data) for i, (data, mime) in enumerate(images, 1))

    def restore(files):
        # The carrier may have stopped after the immutable objects were written
        # but before the workspace transaction. Re-publish under the new lease.
        def originals():
            for file in files:
                name = file["file_name"]
                key = f"{backend.workspace_prefix}/runs/{file['run']}/{file['content_hash']}/output/{name}"
                data = backend.store.get(key)
                if not data or sha256(data).hexdigest() != file["content_hash"]:
                    raise ImageGenerationError("已保存的成图无法恢复，请核对原结果。")
                yield name, data

        write_outputs(originals())

    sources = [
        ImageSource(
            PurePosixPath(path).name,
            lambda path=path: backend._materialize(path),
            PurePosixPath(path).name if path.startswith("uploads/") else path,
            "上轮成图" if path.startswith("output/") else "原件",
            records[path].content_hash,
        )
        for path in paths
    ]
    return ImageSession(
        user_id=user_id,
        tenant_id=run.tenant_id,
        scope=f"assistant:{run.workspace_id}:{run.run_id}:{run.batch_key}",
        inputs=sources,
        publish=publish,
        restore_outputs=restore,
        required=bool(sources) or missing or needs_image(text),
        unavailable=missing or unclear_selection(text, len(sources)),
    )
