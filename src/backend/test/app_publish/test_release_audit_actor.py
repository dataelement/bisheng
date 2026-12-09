"""F027 AC-24 — release rows defaulted to the submitter carry the submitter's name."""

from types import SimpleNamespace

from bisheng.app_publish.domain.services.release_audit import write_release_audit


def _deployment(submitted_by_user_id: int):
    return SimpleNamespace(
        id="dep-1",
        app_id="app",
        tenant_id=1,
        version_id="v1",
        submitted_by_user_id=submitted_by_user_id,
        authorization_context={"actor": {"subject_type": "service_account"}, "actor_name": "ci-bot"},
    )


async def test_service_account_submission_rows_name_the_account(audit_sink):
    await write_release_audit("app.release.version_created", deployment=_deployment(0), version_no=1)

    assert audit_sink[0]["operator_id"] == 0
    assert audit_sink[0]["operator_name"] == "ci-bot"


async def test_explicit_operator_is_not_renamed_after_the_submitter(audit_sink):
    await write_release_audit("app.release.self_approval", deployment=_deployment(0), operator_id=11)

    assert audit_sink[0]["operator_id"] == 11
    assert audit_sink[0]["operator_name"] is None
