from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy.dialects import sqlite

from bisheng.permission.application.resource_api import F048ResourcePermissionApi
from bisheng.permission.domain.models import (
    PermissionGrant,
    PermissionGrantAssignee,
    ResourcePermissionMode,
)
from bisheng.permission.domain.repositories.grant_repository import (
    GrantRepository,
    ResourcePermissionModeRepository,
)


class Subjects:
    async def resource_display_names(self, resources):
        return {resource: f"name-{resource[1]}" for resource in resources}


async def test_subject_grants_are_aggregated_with_resource_and_model_names(monkeypatch):
    granted_at = datetime(2026, 9, 1, 10, 22)
    assignee = PermissionGrantAssignee(
        id=31,
        tenant_id=1,
        grant_id=21,
        subject_type="service_account",
        subject_id="7",
        source_type="DIRECT",
        source_ref="admin",
        source_locator="admin",
        source_fingerprint="a" * 64,
        projected_subject="service_account:7",
        state="ACTIVE",
        version=2,
        create_time=granted_at,
    )
    grant = PermissionGrant(
        id=21,
        tenant_id=1,
        resource_type="knowledge_space",
        resource_id="9",
        model_key="manager",
        state="ACTIVE",
    )

    async def rows(_self, *, tenant_id, subject_type, subject_id):
        assert tenant_id == 1
        assert (subject_type, subject_id) == ("service_account", "7")
        return [(assignee, grant)]

    monkeypatch.setattr(GrantRepository, "alist_active_subject_grants", rows)
    runtime = SimpleNamespace(
        current_catalog=lambda: _catalog(),
    )
    api = F048ResourcePermissionApi(
        resources=SimpleNamespace(),
        runtime=runtime,
        subjects=Subjects(),
    )

    result = await api.list_service_account_grants(tenant_id=1, service_account_id=7)

    assert result == [
        {
            "resource_type": "knowledge_space",
            "resource_id": "9",
            "resource_name": "name-9",
            "model_key": "manager",
            "model_name": "Manager",
            "assignee_id": "31",
            "assignee_version": 2,
            "source_type": "DIRECT",
            "granted_at": granted_at,
            "protected": False,
            "editable": True,
        }
    ]


async def _catalog():
    return SimpleNamespace(models=[SimpleNamespace(snapshot=SimpleNamespace(model_key="manager"), name="Manager")])


async def test_resource_candidates_filter_by_name_before_the_limit(monkeypatch):
    """The keyword reaches SQL as business-side name matches, not a post-limit filter."""

    calls = {}

    class _Subjects(Subjects):
        async def search_resource_names(self, *, keyword, resource_type, limit):
            calls["search"] = (keyword, resource_type, limit)
            return (("knowledge_space", "4473"),)

    async def rows(_self, **kwargs):
        calls["rows"] = kwargs
        return [
            ResourcePermissionMode(
                tenant_id=1,
                resource_type="knowledge_space",
                resource_id="4473",
                mode="CUSTOM",
                version=3,
                projection_state="CURRENT",
            ),
            # Mode row whose resource is gone: no name, so it is dropped.
            ResourcePermissionMode(
                tenant_id=1,
                resource_type="knowledge_space",
                resource_id="missing",
                mode="CUSTOM",
                version=1,
                projection_state="CURRENT",
            ),
        ]

    async def names(resources):
        return {("knowledge_space", "4473"): "验收空间-1208"}

    monkeypatch.setattr(ResourcePermissionModeRepository, "alist_current_resources", rows)
    subjects = _Subjects()
    monkeypatch.setattr(subjects, "resource_display_names", names)
    api = F048ResourcePermissionApi(resources=SimpleNamespace(), runtime=SimpleNamespace(), subjects=subjects)

    result = await api.list_grantable_resources(tenant_id=1, resource_type="knowledge_space", keyword=" 1208 ")

    assert calls["search"] == ("1208", "knowledge_space", 500)
    assert calls["rows"] == {
        "tenant_id": 1,
        "resource_type": "knowledge_space",
        "exclude_types": ("folder", "knowledge_file"),
        "keyword": "1208",
        "name_matches": (("knowledge_space", "4473"),),
    }
    assert result == [
        {
            "resource_type": "knowledge_space",
            "resource_id": "4473",
            "resource_name": "验收空间-1208",
            "mode": "CUSTOM",
            "resource_version": 3,
        }
    ]


async def test_resource_candidates_without_keyword_skip_name_search(monkeypatch):
    class _Subjects(Subjects):
        async def search_resource_names(self, **_kwargs):
            raise AssertionError("no keyword, no name search")

    async def rows(_self, **kwargs):
        assert kwargs["keyword"] is None
        assert kwargs["name_matches"] == ()
        return []

    monkeypatch.setattr(ResourcePermissionModeRepository, "alist_current_resources", rows)
    api = F048ResourcePermissionApi(resources=SimpleNamespace(), runtime=SimpleNamespace(), subjects=_Subjects())

    assert await api.list_grantable_resources(tenant_id=1, resource_type=None, keyword="  ") == []


async def test_current_resource_query_filters_in_sql_newest_first():
    captured = {}

    class _Session:
        async def execute(self, statement):
            captured["sql"] = " ".join(
                str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True})).split()
            )
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    @asynccontextmanager
    async def _factory():
        yield _Session()

    await ResourcePermissionModeRepository(session_factory=_factory).alist_current_resources(
        tenant_id=1,
        exclude_types=("folder", "knowledge_file"),
        keyword="50%",
        name_matches=(("workflow", "abc"), ("knowledge_space", "4473")),
    )

    sql = captured["sql"]
    assert "resource_permission_mode.tenant_id = 1" in sql
    assert "resource_permission_mode.projection_state = 'CURRENT'" in sql
    assert "resource_type NOT IN ('folder', 'knowledge_file')" in sql
    assert "resource_permission_mode.resource_id LIKE '%50/%%' ESCAPE '/'" in sql
    assert (
        "resource_permission_mode.resource_type = 'workflow' AND resource_permission_mode.resource_id IN ('abc')" in sql
    )
    assert "resource_permission_mode.resource_id IN ('4473')" in sql
    assert sql.endswith("ORDER BY resource_permission_mode.id DESC LIMIT 500 OFFSET 0")


async def test_service_account_delete_revokes_all_grants_in_bounded_batches(monkeypatch):
    api = F048ResourcePermissionApi(
        resources=SimpleNamespace(),
        runtime=SimpleNamespace(),
        subjects=Subjects(),
    )
    grants = [
        {
            "resource_type": "knowledge_space",
            "resource_id": "9",
            "assignee_id": str(index + 1),
            "assignee_version": 2,
        }
        for index in range(51)
    ]
    list_grants = AsyncMock(return_value=grants)
    contexts = AsyncMock(
        side_effect=[
            {"resource_version": 3, "catalog_release_id": 5},
            {"resource_version": 4, "catalog_release_id": 5},
        ]
    )
    mutate = AsyncMock(return_value={})
    monkeypatch.setattr(api, "list_service_account_grants", list_grants)
    monkeypatch.setattr(api, "get_context", contexts)
    monkeypatch.setattr(api, "mutate_grants", mutate)

    result = await api.revoke_service_account_grants(
        tenant_id=1,
        service_account_id=7,
        actor=SimpleNamespace(),
    )

    assert result == grants
    assert [len(call.kwargs["request"].changes) for call in mutate.await_args_list] == [50, 1]
    assert [call.kwargs["request"].expected_resource_version for call in mutate.await_args_list] == [3, 4]


async def test_name_search_runs_like_in_each_business_table(monkeypatch):
    from bisheng.core import database as database_module
    from bisheng.tenant.domain.services.f048_permission_subject import TenantPermissionSubjectDirectory

    statements = []

    class _Session:
        async def exec(self, statement):
            statements.append(
                " ".join(
                    str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True})).split()
                )
            )
            ids = [4473] if "FROM knowledge" in statements[-1] else []
            return SimpleNamespace(all=lambda: ids)

    @asynccontextmanager
    async def _factory():
        yield _Session()

    monkeypatch.setattr(database_module, "get_async_db_session", _factory)

    keys = await TenantPermissionSubjectDirectory().search_resource_names(
        keyword="a_b", resource_type="knowledge_space", limit=500
    )

    assert keys == (("knowledge_space", "4473"), ("knowledge_library", "4473"))
    assert len(statements) == 1
    assert "knowledge.name LIKE '%a/_b%' ESCAPE '/'" in statements[0]
    assert statements[0].endswith("ORDER BY knowledge.create_time DESC LIMIT 500 OFFSET 0")

    statements.clear()
    await TenantPermissionSubjectDirectory().search_resource_names(keyword="x", resource_type=None, limit=10)
    assert len(statements) == 7
    assert any("flow.is_delete = 0" in sql for sql in statements)
    assert any("dashboard.title LIKE" in sql for sql in statements)
