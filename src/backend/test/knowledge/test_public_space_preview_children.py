"""Public catalog browsing remains separate from membership and file access."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.knowledge_space import SpacePermissionDeniedError
from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFileStatus
from bisheng.knowledge.domain.services import knowledge_space_service as module
from bisheng.permission.domain.services.permission_action_service import PermissionActor


def row(file_id, *, folder=False, path="", tenant_id=1, status=KnowledgeFileStatus.SUCCESS.value):
    return SimpleNamespace(
        id=file_id,
        knowledge_id=30,
        tenant_id=tenant_id,
        file_type=FileType.DIR.value if folder else FileType.FILE.value,
        file_level_path=path,
        file_name=f"{file_id}.pdf",
        file_size=12,
        status=status,
        create_time=datetime(2026, 11, 27),
        update_time=datetime(2026, 11, 27),
        object_name="private-storage-key",
    )


def inherited(parent_type, parent_id):
    return SimpleNamespace(
        mode="INHERIT", parent_type=parent_type, parent_id=str(parent_id), projection_state="CURRENT"
    )


@pytest.fixture
def public_space(monkeypatch):
    service = module.KnowledgeSpaceService(
        request=None, login_user=SimpleNamespace(user_id=8, tenant_id=1, is_global_super=False)
    )
    space = SimpleNamespace(
        id=30, tenant_id=1, type=KnowledgeTypeEnum.SPACE.value, auth_type=AuthTypeEnum.PUBLIC, is_released=True
    )
    monkeypatch.setattr(module.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    actor = AsyncMock(return_value=PermissionActor(user_id=8, current_tenant_id=1))
    monkeypatch.setattr(service, "_permission_actor", actor)
    monkeypatch.setattr(service, "_check_action", AsyncMock(return_value=False))
    monkeypatch.setattr(service, "_get_file_change_excluded_ids", AsyncMock(return_value={14}))
    snapshots = {}
    permissions = AsyncMock(side_effect=lambda keys: {key: snapshots[key] for key in keys if key in snapshots})
    monkeypatch.setattr(
        module, "get_f048_runtime", AsyncMock(return_value=SimpleNamespace(get_permission_snapshots=permissions))
    )
    scan_rows = AsyncMock(return_value=[])
    monkeypatch.setattr(module.SpaceFileDao, "async_list_children", scan_rows)
    return SimpleNamespace(service=service, space=space, actor=actor, snapshots=snapshots, scan_rows=scan_rows)


async def test_released_public_list_does_not_require_membership_or_expose_storage_data(public_space):
    public_space.scan_rows.return_value = [
        row(10),
        row(11, status=KnowledgeFileStatus.FAILED.value),
        row(12),
        row(13),
        row(14),
        row(15, tenant_id=2),
        row(16),
    ]
    root = inherited("knowledge_space", 30)
    public_space.snapshots.update(
        {
            (1, "knowledge_file", "10"): root,
            (1, "knowledge_file", "11"): root,
            (1, "knowledge_file", "12"): SimpleNamespace(mode="CUSTOM", parent_type="knowledge_space", parent_id="30"),
            (1, "knowledge_file", "13"): inherited("folder", 123),
            (1, "knowledge_file", "14"): root,
            (2, "knowledge_file", "15"): root,
            (1, "knowledge_file", "16"): SimpleNamespace(**{**vars(root), "projection_state": "FAILED_CLOSED"}),
        }
    )

    page = await public_space.service.list_public_preview_children(30)

    assert [item["id"] for item in page.data] == [10]
    assert "object_name" not in page.data[0]
    assert "file_level_path" not in page.data[0]
    with pytest.raises(SpacePermissionDeniedError):
        await public_space.service.list_space_children(30)


@pytest.mark.parametrize(
    "auth_type, is_released, tenant_id",
    [
        (AuthTypeEnum.APPROVAL, True, 1),
        (AuthTypeEnum.PRIVATE, True, 1),
        (AuthTypeEnum.PUBLIC, False, 1),
        (AuthTypeEnum.PUBLIC, True, 2),
    ],
)
async def test_nonpublic_or_other_tenant_never_enters_the_file_scan(public_space, auth_type, is_released, tenant_id):
    public_space.space.auth_type = auth_type
    public_space.space.is_released = is_released
    public_space.space.tenant_id = tenant_id

    with pytest.raises(SpacePermissionDeniedError):
        await public_space.service.list_public_preview_children(30)

    public_space.scan_rows.assert_not_awaited()


async def test_nested_preview_requires_an_inherited_path_to_the_public_space(public_space, monkeypatch):
    first = row(20, folder=True)
    parent = row(21, folder=True, path="/20")
    monkeypatch.setattr(module.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=parent))
    monkeypatch.setattr(module.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[first]))
    public_space.scan_rows.return_value = [row(22, path="/20/21")]
    public_space.snapshots.update(
        {
            (1, "folder", "20"): inherited("knowledge_space", 30),
            (1, "folder", "21"): inherited("folder", 20),
            (1, "knowledge_file", "22"): inherited("folder", 21),
        }
    )

    page = await public_space.service.list_public_preview_children(30, parent_id=21)

    assert [item["id"] for item in page.data] == [22]
    public_space.snapshots[(1, "folder", "20")].mode = "CUSTOM"
    public_space.scan_rows.reset_mock()

    with pytest.raises(SpacePermissionDeniedError):
        await public_space.service.list_public_preview_children(30, parent_id=21)

    public_space.scan_rows.assert_not_awaited()
