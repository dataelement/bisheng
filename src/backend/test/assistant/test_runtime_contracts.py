"""Runtime scope and additive schema contracts (AC-41, AC-46, AC-66)."""

from dataclasses import replace

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from bisheng.assistant.domain.models.runtime import (
    AssistantSkillBinding,
    AssistantWorkspace,
    AssistantWorkspaceFile,
)
from bisheng.assistant.domain.schemas.runtime import ContextCreateRequest
from bisheng.chat_session.domain.session_subject import SessionSubject


def test_runtime_tables_are_tenant_owned_and_have_bounded_unique_keys():
    for model in (AssistantSkillBinding, AssistantWorkspace, AssistantWorkspaceFile):
        table = model.__table__
        assert {"tenant_id", "create_time", "update_time"} <= set(table.c.keys())
        assert table.c.tenant_id.index
        ddl = str(CreateTable(table).compile(dialect=mysql.dialect()))
        assert "JSON_EXTRACT" not in ddl and "ON UPDATE" not in ddl
        for constraint in table.constraints:
            if constraint.name:
                assert len(constraint.name) <= 30


@pytest.mark.parametrize("channel", ["assistant_openai", "assistant_openapi_ws", "assistant_evaluation"])
def test_assistant_openapi_is_ephemeral_even_with_chat_id(runtime_context, channel):
    assert replace(runtime_context, source_channel=channel).mode == "ephemeral"


def test_workflow_api_is_persistent_and_has_node_identity(runtime_context):
    with pytest.raises(ValueError, match="requires a node"):
        replace(runtime_context, source_channel="workflow_openapi")
    assert replace(runtime_context, source_channel="workflow_openapi", node_id="node-a").mode == "persistent"


def test_debug_requires_window_and_exact_owner(runtime_context):
    with pytest.raises(ValueError, match="window and owner"):
        replace(runtime_context, source_channel="assistant_debug")
    assert (
        replace(runtime_context, source_channel="assistant_debug", context_id="window-a", debug_owner_id=7).mode
        == "debug"
    )


def test_subject_cannot_escape_execution_tenant(runtime_context):
    with pytest.raises(ValueError, match="tenant disagree"):
        replace(runtime_context, subject=SessionSubject.natural_person(tenant_id=202, user_id=7))


def test_request_cannot_supply_runtime_ownership():
    with pytest.raises(ValidationError):
        ContextCreateRequest(assistant_id="assistant-a", tenant_id=202, source_channel="assistant_chat")
