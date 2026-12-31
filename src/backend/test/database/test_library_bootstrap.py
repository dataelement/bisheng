import pytest
from sqlalchemy import create_engine

from bisheng.core.database.model_discovery import discover_sqlmodel_module_names
from test.database.test_work_file_bootstrap import bootstrap


@pytest.mark.parametrize("existing", [False, True])
def test_library_initialization(existing):
    assert "bisheng.workstation.domain.models.library" in discover_sqlmodel_module_names()
    with create_engine("sqlite://").begin() as conn:
        tables = ["library_chat_item", "library_hidden", "library_sync", "library_pending"]
        schema = bootstrap(conn, tables, existing=existing)
        cols = {col["name"]: col for col in schema.get_columns("library_chat_item")}
        assert cols["storage_key"]["type"].length == 64
        assert cols["storage_key"]["nullable"]
        indexes = {i["name"]: i["column_names"] for i in schema.get_indexes("library_chat_item")}
        assert indexes["ix_lib_usage"] == ["tenant_id", "user_id", "storage_key"]


def test_pending_age_is_not_reset_when_delivery_is_deferred(monkeypatch):
    from bisheng.workstation.domain.models import library
    from bisheng.workstation.domain.repositories import library_history

    monkeypatch.setattr(library, "time", lambda: 100)
    job = library.LibraryPending(tenant_id=1, user_id=7, source_kind="answer", source_id="1")
    monkeypatch.setattr(library_history, "time", lambda: 900)
    library_history._retry(job, "unavailable")
    assert job.created_at == 100
    assert job.next_at > 900
