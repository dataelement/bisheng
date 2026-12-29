"""An assistant's existing upload checks capabilities on the SAME MCP connection."""

import json
from contextlib import asynccontextmanager

import pytest

from bisheng.mcp_manage.clients.base import BaseMcpClient
from bisheng.mcp_manage.langchain.tool import McpTool


class Connection(BaseMcpClient):
    def __init__(self, capability):
        self.calls = []
        self.capability = capability

    @asynccontextmanager
    async def get_transport(self):
        yield None, None

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name.endswith("upload_capabilities"):
            return json.dumps({"isError": False, "structuredContent": self.capability})
        return json.dumps({"isError": False, "structuredContent": {"upload_outcome": "uploaded"}})


def _tool(capability, prefix="seedmind_"):
    client = Connection(capability)
    tool = McpTool(
        name="assistant_upload",
        description="upload",
        mcp_client=client,
        mcp_tool_name=prefix + "knowledge_file_upload",
        arg_schema={},
    )
    return tool, client


def _cap(**changes):
    return {
        "schema_version": 1,
        "status": "known",
        "knowledge_id": 7,
        "parent_id": None,
        "resource_type": 3,
        "supported_extensions": ["txt"],
        "filename_rule": "last_suffix_case_insensitive",
        "rule_version": "revision",
        **changes,
    }


async def test_unsupported_file_is_skipped_without_invoking_upload():
    tool, connection = _tool(_cap())
    result = json.loads(await tool.arun(knowledge_id=7, file_name="a.exe", content_base64="YQ=="))
    assert result["structuredContent"]["upload_outcome"] == "skipped"
    assert [name for name, _ in connection.calls] == ["seedmind_knowledge_upload_capabilities"]


@pytest.mark.parametrize("prefix", ["bisheng_", "seedmind_"])
async def test_supported_upload_uses_one_connection_and_unchanged_arguments(prefix):
    tool, connection = _tool(_cap(), prefix)
    arguments = {"knowledge_id": 7, "file_name": "a.TXT", "content_base64": "YQ=="}
    await tool.arun(**arguments)
    assert connection.calls == [
        (prefix + "knowledge_upload_capabilities", {"knowledge_id": 7, "parent_id": None}),
        (prefix + "knowledge_file_upload", arguments),
    ]


@pytest.mark.parametrize(
    "capability",
    [
        None,
        {},
        _cap(status="unknown"),
        _cap(knowledge_id=8),
        _cap(supported_extensions="txt"),
        _cap(schema_version=True),
        _cap(schema_version=2),
        _cap(parent_id=9),
        _cap(supported_extensions=[".txt"]),
        {key: value for key, value in _cap().items() if key != "parent_id"},
    ],
)
async def test_unknown_or_wrong_target_pauses_instead_of_claiming_unsupported(capability):
    tool, connection = _tool(capability)
    result = json.loads(await tool.arun(knowledge_id=7, file_name="a.txt", content_base64="YQ=="))
    assert result["isError"] is True
    assert len(connection.calls) == 1


async def test_cancel_does_not_require_upload_capabilities():
    tool, connection = _tool(None)
    await tool.arun(knowledge_id=7, confirmation_token="a" * 32, decision="cancel")
    assert len(connection.calls) == 1 and connection.calls[0][0].endswith("file_upload")


async def test_empty_supported_set_is_known_and_capabilities_are_not_cached():
    tool, connection = _tool(_cap(supported_extensions=[]))
    arguments = {"knowledge_id": 7, "file_name": "a.txt", "content_base64": "YQ=="}
    first = json.loads(await tool.arun(**arguments))
    assert first["isError"] is False and first["structuredContent"]["upload_outcome"] == "skipped"
    connection.capability = _cap()
    await tool.arun(**arguments)
    assert len(connection.calls) == 3


async def test_confirmation_replace_uses_current_capability_and_leaves_stored_name_to_server():
    tool, connection = _tool(_cap())
    await tool.arun(knowledge_id=7, confirmation_token="a" * 32, decision="replace")
    assert len(connection.calls) == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/a%2EPDF?download=1",
        "https://example.invalid/report.PDF/",
        "https://example.invalid/a%5Creport.PDF",
    ],
)
async def test_url_name_uses_the_same_decoded_last_suffix_as_server(url):
    tool, connection = _tool(_cap(supported_extensions=["pdf"]))
    await tool.arun(knowledge_id=7, file_url=url)
    assert len(connection.calls) == 2


@pytest.mark.parametrize(
    "source",
    [
        {"file_name": " report.txt ", "content_base64": "YQ=="},
        {"file_url": "https://example.invalid/%20report.txt%20"},
    ],
)
async def test_trailing_suffix_space_is_not_silently_normalized_into_a_supported_type(source):
    tool, connection = _tool(_cap())
    result = json.loads(await tool.arun(knowledge_id=7, **source))
    assert result["structuredContent"]["upload_outcome"] == "skipped"
    assert len(connection.calls) == 1


async def test_legacy_text_envelope_works_without_reflecting_upstream_errors(monkeypatch):
    from unittest.mock import AsyncMock

    tool, connection = _tool(None)
    monkeypatch.setattr(
        connection,
        "call_tool",
        AsyncMock(
            side_effect=[
                json.dumps(
                    {
                        "content": [{"type": "text", "text": json.dumps(_cap())}],
                        "isError": False,
                        "structuredContent": None,
                    }
                ),
                "uploaded-result",
            ]
        ),
    )
    assert await tool.arun(knowledge_id=7, file_name="a.txt", content_base64="YQ==") == "uploaded-result"
    monkeypatch.setattr(connection, "call_tool", AsyncMock(side_effect=RuntimeError("sensitive upstream detail")))
    result = await tool.arun(knowledge_id=7, file_name="a.txt", content_base64="YQ==")
    assert "sensitive upstream detail" not in result and json.loads(result)["isError"] is True
