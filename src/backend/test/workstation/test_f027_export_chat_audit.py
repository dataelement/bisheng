"""F027 AC-12: exporting conversation messages writes one ``export_chat`` row."""

from __future__ import annotations

from unittest.mock import MagicMock

from starlette.testclient import TestClient

from bisheng.common.errcode.workstation import ConversationExportRenderFailedError
from bisheng.workstation.api.endpoints import conversation_export as endpoint_mod
from bisheng.workstation.domain.services import conversation_export_service as svc_mod
from test.workstation.test_conversation_export_api import _make_app, _stub_session

Svc = svc_mod.ConversationExportService


def _patch_pipeline(monkeypatch, render_txt):
    async def _load(**kw):
        return [], _stub_session()

    monkeypatch.setattr(Svc, "_load_and_validate_messages", classmethod(lambda cls, **kw: _load(**kw)))
    monkeypatch.setattr(Svc, "_build_turns", classmethod(lambda cls, *a, **kw: []))
    monkeypatch.setattr(Svc, "_render_markdown", classmethod(lambda cls, t: "q"))
    monkeypatch.setattr(Svc, "_render_txt", classmethod(lambda cls, m: render_txt(m)))
    record = MagicMock()
    monkeypatch.setattr(endpoint_mod.AuditLogService, "record", record)
    return record


def _post():
    with TestClient(_make_app()) as client:
        return client.post(
            "/api/v1/chat/messages/export", json={"chat_id": "chat-1", "message_ids": [1, 2], "format": "txt"}
        )


def test_export_writes_one_row(monkeypatch):
    record = _patch_pipeline(monkeypatch, lambda m: b"q")

    assert _post().content == b"q"

    record.assert_called_once()
    kw = record.call_args.kwargs
    assert kw["event_type"] == "export_chat"
    assert (kw["operator_id"], kw["operator_name"]) == (1, "Admin")
    assert (kw["object_type"], kw["object_id"], kw["object_name"]) == ("workstation", "chat-1", "今日黄金行情")
    assert kw["note"] == "格式=txt;消息数=2;结果=成功"


def test_failed_export_writes_nothing(monkeypatch):
    def _boom(m):
        raise ConversationExportRenderFailedError()

    record = _patch_pipeline(monkeypatch, _boom)

    assert _post().json()["status_code"] == ConversationExportRenderFailedError.Code
    record.assert_not_called()
