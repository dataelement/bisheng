"""F027 AC-23 — a knowledge upload that stored no file writes no audit row."""

from types import SimpleNamespace
from unittest.mock import Mock

from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService


def _patch(monkeypatch):
    audit = Mock()
    touch = Mock()
    monkeypatch.setattr(KnowledgeService.audit_telemetry_service, "audit_upload_knowledge_file", audit)
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_service.KnowledgeDao.update_knowledge_update_time", touch
    )
    return audit, touch


def test_no_uploaded_file_writes_no_row(monkeypatch):
    audit, touch = _patch(monkeypatch)
    KnowledgeService.upload_knowledge_file_hook(None, SimpleNamespace(user_name="u"), SimpleNamespace(id=1), [])
    audit.assert_not_called()
    touch.assert_not_called()


def test_uploaded_files_are_audited(monkeypatch):
    audit, touch = _patch(monkeypatch)
    files = [SimpleNamespace(file_name="a.pdf")]
    KnowledgeService.upload_knowledge_file_hook(None, SimpleNamespace(user_name="u"), SimpleNamespace(id=1), files)
    audit.assert_called_once()
    touch.assert_called_once()
