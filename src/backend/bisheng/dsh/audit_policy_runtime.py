"""Read current account policy in a bounded transaction, without a shared cache."""

from bisheng.dsh.domain.repositories.model_audit_setting import AuditPolicyChangedError, DshModelAuditSettingRepository
from bisheng.dsh.infrastructure.model_audit_blocking import run_audit_blocking
from bisheng.dsh.operations_runtime import repository_scope


async def read_user_audit_snapshot(user_id: int):
    def read():
        for attempt in range(2):
            try:
                with repository_scope(DshModelAuditSettingRepository) as repository:
                    return repository.read_effective(user_id)
            except AuditPolicyChangedError:
                if attempt:
                    raise

    return await run_audit_blocking(read)
