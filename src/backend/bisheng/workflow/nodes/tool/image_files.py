"""Workflow image variables. Only producers may register files in this graph run."""

import hashlib
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.core.storage.minio.signed_reference import download_signed_reference
from bisheng.tool.domain.services.image_runtime import (
    ImageSession,
    ImageSource,
    digest,
    image_filename,
    needs_image,
    output_name,
)
from bisheng_langchain.gpts.tools.image_generation.tool import MAX_INPUT_BYTES, ImageGenerationError


def signed_source(value, name=None, content_hash=None):
    name = name or PurePosixPath(unquote(urlsplit(value).path)).name
    if not image_filename(name):
        raise ImageGenerationError("绑定项不是图片，请重新选择图片变量。")

    def read():
        response = download_signed_reference(value, get_minio_storage_sync())
        try:
            return response.read(MAX_INPUT_BYTES + 1)
        finally:
            response.close()
            response.release_conn()

    return ImageSource(name, read, digest(value.split("?")[0]), "上游图片", content_hash)


def record_delivery(node, output_key, lines, files):
    """Keep image download capabilities in the run registry, outside model-visible variables."""
    if not lines:
        return ""
    display, private = [], []
    for line, file in zip(lines.splitlines(), files, strict=True):
        name, _, link = line.rpartition(" ")
        if not name or not link or file["file_name"] != name:
            raise ImageGenerationError("助手交付文件不可用。")
        private.append({"name": name, "path": link, "file_id": file["file_id"], "content_hash": file["content_hash"]})
        display.append(name if image_filename(name) else line)
    value = "\n".join(display)
    outputs = getattr(node.graph_state, "_file_outputs", {})
    outputs[f"{node.id}.{output_key}_deliverables"] = (digest(value), private)
    return value


def _registered(node, variable):
    value = node.graph_state.get_variable_by_str(variable)
    recorded = node.graph_state._file_outputs.get(variable)
    if not value or not recorded or recorded[0] != digest(value):
        raise ImageGenerationError("绑定文件缺失、已变更或属于其他运行，请重新执行上游节点。")
    return value, recorded[1]


def result_files(node, variable):
    value, location = _registered(node, variable)
    if variable.endswith("_deliverables") and isinstance(location, list):
        return location
    if not variable.endswith(".result_images") or not location:
        raise ImageGenerationError("请绑定上游交付的文件。")
    storage = get_minio_storage_sync()
    return [
        {
            "name": file["file_name"],
            "path": storage.get_share_link_sync(location + file["file_name"], bucket=storage.tmp_bucket),
            "file_id": file["file_id"],
            "content_hash": file["content_hash"],
        }
        for file in value
    ]


def _sources(node, variable):
    if variable.endswith((".result_images", "_deliverables")):
        for item in result_files(node, variable):
            yield signed_source(item["path"], item["name"], item["content_hash"])
        return
    value, _ = _registered(node, variable)
    if not isinstance(value, list):
        raise ImageGenerationError("请选择上游图片文件。")
    for item in value:
        if not isinstance(item, str) or not item:
            raise ImageGenerationError("绑定图片缺失，请重新选择。")
        yield signed_source(item)


def workflow_session(node, query=""):
    bindings = node.node_params.get("image_refs", [])
    if isinstance(bindings, str):
        bindings = [bindings] if bindings else []
    if not isinstance(bindings, list) or not all(isinstance(b, str) and "." in b for b in bindings):
        raise ImageGenerationError("请选择有效的参考图变量。")
    inputs = [source for variable in bindings for source in _sources(node, variable)]
    if bindings and not inputs:
        raise ImageGenerationError("绑定的参考图为空，请检查上游文件。")
    # A callback channel can span multiple jobs in one chat.
    run = node.graph_state._image_run_id
    scope = f"workflow:{node.workflow_id}:{run}:{node.id}:{node.current_step}"
    tenant_id = get_current_tenant_id()
    prefix = f"workflow/images/{tenant_id}/{node.user_id}/{digest(scope)}/"

    def register(files):
        # Rebuild only this run's private location, never a caller-provided link.
        node.graph_state._file_outputs[f"{node.id}.result_images"] = (digest(files), prefix)

    def publish(operation, images):
        storage = get_minio_storage_sync()
        files = []
        try:
            for index, (data, mime) in enumerate(images, 1):
                name = output_name(operation, index, mime)
                storage.put_object_tmp_sync(prefix + name, data, content_type=mime)
                files.append(
                    {
                        "file_id": digest(scope, name),
                        "file_name": name,
                        "content_hash": hashlib.sha256(data).hexdigest(),
                        "size": len(data),
                    }
                )
        except Exception:
            for file in files:
                storage.remove_object_sync(bucket_name=storage.tmp_bucket, object_name=prefix + file["file_name"])
            raise
        register(files)
        return files

    return ImageSession(
        user_id=node.user_id,
        tenant_id=tenant_id,
        scope=scope,
        inputs=inputs,
        publish=publish,
        restore_outputs=register,
        required=bool(bindings) or needs_image(query),
    )


def upstream_files(node, variable, output_key):
    """Batch A cannot implicitly inherit the files of batch B."""
    if variable == f"{node.id}.batch_variable":
        keys = [output["key"] for output in node.node_params["output"]]
        variable = node.node_params["batch_variable"][keys.index(output_key)]
    if variable.endswith((".result_images", "_deliverables")):
        return [
            {
                "file_name": item["name"],
                "file_url": item["path"],
                "file_id": item["file_id"],
                "content_hash": item["content_hash"],
            }
            for item in result_files(node, variable)
        ]
    value, _ = _registered(node, variable)
    return value if isinstance(value, list) else [value]
