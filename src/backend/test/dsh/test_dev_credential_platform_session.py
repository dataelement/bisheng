"""Development credentials follow the issuing platform Desktop session."""

from contextlib import contextmanager
from unittest.mock import AsyncMock

import pytest
from starlette.concurrency import run_in_threadpool

from bisheng.app_publish.domain.models.dev_credential_subject import DevCredentialSubject
from bisheng.app_publish.domain.services import dev_credential_service as module
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.dsh import operations_runtime
from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_DEV_CREDENTIAL, ApiCredential
from bisheng.user import platform_auth_runtime
from test.dsh.test_platform_consumers import desktop as desktop


async def test_a_valid_platform_desktop_session_keeps_dev_credentials_usable(desktop, monkeypatch):
    issued = await desktop.platform.issue(7, 9, "bisheng-desktop")
    principal = await desktop.runtime.access.authenticate("Bearer " + issued["access_token"])
    assert principal.platform_reference is not None
    await desktop.platform.validate_reference(principal.platform_reference)

    @contextmanager
    def scope(repository_type):
        with desktop.platform.repository_scope() as repo:
            yield repository_type(repo.db)

    monkeypatch.setattr(operations_runtime, "repository_scope", scope)
    monkeypatch.setattr(platform_auth_runtime, "platform_auth_service", lambda: desktop.platform)
    subject = DevCredentialSubject(
        id=41,
        tenant_id=9,
        user_id=7,
        dsh_session_id=principal.session_id,
        slug="notes",
        session_reference=principal.platform_reference,
    )
    monkeypatch.setattr(module, "_load_subject", AsyncMock(return_value=subject))
    monkeypatch.setattr(module, "_person_still_entitled", AsyncMock(return_value=True))
    with tenant_execution_scope(9), desktop.platform.repository_scope() as repository:
        DevCredentialSubject.__table__.create(repository.db.get_bind())
        repository.db.add(subject)
        repository.db.flush()
        repository.db.refresh(subject)
        repository.db.expunge(subject)

    @contextmanager
    def subjects():
        with desktop.platform.repository_scope() as repository:
            repository.db.expire_on_commit = False
            yield repository.db

    monkeypatch.setattr("bisheng.core.database.get_sync_db_session", subjects)
    credential = ApiCredential(
        id=1,
        tenant_id=9,
        subject_kind=SUBJECT_KIND_DEV_CREDENTIAL,
        subject_id=41,
        name="dev:notes",
        key_prefix="bs-dev-",
        last4="test",
        token_hash="review-only",
        scopes=[],
    )
    with tenant_execution_scope(9):
        resolved = await module.resolve_dev_credential(credential)
    assert resolved.authorization_subject_id == 7
    await run_in_threadpool(module.assert_dev_credential_executable, credential, None)
    await desktop.platform.logout(issued["access_token"])
    with tenant_execution_scope(9), pytest.raises(OpenApiCredentialInvalidError):
        await module.resolve_dev_credential(credential)
    with pytest.raises(OpenApiCredentialInvalidError):
        await run_in_threadpool(module.assert_dev_credential_executable, credential, None)
