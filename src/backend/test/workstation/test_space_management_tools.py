"""Daily chat only binds management to selected knowledge spaces and its caller."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bisheng.workstation.domain.services import chat_service


async def test_daily_chat_binds_selected_spaces_not_ordinary_libraries():
    management = SimpleNamespace(name="bisheng_knowledge_file_rename")
    builder = AsyncMock(return_value=[management])
    with (
        patch.object(chat_service, "_build_knowledge_search_tool", AsyncMock(return_value=None)),
        patch.object(chat_service, "build_assistant_space_tools", builder, create=True),
    ):
        tools, failures = await chat_service._prepare_tools(
            tool_payloads=[],
            login_user=SimpleNamespace(user_id=20, tenant_id=2),
            ws_config=SimpleNamespace(maxTokens=1000),
            citation_collector=object(),
            knowledge_bases_info=[{"id": 7, "source": "space"}, {"id": 9, "source": "organization"}],
        )
    assert management in tools, "The daily assistant has no selected-space management entry"
    assert not failures
    builder.assert_awaited_once_with(user_id=20, tenant_id=2, space_ids=[7])


def test_capability_failure_is_a_failed_tool_observation_not_a_success_card():
    from bisheng.mcp_manage.langchain.knowledge_upload import _unavailable

    assert chat_service._extract_tool_error(_unavailable()) is not None
