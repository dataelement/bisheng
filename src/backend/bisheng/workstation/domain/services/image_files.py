"""Turn ordered workspace selectors into normal attachments after checking ownership."""

from uuid import uuid4

from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.chat_session.domain.repositories.workflow_file_repository import WorkflowFileRepository
from bisheng.common.errcode.http_error import NotFoundError
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersionDao
from bisheng.tool.domain.services.image_runtime import history_request, image_filename


def _name(item):
    return item.get("file_name") or item.get("original_filename") or item.get("filename") or item.get("name") or ""


def _images(items):
    return [item for item in items if isinstance(item, dict) and image_filename(_name(item))]


async def resolve_image_selections(data, conversation, user):
    """Never sign a client-supplied object key, filename or URL."""
    files = list(data.files or [])
    history = history_request(data.text or "") if not _images(files) else None
    if not history and not any("workspace_file_id" in item for item in files):
        return
    chat_id = conversation.chat_id
    owner = await ChatSessionService._own_conversation_or_raise(chat_id, user)
    rows = await WorkflowFileRepository.attachment_messages(chat_id)
    candidates = _images(ChatSessionService._attachment_objects(rows, owner))
    if history:
        for row in reversed(rows):
            if bool(getattr(row, "is_bot", False)) != (history == "output"):
                continue
            previous = _images(ChatSessionService._attachment_objects([row], owner))
            if history == "input":
                # A reselected answer appears on the user's next message too.
                previous = [item for item in previous if "/answers/" not in (item.get("object_name") or "")]
            if not previous:
                continue
            if len(previous) == 1:
                files.append({"workspace_file_id": previous[0]["file_id"]})
            break
        else:
            versions = await LinsightSessionVersionDao.get_session_versions_by_session_id(chat_id)
            if versions:
                latest = versions[0]
                items = (latest.output_result or {}).get("final_files") if history == "output" else latest.files
                previous = _images(items or [])
                if len(previous) == 1 and previous[0].get("file_id"):
                    files.append({"workspace_file_id": previous[0]["file_id"], "workspace_version_id": latest.id})

    for index, selector in enumerate(files):
        if "workspace_file_id" not in selector:
            continue
        file_id = selector.get("workspace_file_id")
        version_id = selector.get("workspace_version_id")
        if not isinstance(file_id, str) or not file_id:
            raise NotFoundError.http_exception()
        if version_id:
            version = await LinsightSessionVersionDao.get_by_id(version_id)
            if not version or version.session_id != chat_id or version.user_id != user.user_id:
                raise NotFoundError.http_exception()
            results = _images((version.output_result or {}).get("final_files") or [])
            matches = [item for item in results + _images(version.files or []) if str(item.get("file_id")) == file_id]
            if len(matches) != 1:
                raise NotFoundError.http_exception()
            match = matches[0]
            is_result = match in results
            key = match.get("file_url" if is_result else "original_file_path") or ""
            prefix = f"linsight/final_result/{version.id}/" if is_result else f"linsight/{version.id}/"
            if not key.startswith(prefix) or ".." in key.split("/"):
                raise NotFoundError.http_exception()
        else:
            matches = [item for item in candidates if str(item.get("file_id")) == file_id]
            if len({(item.get("object_name"), _name(item)) for item in matches}) > 1:
                raise NotFoundError.http_exception()
            match = matches[-1] if matches else None
            if not match:
                # Only unique event aliases are safe. A reused path can have several answer copies.
                aliases = [item for item in candidates if item.get("workspace_file_id") == file_id]
                if len(aliases) == 1:
                    match = aliases[0]
            if not match or match.get("_workflow_image"):
                raise NotFoundError.http_exception()
            key = match["object_name"]
        if selector.get("file_name") not in (None, _name(match)):
            raise NotFoundError.http_exception()
        storage = await get_minio_storage()
        files[index] = {
            "file_id": uuid4().hex,
            "file_name": _name(match),
            "filename": _name(match),
            "size": match.get("size"),
            "workspace_file_id": file_id,
            "filepath": await storage.get_share_link(key),
            "object_name": key,
            "type": match.get("type") or "image",
        }
    data.files = files
