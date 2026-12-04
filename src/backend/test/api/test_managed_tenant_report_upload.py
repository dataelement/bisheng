"""Root management uses selected resources while retaining the editor's real Home."""

from secrets import token_hex
from types import SimpleNamespace
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi import HTTPException

from bisheng.api.services import report_editor_security as security
from bisheng.api.services import report_repository
from bisheng.api.v1 import endpoints, report
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.permission import PermissionInvalidResourceError
from bisheng.common.services.config_service import ConfigService
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.core.database import tenant_filter
from bisheng.knowledge.domain.services import preview_source_service
from bisheng.permission.application import business_authorization as business
from bisheng.permission.application.identity import current_permission_actor
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from test.api.test_report_callback_security import _editor
from test.api.test_report_callback_security import report_db as report_db
from test.fixtures.managed_tenant import management_scope
from test.permission.test_f048_permission_service import _service
from test.security.test_upload_telemetry_authorization import object_store as object_store
from test.security.test_upload_telemetry_authorization import upload


@pytest.fixture
def resource_access(monkeypatch, object_store):
    runtime, catalog, _, _, fga, *_ = _service()
    catalog.available.add(("workflow", "visible"))
    records = {"wf": 60, "foreign": 65}

    async def load(*, resource_id):
        owner = records.get(resource_id)
        return SimpleNamespace(tenant_id=owner) if owner else None

    async def resolve(*, resource_type, resource_id, **kwargs):
        return VerifiedPermissionTarget.from_business_service(
            tenant_id=records[resource_id],
            resource_type=resource_type,
            resource_id=resource_id,
            resource_version=1,
            context_version="v1",
        )

    registry = SimpleNamespace(port_for=lambda _: SimpleNamespace(load_permission_record=load), resolve=resolve)
    monkeypatch.setattr(business, "get_f048_resource_registry", AsyncMock(return_value=registry))
    monkeypatch.setattr(business, "get_f048_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(business, "_require_creation_ready", AsyncMock())
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(ConfigService, "get_from_db", lambda *args, **kwargs: {})
    records_cache = {}

    async def aset(key, value, **kwargs):
        records_cache[key] = value

    async def aget(key):
        return records_cache.get(key)

    redis = SimpleNamespace(aset=aset, aget=aget)
    monkeypatch.setattr(preview_source_service, "get_redis_client", AsyncMock(return_value=redis))
    monkeypatch.setattr(preview_source_service, "get_minio_storage", AsyncMock(return_value=object_store[1]))
    return SimpleNamespace(records=records, cache=records_cache, redis=redis, fga=fga)


@pytest.mark.parametrize("home,super_admin", [(1, True), (60, False)])
async def test_workflow_upload_and_reference_are_bound_to_selected_tenant(
    resource_access, object_store, home, super_admin
):
    resource_access.fga.allowed = True
    user = UserPayload(user_id=7, tenant_id=home, user_role=[], is_global_super=super_admin)
    with management_scope(home, 60):
        result = await endpoints.create_upload_file(upload(), "wf", user)
        item = SimpleNamespace(
            preview_upload_ref=result.data.preview_upload_ref, preview_file_id=None, file_path=result.data.file_path
        )
        source = await preview_source_service.PreviewSourceService.resolve(item=item, login_user=user, knowledge_id=0)
        assert source.object_name.startswith("uploads/60/7/")
        assert object_store[0][source.object_name] == b"first"
        assert await preview_source_service.PreviewSourceService.is_owned_object(
            bucket="tmp", object_name=source.object_name, login_user=user
        )
        assert user.tenant_id == home
        assert get_current_tenant_id() == 60
    for caller, target in [(8, 60), (7, 65), (7, 1)]:
        with management_scope(home, target):
            other = UserPayload(user_id=caller, tenant_id=home, user_role=[])
            with pytest.raises(HTTPException) as error:
                await preview_source_service.PreviewSourceService.resolve(item=item, login_user=other, knowledge_id=0)
            assert error.value.status_code == 404
            assert not await preview_source_service.PreviewSourceService.is_owned_object(
                bucket="tmp", object_name=source.object_name, login_user=other
            )
    assert {value["tenant_id"] for value in resource_access.cache.values()} == {60}


@pytest.mark.parametrize("reason", ["foreign", "missing", "ordinary", "foreign_user", "service_account"])
async def test_workflow_upload_rejects_before_storage(resource_access, object_store, reason):
    flow = reason if reason in {"foreign", "missing"} else "wf"
    home = 65 if reason == "foreign_user" else 1
    user = UserPayload(
        user_id=7, tenant_id=home, user_role=[], is_global_super=reason not in {"ordinary", "foreign_user"}
    )
    token = current_permission_actor.set(
        PermissionActor(subject_type="service_account", subject_id=7, tenant_id=1)
        if reason == "service_account"
        else None
    )
    try:
        expected = PermissionInvalidResourceError if reason in {"foreign", "missing"} else UnAuthorizedError
        with management_scope(home, 60), pytest.raises(expected):
            await endpoints.create_upload_file(upload(), flow, user)
    finally:
        current_permission_actor.reset(token)
    assert object_store[0] == {}
    assert resource_access.cache == {}


@pytest.fixture
def managed_report(report_db, resource_access, monkeypatch):
    tenant_filter.register_tenant_filter_events()
    monkeypatch.setattr(
        tenant_filter, "_tenant_aware_tables", set(tenant_filter._tenant_aware_tables or ()) | {"report"}
    )
    with tenant_execution_scope(1), report_db.session() as session:
        session.add(report_repository.User(user_id=7, user_name="editor", password=""))
        session.add(report_repository.Tenant(id=1, tenant_code="root", tenant_name="Root"))
        session.add(report_repository.Tenant(id=60, tenant_code="child", tenant_name="Child"))
        session.add(report_repository.UserTenant(user_id=7, tenant_id=1, is_active=1))
        session.commit()
    with tenant_execution_scope(60), report_db.session() as session:
        session.add(report_db.model(id=5, tenant_id=60, flow_id="wf", version_key="valid_key"))
        session.commit()
    fresh = UserPayload(user_id=7, tenant_id=1, user_role=[], is_global_super=True)
    identity = AsyncMock(return_value=fresh)
    monkeypatch.setattr(UserPayload, "init_login_user", identity)
    monkeypatch.setattr(security, "get_redis_client", AsyncMock(return_value=resource_access.redis))
    monkeypatch.setattr(
        security, "settings", SimpleNamespace(open_api=SimpleNamespace(public_base_url="https://bisheng.local"))
    )
    storage = SimpleNamespace(
        tmp_bucket="tmp",
        bucket="bucket",
        put_object=AsyncMock(),
        get_share_link=AsyncMock(return_value="https://minio.local/empty"),
    )
    monkeypatch.setattr(security, "get_minio_storage", AsyncMock(return_value=storage))
    office_key = token_hex(32)
    monkeypatch.setattr(report, "bisheng_settings", SimpleNamespace(get_from_db=lambda key: office_key))
    monkeypatch.setattr(report, "get_minio_storage", AsyncMock(return_value=storage))
    monkeypatch.setattr(report, "afetch_office_document", AsyncMock(return_value=b"saved-document"))
    return SimpleNamespace(db=report_db, current=fresh, identity=identity, storage=storage, office_key=office_key)


async def issue_report(identity):
    with management_scope(1, 60):
        config = await security.authorize_editor(_editor(), identity)
        assert get_current_tenant_id() == 60
        assert identity.tenant_id == 1
        return config


async def test_report_open_callback_and_save_use_target_without_spoofing_home(managed_report, resource_access):
    config = await issue_report(managed_report.current)
    grant = resource_access.cache[security._grant_key("valid_key")]
    assert (grant["tenant_id"], grant["home_tenant_id"], grant["user_id"]) == (60, 1, 7)
    assert config["editorConfig"]["callbackUrl"].endswith("/report/callback")
    assert managed_report.storage.put_object.await_args.kwargs["object_name"].startswith("office/empty/60/7/")
    with management_scope(1, 65):
        row = await security.resolve_callback_report("valid_key")
        assert (row.id, row.tenant_id, row.flow_id) == (5, 60, "wf")
        assert get_current_tenant_id() == 65
    managed_report.identity.assert_awaited_once_with(user_id=7, user_name="", tenant_id=1, require_current_super=True)
    body = {"status": 2, "key": "valid_key", "url": "https://office.local/cache/document"}
    with management_scope(1, 65):
        assert await report.callback(
            {**body, "token": jwt.encode(body, managed_report.office_key, algorithm="HS256")}
        ) == {"error": 0}
        assert get_current_tenant_id() == 65
    with tenant_execution_scope(60):
        saved = managed_report.db.repo.find_by_key("valid_key")
        assert saved.object_name == managed_report.storage.put_object.await_args.kwargs["object_name"]
        assert saved.object_name.startswith("report/5/valid_key/")
        assert managed_report.storage.put_object.await_args.kwargs["file"] == b"saved-document"
    with tenant_execution_scope(1):
        assert managed_report.db.repo.find_by_key("valid_key") is None
    assert resource_access.fga.checks == []


@pytest.mark.parametrize("legacy", [False, True])
async def test_child_editor_callback_keeps_same_home_grants_compatible(managed_report, resource_access, legacy):
    with tenant_execution_scope(60), managed_report.db.session() as session:
        session.add(report_repository.User(user_id=8, user_name="child-editor", password=""))
        session.add(report_repository.UserTenant(user_id=8, tenant_id=60, is_active=1))
        session.commit()
    user = UserPayload(user_id=8, tenant_id=60, user_role=[])
    managed_report.identity.return_value = user
    resource_access.fga.allowed = True
    with management_scope(60, 60):
        await security.authorize_editor(_editor(), user)
    if legacy:
        resource_access.cache[security._grant_key("valid_key")].pop("home_tenant_id")
    with management_scope(1, 65):
        row = await security.resolve_callback_report("valid_key")
        assert row.id == 5
        assert get_current_tenant_id() == 65
    managed_report.identity.assert_awaited_once_with(user_id=8, user_name="", tenant_id=60, require_current_super=True)


async def test_callback_identity_backend_failure_remains_closed_and_propagates(managed_report):
    await issue_report(managed_report.current)
    managed_report.identity.side_effect = RuntimeError("identity unavailable")
    with management_scope(1, 65), pytest.raises(RuntimeError, match="identity unavailable"):
        await security.resolve_callback_report("valid_key")
    report.afetch_office_document.assert_not_awaited()


@pytest.mark.parametrize(
    "reason",
    [
        "revoked_super",
        "inactive",
        "disabled_target",
        "changed_home",
        "foreign_parent",
        "deleted_parent",
        "stale_key",
        "forged_home",
        "missing_home",
    ],
)
async def test_callback_rechecks_current_identity_and_target(managed_report, resource_access, reason):
    await issue_report(managed_report.current)
    grant = resource_access.cache[security._grant_key("valid_key")]
    if reason == "revoked_super":
        managed_report.current.is_global_super = False
    elif reason == "inactive":
        with tenant_execution_scope(1), managed_report.db.session() as session:
            user = session.get(report_repository.User, 7)
            user.delete = 1
            session.add(user)
            session.commit()
    elif reason == "changed_home":
        managed_report.current.tenant_id = 65
    elif reason == "disabled_target":
        with tenant_execution_scope(1), managed_report.db.session() as session:
            target = session.get(report_repository.Tenant, 60)
            target.status = "disabled"
            session.add(target)
            session.commit()
    elif reason == "foreign_parent":
        resource_access.records["wf"] = 65
    elif reason == "deleted_parent":
        resource_access.records.pop("wf")
    elif reason == "stale_key":
        with tenant_execution_scope(60), managed_report.db.session() as session:
            row = session.get(report_repository.Report, 5)
            row.newversion_key = "new-key"
            session.add(row)
            session.commit()
    elif reason == "forged_home":
        grant["home_tenant_id"] = True
    else:
        grant.pop("home_tenant_id")
    # An unrelated valid cookie must not supply callback privileges.
    token = current_permission_actor.set(PermissionActor(user_id=99, tenant_id=65, super_admin=True))
    try:
        with management_scope(1, 65):
            assert await security.resolve_callback_report("valid_key") is None
            assert get_current_tenant_id() == 65
        assert current_permission_actor.get().user_id == 99
    finally:
        current_permission_actor.reset(token)


@pytest.mark.parametrize("reason", ["foreign", "missing", "ordinary", "service_account"])
async def test_report_issuer_denied_before_storage_and_grant(managed_report, resource_access, reason):
    user = managed_report.current
    if reason == "foreign":
        resource_access.records["wf"] = 65
    elif reason == "missing":
        resource_access.records.pop("wf")
    elif reason == "ordinary":
        user.is_global_super = False
    token = current_permission_actor.set(
        PermissionActor(subject_type="service_account", subject_id=7, tenant_id=1)
        if reason == "service_account"
        else None
    )
    expected = PermissionInvalidResourceError if reason in {"foreign", "missing"} else HTTPException
    try:
        with management_scope(1, 60), pytest.raises(expected):
            await security.authorize_editor(_editor(), user)
    finally:
        current_permission_actor.reset(token)
    assert resource_access.cache == {}
    managed_report.storage.put_object.assert_not_awaited()


@pytest.mark.parametrize("owner", [60, 65, None])
async def test_workflow_template_editor_preserves_selected_target(managed_report, resource_access, monkeypatch, owner):
    flow_id = "a" * 32
    key = flow_id + "-" + "b" * 32 + "_123"
    if owner is not None:
        resource_access.records[flow_id] = owner
    monkeypatch.setattr(
        security.report_template,
        "aget_edit_session",
        AsyncMock(return_value={"workflow_id": flow_id, "can_edit": True}),
    )
    with management_scope(1, 60):
        if owner == 60:
            config = await security.authorize_editor(_editor(key, workflow=True), managed_report.current)
            assert config["editorConfig"]["callbackUrl"].endswith("/workflow/report/callback")
        else:
            with pytest.raises(PermissionInvalidResourceError):
                await security.authorize_editor(_editor(key, workflow=True), managed_report.current)
            managed_report.storage.put_object.assert_not_awaited()
        assert get_current_tenant_id() == 60
    assert resource_access.cache == {}
