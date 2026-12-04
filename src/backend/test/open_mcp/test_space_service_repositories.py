"""The MCP path builds its own space service, so it has to provide every
repository the service may need. The file repository is required by folder
enrichment: without it list_space_children raises RuntimeError and the MCP
tool answers with -32603 Internal error.
"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile
from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
    KnowledgeFileRepositoryImpl,
)
from bisheng.open_mcp import application


def _space_service(version_repo=None, doc_repo=None, file_repo=None):
    return application._space_service(
        application.current_request(),
        SimpleNamespace(user_id=7, tenant_id=1),
        version_repo if version_repo is not None else object(),
        doc_repo if doc_repo is not None else object(),
        file_repo if file_repo is not None else object(),
    )


def _folder(folder_id: int = 10, space_id: int = 7) -> KnowledgeFile:
    return KnowledgeFile(
        id=folder_id,
        knowledge_id=space_id,
        file_type=FileType.DIR,
        file_level_path="",
        file_name="folder",
    )


@pytest.mark.asyncio
async def test_knowledge_repositories_build_every_repository_on_one_session(monkeypatch):
    session = object()

    @asynccontextmanager
    async def _session():
        yield session

    monkeypatch.setattr(application, "get_async_db_session", _session)

    async with application.knowledge_repositories() as repos:
        assert repos.version.session is session
        assert repos.document.session is session
        assert repos.file.session is session


def test_space_service_receives_the_given_file_repository():
    file_repo = object()

    service = _space_service(file_repo=file_repo)

    assert service.knowledge_file_repo is file_repo


def test_space_service_keeps_the_version_and_document_repositories():
    version_repo = object()
    doc_repo = object()

    service = _space_service(version_repo=version_repo, doc_repo=doc_repo)

    assert service.version_repo is version_repo
    assert service.doc_repo is doc_repo


def test_space_service_fails_fast_without_a_file_repository():
    with pytest.raises(RuntimeError, match="knowledge file repository"):
        application._space_service(
            application.current_request(),
            SimpleNamespace(user_id=7, tenant_id=1),
            object(),
            object(),
            None,
        )


@pytest.mark.asyncio
async def test_list_knowledge_files_forwards_the_file_repository(monkeypatch):
    """The defect lived between the facade and the space service: the facade
    built the service without the file repository. Pin that it forwards it."""
    file_repo = object()
    captured = {}

    def _build(request, login_user, version_repo, doc_repo, repo):
        captured["file_repo"] = repo
        return SimpleNamespace(
            list_space_children=AsyncMock(return_value=SimpleNamespace(model_dump=lambda: {})),
            can_write_space_container=AsyncMock(return_value=True),
        )

    monkeypatch.setattr(application, "get_open_api_operator_async", AsyncMock(return_value=SimpleNamespace(user_id=7)))
    monkeypatch.setattr(
        application.KnowledgeDao,
        "aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(type=3)),
    )
    monkeypatch.setattr(application, "_space_service", _build)

    await application.list_knowledge_files(
        request=application.current_request(),
        command=SimpleNamespace(
            knowledge_id=7, parent_id=None, keyword=None, status=None, page_size=20, cursor=None
        ),
        version_repo=object(),
        doc_repo=object(),
        file_repo=file_repo,
    )

    assert captured["file_repo"] is file_repo


@pytest.mark.asyncio
async def test_folder_enrichment_does_not_raise_on_the_mcp_path(monkeypatch):
    """The regression: the MCP service used to reach folder enrichment with no
    file repository, which raised RuntimeError and surfaced as -32603."""
    monkeypatch.setattr(
        KnowledgeFileRepositoryImpl,
        "find_folder_descendant_status_flags",
        AsyncMock(return_value={}),
    )
    service = _space_service(file_repo=KnowledgeFileRepositoryImpl(object()))
    # The approval pass needs a live request/OpenFGA; it is not what this test
    # is about.
    service._enrich_file_change_approval_views = AsyncMock(side_effect=lambda _res, result: result)

    (result,) = await service._handle_file_folder_extra_info([_folder()], space_creator_user_id=7)

    assert result["has_failed_files"] is False
    assert result["has_abnormal_files"] is False
    assert result["has_processing_files"] is False


@pytest.mark.asyncio
async def test_folder_enrichment_still_raises_without_a_file_repository():
    """The guard in the service stays: a service built without the file
    repository must fail loudly rather than report wrong folder state."""
    service = _space_service()
    service.knowledge_file_repo = None
    service._enrich_file_change_approval_views = AsyncMock(side_effect=lambda _res, result: result)

    with pytest.raises(RuntimeError, match="KnowledgeFileRepository is required"):
        await service._handle_file_folder_extra_info([_folder()], space_creator_user_id=7)
