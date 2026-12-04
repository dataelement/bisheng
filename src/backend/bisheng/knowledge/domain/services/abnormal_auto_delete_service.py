"""System cleanup for terminal abnormal knowledge-space source files."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from fastapi import Request

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileStatus
from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import KnowledgeFileRepository
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

logger = logging.getLogger(__name__)

AUTO_DELETE_AGE = timedelta(hours=24)
CLAIM_TTL = timedelta(minutes=15)
DEFAULT_BATCH_SIZE = 200
STALE_MEMBERSHIP_MARKER = "stale membership generation"
_SYSTEM_USER_NAME = "system-auto-delete"


def _parse_remark(remark: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(remark or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def auto_delete_category(status: int | None, remark: str | None) -> str | None:
    """Return the auto-delete category only from structured evidence."""
    numeric_status = int(status or -1)
    payload = _parse_remark(remark)
    if numeric_status == KnowledgeFileStatus.VIOLATION.value:
        return "violation" if payload.get("reason") == "sensitive_check" else None
    if numeric_status != KnowledgeFileStatus.FAILED.value:
        return None
    if STALE_MEMBERSHIP_MARKER in str(remark or "").lower():
        return "stale"
    code = payload.get("status_code")
    try:
        code = int(code)
    except (TypeError, ValueError):
        return None
    if code == 10958:
        reason = (payload.get("data") or {}).get("reason")
        return reason if reason in {"encrypted", "damaged"} else None
    if code == 10913:
        return "damaged"
    if code == 10914:
        return "unsupported"
    return None


def _system_request() -> Request:
    return Request(scope={"type": "http", "headers": [], "client": ("127.0.0.1", 0)})


def _system_user(tenant_id: int) -> UserPayload:
    return UserPayload(
        user_id=0,
        user_name=_SYSTEM_USER_NAME,
        tenant_id=tenant_id,
        is_global_super=True,
    )


class AbnormalAutoDeleteService:
    """Delete terminal abnormal source files that are past the 24-hour window."""

    def __init__(
        self,
        *,
        tenant_id: int,
        file_repository: KnowledgeFileRepository,
        now: datetime | None = None,
        limit: int = DEFAULT_BATCH_SIZE,
        space_service_factory: Any | None = None,
    ) -> None:
        self.tenant_id = int(tenant_id)
        self.file_repository = file_repository
        self.now = now or datetime.now()
        self.limit = limit
        self._space_service_factory = space_service_factory

    def _space_service(self) -> KnowledgeSpaceService:
        if self._space_service_factory is not None:
            return self._space_service_factory(self.tenant_id)
        return KnowledgeSpaceService(request=_system_request(), login_user=_system_user(self.tenant_id))

    async def run(self) -> dict[str, int]:
        cutoff = self.now - AUTO_DELETE_AGE
        candidates = await self.file_repository.list_auto_delete_candidates(cutoff=cutoff, limit=self.limit)
        counts = {"scanned": len(candidates), "deleted": 0, "skipped": 0, "failed": 0}
        for candidate in candidates:
            category = auto_delete_category(candidate.status, candidate.remark)
            if category is None:
                counts["skipped"] += 1
                continue
            file_id = int(candidate.id)
            try:
                claimed = await self.file_repository.claim_auto_delete(
                    file_id,
                    now=self.now,
                    stale_before=self.now - CLAIM_TTL,
                    cutoff=cutoff,
                )
            except Exception:
                logger.exception(
                    "abnormal auto delete claim failed tenant=%s file_id=%s",
                    self.tenant_id,
                    file_id,
                )
                counts["failed"] += 1
                continue
            if not claimed:
                counts["skipped"] += 1
                continue

            try:
                locked = await self.file_repository.lock_abnormal_source_file(file_id)
                if locked is None:
                    await self.file_repository.session.rollback()
                    counts["skipped"] += 1
                    continue
                current_category = auto_delete_category(locked.status, locked.remark)
                if (
                    current_category is None
                    or bool(locked.abnormal_auto_delete_exempt)
                    or int(locked.status or -1)
                    not in {KnowledgeFileStatus.FAILED.value, KnowledgeFileStatus.VIOLATION.value}
                    or locked.update_time is None
                    or locked.update_time > cutoff
                    or getattr(locked, "reference_document_id", None) is not None
                    or getattr(locked, "entry_type", None) is not None
                    or await self.file_repository.has_document_version(file_id)
                ):
                    # Version/distribution entries stay for the manual delete flow.
                    await self.file_repository.session.commit()
                    counts["skipped"] += 1
                    continue
                category = current_category
                await self.file_repository.session.commit()

                try:
                    await self._space_service().delete_file(
                        file_id,
                        skip_space_permission=True,
                        require_statuses={KnowledgeFileStatus.FAILED.value, KnowledgeFileStatus.VIOLATION.value},
                    )
                    counts["deleted"] += 1
                    await self._audit(file_id, category, "deleted_to_recycle")
                except Exception:
                    logger.exception(
                        "abnormal auto delete rejected tenant=%s file_id=%s category=%s",
                        self.tenant_id,
                        file_id,
                        category,
                    )
                    counts["failed"] += 1
                    await self._audit(file_id, category, "delete_failed")
            except Exception:
                logger.exception(
                    "abnormal auto delete recheck failed tenant=%s file_id=%s",
                    self.tenant_id,
                    file_id,
                )
                counts["failed"] += 1
            finally:
                try:
                    await self.file_repository.release_auto_delete_claim(file_id)
                except Exception:
                    # The claim expires by TTL; the next hourly run can take over.
                    logger.exception(
                        "abnormal auto delete claim release failed tenant=%s file_id=%s",
                        self.tenant_id,
                        file_id,
                    )
        logger.info("abnormal auto delete tenant=%s %s", self.tenant_id, counts)
        return counts

    async def _audit(self, file_id: int, category: str, result: str) -> None:
        try:
            await AuditLogDao.ainsert_v2(
                tenant_id=self.tenant_id,
                operator_id=0,
                operator_tenant_id=self.tenant_id,
                action="abnormal_upload.auto_delete",
                target_type="knowledge_file",
                target_id=str(file_id),
                operator_name=_SYSTEM_USER_NAME,
                metadata={"category": category, "result": result},
            )
        except Exception:
            logger.exception("abnormal auto delete audit failed file_id=%s", file_id)
