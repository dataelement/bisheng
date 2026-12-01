"""Ledger access for staged viewer upload batches (F027).

Every method takes the caller's session and an explicit ``tenant_id``: a
``request_id`` appears in URLs and ``instance_id`` is globally unique, so the
tenant is part of the lookup rather than something the auto filter is trusted
to add. Callers own the transaction boundary.
"""

from datetime import datetime

from sqlalchemy import func, update

# ``sqlmodel.select`` (not ``sqlalchemy.select``) so ``session.exec`` yields model
# instances: sqlmodel 0.0.27 only unwraps rows for ``SelectOfScalar``, which
# ``sqlalchemy.select`` no longer produces with SQLAlchemy 2.0.44.
from sqlmodel import select

from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    OPEN_STATUSES,
    KnowledgeUploadApproval,
    upload_approval_now,
)


def _lock(query, session):
    """SQLite has no row locks; skip FOR UPDATE there (it would not compile)."""
    if session.get_bind().dialect.name == "sqlite":
        return query
    return query.with_for_update()


class UploadApprovalRepository:
    """CRUD + lifecycle CAS for ``knowledge_upload_approval``."""

    async def acreate(self, session, row: KnowledgeUploadApproval) -> KnowledgeUploadApproval:
        """Insert a draft row; the generated id becomes the staging prefix."""
        session.add(row)
        await session.flush()
        return row

    async def afind_by_id(self, session, *, tenant_id: int, request_id: int) -> KnowledgeUploadApproval | None:
        return (
            await session.exec(
                select(KnowledgeUploadApproval).where(
                    KnowledgeUploadApproval.tenant_id == tenant_id,
                    KnowledgeUploadApproval.id == request_id,
                )
            )
        ).one_or_none()

    async def afind_by_batch_key(
        self, session, *, tenant_id: int, applicant_user_id: int, batch_key: str
    ) -> KnowledgeUploadApproval | None:
        """Idempotency lookup: one row per applicant per client batch key."""
        return (
            await session.exec(
                select(KnowledgeUploadApproval).where(
                    KnowledgeUploadApproval.tenant_id == tenant_id,
                    KnowledgeUploadApproval.applicant_user_id == applicant_user_id,
                    KnowledgeUploadApproval.batch_key == batch_key,
                )
            )
        ).one_or_none()

    async def afind_by_instance(self, session, *, tenant_id: int, instance_id: int) -> KnowledgeUploadApproval | None:
        """Resolve an execution callback (the outbox carries ``instance_id`` only)."""
        return (
            await session.exec(
                select(KnowledgeUploadApproval).where(
                    KnowledgeUploadApproval.tenant_id == tenant_id,
                    KnowledgeUploadApproval.instance_id == instance_id,
                )
            )
        ).one_or_none()

    async def alock_by_instance(self, session, *, tenant_id: int, instance_id: int) -> KnowledgeUploadApproval | None:
        """Same as ``afind_by_instance`` but serialises concurrent replays."""
        return (
            await session.exec(
                _lock(
                    select(KnowledgeUploadApproval).where(
                        KnowledgeUploadApproval.tenant_id == tenant_id,
                        KnowledgeUploadApproval.instance_id == instance_id,
                    ),
                    session,
                )
            )
        ).one_or_none()

    async def abind_instance(self, session, *, request_id: int, instance_id: int, status: str) -> bool:
        """Attach the approval instance created by the gate to a submitted draft."""
        result = await session.exec(
            update(KnowledgeUploadApproval)
            .where(
                KnowledgeUploadApproval.id == request_id,
                KnowledgeUploadApproval.status == "draft",
            )
            .values(instance_id=instance_id, status=status, update_time=upload_approval_now())
        )
        return result.rowcount == 1

    async def acas_status(
        self,
        session,
        *,
        tenant_id: int,
        request_id: int,
        expect: str | tuple[str, ...],
        to: str,
        **fields,
    ) -> bool:
        """Move a row between states only if it is still in ``expect``.

        Returns ``False`` when another actor already advanced it — the caller
        must not treat that as success.
        """
        expected = (expect,) if isinstance(expect, str) else tuple(expect)
        values = {key: value for key, value in fields.items() if hasattr(KnowledgeUploadApproval, key)}
        values["status"] = to
        values["update_time"] = upload_approval_now()
        result = await session.exec(
            update(KnowledgeUploadApproval)
            .where(
                KnowledgeUploadApproval.tenant_id == tenant_id,
                KnowledgeUploadApproval.id == request_id,
                KnowledgeUploadApproval.status.in_(expected),
            )
            .values(**values)
        )
        return result.rowcount == 1

    async def amark_item(
        self,
        session,
        *,
        tenant_id: int,
        request_id: int,
        index: int,
        state: str,
        file_id: int | None = None,
        staged_object: str | None = None,
    ) -> bool:
        """Record per-file progress inside ``file_manifest`` (retry checkpoint).

        Read-modify-write under the row lock: one item never rewrites another
        item's outcome, which is what makes a resumed execution idempotent.
        """
        row = (
            await session.exec(
                _lock(
                    select(KnowledgeUploadApproval).where(
                        KnowledgeUploadApproval.tenant_id == tenant_id,
                        KnowledgeUploadApproval.id == request_id,
                    ),
                    session,
                )
            )
        ).one_or_none()
        if row is None:
            return False
        manifest = [dict(item) for item in (row.file_manifest or [])]
        target = next((item for item in manifest if int(item.get("index", -1)) == int(index)), None)
        if target is None:
            return False
        target["state"] = state
        if file_id is not None:
            target["file_id"] = int(file_id)
        if staged_object is not None:
            target["staged_object"] = staged_object
        row.file_manifest = manifest
        row.update_time = upload_approval_now()
        session.add(row)
        await session.flush()
        return True

    async def acount_open_by_applicant(self, session, *, tenant_id: int, applicant_user_id: int) -> int:
        """In-flight batches (draft → failed), used for the per-applicant cap."""
        total = (
            await session.exec(
                select(func.count())
                .select_from(KnowledgeUploadApproval)
                .where(
                    KnowledgeUploadApproval.tenant_id == tenant_id,
                    KnowledgeUploadApproval.applicant_user_id == applicant_user_id,
                    KnowledgeUploadApproval.status.in_(OPEN_STATUSES),
                )
            )
        ).one()
        return int(total or 0)

    async def alist_backlog(
        self,
        session,
        *,
        tenant_id: int,
        statuses: tuple[str, ...],
        after: tuple[datetime, int] | None = None,
        limit: int = 50,
    ) -> list[KnowledgeUploadApproval]:
        """Oldest-first governance view; ``after`` is the last ``(create_time, id)``."""
        query = select(KnowledgeUploadApproval).where(
            KnowledgeUploadApproval.tenant_id == tenant_id,
            KnowledgeUploadApproval.status.in_(statuses),
        )
        if after is not None:
            created, last_id = after
            query = query.where(
                (KnowledgeUploadApproval.create_time > created)
                | ((KnowledgeUploadApproval.create_time == created) & (KnowledgeUploadApproval.id > last_id))
            )
        query = query.order_by(KnowledgeUploadApproval.create_time.asc(), KnowledgeUploadApproval.id.asc()).limit(limit)
        return list((await session.exec(query)).all())

    async def alist_expired_drafts(
        self, session, *, tenant_id: int, before: datetime, limit: int = 100
    ) -> list[KnowledgeUploadApproval]:
        """Abandoned drafts only; a submitted batch never auto-expires."""
        query = (
            select(KnowledgeUploadApproval)
            .where(
                KnowledgeUploadApproval.tenant_id == tenant_id,
                KnowledgeUploadApproval.status == "draft",
                KnowledgeUploadApproval.create_time < before,
            )
            .order_by(KnowledgeUploadApproval.id.asc())
            .limit(limit)
        )
        return list((await session.exec(query)).all())
