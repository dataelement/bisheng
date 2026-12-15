"""Read-only queries the IAM self-check items need and no existing DAO offers (F001 T015).

Every query bypasses the tenant filter: the checks look at the whole deployment.
"""

from collections import Counter
from datetime import timedelta

from sqlalchemy import func
from sqlmodel import select

from bisheng.approval.domain.models.approval_instance import ApprovalException
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.database.models.department import Department
from bisheng.database.models.failed_tuple import FailedTuple
from bisheng.database.models.group import Group
from bisheng.database.models.role import Role
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
from bisheng.selfcheck.domain.services.cleanup import is_run_name


class IamRepository:
    @classmethod
    async def failed_tuple_backlog(cls, stale_after: timedelta) -> tuple[int, int, int]:
        """Return (dead, pending older than ``stale_after``, newer pending) row counts.

        Age is measured on the database clock: ``create_time`` is a DB default and the
        database may run in another time zone than the worker.
        """
        async with get_async_db_session() as session:
            stale_before = (await session.exec(select(func.now()))).one() - stale_after
            pending = FailedTuple.status == "pending"
            conditions = (
                FailedTuple.status == "dead",
                pending & (FailedTuple.create_time < stale_before),
                pending & (FailedTuple.create_time >= stale_before),
            )
            with bypass_tenant_filter():
                return tuple(
                    [(await session.exec(select(func.count(FailedTuple.id)).where(c))).one() for c in conditions]
                )

    @classmethod
    async def open_approval_exceptions(cls) -> Counter:
        """Unresolved approval exceptions of every tenant, counted by type."""
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                types = (
                    await session.exec(
                        select(ApprovalException.exception_type).where(ApprovalException.status == "open")
                    )
                ).all()
        return Counter(types)

    # The *_named queries narrow by ``prefix`` in SQL, then keep only run-prefixed names
    # (is_run_name), so a user's own ``selfcheck_...`` data is never returned for deletion.

    @classmethod
    async def departments_named(cls, prefix: str) -> list[Department]:
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                rows = (
                    await session.exec(select(Department).where(Department.name.startswith(prefix, autoescape=True)))
                ).all()
        return [row for row in rows if is_run_name(row.name)]

    @classmethod
    async def group_ids_named(cls, prefix: str) -> list[int]:
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                rows = (
                    await session.exec(
                        select(Group.id, Group.group_name).where(Group.group_name.startswith(prefix, autoescape=True))
                    )
                ).all()
        return [group_id for group_id, name in rows if is_run_name(name)]

    @classmethod
    async def role_ids_named(cls, prefix: str) -> list[int]:
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                rows = (
                    await session.exec(
                        select(Role.id, Role.role_name).where(Role.role_name.startswith(prefix, autoescape=True))
                    )
                ).all()
        return [role_id for role_id, name in rows if is_run_name(name)]

    @classmethod
    async def spaces_named(cls, prefix: str) -> list[Knowledge]:
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                rows = (
                    await session.exec(
                        select(Knowledge).where(
                            Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                            Knowledge.name.startswith(prefix, autoescape=True),
                        )
                    )
                ).all()
        return [row for row in rows if is_run_name(row.name)]
