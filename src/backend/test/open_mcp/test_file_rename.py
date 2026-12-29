"""Rename transport contract and shared-service integration (no live environment)."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.open_mcp.registry import TOOL_REGISTRY


def test_rename_is_a_connected_write_tool_with_explicit_resource_type():
    definition = TOOL_REGISTRY.get("bisheng_knowledge_file_rename")
    assert definition is not None, "The shared file/folder rename tool is missing"
    from bisheng.open_mcp.tools.file import FILE_HANDLERS

    assert definition.name in FILE_HANDLERS
    assert definition.scope == "knowledge:write" and definition.allow_pat
    assert definition.input_model.model_json_schema()["properties"]["resource_type"]["enum"] == ["file", "folder"]
    assert "success" not in definition.output_model.model_fields


def _input(**changes):
    from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import KnowledgeSpaceRenameInput

    return KnowledgeSpaceRenameInput.model_validate(
        {
            "knowledge_id": 7,
            "resource_id": 11,
            "resource_type": "file",
            "name": "new.pdf",
            "expected_name": "old.pdf",
            "expected_parent_id": None,
            "confirmed": True,
            **changes,
        }
    )


@pytest.fixture
def shared(monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_space_rename_service as module
    from bisheng.knowledge.domain.services.knowledge_space_file_change_service import FileChangeRequestCommand

    user = SimpleNamespace(user_id=3, user_name="employee", tenant_id=1)
    owner = SimpleNamespace(
        build_file_change_command=AsyncMock(
            return_value=FileChangeRequestCommand(
                action="rename",
                space_id=7,
                applicant_user_id=3,
                applicant_user_name="employee",
                resource_type="knowledge_file",
                resource_id=11,
                resource_name="old.pdf",
                action_snapshot={"old_name": "old.pdf", "new_name": "new.pdf", "source_path": ""},
            )
        ),
        authorize_file_change=AsyncMock(),
    )
    changes = SimpleNamespace(
        request_change=AsyncMock(
            return_value=SimpleNamespace(
                decision="direct",
                resource=SimpleNamespace(id=11, knowledge_id=7, file_type=1, file_name="new.pdf"),
            )
        )
    )
    monkeypatch.setattr(module, "KnowledgeSpaceService", Mock(return_value=owner))
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(
        module.KnowledgeSpaceFileChangeRepository, "get_space", AsyncMock(return_value=SimpleNamespace(type=3))
    )

    @asynccontextmanager
    async def sessions():
        yield Mock()

    service = module.KnowledgeSpaceRenameService(
        request=Mock(),
        login_user=user,
        change_service_factory=lambda actual: changes,
        session_factory=sessions,
    )
    return service, owner, changes


async def test_shared_service_returns_completion_only_from_direct_execution(shared):
    service, owner, changes = shared
    result = await service.rename(_input())
    assert result.status == "completed" and result.current_name == "new.pdf"
    assert result.resource_id == 11
    owner.authorize_file_change.assert_awaited_once()
    changes.request_change.assert_awaited_once()


async def test_unconfirmed_call_does_not_load_or_submit(shared):
    service, owner, changes = shared
    assert (await service.rename(_input(confirmed=False))).status == "not_submitted"
    owner.build_file_change_command.assert_not_awaited()
    changes.request_change.assert_not_awaited()


async def test_unchanged_name_checks_authorization_without_creating_approval(shared):
    service, owner, changes = shared
    result = await service.rename(_input(name="  old.pdf  "))
    assert result.status == "unchanged"
    owner.authorize_file_change.assert_awaited_once()
    changes.request_change.assert_not_awaited()


@pytest.mark.parametrize("decision", ["pending", "queued"])
async def test_approval_is_not_reported_as_a_completed_rename(shared, decision):
    service, _, changes = shared
    changes.request_change.return_value = SimpleNamespace(
        decision=decision,
        approval_instance_id=23,
        change_request_id=24,
        approval_status="pending",
    )
    result = await service.rename(_input())
    assert result.status == decision and result.current_name is None
    assert (result.approval_instance_id, result.change_request_id) == (23, 24)


@pytest.mark.parametrize("failure", [TimeoutError(), ConnectionError(), RuntimeError("internal failure")])
async def test_submission_failure_is_unknown_and_never_automatically_retried(shared, failure):
    service, _, changes = shared
    changes.request_change.side_effect = failure
    result = await service.rename(_input())
    assert result.status == "unknown" and result.current_name is None
    changes.request_change.assert_awaited_once()


@pytest.mark.parametrize("changes", [{"expected_name": "someone-else.pdf"}, {"expected_parent_id": 88}])
async def test_changed_confirmation_snapshot_is_rejected_before_submit(shared, changes):
    from bisheng.common.errcode.knowledge_space import SpaceFileChangeConflictError

    service, _, mutations = shared
    with pytest.raises(SpaceFileChangeConflictError):
        await service.rename(_input(**changes))
    mutations.request_change.assert_not_awaited()


async def test_invisible_or_uneditable_target_does_not_leak_original_name(shared):
    from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError

    service, owner, mutations = shared
    owner.authorize_file_change.side_effect = SpacePermissionDeniedError()
    with pytest.raises(SpacePermissionDeniedError):
        await service.rename(_input())
    mutations.request_change.assert_not_awaited()


def test_name_is_trimmed_before_the_gui_weighted_limit_without_restricting_expected_name():
    old_name = " \ufeff" + "x" * 501 + "\u0085 "
    command = _input(name=" \ufeff" + "x" * 100 + "\u3000 ", expected_name=old_name)
    assert command.name == "x" * 100
    assert command.expected_name == old_name
    with pytest.raises(ValueError, match="GUI weighted length"):
        _input(name=" " + "x" * 101 + " ", expected_name=old_name)


@pytest.mark.parametrize(
    "patch",
    [
        {"knowledge_id": "7"},
        {"resource_id": 0},
        {"resource_type": "space"},
        {"resource_type": "knowledge_file"},
        {"expected_parent_id": 0},
        {"confirmed": "true"},
        {"name": "   "},
        {"name": "x" * 501},
        {"user_id": 1},
        {"tenant_id": 2},
        {"login_user": {}},
        {"name": 123},
    ],
)
def test_rename_input_rejects_identity_injection_and_invalid_shapes(patch):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _input(**patch)


@pytest.mark.parametrize("key", ["expected_name", "expected_parent_id"])
def test_confirmation_snapshot_must_be_explicit(key):
    from pydantic import ValidationError

    from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import KnowledgeSpaceRenameInput

    data = _input().model_dump()
    del data[key]
    with pytest.raises(ValidationError):
        KnowledgeSpaceRenameInput.model_validate(data)


@pytest.mark.parametrize("tenant", [None, 2])
async def test_missing_or_wrong_tenant_never_loads_resource(shared, monkeypatch, tenant):
    from bisheng.common.errcode.knowledge_space import SpaceNotFoundError
    from bisheng.knowledge.domain.services import knowledge_space_rename_service as module

    service, owner, mutations = shared
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: tenant)
    with pytest.raises(SpaceNotFoundError):
        await service.rename(_input())
    owner.build_file_change_command.assert_not_awaited()
    mutations.request_change.assert_not_awaited()


@pytest.mark.parametrize("space", [None, SimpleNamespace(type=0), SimpleNamespace(type=1)])
async def test_nonspace_or_missing_target_never_loads_resource(shared, monkeypatch, space):
    from bisheng.common.errcode.knowledge_space import SpaceNotFoundError
    from bisheng.knowledge.domain.services import knowledge_space_rename_service as module

    service, owner, mutations = shared
    monkeypatch.setattr(module.KnowledgeSpaceFileChangeRepository, "get_space", AsyncMock(return_value=space))
    with pytest.raises(SpaceNotFoundError):
        await service.rename(_input())
    owner.build_file_change_command.assert_not_awaited()
    mutations.request_change.assert_not_awaited()


@pytest.mark.parametrize("resource", [None, {}, {"id": 12}, {"id": 11, "file_name": "new.pdf"}])
async def test_a_matching_name_without_call_correlated_resource_evidence_is_unknown(shared, resource):
    service, _, mutations = shared
    mutations.request_change.return_value = SimpleNamespace(decision="direct", resource=resource)
    assert (await service.rename(_input())).status == "unknown"


async def test_folder_with_dots_uses_folder_kind_and_does_not_list_descendants(shared):
    from dataclasses import replace

    service, owner, mutations = shared
    owner.build_file_change_command.return_value = replace(
        owner.build_file_change_command.return_value,
        resource_type="folder",
        action_snapshot={"old_name": "old.folder", "source_path": "/9"},
    )
    mutations.request_change.return_value = SimpleNamespace(
        decision="direct",
        resource={"id": 11, "knowledge_id": 7, "file_type": 0, "file_name": "new.folder"},
    )
    result = await service.rename(
        _input(
            resource_type="folder",
            expected_name="old.folder",
            expected_parent_id=9,
            name="new.folder",
        )
    )
    assert result.status == "completed" and result.resource_type == "folder"
    assert "children" not in result.model_dump()
    assert owner.build_file_change_command.await_args.kwargs["resource_type"] == "folder"


async def test_service_identity_cannot_manufacture_employee_approval(shared):
    service, _, mutations = shared
    service.supports_approval = False
    await service.rename(_input())
    assert mutations.request_change.await_args.args[0].supports_approval is False


@pytest.mark.parametrize(
    "error_cls",
    [
        "SpaceFileExtensionError",
        "SpaceFileNameDuplicateError",
        "SpaceFolderDuplicateError",
        "SpaceFileChangeConflictError",
        "SpaceFileNotFoundError",
    ],
)
async def test_shared_business_errors_preserve_the_existing_error_code(shared, error_cls):
    from bisheng.common.errcode import knowledge_space

    service, _, mutations = shared
    error = getattr(knowledge_space, error_cls)()
    mutations.request_change.side_effect = error
    with pytest.raises(type(error)) as captured:
        await service.rename(_input())
    assert captured.value.code == error.code


async def test_cancellation_after_submission_is_never_retried_or_reversed(shared):
    import asyncio

    service, _, mutations = shared
    mutations.request_change.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await service.rename(_input())
    mutations.request_change.assert_awaited_once()


async def test_missing_shared_result_remains_unknown_instead_of_claiming_rollback(shared):
    service, _, mutations = shared
    mutations.request_change.return_value = None
    assert (await service.rename(_input())).status == "unknown"


async def test_invalid_shared_result_keeps_the_domain_error_code(shared):
    from bisheng.common.errcode.knowledge_space import SpaceFileChangeInvalidStateError, SpaceFileNameDuplicateError

    service, _, mutations = shared
    mutations.request_change.return_value = SimpleNamespace(
        decision="invalid",
        error_code=SpaceFileNameDuplicateError.Code,
    )
    with pytest.raises(SpaceFileChangeInvalidStateError) as captured:
        await service.rename(_input())
    assert captured.value.code == SpaceFileNameDuplicateError.Code


@pytest.mark.parametrize("decision", ["direct", "pending", "invalid"])
async def test_explicitly_uncertain_shared_result_is_never_promoted_to_success(shared, decision):
    service, _, mutations = shared
    mutations.request_change.return_value = SimpleNamespace(
        decision=decision,
        outcome_unknown=True,
        resource={"id": 11, "knowledge_id": 7, "file_type": 1, "file_name": "new.pdf"},
    )
    assert (await service.rename(_input())).status == "unknown"


@pytest.mark.parametrize(
    "mode,actor_kind,supports_approval",
    [("S", "natural_person", True), ("D", "service_account", True), ("S", "service_account", False)],
)
async def test_mcp_dispatch_passes_only_the_authenticated_operator_to_shared_service(
    monkeypatch, mode, actor_kind, supports_approval
):
    from bisheng.bootstrap import open_api_knowledge as wiring
    from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import KnowledgeSpaceRenameData
    from bisheng.open_api.domain.context import (
        OpenApiPrincipal,
        reset_current_open_api_principal,
        set_current_open_api_principal,
    )
    from bisheng.open_mcp import application
    from bisheng.open_mcp.tools import execute_tool

    operator = SimpleNamespace(user_id=3, tenant_id=1)
    request = application.current_request()
    service = SimpleNamespace(
        rename=AsyncMock(
            return_value=KnowledgeSpaceRenameData(
                knowledge_id=7,
                resource_id=11,
                resource_type="file",
                requested_name="new.pdf",
                status="pending",
                message="Awaiting approval",
                change_request_id=24,
            )
        )
    )
    factory = Mock(return_value=service)

    @asynccontextmanager
    async def repositories():
        yield application.Repositories(version=Mock(), document=Mock(), file=Mock())

    monkeypatch.setattr(application, "get_open_api_operator_async", AsyncMock(return_value=operator))
    monkeypatch.setattr(application, "current_request", lambda: request)
    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    monkeypatch.setattr(wiring, "build_knowledge_space_rename_service", factory)
    token = set_current_open_api_principal(
        OpenApiPrincipal(
            credential_id=1,
            actor_kind=actor_kind,
            actor_id=3,
            actor_name="employee",
            tenant_id=1,
            mode=mode,
            scopes=frozenset({"knowledge:write"}),
            authorization_subject_type="user",
            authorization_subject_id=3,
            effective_user_id=3,
            resource_owner_user_id=3,
        )
    )
    try:
        result = await execute_tool("bisheng_knowledge_file_rename", _input().model_dump())
    finally:
        reset_current_open_api_principal(token)
    assert result.status == "pending"
    assert factory.call_args.kwargs["request"] is request
    assert factory.call_args.kwargs["login_user"] is operator
    assert factory.call_args.kwargs["supports_approval"] is supports_approval
    assert service.rename.await_args.args[0].resource_id == 11


async def test_read_only_mcp_execution_cannot_reach_the_rename_handler(monkeypatch):
    from mcp import types

    from bisheng.open_api.domain.context import (
        OpenApiPrincipal,
        reset_current_open_api_principal,
        set_current_open_api_principal,
    )
    from bisheng.open_mcp import server
    from bisheng.open_mcp.registry import list_tools_for

    runtime = server.create_open_mcp_runtime()
    execute = AsyncMock()
    monkeypatch.setattr(server, "execute_tool", execute)
    monkeypatch.setattr(server.open_api_call_audit_service, "enqueue", Mock())
    principal = OpenApiPrincipal(
        credential_id=1,
        actor_kind="natural_person",
        actor_id=3,
        actor_name="employee",
        tenant_id=1,
        mode="S",
        scopes=frozenset({"knowledge:read"}),
        authorization_subject_type="user",
        authorization_subject_id=3,
        effective_user_id=3,
        resource_owner_user_id=3,
    )
    token = set_current_open_api_principal(principal)
    try:
        assert "bisheng_knowledge_file_rename" not in {item.name for item in list_tools_for(principal)}
        result = await runtime.manager.app.request_handlers[types.CallToolRequest](
            types.CallToolRequest(
                params=types.CallToolRequestParams(
                    name="bisheng_knowledge_file_rename", arguments=_input().model_dump()
                ),
            )
        )
    finally:
        reset_current_open_api_principal(token)
    assert result.root.isError is True
    assert "PERMISSION_DENIED" in result.root.content[0].text
    execute.assert_not_awaited()


def _direct_rename_ports(monkeypatch, gui, row, *, duplicate=False):
    """Unit-only session/repository ports; execute the actual direct helper."""
    from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
        KnowledgeSpaceMutationRepository,
    )

    state = {"committed": False, "rolled_back": False}

    @asynccontextmanager
    async def transaction():
        try:
            yield
        except BaseException:
            state["rolled_back"] = True
            raise
        else:
            state["committed"] = True

    session = SimpleNamespace(begin=transaction)

    @asynccontextmanager
    async def session_port():
        yield session

    async def update_record(*, root, target_name):
        assert root is row
        assert not state["committed"]
        root.file_name = target_name
        return root

    lock = AsyncMock(return_value=SimpleNamespace(id=row.knowledge_id, tenant_id=1))
    load = AsyncMock(return_value=row)
    conflict = AsyncMock(return_value=duplicate)
    update = AsyncMock(side_effect=update_record)
    monkeypatch.setattr(gui, "get_async_db_session", session_port)
    monkeypatch.setattr(KnowledgeSpaceMutationRepository, "lock_space", lock)
    monkeypatch.setattr(KnowledgeSpaceMutationRepository, "get_formal_file", load)
    monkeypatch.setattr(KnowledgeSpaceMutationRepository, "direct_rename_name_conflicts", conflict)
    monkeypatch.setattr(KnowledgeSpaceMutationRepository, "apply_direct_rename", update)
    return SimpleNamespace(lock=lock, load=load, conflict=conflict, update=update, state=state)


@pytest.mark.parametrize("kind,duplicate", [("file", False), ("file", True), ("folder", False), ("folder", True)])
async def test_existing_gui_direct_rename_owns_extension_and_duplicate_rules(monkeypatch, kind, duplicate):
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError, SpaceFolderDuplicateError
    from bisheng.knowledge.domain.services import knowledge_space_service as gui

    owner = gui.KnowledgeSpaceService.__new__(gui.KnowledgeSpaceService)
    owner.login_user = SimpleNamespace(user_id=3, tenant_id=1)
    row = SimpleNamespace(
        id=11,
        knowledge_id=7,
        tenant_id=1,
        file_type=0 if kind == "folder" else 1,
        file_source=0,
        file_name="old.pdf",
        file_level_path="/9",
        status=5,
    )
    monkeypatch.setattr(owner, "_require_action", AsyncMock())
    monkeypatch.setattr(owner, "_get_file_for_action", AsyncMock(return_value=row))
    monkeypatch.setattr(owner, "_ensure_space_async_task_tenant_consistency", Mock())
    monkeypatch.setattr(owner, "update_folder_update_time", AsyncMock())
    monkeypatch.setattr(gui.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=row))
    ports = _direct_rename_ports(monkeypatch, gui, row, duplicate=duplicate)
    update = ports.update
    monkeypatch.setattr(gui.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=7, tenant_id=1)))
    monkeypatch.setattr(gui.KnowledgeDao, "async_update_knowledge_update_time_by_id", AsyncMock())
    assert owner._rename_direct_resource.__func__ is gui.KnowledgeSpaceService._rename_direct_resource
    rename = owner.rename_folder if kind == "folder" else owner.rename_file
    if duplicate:
        with pytest.raises(SpaceFolderDuplicateError if kind == "folder" else SpaceFileNameDuplicateError):
            await rename(11, "new.pdf")
        update.assert_not_awaited()
        assert ports.state == {"committed": False, "rolled_back": True}
    else:
        result = await rename(11, "new.pdf")
        assert result.id == 11 and result.file_level_path == "/9" and result.file_name == "new.pdf"
        update.assert_awaited_once_with(root=row, target_name="new.pdf")
        assert ports.state == {"committed": True, "rolled_back": False}
    ports.lock.assert_awaited_once_with(tenant_id=1, space_id=7)
    ports.load.assert_awaited_once_with(tenant_id=1, space_id=7, file_id=11, for_update=True)
    ports.conflict.assert_awaited_once_with(tenant_id=1, root=row, target_name="new.pdf")
    assert row.file_level_path == "/9"


async def test_gui_direct_ordinary_file_rejects_extension_change_before_name_update(monkeypatch):
    from bisheng.common.errcode.knowledge_space import SpaceFileExtensionError
    from bisheng.knowledge.domain.services import knowledge_space_service as gui

    owner = gui.KnowledgeSpaceService.__new__(gui.KnowledgeSpaceService)
    owner.login_user = SimpleNamespace(user_id=3, tenant_id=1)
    row = SimpleNamespace(id=11, knowledge_id=7, file_type=1, file_source=0, file_name="a.PDF")
    monkeypatch.setattr(owner, "_require_action", AsyncMock())
    monkeypatch.setattr(owner, "_get_file_for_action", AsyncMock(return_value=row))
    monkeypatch.setattr(owner, "_ensure_space_async_task_tenant_consistency", Mock())
    monkeypatch.setattr(gui.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(id=7)))
    ports = _direct_rename_ports(monkeypatch, gui, row)
    update = ports.update
    assert owner._rename_direct_resource.__func__ is gui.KnowledgeSpaceService._rename_direct_resource
    with pytest.raises(SpaceFileExtensionError):
        await owner.rename_file(11, "a.pdf")
    update.assert_not_awaited()
    ports.conflict.assert_not_awaited()
    assert row.file_name == "a.PDF"
    assert ports.state == {"committed": False, "rolled_back": True}


@pytest.mark.parametrize(
    "kind,error_name", [("file", "SpaceFileNotFoundError"), ("folder", "SpaceFolderNotFoundError")]
)
async def test_shared_authorizer_rejects_resource_kind_mismatch(shared, monkeypatch, kind, error_name):
    from bisheng.common.errcode import knowledge_space as errors
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    service, owner, mutations = shared
    actual = KnowledgeSpaceService.__new__(KnowledgeSpaceService)
    actual._get_file_for_action = AsyncMock(side_effect=errors.SpaceFileNotFoundError())
    actual._get_folder_for_action = AsyncMock(side_effect=errors.SpaceFolderNotFoundError())
    actual._require_action = AsyncMock()
    from dataclasses import replace

    owner.build_file_change_command.return_value = replace(
        owner.build_file_change_command.return_value,
        resource_type="folder" if kind == "folder" else "knowledge_file",
    )
    owner.authorize_file_change = actual.authorize_file_change
    with pytest.raises(getattr(errors, error_name)):
        await service.rename(_input(resource_type=kind))
    mutations.request_change.assert_not_awaited()


async def test_real_factory_composes_the_gui_change_service_and_direct_executor(monkeypatch):
    from starlette.requests import Request

    from bisheng.bootstrap import open_api_knowledge as wiring
    from bisheng.knowledge.domain.services.knowledge_space_file_change_service import (
        FileChangeRequestCommand,
        KnowledgeSpaceFileChangeService,
    )
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    request = Request({"type": "http", "method": "POST", "path": "/trusted-private-tool", "headers": []})
    user = SimpleNamespace(user_id=3, user_name="employee", tenant_id=1)
    port, file_repo = object(), object()
    monkeypatch.setattr(wiring, "get_approval_submission_port", lambda: port)
    service = wiring.build_knowledge_space_rename_service(
        request=request,
        login_user=user,
        knowledge_file_repo=file_repo,
    )
    assert isinstance(service.owner, KnowledgeSpaceService)
    assert isinstance(service.changes, KnowledgeSpaceFileChangeService)
    assert service.owner.request is request and service.owner.login_user is user
    assert service.owner.knowledge_file_repo is file_repo
    assert service.changes.submission_port is port
    assert service.changes.mutation_authorizer.__self__ is service.owner
    rename = AsyncMock(return_value={"id": 11, "knowledge_id": 7, "file_type": 0, "file_name": "new.folder"})
    monkeypatch.setattr(service.owner, "rename_folder", rename)
    result = await service.changes.direct_executor(
        FileChangeRequestCommand(
            action="rename",
            space_id=7,
            applicant_user_id=3,
            applicant_user_name="employee",
            resource_type="folder",
            resource_id=11,
            resource_name="old.folder",
            action_snapshot={"new_name": "new.folder"},
        )
    )
    assert result["id"] == 11
    rename.assert_awaited_once_with(11, "new.folder")
