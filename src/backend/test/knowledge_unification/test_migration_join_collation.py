"""Actual migration queries must compare numeric and text IDs across dialects."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import mysql, sqlite

from bisheng.knowledge.domain.repositories import unification_history_empty_root as helper
from bisheng.knowledge.domain.repositories.unification_conversion_repository import UnificationConversionRepository
from bisheng.knowledge.domain.schemas.unification_conversion import TagConversionCommand


@pytest.mark.parametrize("dialect_name", ["mysql", "sqlite", "dm"])
async def test_empty_root_candidate_join_uses_database_adapter(dialect_name):
    if dialect_name == "dm":
        dialect = pytest.importorskip("dmSQLAlchemy.dmpython").dialect()
    else:
        dialect = {"mysql": mysql, "sqlite": sqlite}[dialect_name].dialect()

    session = SimpleNamespace(
        exec=AsyncMock(return_value=SimpleNamespace(all=lambda: [])),
        begin=nullcontext,
    )
    assert await helper.candidates(lambda: nullcontext(session), {}) == []
    statement = session.exec.await_args.args[0]
    sql = str(statement.compile(dialect=dialect, compile_kwargs={"literal_binds": True})).lower()

    if dialect_name == "mysql":
        assert "resource_permission_mode.resource_id = cast(knowledge.id as char) collate utf8mb4_unicode_ci" in sql
    else:
        assert "resource_permission_mode.resource_id = cast(knowledge.id as" in sql
        assert "collate" not in sql

    assert "resource_permission_mode.tenant_id = knowledge.tenant_id" in sql
    assert "resource_permission_mode.resource_type = 'knowledge_library'" in sql
    assert "knowledge.type = 0" in sql and "resource_permission_mode.id is null" in sql
    assert sql.count("not (exists") == 3


@pytest.mark.parametrize("dialect_name", ["mysql", "sqlite", "dm"])
async def test_tag_relation_checks_use_database_adapter(dialect_name):
    if dialect_name == "dm":
        dialect = pytest.importorskip("dmSQLAlchemy.dmpython").dialect()
    else:
        dialect = {"mysql": mysql, "sqlite": sqlite}[dialect_name].dialect()
    command = TagConversionCommand(
        schema_version=1,
        run_id="collation-check",
        writer_contract_version="f118-v1",
        tenant_id=101,
        command_key="tag:17",
        operation="tag_conversion",
        tag_id=17,
        knowledge_id=9000,
        before_digest="a" * 64,
        after_digest="b" * 64,
        from_business_type="knowledge",
        to_business_type="knowledge_space",
    )
    repo = UnificationConversionRepository()
    repo._read = AsyncMock(return_value=())
    await repo._tag_relations(None, (command,))
    statement = repo._read.await_args_list[0].args[1]
    sql = str(statement.compile(dialect=dialect, compile_kwargs={"literal_binds": True})).lower()

    if dialect_name == "mysql":
        assert "cast(conversion_file.id as char) collate utf8mb4_unicode_ci != conversion_link.resource_id" in sql
        assert (
            "cast(conversion_file.knowledge_id as char) collate utf8mb4_unicode_ci != conversion_tag.business_id" in sql
        )
    else:
        assert "cast(conversion_file.id as" in sql and "cast(conversion_file.knowledge_id as" in sql
        assert "collate" not in sql
    assert "conversion_link.tenant_id != conversion_tag.tenant_id" in sql
    assert "conversion_file.tenant_id != conversion_tag.tenant_id" in sql
    assert "conversion_tag.id in (17)" in sql
