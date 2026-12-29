"""The sender migration widens a short column once and keeps its other attributes."""

from io import StringIO
from unittest.mock import Mock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import mysql

from bisheng.database.models.message import ChatMessage
from test.database.test_alembic_single_head import _script_directory


def _run(monkeypatch, column_type) -> str:
    rev = _script_directory().get_revision("widen_chatmessage_sender").module
    ddl = StringIO()
    operations = Operations(
        MigrationContext.configure(dialect_name="mysql", opts={"as_sql": True, "output_buffer": ddl})
    )
    conn = Mock()
    conn.dialect.name = "mysql"
    inspector = Mock()
    inspector.get_table_names.return_value = ["chatmessage"]
    inspector.get_columns.return_value = [{"name": "sender", "type": column_type, "nullable": True, "default": None}]
    monkeypatch.setattr(rev.sa, "inspect", lambda _: inspector)
    monkeypatch.setattr(rev, "table_exists", lambda *_: True)
    monkeypatch.setattr(rev, "column_exists", lambda *_: True)
    monkeypatch.setattr(rev.op, "get_bind", lambda: conn)
    monkeypatch.setattr(rev.op, "alter_column", operations.alter_column)
    rev.upgrade()
    return ddl.getvalue()


def test_short_column_is_widened_and_keeps_its_charset(monkeypatch):
    sql = _run(monkeypatch, mysql.VARCHAR(32, charset="utf8mb3", collation="utf8mb3_unicode_ci"))
    assert "ALTER TABLE chatmessage MODIFY sender VARCHAR(255) CHARACTER SET utf8mb3 COLLATE utf8mb3_unicode_ci" in sql
    assert "NOT NULL" not in sql


@pytest.mark.parametrize("length", [255, 512])
def test_wide_column_is_left_alone(monkeypatch, length):
    assert _run(monkeypatch, mysql.VARCHAR(length)) == ""


def test_new_database_gets_the_same_length():
    ddl = ChatMessage.__table__.c.sender.type.compile(dialect=mysql.dialect())
    assert ddl == "VARCHAR(255)"
