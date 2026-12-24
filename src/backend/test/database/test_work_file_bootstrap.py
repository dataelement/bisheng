"""New feature tables must be available even if alpha3 is already at the Alembic head."""

import pytest
from sqlalchemy import MetaData, create_engine, inspect
from sqlmodel import SQLModel

from bisheng.core.database.alembic_helpers.online import create_missing_model_tables
from bisheng.core.database.model_discovery import discover_sqlmodel_module_names, import_all_sqlmodel_models


def bootstrap(conn, names, *, existing):
    if existing:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('v320_merge_alpha2_main')")
        conn.exec_driver_sql("CREATE TABLE knowledge_file (id INTEGER PRIMARY KEY, file_size BIGINT)")
        conn.exec_driver_sql("INSERT INTO knowledge_file VALUES (1, 8024)")
    import_all_sqlmodel_models()
    metadata = MetaData()
    for name in names:
        SQLModel.metadata.tables[name].to_metadata(metadata)
    assert set(create_missing_model_tables(conn, metadata)) == set(names)
    assert create_missing_model_tables(conn, metadata) == ()
    if existing:
        assert conn.exec_driver_sql("SELECT file_size FROM knowledge_file").scalar_one() == 8024
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "v320_merge_alpha2_main"
    schema = inspect(conn)
    for table in metadata.tables.values():
        assert {col["name"] for col in schema.get_columns(table.name)} == set(table.columns.keys())
        actual = {index["name"]: index["column_names"] for index in schema.get_indexes(table.name)}
        for index in table.indexes:
            assert actual[index.name] == list(index.columns.keys())
    return schema


@pytest.mark.parametrize("existing", [False, True])
def test_work_file_initialization(existing):
    assert "bisheng.dsh.domain.models.work_files" in discover_sqlmodel_module_names()
    with create_engine("sqlite://").begin() as conn:
        tables = ["dsh_work_file", "dsh_work_task", "dsh_work_version"]
        schema = bootstrap(conn, tables, existing=existing)
        cols = {col["name"]: col for col in schema.get_columns("dsh_work_version")}
        for name in ("delete_after", "delete_attempts"):
            assert not cols[name]["nullable"]
            assert cols[name]["default"].strip("'") == "0"
        assert {i["name"] for t in tables for i in schema.get_indexes(t)} >= {
            "ix_wf_expiry",
            "ix_wt_version",
            "ix_wv_retry",
        }
