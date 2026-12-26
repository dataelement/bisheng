"""Check generated MySQL DDL and confirm no action on DM8 or an upgraded schema."""

from io import StringIO
from unittest.mock import Mock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import mysql

from test.database.test_alembic_single_head import _script_directory


def _revision():
    return _script_directory().get_revision("f020_chat_id_charset").module


def test_legacy_column_preserves_attributes(monkeypatch):
    rev = _revision()
    ddl = StringIO()
    operations = Operations(
        MigrationContext.configure(dialect_name="mysql", opts={"as_sql": True, "output_buffer": ddl})
    )
    conn = Mock()
    conn.dialect.name = "mysql"
    conn.execute.return_value = [
        ("message_session", "utf8mb4", "utf8mb4_0900_ai_ci"),
        ("chatmessage", "utf8mb3", "utf8mb3_unicode_ci"),
    ]
    inspector = Mock()
    inspector.get_columns.return_value = [
        {"name": "chat_id", "type": mysql.VARCHAR(128), "nullable": True, "comment": "ref"}
    ]
    monkeypatch.setattr(rev.sa, "inspect", lambda _: inspector)
    monkeypatch.setattr(rev, "column_exists", lambda *_: True)
    monkeypatch.setattr(rev.op, "get_bind", lambda: conn)
    monkeypatch.setattr(rev.op, "alter_column", operations.alter_column)
    rev.upgrade()
    sql = ddl.getvalue()
    assert "ALTER TABLE chatmessage MODIFY chat_id VARCHAR(128)" in sql
    assert "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci" in sql
    assert "NOT NULL" not in sql and "COMMENT 'ref'" in sql
    conn.execute.return_value[1] = ("chatmessage", "utf8mb4", "utf8mb4_0900_ai_ci")
    rev.upgrade()
    rev.downgrade()
    assert ddl.getvalue() == sql


@pytest.mark.parametrize("dialect", ["dm", "sqlite"])
def test_non_mysql_skipped(monkeypatch, dialect):
    rev = _revision()
    conn = Mock()
    conn.dialect.name = dialect
    monkeypatch.setattr(rev.op, "get_bind", lambda: conn)
    rev.upgrade()
    conn.execute.assert_not_called()
