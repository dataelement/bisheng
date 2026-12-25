"""Expert-suite additions to the open MCP surface: folders, tags, move, delete_status, duplicate uploads.

These tools and the personal-token write access exist for the COFCO "SeedMind Expert" suite
(see docs/api/open-mcp.md, section 专家套件专用工具).
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bisheng.bootstrap.open_api_knowledge import mark_existing_upload
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_endpoints.domain.schemas.filelib import OpenFileMove
from bisheng.open_mcp import contracts
from bisheng.open_mcp.registry import TOOL_REGISTRY, list_tools_for

SUITE_WRITE_TOOLS = {
    "bisheng_knowledge_folder_create",
    "bisheng_knowledge_file_move",
    "bisheng_knowledge_tag_create",
    "bisheng_knowledge_file_tags_set",
    "bisheng_knowledge_upload_token",
}


def _pat(scopes):
    return OpenApiPrincipal(
        credential_id=1, actor_kind="natural_person", actor_id=2, actor_name="emp", tenant_id=3,
        mode="S", scopes=scopes, authorization_subject_type="user", authorization_subject_id=2,
        effective_user_id=2, resource_owner_user_id=2,
    )


def test_suite_tools_are_registered_with_the_right_scope_and_pat_flag():
    for name in SUITE_WRITE_TOOLS:
        assert TOOL_REGISTRY[name].scope == "knowledge:write" and TOOL_REGISTRY[name].allow_pat, name
    assert TOOL_REGISTRY["bisheng_knowledge_tag_list"].scope == "knowledge:read"
    assert TOOL_REGISTRY["bisheng_knowledge_tag_list"].allow_pat


def test_read_only_pat_sees_tag_list_but_none_of_the_suite_writes():
    names = {t.name for t in list_tools_for(_pat(frozenset({"knowledge:read"})))}
    assert "bisheng_knowledge_tag_list" in names
    assert not names & (SUITE_WRITE_TOOLS | {"bisheng_knowledge_create", "bisheng_knowledge_file_upload"})


def test_write_pat_never_sees_delete_tools():
    names = {t.name for t in list_tools_for(_pat(frozenset({"knowledge:read", "knowledge:write"})))}
    assert SUITE_WRITE_TOOLS <= names
    assert not names & {
        "bisheng_knowledge_delete", "bisheng_knowledge_clear",
        "bisheng_knowledge_file_delete", "bisheng_knowledge_files_delete",
    }


def test_file_move_input_limits_items_and_types():
    ok = OpenFileMove.model_validate({"knowledge_id": 1, "items": [{"id": 2, "type": "file"}]})
    assert ok.target_space_id is None and ok.target_folder_id is None
    with pytest.raises(ValidationError):
        OpenFileMove.model_validate({"knowledge_id": 1, "items": []})
    with pytest.raises(ValidationError):
        OpenFileMove.model_validate({"knowledge_id": 1, "items": [{"id": i, "type": "file"} for i in range(1, 52)]})
    with pytest.raises(ValidationError):
        OpenFileMove.model_validate({"knowledge_id": 1, "items": [{"id": 2, "type": "space"}]})
    with pytest.raises(ValidationError):
        OpenFileMove.model_validate({"knowledge_id": 1, "items": [{"id": 2, "type": "file"}], "extra": 1})


def test_folder_and_tag_inputs_are_strict():
    assert contracts.FolderCreateInput.model_validate({"knowledge_id": 1, "name": "采购合同"}).parent_id is None
    with pytest.raises(ValidationError):
        contracts.FolderCreateInput.model_validate({"knowledge_id": 1, "name": ""})
    with pytest.raises(ValidationError):
        contracts.FolderCreateInput.model_validate({"knowledge_id": "1", "name": "x"})
    with pytest.raises(ValidationError):
        contracts.SpaceTagCreateInput.model_validate({"knowledge_id": 1, "tag_name": "x" * 101})


def test_recycle_list_contract_accepts_the_server_time_the_http_endpoint_returns():
    data = contracts.RecycleListData.model_validate(
        {"data": [], "page_size": 10, "has_more": False, "next_cursor": None, "server_time": "2026-12-14T12:42:57Z"}
    )
    assert data.server_time is not None
    assert contracts.RecycleListData.model_validate(
        {"data": [], "page_size": 10, "has_more": False, "next_cursor": None}
    ).server_time is None


def test_file_item_delete_status_only_accepts_the_documented_values():
    base = {"id": 1, "knowledge_id": 2, "file_name": "a.txt", "file_type": 1}
    assert contracts.FileItem.model_validate(base).delete_status is None
    assert contracts.FileItem.model_validate({**base, "delete_status": "pending"}).delete_status == "pending"
    assert contracts.FileItem.model_validate({**base, "delete_status": "deleting"}).delete_status == "deleting"
    with pytest.raises(ValidationError):
        contracts.FileItem.model_validate({**base, "delete_status": "trashed"})


def test_mark_existing_upload_compares_ids_not_clocks():
    # 新建的文件 id 一定大于上传前的最大 id；返回的 id 不大于它，就是已有文件
    assert mark_existing_upload({}, 101, 100)["already_exists"] is False
    assert mark_existing_upload({}, 100, 100)["already_exists"] is True
    assert mark_existing_upload({}, 7, 100)["already_exists"] is True
    # 数据库机器和后端机器的时钟差多大都不影响判断：函数根本不看时间
    assert mark_existing_upload({"existing_create_time": "anything"}, 250, 249)["already_exists"] is False
    # 拿不到 id 时不误报
    assert mark_existing_upload({}, None, 100)["already_exists"] is False
    assert mark_existing_upload({}, "x", 100)["already_exists"] is False


@pytest.mark.asyncio
async def test_trashing_an_item_already_in_the_recycle_bin_is_invalid_not_a_second_direct(monkeypatch):
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle_repo
    from bisheng.knowledge.domain.services import knowledge_space_recycle_approval as approval

    row = SimpleNamespace(id=7, knowledge_id=5, file_type=1, file_level_path="", file_size=1)
    monkeypatch.setattr(approval.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[row]))
    monkeypatch.setattr(approval, "get_current_tenant_id", lambda: 1)
    locked = AsyncMock(return_value={7})
    monkeypatch.setattr(recycle_repo, "locked_ids", locked)
    owner, change_service = AsyncMock(), AsyncMock()

    results = await approval.request_recycle_mutations(owner, change_service, 5, [(7, None)])

    assert [r.decision for r in results] == ["invalid"]
    assert results[0].error_code == 18074
    owner.build_file_change_command.assert_not_awaited()
    change_service.request_changes.assert_not_awaited()
    locked.assert_awaited_once()


@pytest.mark.asyncio
async def test_restoring_does_not_consult_the_recycle_lock_check(monkeypatch):
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle_repo
    from bisheng.knowledge.domain.services import knowledge_space_recycle_approval as approval

    monkeypatch.setattr(approval.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(approval, "get_current_tenant_id", lambda: 1)
    locked = AsyncMock(return_value={7})
    monkeypatch.setattr(recycle_repo, "locked_ids", locked)

    results = await approval.request_recycle_mutations(AsyncMock(), AsyncMock(), 5, [(7, None)], restore=True)

    assert [r.decision for r in results] == ["invalid"]  # row missing => not found, unrelated to the lock
    locked.assert_not_awaited()


@pytest.mark.parametrize("name", ["   ", "a/b", "a\\b", ".", ".."])
def test_folder_name_rejects_blank_and_path_separators(name):
    with pytest.raises(ValidationError):
        contracts.FolderCreateInput.model_validate({"knowledge_id": 1, "name": name})


def test_folder_name_is_stripped():
    assert contracts.FolderCreateInput.model_validate({"knowledge_id": 1, "name": "  采购合同 "}).name == "采购合同"


def test_upload_token_tool_is_a_personal_write_tool_bound_to_space_folder_and_size():
    from bisheng.open_api.domain.services.personal_token_service import (
        PURPOSE_AUDIT_PREFIXES,
        PURPOSE_TOKEN_NAMES,
        TOKEN_PURPOSE_UPLOAD,
        UPLOAD_TOKEN_TTL_MINUTES,
    )

    definition = TOOL_REGISTRY["bisheng_knowledge_upload_token"]
    assert definition.scope == "knowledge:write"
    assert definition.source_route == "/api/v2/filelib/upload_token"
    assert contracts.UploadTokenInput.model_validate({"knowledge_id": 1, "file_size": 10}).parent_id is None
    with pytest.raises(ValidationError):
        contracts.UploadTokenInput.model_validate({})
    # The upload slot is separate from the connector token, so issuing it never revokes the connector.
    assert PURPOSE_TOKEN_NAMES[TOKEN_PURPOSE_UPLOAD] not in {
        name for purpose, name in PURPOSE_TOKEN_NAMES.items() if purpose != TOKEN_PURPOSE_UPLOAD
    }
    assert PURPOSE_AUDIT_PREFIXES[TOKEN_PURPOSE_UPLOAD] == "open_api.upload_token"
    assert UPLOAD_TOKEN_TTL_MINUTES == 10


@pytest.mark.asyncio
@pytest.mark.parametrize("parent_id", [None, 7])
async def test_upload_token_tool_passes_request_and_binding_to_issuer(monkeypatch, parent_id):
    from bisheng.bootstrap import open_api_knowledge as oak
    from bisheng.open_mcp.tools.file import issue_upload_token

    calls = []

    async def fake_issue(request, **kwargs):
        calls.append((request, kwargs))
        return {
            "token": "upload-ticket",
            "expires_at": None,
            "ttl_seconds": 600,
            "upload_path": "/api/v2/filelib/file/101",
            "parent_id": kwargs["parent_id"],
            "max_bytes": 10,
        }

    monkeypatch.setattr(oak, "issue_upload_token", fake_issue)
    arguments = contracts.UploadTokenInput.model_validate(
        {"knowledge_id": 101, "parent_id": parent_id, "file_size": 10}
    )

    result = await issue_upload_token(arguments)

    assert result.token == "upload-ticket"
    assert result.parent_id == parent_id
    assert len(calls) == 1
    request, kwargs = calls[0]
    assert request.url.path == "/api/v2/mcp"
    assert kwargs == {"knowledge_id": 101, "parent_id": parent_id, "file_size": 10}


@pytest.mark.asyncio
async def test_same_name_upload_with_different_content_is_rejected(monkeypatch):
    from types import SimpleNamespace

    from bisheng.bootstrap.open_api_knowledge import reject_name_conflict
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    async def fake_query(file_id):
        return SimpleNamespace(md5="aaa")

    monkeypatch.setattr(KnowledgeFileDao, "query_by_id", staticmethod(fake_query))
    # 新建的文件（id 大于上传前的最大 id）：不检查
    await reject_name_conflict(11, 10, "bbb")
    # 返回的是已有文件，内容一致：放行，调用方标 already_exists
    await reject_name_conflict(5, 10, "aaa")
    # 返回的是已有文件，内容不同：同名冲突
    with pytest.raises(SpaceFileNameDuplicateError):
        await reject_name_conflict(5, 10, "bbb")


@pytest.mark.parametrize("name", ["a/b", "a\\b", ".", ".."])
def test_rest_folder_create_rejects_the_same_names_as_mcp(name):
    from bisheng.open_endpoints.domain.schemas.filelib import OpenSpaceFolderCreate

    with pytest.raises(ValidationError):
        OpenSpaceFolderCreate.model_validate({"name": name})


def test_rest_folder_create_accepts_a_normal_name():
    from bisheng.open_endpoints.domain.schemas.filelib import OpenSpaceFolderCreate

    assert OpenSpaceFolderCreate.model_validate({"name": " 采购合同 "}).name == "采购合同"
