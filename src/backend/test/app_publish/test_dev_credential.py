"""F006 — the cloud workbench's local-development credential (plan v1.4 §4.5).

What is pinned here:

* **issue** is gated like a first cloud workbench publish (``plugin_workbench_cloud``
  or administrator), resolves the declaration the way a publish precheck does
  (an unresolvable knowledge base refuses the whole request), stores the resolved
  form on the subject row, mints a ``bs-dev-`` credential for 8 hours with the
  scopes the declaration derives, and answers with the environment the Desktop
  injects plus the employee's visitor token;
* **renewal** keeps the previous two live credentials and revokes older ones;
* **resolution** is as strict as a hosted application's: a missing subject, a
  foreign tenant, a Desktop session that is gone, a person who left or lost the
  menu — all answer 26002, and a live one yields a principal that acts *as the
  employee* with ``effective_user_id`` left empty;
* the capability bus reads a ``dev:{id}`` reference as the stored declaration.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.app_publish.domain.models.dev_credential_subject import (
    DevCredentialSubject,
    dev_capability_ref,
    dev_subject_id_of,
)
from bisheng.app_publish.domain.schemas.app_manifest import CapabilityDeclaration
from bisheng.app_publish.domain.services import capability_bus_service
from bisheng.app_publish.domain.services import dev_credential_service as module
from bisheng.app_publish.domain.services.capability_bus_service import REASON_REVOKED, DeclaredKnowledge
from bisheng.common.errcode.app_publish import AppCloudWorkbenchPermissionError, AppPackageInvalidError
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_DEV_CREDENTIAL, ApiCredential

ACTOR = SimpleNamespace(user_id=93, tenant_id=9, user_name="dev", is_global_super=False)
PRINCIPAL = SimpleNamespace(tenant_id="9", user_id="93", session_id="desktop-session-1")


def declaration(models=("gpt-4o",), knowledge=("财务档案",)):
    return CapabilityDeclaration.model_validate(
        {"models": [{"name": name} for name in models], "knowledge_bases": [{"name": name} for name in knowledge]}
    )


@pytest.fixture
def issuing(monkeypatch):
    """Everything around ``issue`` stubbed; the recorder keeps what each collaborator received."""
    calls = {"gate": [], "subject": None, "issued": [], "trim": [], "obo": []}
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=False))
    monkeypatch.setattr(module, "_holds_cloud_menu", AsyncMock(return_value=True))

    async def resolve(decl, *, tenant_id):
        return tuple(
            DeclaredKnowledge(label=ref.name, knowledge_id=700 + index, knowledge_name=ref.name)
            for index, ref in enumerate(decl.knowledge_bases)
        )

    monkeypatch.setattr(capability_bus_service, "_resolve_knowledge_refs", resolve)

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def begin(self):
            return self

    monkeypatch.setattr(module, "get_async_db_session", lambda: FakeSession())

    async def upsert(session, **kwargs):
        calls["subject"] = kwargs
        return DevCredentialSubject(id=41, **kwargs)

    monkeypatch.setattr(module.DevCredentialSubjectDao, "aupsert", upsert)

    async def trim(subject_id, operator):
        calls["trim"].append((subject_id, operator))
        return 0

    monkeypatch.setattr(module.DevCredentialService, "_trim", trim)

    async def issue(**kwargs):
        calls["issued"].append(kwargs)
        return SimpleNamespace(id=5, plaintext="bs-dev-" + "k" * 43, scopes=kwargs["request"].scopes)

    monkeypatch.setattr(module.CredentialService, "issue", issue)
    monkeypatch.setattr(
        module,
        "_issue_access_token",
        lambda ref, user_id, tenant_id: calls["obo"].append((ref, user_id, tenant_id)) or "obo-token",
    )
    monkeypatch.setattr(module, "_platform_api_base", lambda: "https://bisheng.example.com")
    monkeypatch.setattr(
        capability_bus_service, "model_face_base_url", lambda: "https://bisheng.example.com/api/v2/model"
    )
    return calls


async def test_issue_resolves_stores_and_answers_with_the_environment(issuing):
    result = await module.DevCredentialService.issue(
        ACTOR, PRINCIPAL, module.DevCredentialRequest(slug="team-notes", capabilities=declaration())
    )
    stored = issuing["subject"]
    assert (stored["tenant_id"], stored["user_id"], stored["dsh_session_id"], stored["slug"]) == (
        9,
        93,
        "desktop-session-1",
        "team-notes",
    )
    assert stored["declaration"] == {
        "models": ["gpt-4o"],
        "knowledge": [{"label": "财务档案", "knowledge_id": 700, "knowledge_name": "财务档案"}],
    }
    issued = issuing["issued"][0]
    assert (issued["tenant_id"], issued["subject_kind"], issued["subject_id"], issued["created_by"]) == (
        9,
        SUBJECT_KIND_DEV_CREDENTIAL,
        41,
        93,
    )
    assert issued["request"].name == "dev:team-notes" and issued["request"].scopes == ["model:invoke", "knowledge:read"]
    assert timedelta(hours=7, minutes=59) < issued["request"].expires_at - datetime.now() <= timedelta(hours=8)
    assert issued["audit_operator"].user_id == 93 and issued["audit_operator"].tenant_id == 9
    assert issuing["trim"] == [(41, issued["audit_operator"])]
    assert result["token"] == "bs-dev-" + "k" * 43 and result["capability_ref"] == "dev:41"
    assert result["access_token"] == "obo-token" and issuing["obo"] == [("dev:41", 93, 9)]
    assert result["env"] == {
        "BISHENG_APP_TOKEN": result["token"],
        "BISHENG_PLATFORM_API_BASE": "https://bisheng.example.com",
        "OPENAI_API_KEY": result["token"],
        "OPENAI_BASE_URL": "https://bisheng.example.com/api/v2/model",
        "BISHENG_MODEL_BASE_URL": "https://bisheng.example.com/api/v2/model",
    }
    assert result["declaration"]["knowledge"][0]["knowledge_id"] == 700


async def test_issue_without_models_injects_no_model_face(issuing):
    result = await module.DevCredentialService.issue(
        ACTOR, PRINCIPAL, module.DevCredentialRequest(slug="notes", capabilities=declaration(models=()))
    )
    assert set(result["env"]) == {"BISHENG_APP_TOKEN", "BISHENG_PLATFORM_API_BASE"}
    assert issuing["issued"][0]["request"].scopes == ["knowledge:read"]
    empty = await module.DevCredentialService.issue(ACTOR, PRINCIPAL, module.DevCredentialRequest(slug="notes"))
    assert issuing["issued"][1]["request"].scopes == [] and empty["declaration"] == {"models": [], "knowledge": []}


async def test_issue_preserves_platform_session_authority(issuing):
    reference = {
        "kind": "platform_session",
        "session_id": "a" * 32,
        "user_id": 93,
        "tenant_id": 9,
        "session_version": 1,
        "token_version": 0,
        "expires_at": "2099-01-01T00:00:00",
    }
    principal = SimpleNamespace(session_id=reference["session_id"], platform_reference=reference)
    await module.DevCredentialService.issue(ACTOR, principal, module.DevCredentialRequest(slug="notes"))
    assert issuing["subject"]["session_reference"] == reference


async def test_issue_is_gated_like_a_first_cloud_workbench_publish(issuing):
    module._holds_cloud_menu.return_value = False
    with pytest.raises(AppCloudWorkbenchPermissionError):
        await module.DevCredentialService.issue(ACTOR, PRINCIPAL, module.DevCredentialRequest(slug="notes"))
    assert issuing["issued"] == []
    module._is_administrator.return_value = True
    await module.DevCredentialService.issue(ACTOR, PRINCIPAL, module.DevCredentialRequest(slug="notes"))
    assert len(issuing["issued"]) == 1


async def test_an_unresolvable_knowledge_base_refuses_the_whole_request(issuing, monkeypatch):
    async def resolve(decl, *, tenant_id):
        return (
            DeclaredKnowledge(label="财务档案", knowledge_id=700, knowledge_name="财务档案"),
            DeclaredKnowledge(label="不存在", reason=REASON_REVOKED),
        )

    monkeypatch.setattr(capability_bus_service, "_resolve_knowledge_refs", resolve)
    with pytest.raises(AppPackageInvalidError) as excinfo:
        await module.DevCredentialService.issue(
            ACTOR,
            PRINCIPAL,
            module.DevCredentialRequest(slug="notes", capabilities=declaration(knowledge=("财务档案", "不存在"))),
        )
    assert excinfo.value.kwargs["details"] == {"reason": "knowledge_reference_invalid", "labels": ["不存在"]}
    assert issuing["issued"] == [] and issuing["subject"] is None


def test_the_request_rejects_unknown_fields_and_bad_slugs():
    with pytest.raises(ValueError):
        module.DevCredentialRequest(slug="Team Notes")
    with pytest.raises(ValueError):
        module.DevCredentialRequest.model_validate({"slug": "notes", "token": "x"})


async def test_renewal_keeps_the_newest_two_live_credentials(monkeypatch):
    now = datetime.now()
    rows = [
        ApiCredential(
            id=i,
            tenant_id=9,
            subject_kind=SUBJECT_KIND_DEV_CREDENTIAL,
            subject_id=41,
            name="dev:x",
            key_prefix="bs-dev-",
            last4="0000",
            token_hash=str(i),
            scopes=[],
            expires_at=now + timedelta(hours=1),
        )
        for i in (1, 2, 3, 4)
    ]
    rows[0].revoked_at = now  # already revoked: not counted, not touched
    listed = AsyncMock(return_value=rows)
    revoked = AsyncMock()
    monkeypatch.setattr(module.CredentialRepository, "list_by_subject", listed)
    monkeypatch.setattr(module.CredentialService, "revoke", revoked)
    operator = module.AuditOperator(user_id=93, tenant_id=9)
    assert await module.DevCredentialService._trim(41, operator) == 1
    revoked.assert_awaited_once_with(SUBJECT_KIND_DEV_CREDENTIAL, 41, 2, reason="reissued", audit_operator=operator)


# --- resolution ---------------------------------------------------------------


def credential_row(subject_id=41, tenant_id=9):
    return ApiCredential(
        id=88,
        tenant_id=tenant_id,
        subject_kind=SUBJECT_KIND_DEV_CREDENTIAL,
        subject_id=subject_id,
        name="dev:team-notes",
        key_prefix="bs-dev-",
        last4="abcd",
        token_hash="h",
        scopes=["model:invoke"],
    )


@pytest.fixture
def live_subject(monkeypatch):
    subject = DevCredentialSubject(
        id=41,
        tenant_id=9,
        user_id=93,
        dsh_session_id="desktop-session-1",
        slug="team-notes",
        declaration={
            "models": ["gpt-4o"],
            "knowledge": [{"label": "财务档案", "knowledge_id": 700, "knowledge_name": "财务档案"}],
        },
    )
    state = {"subject": subject, "session_active": True, "entitled": True}
    monkeypatch.setattr(
        module,
        "_load_subject",
        AsyncMock(side_effect=lambda subject_id: state["subject"] if subject_id == 41 else None),
    )
    monkeypatch.setattr(
        module, "_session_active_sync", lambda session_id: state["session_active"] and session_id == "desktop-session-1"
    )
    monkeypatch.setattr(module, "_person_still_entitled", AsyncMock(side_effect=lambda subject: state["entitled"]))
    return state


async def test_a_live_dev_credential_acts_as_the_employee(live_subject):
    principal = await module.resolve_dev_credential(credential_row())
    assert (
        principal.actor_kind == "dev_credential" and principal.actor_id == 41 and principal.actor_name == "team-notes"
    )
    assert principal.subject_ref == "dev:41" and principal.tenant_id == 9
    assert (principal.authorization_subject_type, principal.authorization_subject_id) == ("user", 93)
    assert principal.resource_owner_user_id == 93 and principal.effective_user_id is None
    assert principal.scopes == frozenset({"model:invoke"}) and principal.credential_id == 88


@pytest.mark.parametrize("broken", ["missing_subject", "foreign_tenant", "session_gone", "person_gone"])
async def test_every_reason_to_refuse_is_the_same_26002(live_subject, broken):
    row = credential_row()
    if broken == "missing_subject":
        row = credential_row(subject_id=42)
    elif broken == "foreign_tenant":
        row = credential_row(tenant_id=8)
    elif broken == "session_gone":
        live_subject["session_active"] = False
    else:
        live_subject["entitled"] = False
    with pytest.raises(OpenApiCredentialInvalidError) as excinfo:
        await module.resolve_dev_credential(row)
    assert excinfo.value.code == 26002


async def test_the_person_check_requires_an_active_member_with_the_cloud_menu(monkeypatch):
    subject = DevCredentialSubject(id=41, tenant_id=9, user_id=93, dsh_session_id="s", slug="x", declaration={})
    person = AsyncMock(return_value=(SimpleNamespace(user_id=93), 9))
    monkeypatch.setattr("bisheng.user.domain.repositories.runtime_identity.current_runtime_person", person)
    monkeypatch.setattr(
        "bisheng.app_runtime.domain.services.desktop_apps_service.current_global_super", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=False))
    holds = AsyncMock(return_value=True)
    monkeypatch.setattr(module, "_holds_cloud_menu", holds)
    assert await module._person_still_entitled(subject) is True
    holds.return_value = False
    assert await module._person_still_entitled(subject) is False
    person.return_value = (SimpleNamespace(user_id=93), 8)  # moved to another tenant
    holds.return_value = True
    assert await module._person_still_entitled(subject) is False
    person.return_value = None  # disabled or deleted
    assert await module._person_still_entitled(subject) is False


def test_the_execution_guard_checks_subject_and_session(monkeypatch):
    from contextlib import contextmanager

    subject = DevCredentialSubject(
        id=41, tenant_id=9, user_id=93, dsh_session_id="desktop-session-1", slug="x", declaration={}
    )

    class FakeResult:
        def __init__(self, row):
            self.row = row

        def first(self):
            return self.row

    class FakeSession:
        def __init__(self, row):
            self.row = row

        def exec(self, statement):
            return FakeResult(self.row)

    @contextmanager
    def session_factory(row):
        yield FakeSession(row)

    monkeypatch.setattr("bisheng.core.database.get_sync_db_session", lambda: session_factory(subject))
    monkeypatch.setattr(module, "_session_active_sync", lambda session_id: session_id == "desktop-session-1")
    module.assert_dev_credential_executable(credential_row(), snapshot=None)
    with pytest.raises(OpenApiCredentialInvalidError):
        module.assert_dev_credential_executable(credential_row(tenant_id=8), snapshot=None)
    monkeypatch.setattr(module, "_session_active_sync", lambda session_id: False)
    with pytest.raises(OpenApiCredentialInvalidError):
        module.assert_dev_credential_executable(credential_row(), snapshot=None)


# --- the declaration the capability bus reads ---------------------------------


def test_capability_refs_round_trip():
    assert dev_capability_ref(41) == "dev:41" and dev_subject_id_of("dev:41") == 41
    assert (
        dev_subject_id_of("app-uuid") is None and dev_subject_id_of("dev:x") is None and dev_subject_id_of(None) is None
    )


async def test_load_dev_declaration_reads_the_stored_resolution(live_subject):
    declared = await module.load_dev_declaration("dev:41")
    assert declared.app_id == "dev:41" and declared.tenant_id == 9 and declared.version_id == "dev"
    assert declared.app_name == "team-notes" and declared.model_names == frozenset({"gpt-4o"})
    assert declared.knowledge_whitelist == [700] and declared.knowledge[0].label == "财务档案"
    assert await module.load_dev_declaration("dev:42") is None
    assert await module.load_dev_declaration("app-uuid") is None


async def test_the_capability_bus_routes_dev_refs_to_the_stored_declaration(live_subject):
    declared = await capability_bus_service.load_effective_declaration("dev:41")
    assert declared.model_names == frozenset({"gpt-4o"})
    port = capability_bus_service.HostedAppDeclarationAdapter()
    assert await port.declared_model_names("dev:41", 9) == frozenset({"gpt-4o"})
    assert await port.declared_model_names("dev:41", 8) is None  # another tenant cannot read it


async def test_the_dao_upserts_one_row_per_employee_session_and_slug(publish_db):
    from bisheng.app_publish.domain.models.dev_credential_subject import DevCredentialSubjectDao

    async with publish_db() as session:
        first = await DevCredentialSubjectDao.aupsert(
            session,
            tenant_id=1,
            user_id=7,
            dsh_session_id="s1",
            slug="notes",
            declaration={"models": ["a"], "knowledge": []},
        )
        await session.commit()
    async with publish_db() as session:
        again = await DevCredentialSubjectDao.aupsert(
            session,
            tenant_id=1,
            user_id=7,
            dsh_session_id="s1",
            slug="notes",
            declaration={"models": ["b"], "knowledge": []},
        )
        other = await DevCredentialSubjectDao.aupsert(
            session,
            tenant_id=1,
            user_id=7,
            dsh_session_id="s2",
            slug="notes",
            declaration={"models": [], "knowledge": []},
        )
        await session.commit()
    assert again.id == first.id and again.declaration == {"models": ["b"], "knowledge": []}
    assert other.id != first.id
    async with publish_db() as session:
        loaded = await DevCredentialSubjectDao.aget(session, first.id)
    assert loaded.capability_ref == f"dev:{first.id}" and loaded.declaration["models"] == ["b"]
