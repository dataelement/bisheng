"""Preflight the existing knowledge uploader without changing its credentials.

No cache: every attempted upload observes the same connection's current target
capabilities. The server remains authoritative at registration/confirmation.
"""

import json

from loguru import logger

from bisheng.knowledge.domain.upload_file_name import upload_type_source_name

_UPLOAD_NAMES = {
    "bisheng_knowledge_file_upload": "bisheng_knowledge_upload_capabilities",
    "seedmind_knowledge_file_upload": "seedmind_knowledge_upload_capabilities",
}


def _result(payload, *, error=False):
    return json.dumps(
        {
            "isError": error,
            "structuredContent": payload,
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        },
        ensure_ascii=False,
    )


def _unavailable():
    return _result(
        {
            "error": {
                "code": "UPLOAD_CAPABILITIES_UNAVAILABLE",
                "message": "The target upload capabilities are unavailable or incompatible. Upload was not submitted; do not classify the file as unsupported or retry another backend to bypass this check.",
            }
        },
        error=True,
    )


def _payload(raw):
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict) or raw.get("isError", False) is not False:
        return None
    if raw.get("structuredContent") is not None:
        return raw["structuredContent"]
    content = raw.get("content")
    if isinstance(content, list) and len(content) == 1 and content[0].get("type") == "text":
        return json.loads(content[0]["text"])
    return None


def _valid(cap, arguments):
    required = {
        "schema_version",
        "status",
        "knowledge_id",
        "parent_id",
        "resource_type",
        "supported_extensions",
        "filename_rule",
        "rule_version",
    }
    if not isinstance(cap, dict) or not required.issubset(cap):
        return False
    extensions = cap.get("supported_extensions")
    return (
        type(cap.get("schema_version")) is int
        and cap["schema_version"] == 1
        and cap.get("status") == "known"
        and type(cap.get("knowledge_id")) is int
        and cap["knowledge_id"] == arguments.get("knowledge_id")
        and cap.get("parent_id") == arguments.get("parent_id")
        and (cap.get("parent_id") is None or type(cap["parent_id"]) is int)
        and type(cap.get("resource_type")) is int
        and cap["resource_type"] in {0, 1, 3}
        and cap.get("filename_rule") == "last_suffix_case_insensitive"
        and isinstance(cap.get("rule_version"), str)
        and bool(cap["rule_version"])
        and isinstance(extensions, list)
        and all(isinstance(ext, str) and ext.isascii() and ext.isalnum() and ext == ext.lower() for ext in extensions)
    )


async def preflight_knowledge_upload(client, tool_name, arguments):
    """Return a tool observation when blocked/skipped, otherwise None to upload."""
    capability_name = _UPLOAD_NAMES.get(tool_name)
    if capability_name is None:
        return None
    if not isinstance(arguments, dict):
        return _unavailable()
    if arguments.get("confirmation_token") and arguments.get("decision") == "cancel":
        return None
    try:
        raw = await client.call_tool(
            capability_name,
            {
                "knowledge_id": arguments.get("knowledge_id"),
                "parent_id": arguments.get("parent_id"),
            },
        )
        capability = _payload(raw)
        if not _valid(capability, arguments):
            return _unavailable()
        if arguments.get("confirmation_token") and arguments.get("decision") == "replace":
            # The confirmation store owns the incoming name. Never substitute
            # the existing file's extension; the server rechecks the stored name.
            return None
        file_name = arguments.get("file_name")
        if file_name is not None and not isinstance(file_name, str):
            return _unavailable()
        if file_name is None and not arguments.get("file_url"):
            return _unavailable()
        file_name = upload_type_source_name(file_name, arguments.get("file_url"))
        extension = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
        if extension not in capability["supported_extensions"]:
            return _result(
                {
                    "upload_outcome": "skipped",
                    "reason": "unsupported_file_type",
                    "file_name": file_name,
                    "message": "The current target does not support this file type; upload was skipped.",
                }
            )
    except Exception as exc:
        # Upstream errors can contain connection details. Do not reflect them.
        logger.warning("Knowledge upload capability preflight failed ({})", type(exc).__name__)
        return _unavailable()
    return None
