"""Employee default-model rows of the current tenant."""

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from bisheng.common.errcode.dsh import DshOperationConflictError
from bisheng.core.context.tenant import strict_tenant_filter
from bisheng.dsh.domain.models.user_default_model import DshUserDefaultModel
from bisheng.dsh.domain.repositories.admin_operation import require_tenant


class DshUserDefaultModelRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, user_id: int) -> DshUserDefaultModel | None:
        require_tenant()
        with strict_tenant_filter():
            return self.session.exec(
                select(DshUserDefaultModel).where(DshUserDefaultModel.user_id == user_id)
            ).one_or_none()

    def save(self, user_id: int, mode: str | None, model_id: int | None, expected_version: int | None = None) -> int:
        """Store the setting (``mode=None`` follows the tenant) and return the new version.

        ``expected_version`` is the version the caller last read; a save made against an
        older one (say, a request that stalled past its client timeout while a later save
        went through) is refused instead of overwriting the newer setting.
        """
        tenant = require_tenant()
        with strict_tenant_filter():
            row = self.session.exec(
                select(DshUserDefaultModel).where(DshUserDefaultModel.user_id == user_id).with_for_update()
            ).one_or_none()
        current = row.version if row else 0
        if expected_version is not None and expected_version != current:
            raise DshOperationConflictError()
        row = row or DshUserDefaultModel(tenant_id=tenant, user_id=user_id)
        row.mode, row.model_id, row.version = mode, model_id, current + 1
        self.session.add(row)
        try:
            self.session.flush()
        except IntegrityError as error:
            # A concurrent first save of the same employee; the client re-reads and retries.
            raise DshOperationConflictError() from error
        return row.version
