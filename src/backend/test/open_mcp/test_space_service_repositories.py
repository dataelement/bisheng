"""The MCP path builds its own space service, so it has to provide every
repository the service may need. The file repository is required by folder
enrichment: without it list_space_children raises RuntimeError and the MCP
tool answers with -32603 Internal error.
"""

from types import SimpleNamespace

from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
    KnowledgeFileRepositoryImpl,
)
from bisheng.open_mcp import application


def _version_repo(session):
    return SimpleNamespace(session=session)


def test_space_service_receives_the_file_repository_from_the_same_session():
    session = object()
    service = application._space_service(
        application.current_request(),
        SimpleNamespace(user_id=7),
        _version_repo(session),
        object(),
    )

    assert isinstance(service.knowledge_file_repo, KnowledgeFileRepositoryImpl)
    assert service.knowledge_file_repo.session is session


def test_space_service_keeps_the_version_and_document_repositories():
    version_repo = _version_repo(object())
    doc_repo = object()
    service = application._space_service(
        application.current_request(),
        SimpleNamespace(user_id=7),
        version_repo,
        doc_repo,
    )

    assert service.version_repo is version_repo
    assert service.doc_repo is doc_repo
