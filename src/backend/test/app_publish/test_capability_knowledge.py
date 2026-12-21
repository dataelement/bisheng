"""T057 — knowledge capability injection and fail-closed (AC-50 / AC-52).

Four claims, and each one has a way of being quietly false:

* **the whitelist comes from the platform.** The application sends a query and,
  at most, a narrowing subset of ids; nothing it sends can widen the scope. The
  test that matters names an id the access user *can* see and the application
  never declared, and requires a refusal.
* **reach = whitelist ∩ the access user's visible scope**, asserted as a set
  equality against what the same user gets retrieving on the platform — AC-50's
  "不多给不少给" is a set equation, so the test is one too.
* **no access user, no retrieval** — never the owner, never "everything
  declared", never a public subset. The interesting variants are "the header is
  absent" and "the token is present but does not verify".
* **a hosted application cannot reach the facade by another door.** The two
  faces that build an identity from a credential refuse this actor kind, so a
  face added later that forgets the bus fails closed rather than inheriting the
  owner's visibility.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bisheng.app_publish.domain.services import capability_bus_service
from bisheng.app_publish.domain.services.capability_bus_service import (
    CapabilityBusService,
    hosted_app_access_user,
    load_effective_declaration,
)
from bisheng.common.errcode.app_publish import AppCapabilityNotDeclaredError, AppCapabilityRevokedError
from bisheng.common.errcode.mcp_face import KnowledgeCapabilityRevokedError, RetrievalIdentityMissingError
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum

from .reference_fixtures import bind_saved_source as bind_saved_source

ACCESS_USER_ID = 93001


@pytest.fixture()
def recorded_retrievals(monkeypatch):
    """Replace the facade with a recorder that honours the whitelist it is given.

    The facade's own behaviour is F052's suite to prove; what this suite has to
    prove is which *arguments* reach it, so the double narrows exactly as the
    real one documents (``whitelist ∩ visible``) and records the call.
    """
    from bisheng.knowledge.domain.services.retrieval_facade_service import RetrievalFacadeService

    calls: list[dict] = []
    visible = {"ids": set()}

    async def _retrieve(identity, req, *, version_repo=None):
        calls.append({"identity": identity, "req": req})
        if identity is None:
            raise RetrievalIdentityMissingError()
        scope = set(req.whitelist or []) & visible["ids"]
        if req.knowledge_ids:
            scope &= set(req.knowledge_ids)
        return SimpleNamespace(chunks=[], total=0, effective_scope=sorted(scope), truncated_params={})

    async def _from_user(user_id, tenant_id, **kwargs):
        return SimpleNamespace(actor=SimpleNamespace(subject_id=user_id), login_user=None)

    monkeypatch.setattr(RetrievalFacadeService, "retrieve", classmethod(lambda cls, *a, **k: _retrieve(*a, **k)))
    from bisheng.knowledge.domain.schemas.retrieval_facade import RetrievalIdentity

    monkeypatch.setattr(RetrievalIdentity, "from_user", classmethod(lambda cls, *a, **k: _from_user(*a, **k)))
    return SimpleNamespace(calls=calls, visible=visible)


async def _online_app_declaring(publish_db, app_factory, knowledge_refs, *, binding=None):
    from bisheng.database.models.app_version import AppVersionDao

    app_row, version = await app_factory(state="online")
    async with publish_db() as session:
        row = await AppVersionDao.aget(session, app_row.id, version.id)
        row.capabilities = {"knowledge_bases": list(knowledge_refs)}
        session.add(row)
        await session.commit()
    if binding is not None:
        await binding(app_row, version)
    return app_row


# ---------------------------------------------------------------------------
# The whitelist is the platform's (AC-50)
# ---------------------------------------------------------------------------


async def test_the_whitelist_is_the_declaration_the_application_never_supplies_it(
    publish_db, app_factory, knowledge_factory, recorded_retrievals, bind_saved_source
):
    declared = await knowledge_factory(name="产品手册")
    other = await knowledge_factory(name="财务档案")
    app_row = await _online_app_declaring(
        publish_db, app_factory, [{"id": str(declared.id)}], binding=bind_saved_source
    )
    recorded_retrievals.visible["ids"] = {declared.id, other.id}

    result = await CapabilityBusService.retrieve(app_id=app_row.id, access_user_id=ACCESS_USER_ID, query="报销流程")

    assert recorded_retrievals.calls[0]["req"].whitelist == [declared.id]
    # The user can see both; through this application only the declared one.
    assert result.effective_scope == [declared.id]


async def test_a_knowledge_base_the_user_can_see_but_the_app_never_declared_is_refused(
    publish_db, app_factory, knowledge_factory, recorded_retrievals, bind_saved_source
):
    declared = await knowledge_factory(name="产品手册")
    undeclared = await knowledge_factory(name="财务档案")
    app_row = await _online_app_declaring(
        publish_db, app_factory, [{"id": str(declared.id)}], binding=bind_saved_source
    )
    recorded_retrievals.visible["ids"] = {declared.id, undeclared.id}

    with pytest.raises(AppCapabilityNotDeclaredError) as excinfo:
        await CapabilityBusService.retrieve(
            app_id=app_row.id,
            access_user_id=ACCESS_USER_ID,
            query="报销流程",
            knowledge_ids=[undeclared.id],
        )

    assert excinfo.value.code == 16274
    # Refused before the facade ran: naming the capability is the whole point.
    assert recorded_retrievals.calls == []


async def test_a_declaration_by_name_resolves_and_an_ambiguous_one_does_not(publish_db, app_factory, knowledge_factory):
    unique = await knowledge_factory(name="产品手册")
    await knowledge_factory(name="重名库")
    await knowledge_factory(name="重名库")
    # Ambiguous/missing declarations are previewed before a saved source exists.
    rows = await capability_bus_service.capability_status(
        tenant_id=unique.tenant_id,
        capabilities={"knowledge_bases": [{"name": "产品手册"}, {"name": "重名库"}, {"name": "不存在的库"}]},
    )
    assert [row.detail["knowledge_id"] for row in rows if not row.revoked] == [unique.id]
    reasons = {one.label: one.reason for one in rows}
    assert reasons == {
        "产品手册": capability_bus_service.REASON_OK,
        "重名库": capability_bus_service.REASON_AMBIGUOUS,
        "不存在的库": capability_bus_service.REASON_REVOKED,
    }


async def test_a_declared_qa_library_is_not_retrievable(publish_db, app_factory, knowledge_factory):
    qa = await knowledge_factory(name="问答库", knowledge_type=KnowledgeTypeEnum.QA.value)
    rows = await capability_bus_service.capability_status(
        tenant_id=qa.tenant_id, capabilities={"knowledge_bases": [{"id": str(qa.id)}]}
    )

    # Unsupported type answers exactly like "gone" — telling the two apart would
    # let a declaration probe for knowledge bases the owner may not see.
    assert rows[0].revoked is True
    assert rows[0].reason == capability_bus_service.REASON_REVOKED


# ---------------------------------------------------------------------------
# AC-50's set equality
# ---------------------------------------------------------------------------


async def test_the_reachable_set_equals_the_intersection_exactly(
    publish_db, app_factory, knowledge_factory, recorded_retrievals, bind_saved_source
):
    """AC-50 「不多给不少给」, written as the set equation it is."""
    declared_and_visible = await knowledge_factory(name="A")
    declared_not_visible = await knowledge_factory(name="B")
    visible_not_declared = await knowledge_factory(name="C")

    app_row = await _online_app_declaring(
        publish_db,
        app_factory,
        [{"id": str(declared_and_visible.id)}, {"id": str(declared_not_visible.id)}],
        binding=bind_saved_source,
    )
    recorded_retrievals.visible["ids"] = {declared_and_visible.id, visible_not_declared.id}

    declaration = await load_effective_declaration(app_row.id)
    result = await CapabilityBusService.retrieve(app_id=app_row.id, access_user_id=ACCESS_USER_ID, query="任何问题")

    whitelist = set(declaration.knowledge_whitelist)
    user_visible = set(recorded_retrievals.visible["ids"])
    assert set(result.effective_scope) == whitelist & user_visible


# ---------------------------------------------------------------------------
# Fail-closed (AC-52)
# ---------------------------------------------------------------------------


async def test_no_access_user_means_refused_never_the_owner(
    publish_db, app_factory, knowledge_factory, recorded_retrievals, bind_saved_source
):
    declared = await knowledge_factory(name="产品手册")
    app_row = await _online_app_declaring(
        publish_db, app_factory, [{"id": str(declared.id)}], binding=bind_saved_source
    )
    recorded_retrievals.visible["ids"] = {declared.id}

    with pytest.raises(RetrievalIdentityMissingError) as excinfo:
        await CapabilityBusService.retrieve(app_id=app_row.id, access_user_id=None, query="报销流程")

    assert excinfo.value.code == 26320
    # The facade was reached with no identity — that is the single implementation
    # of "no identity, no retrieval" — and it never fell back to a whitelist-wide
    # pass: nothing was returned.
    assert recorded_retrievals.calls[0]["identity"] is None


async def test_an_application_that_is_not_online_holds_no_capability(
    publish_db, app_factory, knowledge_factory, recorded_retrievals, bind_saved_source
):
    declared = await knowledge_factory(name="产品手册")
    app_row = await _online_app_declaring(
        publish_db, app_factory, [{"id": str(declared.id)}], binding=bind_saved_source
    )
    from bisheng.database.models.app import AppDao

    async with publish_db() as session:
        row = await AppDao.aget(session, app_row.id)
        row.state = "stopped"
        session.add(row)
        await session.commit()

    with pytest.raises(OpenApiCredentialInvalidError):
        await CapabilityBusService.retrieve(app_id=app_row.id, access_user_id=ACCESS_USER_ID, query="报销流程")
    assert recorded_retrievals.calls == []


def test_an_unverifiable_access_token_is_no_access_user(monkeypatch):
    """A forged, expired or wrong-application token must not degrade to "the app".

    ``hosted_app_access_user`` returns ``None``, which every caller turns into a
    refusal — the alternative, falling through to the application itself, would
    make attribution something the caller can steer by sending garbage.
    """
    from bisheng.open_api.domain.services import model_range_policy

    class RefusingVerifier:
        def verify(self, token, *, app_id, tenant_id):
            return None

    monkeypatch.setattr(model_range_policy, "_access_subject_verifier", RefusingVerifier())
    principal = SimpleNamespace(subject_ref="app-uuid", tenant_id=1, preview_session_id=None)
    request = SimpleNamespace(headers={"X-BiSheng-Access-Token": "forged"})

    assert hosted_app_access_user(request, principal) is None
    assert hosted_app_access_user(SimpleNamespace(headers={}), principal) is None


def test_a_verified_token_names_the_visitor(monkeypatch):
    from bisheng.open_api.domain.services import model_range_policy

    class Verifier:
        def verify(self, token, *, app_id, tenant_id):
            assert (token, app_id, tenant_id) == ("signed", "app-uuid", 1)
            return model_range_policy.AccessSubject(user_id=ACCESS_USER_ID)

    monkeypatch.setattr(model_range_policy, "_access_subject_verifier", Verifier())
    principal = SimpleNamespace(subject_ref="app-uuid", tenant_id=1, preview_session_id=None)

    assert hosted_app_access_user(SimpleNamespace(headers={"X-BiSheng-Access-Token": "signed"}), principal) == (
        ACCESS_USER_ID
    )


# ---------------------------------------------------------------------------
# No second door into the facade
# ---------------------------------------------------------------------------


def test_a_hosted_app_principal_cannot_build_a_facade_identity():
    """The structural half of AC-52.

    Without this, any face that builds an identity from the credential — today
    ``POST /api/v2/filelib/retrieve`` and the MCP search tool, tomorrow whatever
    is added next — would hand the application its *owner's* visibility with no
    whitelist at all, by omission rather than by decision.
    """
    from bisheng.knowledge.domain.schemas.retrieval_facade import RetrievalIdentity

    principal = SimpleNamespace(
        actor_kind="hosted_app",
        authorization_subject_type="user",
        authorization_subject_id=42,
        tenant_id=1,
        actor_id=5,
        actor_name="调研应用",
        effective_user_id=None,
        subject_ref="app-uuid",
    )

    with pytest.raises(RetrievalIdentityMissingError):
        RetrievalIdentity.from_open_api_principal(principal)


def test_a_hosted_app_cannot_borrow_its_owner_through_the_legacy_v2_helpers(monkeypatch):
    """The other half of the same door, and the one the declaration opens.

    A declaration naming one knowledge base derives ``knowledge:read`` — and
    that single scope also admits ``GET /filelib``, ``GET /filelib/file/list``,
    ``detail_qa``, ``query_qa`` and the citation detail, all of which execute as
    ``get_open_api_operator()``. For this subject that resolves to the
    application's **owner**, with the owner's roles: the application would read
    every knowledge base the owner can see, whitelist or no whitelist.

    So the refusal sits in ``_principal_user_id``, which all of them share — one
    place rather than five, and the route added next inherits it.
    """
    from bisheng.common.errcode.open_api import OpenApiHostedAppEndpointRefusedError
    from bisheng.open_endpoints.domain import utils as open_api_utils

    principal = SimpleNamespace(
        actor_kind="hosted_app",
        actor_id=5,
        actor_name="调研应用",
        subject_ref="app-uuid",
        tenant_id=1,
        mode="S",
        effective_user_id=None,
        # The owner is right there and readable — the point is that it is never
        # adopted, not that this application happens to have no owner.
        resource_owner_user_id=42,
    )
    monkeypatch.setattr(open_api_utils, "get_current_open_api_principal", lambda: principal)

    for helper in (open_api_utils.get_open_api_operator, open_api_utils.get_open_api_operator_async):
        with pytest.raises(OpenApiHostedAppEndpointRefusedError) as excinfo:
            result = helper()
            if hasattr(result, "__await__"):
                # ``get_open_api_operator_async`` refuses before its first await,
                # so the coroutine has to be driven one step to surface it.
                result.send(None)
        assert excinfo.value.code == 26052
        assert excinfo.value.http_status == 403


def test_a_service_account_still_reaches_the_legacy_v2_helpers(monkeypatch):
    """The refusal above is keyed on the subject kind, not on v2 as a whole."""
    from bisheng.open_endpoints.domain import utils as open_api_utils

    principal = SimpleNamespace(
        actor_kind="service_account",
        actor_id=5,
        mode="S",
        effective_user_id=None,
        resource_owner_user_id=42,
    )
    monkeypatch.setattr(open_api_utils, "get_current_open_api_principal", lambda: principal)

    assert open_api_utils._principal_user_id() == (42, True)


# ---------------------------------------------------------------------------
# Revocation surfaces as 16273 rather than as a quietly smaller search
# ---------------------------------------------------------------------------


async def test_a_deleted_declared_knowledge_base_becomes_16273_with_its_name(
    monkeypatch, publish_db, app_factory, knowledge_factory, bind_saved_source
):
    declared = await knowledge_factory(name="产品手册")
    app_row = await _online_app_declaring(
        publish_db, app_factory, [{"id": str(declared.id)}], binding=bind_saved_source
    )

    from bisheng.knowledge.domain.schemas.retrieval_facade import RetrievalIdentity
    from bisheng.knowledge.domain.services.retrieval_facade_service import RetrievalFacadeService

    async def _raise(identity, req, *, version_repo=None):
        raise KnowledgeCapabilityRevokedError(knowledge_id=declared.id)

    monkeypatch.setattr(RetrievalFacadeService, "retrieve", classmethod(lambda cls, *a, **k: _raise(*a, **k)))

    async def _from_user(user_id, tenant_id, **kwargs):
        return SimpleNamespace(actor=SimpleNamespace(subject_id=user_id), login_user=None)

    monkeypatch.setattr(RetrievalIdentity, "from_user", classmethod(lambda cls, *a, **k: _from_user(*a, **k)))

    with pytest.raises(AppCapabilityRevokedError) as excinfo:
        await CapabilityBusService.retrieve(app_id=app_row.id, access_user_id=ACCESS_USER_ID, query="报销流程")

    assert excinfo.value.code == 16273
    # The owner recognises the knowledge base's name, not the facade's numeric id.
    assert excinfo.value.capability == "产品手册"
    assert excinfo.value.reason == capability_bus_service.REASON_REVOKED


# --- F006: the local-development credential on the knowledge side ------------


def _dev_principal(employee=93):
    return SimpleNamespace(
        actor_kind="dev_credential",
        actor_id=41,
        actor_name="team-notes",
        subject_ref="dev:41",
        tenant_id=9,
        mode="S",
        effective_user_id=None,
        resource_owner_user_id=employee,
        authorization_subject_type="user",
        authorization_subject_id=employee,
        preview_session_id=None,
    )


def test_a_dev_credential_access_user_is_the_employee_with_or_without_the_header(monkeypatch):
    from bisheng.open_api.domain.services import model_range_policy

    class Verifier:
        def __init__(self, user_id):
            self.user_id = user_id

        def verify(self, token, *, app_id, tenant_id):
            assert (app_id, tenant_id) == ("dev:41", 9)
            return None if self.user_id is None else SimpleNamespace(user_id=self.user_id, preview_session=None)

    monkeypatch.setattr(model_range_policy, "get_access_subject_verifier", lambda: Verifier(93))
    assert hosted_app_access_user(SimpleNamespace(headers={}), _dev_principal()) == 93
    assert hosted_app_access_user(SimpleNamespace(headers={"X-BiSheng-Access-Token": "obo"}), _dev_principal()) == 93
    monkeypatch.setattr(model_range_policy, "get_access_subject_verifier", lambda: Verifier(94))
    assert hosted_app_access_user(SimpleNamespace(headers={"X-BiSheng-Access-Token": "obo"}), _dev_principal()) is None
    monkeypatch.setattr(model_range_policy, "get_access_subject_verifier", lambda: Verifier(None))
    assert (
        hosted_app_access_user(SimpleNamespace(headers={"X-BiSheng-Access-Token": "forged"}), _dev_principal()) is None
    )


def test_a_dev_credential_is_refused_on_the_owner_executing_routes_too(monkeypatch):
    from bisheng.common.errcode.open_api import OpenApiHostedAppEndpointRefusedError
    from bisheng.open_endpoints.domain import utils as open_api_utils

    monkeypatch.setattr(open_api_utils, "get_current_open_api_principal", lambda: _dev_principal())
    with pytest.raises(OpenApiHostedAppEndpointRefusedError):
        open_api_utils.get_open_api_operator()


def test_a_dev_credential_cannot_build_a_retrieval_identity_from_its_credential():
    from bisheng.knowledge.domain.schemas.retrieval_facade import RetrievalIdentity

    with pytest.raises(RetrievalIdentityMissingError):
        RetrievalIdentity.from_open_api_principal(_dev_principal())
