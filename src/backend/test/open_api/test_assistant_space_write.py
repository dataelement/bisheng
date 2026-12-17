from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum
from bisheng.knowledge.domain.services.knowledge_space_file_change_service import FileChangeMutationResult
from bisheng.open_api.api.dependencies import verify_open_api_access
from bisheng.open_api.api.exception_handlers import register_open_api_exception_handlers
from bisheng.open_endpoints.api.endpoints import filelib
from test.open_api.test_dependencies import natural_person_principal


@pytest.fixture
async def assistant_client(monkeypatch):
    principal = natural_person_principal().model_copy(
        update={"scopes": frozenset({"knowledge:read", "knowledge:write"})}
    )
    monkeypatch.setattr("bisheng.open_api.api.dependencies.validate_bearer", AsyncMock(return_value=principal))
    monkeypatch.setattr("bisheng.open_api.api.dependencies.settings.open_api.pat_enabled", True)
    monkeypatch.setattr(
        "bisheng.open_api.api.dependencies.TenantSettingService.get_policy",
        AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=True, data_scope="all_visible")),
    )
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", AsyncMock(return_value=False))
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", AsyncMock(return_value=False))
    # Exercise bearer, HTTP and F046 dispatch with substituted business I/O.
    app = FastAPI()
    register_open_api_exception_handlers(app)
    app.include_router(filelib.router, prefix="/api/v2", dependencies=[Depends(verify_open_api_access)])
    for dependency in (
        filelib.get_knowledge_document_version_repository,
        filelib.get_knowledge_document_repository,
        filelib.get_knowledge_file_repository,
    ):
        app.dependency_overrides[dependency] = lambda: None

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer test-pat"},
    ) as client:
        yield client


async def test_personal_upload_uses_f046_pending_or_direct(assistant_client, monkeypatch):
    operator = SimpleNamespace(tenant_id=9, user_id=12)
    space = SimpleNamespace(tenant_id=9, type=KnowledgeTypeEnum.SPACE.value)
    monkeypatch.setattr(filelib, "get_open_api_operator_async", AsyncMock(return_value=operator))
    monkeypatch.setattr(filelib.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    monkeypatch.setattr(filelib.KnowledgeService, "save_upload_file_original_name", AsyncMock(return_value="staged.txt"))
    monkeypatch.setattr(filelib, "save_uploaded_file", AsyncMock())
    monkeypatch.setattr(filelib, "max_file_id", AsyncMock(return_value=41))
    monkeypatch.setattr("bisheng.knowledge.domain.upload_file_size.get_upload_size_limits_mb", lambda: (20, 100))
    stage = SimpleNamespace(create_stage=AsyncMock(return_value=SimpleNamespace(upload_id="staged-1")))
    owner = SimpleNamespace(authorize_upload_stage=AsyncMock(), build_file_change_command=AsyncMock(return_value="cmd"))
    change_service = SimpleNamespace(request_change=AsyncMock(return_value=SimpleNamespace(
        decision="pending", approval_instance_id=13, change_request_id=15, resource=None,
    )))
    monkeypatch.setattr(filelib, "_build_space_service", lambda *args: owner)
    monkeypatch.setattr(filelib, "build_knowledge_space_upload_stage_service", AsyncMock(return_value=stage))
    monkeypatch.setattr(filelib, "get_approval_submission_port", lambda: object())
    monkeypatch.setattr(filelib, "build_knowledge_space_file_change_service", lambda *_: change_service)

    async def upload():
        return await assistant_client.post(
            "/api/v2/filelib/file/8", data={"parent_id": "10"}, files={"file": ("policy.txt", b"input")},
        )

    pending = await upload()
    assert pending.status_code == 200, pending.text
    assert pending.json()["data"]["approval_instance_id"] == 13
    assert pending.json()["data"]["file_id"] is None
    owner.authorize_upload_stage.assert_awaited_once_with(8, 10)
    owner.build_file_change_command.assert_awaited_once_with(
        action="upload", space_id=8, upload_id="staged-1", parent_id=10, open_api_upload=True,
    )

    change_service.request_change.return_value = SimpleNamespace(
        decision="direct", approval_instance_id=None, change_request_id=None, resource={"id": 42, "status": 1},
    )
    direct = await upload()
    assert direct.json()["data"]["file_id"] == 42

    remote = await assistant_client.post(
        "/api/v2/filelib/file/8", data={"file_url": "https://example.test/file.txt"},
    )
    assert remote.status_code == 400
    assert change_service.request_change.await_count == 2


async def test_static_tag_route_validates_and_preserves_user_confirmation(assistant_client, monkeypatch):
    svc = SimpleNamespace(update_file_tags=AsyncMock(return_value=[7]))
    monkeypatch.setattr(filelib, "_open_space_service", AsyncMock(return_value=svc))
    url = "/api/v2/filelib/file/tags"
    data = {"knowledge_id": 8, "file_id": 42, "tag_ids": [7, 7], "expected_tag_ids": []}
    response = await assistant_client.post(url, json=data)
    assert response.json()["data"] == {"file_id": 42, "tag_ids": [7]}
    svc.update_file_tags.assert_awaited_once_with(8, 42, [7], expected_tag_ids=[], open_api=True)
    too_many = await assistant_client.post(url, json={**data, "tag_ids": list(range(1, 12))})
    assert too_many.status_code == 400
    assert svc.update_file_tags.await_count == 1


@pytest.mark.parametrize(
    ("action", "payload", "restore"),
    (
        ("trash", {"knowledge_id": 8, "items": [{"id": 42, "file_type": 1}]}, False),
        ("restore", {"knowledge_id": 8, "ids": [42]}, True),
    ),
)
async def test_personal_recycle_write_preserves_queued_decision(
    assistant_client, monkeypatch, action, payload, restore,
):
    owner = object()
    monkeypatch.setattr(filelib, "_open_space_service", AsyncMock(return_value=owner))
    change = AsyncMock(return_value=[FileChangeMutationResult(decision="queued")])
    monkeypatch.setattr("bisheng.bootstrap.open_api_knowledge.request_open_recycle_mutations", change)
    response = await assistant_client.post(f"/api/v2/filelib/recycle_bin/{action}", json=payload)
    assert response.status_code == 200
    assert response.json()["data"] == {"items": [{"resource_id": 42, "decision": "queued"}]}
    assert change.await_args.args[0] is owner
    assert change.await_args.kwargs.get("restore", False) is restore


async def test_public_recycle_limits_selected_items_and_does_not_expose_purge(assistant_client, monkeypatch):
    change = AsyncMock()
    monkeypatch.setattr("bisheng.bootstrap.open_api_knowledge.request_open_recycle_mutations", change)
    too_many = await assistant_client.post(
        "/api/v2/filelib/recycle_bin/restore", json={"knowledge_id": 8, "ids": list(range(1, 52))},
    )
    assert too_many.status_code == 400
    change.assert_not_awaited()
    purge = await assistant_client.post("/api/v2/filelib/recycle_bin/purge", json={"knowledge_id": 8, "ids": [42]})
    assert purge.status_code == 404


async def test_tag_store_rejects_cross_space_tags_and_stale_confirmation(monkeypatch):
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.common.errcode.knowledge_space import SpaceFileChangeConflictError, SpaceTagExistsError
    from bisheng.common.errcode.tag import TagNotExistError
    from bisheng.database.models.tag import Tag, TagLink
    from bisheng.knowledge.domain.models.knowledge import Knowledge
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository

    engine = create_async_engine("sqlite+aiosqlite://")

    @asynccontextmanager
    async def get_session():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(
        "bisheng.knowledge.domain.repositories.knowledge_space_tag_repository.get_async_db_session",
        get_session,
    )
    try:
        async with engine.begin() as connection:
            for model in (Knowledge, KnowledgeFile, Tag, TagLink):
                await connection.run_sync(model.__table__.create)
        async with get_session() as session:
            session.add_all([
                Knowledge(id=8, name="Target", type=3),
                Knowledge(id=9, name="Other", type=3),
                KnowledgeFile(id=42, knowledge_id=8, file_name="policy.txt"),
            ])
            await session.commit()

        repo = KnowledgeSpaceTagRepository()
        first = await repo.add(8, "Policy", 12)
        other = await repo.add(9, "Other tag", 12)
        with pytest.raises(SpaceTagExistsError):
            await repo.add(8, "Policy", 12)
        with pytest.raises(TagNotExistError):
            await repo.update_file(8, 42, [other.id], 12, validate_space=True)
        assert await repo.update_file(8, 42, [first.id], 12, expected_tag_ids=[], validate_space=True) == [first.id]
        with pytest.raises(SpaceFileChangeConflictError):
            await repo.update_file(8, 42, [], 12, expected_tag_ids=[], validate_space=True)
        assert await repo.update_file(8, 42, [], 12, expected_tag_ids=[first.id], validate_space=True) == []
    finally:
        await engine.dispose()


async def test_folder_lookup_paginates_visible_items_and_hides_unreadable_path(monkeypatch):
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    hidden = SimpleNamespace(id=10, file_name="Restricted", file_type=0, knowledge_id=8, file_level_path="")
    child = SimpleNamespace(id=12, file_name="Shared", file_type=0, knowledge_id=8, file_level_path="/10")
    nested = SimpleNamespace(id=13, file_name="2026", file_type=0, knowledge_id=8, file_level_path="/10/12")
    svc = object.__new__(KnowledgeSpaceService)

    async def list_items(_space_id, *, after_id, **_kwargs):
        return [item for item in (hidden, child, nested) if item.id > after_id]

    async def visible(items, **_kwargs):
        return [item for item in items if item.id != hidden.id]

    svc.knowledge_file_repo = SimpleNamespace(
        list_open_space_items=list_items, find_by_ids=AsyncMock(return_value=[hidden, child]),
    )
    svc._require_container_read_permission = AsyncMock(return_value=(SimpleNamespace(id=8), None))
    svc._build_child_permission_context = AsyncMock(return_value={})
    svc._get_file_change_excluded_ids = AsyncMock(return_value=set())
    svc._filter_visible_child_items = visible

    first = await svc.list_open_space_items(8, parent_id=None, file_ids=None, page_size=1, cursor=None)
    assert first.has_more and first.data[0]["id"] == 12
    assert first.data[0]["parent_path"] is None
    second = await svc.list_open_space_items(8, parent_id=None, file_ids=None, page_size=1, cursor=first.next_cursor)
    assert second.data[0]["id"] == 13 and second.data[0]["parent_path"] == "Shared"
    assert not second.has_more
