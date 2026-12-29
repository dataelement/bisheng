from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_mcp.registry import SOURCE_ALLOWLIST, TOOL_DEFINITIONS, TOOL_REGISTRY, list_tools_for

EXPECTED_SOURCES = {
    ("GET", "/api/v2/filelib/"),
    ("POST", "/api/v2/filelib/"),
    ("PUT", "/api/v2/filelib/"),
    ("DELETE", "/api/v2/filelib/{knowledge_id}"),
    ("DELETE", "/api/v2/filelib/clear/{knowledge_id}"),
    ("POST", "/api/v2/filelib/retrieve"),
    ("POST", "/api/v2/filelib/file/{knowledge_id}"),
    ("GET", "/api/v2/filelib/file/list"),
    ("GET", "/api/v2/filelib/upload_capabilities"),
    ("DELETE", "/api/v2/filelib/file/{file_id}"),
    ("POST", "/api/v2/filelib/delete_file"),
    ("GET", "/api/v2/filelib/recycle_bin"),
    ("POST", "/api/v2/filelib/recycle_bin/trash"),
    ("POST", "/api/v2/filelib/recycle_bin/restore"),
    ("POST", "/api/v2/filelib/folder/{knowledge_id}"),
    ("POST", "/api/v2/filelib/file/move"),
    ("POST", "/api/v2/filelib/upload_token"),
    ("GET", "/api/v2/filelib/tag/{knowledge_id}"),
    ("POST", "/api/v2/filelib/tag/{knowledge_id}"),
    ("POST", "/api/v2/filelib/file/tags"),
}


def _principal(*, actor_kind="service_account", scopes=frozenset({"knowledge:read", "knowledge:write"})):
    natural_person = actor_kind == "natural_person"
    return OpenApiPrincipal(
        credential_id=1,
        actor_kind=actor_kind,
        actor_id=2,
        actor_name="caller",
        tenant_id=3,
        resource_owner_user_id=2,
        scopes=scopes,
        authorization_subject_type="user" if natural_person else "service_account",
        authorization_subject_id=2,
        effective_user_id=2 if natural_person else None,
    )


def test_allowlist_is_explicit_and_bidirectional():
    assert len(TOOL_DEFINITIONS) == len(TOOL_REGISTRY) == 21
    assert SOURCE_ALLOWLIST == EXPECTED_SOURCES


def test_read_only_pat_discovers_the_six_read_tools():
    tools = list_tools_for(_principal(actor_kind="natural_person", scopes=frozenset({"knowledge:read"})))
    assert {tool.name for tool in tools} == {
        "bisheng_knowledge_list",
        "bisheng_knowledge_retrieve",
        "bisheng_knowledge_file_list",
        "bisheng_knowledge_recycle_list",
        "bisheng_knowledge_tag_list",
        "bisheng_knowledge_upload_capabilities",
    }


def test_service_account_discovery_obeys_scope():
    tools = list_tools_for(_principal(scopes=frozenset({"knowledge:write"})))
    assert len(tools) == 15
    assert all(TOOL_REGISTRY[tool.name].scope == "knowledge:write" for tool in tools)


def test_writable_pat_discovers_only_the_expert_suite_writes_and_never_deletes():
    """The expert suite needs create/update/upload, folders, move, recycle and tags; deletes stay hidden."""
    tools = list_tools_for(_principal(actor_kind="natural_person", scopes=frozenset({"knowledge:write"})))
    assert {tool.name for tool in tools} == {
        "bisheng_knowledge_file_rename",
        "bisheng_knowledge_create",
        "bisheng_knowledge_update",
        "bisheng_knowledge_file_upload",
        "bisheng_knowledge_folder_create",
        "bisheng_knowledge_file_move",
        "bisheng_knowledge_recycle_trash",
        "bisheng_knowledge_recycle_restore",
        "bisheng_knowledge_tag_create",
        "bisheng_knowledge_file_tags_set",
        "bisheng_knowledge_upload_token",
    }
