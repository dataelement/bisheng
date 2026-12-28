from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from bisheng.knowledge.domain.schemas.knowledge_space_schema import KnowledgeSpaceFileResponse
from bisheng.open_api.domain.services import upload_confirmation as confirmation
from bisheng.open_mcp.contracts import KnowledgeFileUploadInput, OpenFileMove

pytestmark = pytest.mark.usefixtures("configured_upload_type_source")


@pytest.fixture
def upload(monkeypatch):
    records = {}
    cache = AsyncMock()
    cache.aset.side_effect = lambda key, value, expiration: records.update({key: value})
    cache.aget.side_effect = records.get
    cache.amget.side_effect = lambda keys: [records[k] for k in keys if k in records]
    cache.adelete.side_effect = lambda key: int(records.pop(key, None) is not None)
    monkeypatch.setattr(confirmation, "get_redis_client", AsyncMock(return_value=cache))
    principal = SimpleNamespace(
        tenant_id=1, credential_id=2, actor_kind="natural_person", actor_id=3, effective_user_id=3
    )
    monkeypatch.setattr(confirmation, "get_current_open_api_principal", lambda: principal)
    monkeypatch.setattr(confirmation, "is_recycle_locked", AsyncMock(return_value=False))
    row = KnowledgeSpaceFileResponse(id=7, knowledge_id=5, file_name="a.txt", file_level_path="/8", tenant_id=1)
    staged = row.model_copy(
        update=dict(
            old_file_level_path="/原目录",
            file_level_path="/9",
            object_name="tmp/test.txt",
            remark='{"new_name":"a.txt"}',
            split_rule='{"_open_api_upload":true}',
            status=3,
        )
    )
    monkeypatch.setattr(confirmation.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=row))
    service = AsyncMock()
    service._require_file_action.return_value = row
    service._get_folder_for_action.return_value = SimpleNamespace(id=9, file_level_path="")
    command = KnowledgeFileUploadInput(knowledge_id=5, parent_id=9, file_name="a.txt", content_base64="YQ==")
    return service, command, staged, row


@pytest.mark.parametrize("decision", ["cancel", "replace"])
async def test_cross_folder_confirmation(upload, decision, monkeypatch):
    service, command, staged, row = upload
    pending = await confirmation.request_confirmation(service, command, staged, "a.txt")
    assert pending["file_level_path"] == "/8" and pending["already_exists"]
    assert "取消 / 替换" in pending["confirmation_prompt"]
    assert pending["upload_outcome"] == "confirmation_required"
    service.retry_space_files.assert_not_awaited()
    # Follow-up MCP calls use the employee's regular token after the upload ticket is consumed.
    monkeypatch.setattr(confirmation.get_current_open_api_principal(), "credential_id", 99)
    move = OpenFileMove(knowledge_id=5, target_folder_id=9, items=[{"id": 7, "type": "file"}])
    with pytest.raises(HTTPException):
        await confirmation.guard_pending_move(move)
    await confirmation.guard_pending_move(move.model_copy(update={"target_folder_id": 10}))
    reply = KnowledgeFileUploadInput(
        knowledge_id=5, parent_id=9, decision=decision, confirmation_token=pending["confirmation_token"]
    )
    with pytest.raises(HTTPException):
        await confirmation.resolve_confirmation(service, reply.model_copy(update={"parent_id": 10}))
    result = await confirmation.resolve_confirmation(service, reply)
    if decision == "cancel":
        assert result["upload_outcome"] == "cancelled" and row.file_level_path == "/8"
        service.retry_space_files.assert_not_awaited()
    else:
        assert result["upload_outcome"] == "replaced"
        service.retry_space_files.assert_awaited_once()
        obj = service.retry_space_files.await_args.args[1]["file_objs"][0]
        assert obj["split_rule"] == staged.split_rule
        assert (obj["id"], obj["object_name"], obj["file_level_path"]) == (7, "tmp/test.txt", "/9")
    with pytest.raises(HTTPException):
        await confirmation.resolve_confirmation(service, reply)


async def test_stale_confirmation_never_replaces(upload):
    service, command, staged, row = upload
    pending = await confirmation.request_confirmation(service, command, staged, "a.txt")
    row.file_level_path = "/12"
    with pytest.raises(HTTPException):
        await confirmation.resolve_confirmation(
            service,
            KnowledgeFileUploadInput(
                knowledge_id=5, parent_id=9, decision="replace", confirmation_token=pending["confirmation_token"]
            ),
        )
    service.retry_space_files.assert_not_awaited()


async def test_replacement_rechecks_current_policy_and_still_allows_cancel(upload, monkeypatch):
    from bisheng.common.errcode.knowledge import KnowledgeFileNotSupportedError
    from bisheng.knowledge.domain.services import upload_type_policy

    service, command, staged, _row = upload
    pending = await confirmation.request_confirmation(service, command, staged, "a.txt")
    monkeypatch.setattr(upload_type_policy, "current_upload_extensions", lambda: ())
    reply = KnowledgeFileUploadInput(
        knowledge_id=5, parent_id=9, decision="replace", confirmation_token=pending["confirmation_token"]
    )
    with pytest.raises(KnowledgeFileNotSupportedError):
        await confirmation.resolve_confirmation(service, reply)
    service.retry_space_files.assert_not_awaited()
    answer = await confirmation.resolve_confirmation(service, reply.model_copy(update={"decision": "cancel"}))
    assert answer["upload_outcome"] == "cancelled"


def test_cannot_replace_on_first_upload():
    with pytest.raises(ValueError):
        KnowledgeFileUploadInput(knowledge_id=5, file_name="a.txt", content_base64="YQ==", decision="replace")


async def test_mcp_upload_dispatch_pauses_before_replace(monkeypatch, upload):
    from contextlib import asynccontextmanager

    from bisheng.open_mcp import application
    from bisheng.open_mcp.tools import execute_tool

    service, command, staged, row = upload
    service.add_file.return_value = [staged]
    monkeypatch.setattr("bisheng.open_mcp.upload.get_max_upload_bytes", lambda name: 1024)
    space = SimpleNamespace(type=application.KnowledgeTypeEnum.SPACE.value, tenant_id=1)
    monkeypatch.setattr(application.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    monkeypatch.setattr(
        application, "get_open_api_operator_async", AsyncMock(return_value=SimpleNamespace(tenant_id=1))
    )
    monkeypatch.setattr(application, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(application, "_space_service", lambda *args: service)
    monkeypatch.setattr("bisheng.open_mcp.tools.file.max_file_id", AsyncMock(return_value=7))

    @asynccontextmanager
    async def repositories():
        yield application.Repositories(version=None, document=None, file=None)

    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    tool = "bisheng_knowledge_file_upload"
    pending = await execute_tool(tool, command.model_dump())
    assert pending.upload_outcome == "confirmation_required"
    service.retry_space_files.assert_not_awaited()
    result = await execute_tool(
        tool, dict(knowledge_id=5, parent_id=9, decision="replace", confirmation_token=pending.confirmation_token)
    )
    assert result.upload_outcome == "replaced"
    service.add_file.assert_awaited_once()
    assert service.add_file.await_args.kwargs["open_api_upload"] is True
    service.retry_space_files.assert_awaited_once()


@pytest.mark.parametrize("choice", ["cancel", "replace"])
async def test_personal_skill_upload_requires_a_separate_decision(monkeypatch, upload, choice):
    from io import BytesIO

    from fastapi import UploadFile

    from bisheng.open_endpoints.api.endpoints import filelib

    service, _, staged, _ = upload
    operator = SimpleNamespace(user_id=3, tenant_id=1)
    space = SimpleNamespace(type=filelib.KnowledgeTypeEnum.SPACE.value, tenant_id=1)
    monkeypatch.setattr(filelib, "_require_resolved_tenant", lambda *args: None)
    monkeypatch.setattr(filelib, "get_open_api_operator_async", AsyncMock(return_value=operator))
    monkeypatch.setattr(filelib.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    monkeypatch.setattr(filelib, "_build_space_service", lambda *args: service)
    monkeypatch.setattr(filelib, "max_file_id", AsyncMock(return_value=7))
    monkeypatch.setattr(filelib, "validate_knowledge_upload_file_size", lambda *args: None)
    monkeypatch.setattr(filelib, "build_knowledge_space_upload_stage_service", AsyncMock())
    monkeypatch.setattr(filelib, "get_approval_submission_port", lambda: None)
    changes = AsyncMock()
    changes.request_change.return_value = SimpleNamespace(decision="direct", resource=staged)
    monkeypatch.setattr(filelib, "build_knowledge_space_file_change_service", lambda *args: changes)
    monkeypatch.setattr(filelib.KnowledgeService, "save_upload_file_original_name", AsyncMock(return_value="a.txt"))
    monkeypatch.setattr(filelib, "save_uploaded_file", AsyncMock())
    file = UploadFile(file=BytesIO(b"a"), filename="a.txt", size=1)
    first = await filelib._submit_personal_space_upload(None, 5, 9, file, None, None)
    assert first.data["decision"] == "confirmation_required"
    assert first.data["file_level_path"] == "/8"
    service.retry_space_files.assert_not_awaited()
    final = await filelib._submit_personal_space_upload(
        None,
        5,
        9,
        None,
        None,
        None,
        first.data["confirmation_token"],
        choice,
    )
    assert final.data["upload_outcome"] == ("cancelled" if choice == "cancel" else "replaced")
    assert service.retry_space_files.await_count == int(choice == "replace")
    changes.request_change.assert_awaited_once()


def _patch_personal_upload(monkeypatch, upload):
    from bisheng.open_endpoints.api.endpoints import filelib

    service, _, staged, _ = upload
    space = SimpleNamespace(type=filelib.KnowledgeTypeEnum.SPACE.value, tenant_id=1)
    monkeypatch.setattr(filelib, "_require_resolved_tenant", lambda *args: None)
    monkeypatch.setattr(
        filelib, "get_open_api_operator_async", AsyncMock(return_value=SimpleNamespace(user_id=3, tenant_id=1))
    )
    monkeypatch.setattr(filelib.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    monkeypatch.setattr(filelib, "_build_space_service", lambda *args: service)
    monkeypatch.setattr(filelib, "max_file_id", AsyncMock(return_value=7))
    monkeypatch.setattr(filelib, "validate_knowledge_upload_file_size", lambda *args: None)
    monkeypatch.setattr(filelib, "build_knowledge_space_upload_stage_service", AsyncMock())
    monkeypatch.setattr(filelib, "get_approval_submission_port", lambda: None)
    changes = AsyncMock()
    changes.request_change.return_value = SimpleNamespace(decision="direct", resource=staged)
    monkeypatch.setattr(filelib, "build_knowledge_space_file_change_service", lambda *args: changes)
    monkeypatch.setattr(filelib.KnowledgeService, "save_upload_file_original_name", AsyncMock(return_value="a.txt"))
    monkeypatch.setattr(filelib, "save_uploaded_file", AsyncMock())
    return filelib


async def test_one_time_credential_upload_returns_confirmation_the_employee_can_answer(monkeypatch, upload):
    from io import BytesIO

    from fastapi import UploadFile

    filelib = _patch_personal_upload(monkeypatch, upload)
    service, _, _, row = upload
    file = UploadFile(file=BytesIO(b"a"), filename="a.txt", size=1)
    first = await filelib._submit_personal_space_upload(None, 5, 9, file, None, None)
    assert first.data["decision"] == "confirmation_required"
    token = first.data["confirmation_token"]
    # 上传凭证用完即作废；员工本人的另一个令牌（凭证 ID 不同）可以兑现同一个确认
    other = SimpleNamespace(tenant_id=1, credential_id=99, actor_kind="natural_person", actor_id=3, effective_user_id=3)
    monkeypatch.setattr(confirmation, "get_current_open_api_principal", lambda: other)
    final = await filelib._submit_personal_space_upload(None, 5, 9, None, None, None, token, "replace")
    assert final.data["upload_outcome"] == "replaced"
    service.retry_space_files.assert_awaited_once()


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", 2),
        ("actor_id", 4),
        ("effective_user_id", 4),
        ("actor_kind", "service_account"),
    ],
)
async def test_confirmation_is_bound_to_the_same_identity(monkeypatch, upload, field, value):
    service, command, staged, _ = upload
    pending = await confirmation.request_confirmation(service, command, staged, "a.txt")
    monkeypatch.setattr(confirmation.get_current_open_api_principal(), field, value)
    with pytest.raises(HTTPException) as caught:
        await confirmation.resolve_confirmation(
            service,
            KnowledgeFileUploadInput(
                knowledge_id=5, parent_id=9, decision="replace", confirmation_token=pending["confirmation_token"]
            ),
        )
    assert caught.value.status_code == 409
    service.retry_space_files.assert_not_awaited()


async def test_service_account_confirmation_remains_credential_bound(monkeypatch, upload):
    service, command, staged, _ = upload
    principal = confirmation.get_current_open_api_principal()
    monkeypatch.setattr(principal, "actor_kind", "service_account")
    pending = await confirmation.request_confirmation(service, command, staged, "a.txt")
    monkeypatch.setattr(principal, "credential_id", 99)
    reply = command.model_copy(update={"decision": "replace", "confirmation_token": pending["confirmation_token"]})
    with pytest.raises(HTTPException) as caught:
        await confirmation.resolve_confirmation(service, reply)
    assert caught.value.status_code == 409
    service.retry_space_files.assert_not_awaited()


def test_server_instructions_follow_the_confirmation_flow():
    from bisheng.open_mcp.registry import _USAGE_NOTES, SERVER_INSTRUCTIONS

    rule5 = next(line for line in SERVER_INSTRUCTIONS.splitlines() if line.startswith("5)"))
    assert "confirmation_required" in rule5 and "confirmation_token" in rule5 and "replace" in rule5
    assert "18023" not in SERVER_INSTRUCTIONS
    assert "18023" not in _USAGE_NOTES["bisheng_knowledge_file_upload"]
