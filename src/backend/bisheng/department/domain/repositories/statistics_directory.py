"""Current directory facts for labels, zero rows and per-capita denominators."""

from sqlmodel import select

from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.core.database import get_sync_db_session
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.tenant import UserTenant
from bisheng.department.domain.repositories.directory_repository import DirectoryRepository
from bisheng.user.domain.models.user import User


class StatisticsDirectoryRepository:
    @staticmethod
    def member_departments(tenant_id: int, user_id: int) -> list[dict]:
        directory = DirectoryRepository.scope_sync(tenant_id)
        with tenant_execution_scope(directory.storage_tenant_id), strict_tenant_filter():
            statement = (
                select(Department.id, Department.name)
                .join(UserDepartment, UserDepartment.department_id == Department.id)
                .where(
                    UserDepartment.user_id == user_id,
                    Department.path.like(f"{directory.root_path}%"),
                    Department.is_deleted == 0,
                    Department.status == "active",
                )
                .distinct()
                .order_by(Department.id)
            )
            for excluded in directory.excluded_paths:
                statement = statement.where(~Department.path.like(f"{excluded}%"))
            statement = apply_strict_tenant_filter(statement, Department.tenant_id)
            with get_sync_db_session() as session:
                rows = session.exec(statement).all()
        return [{"department_id": str(identifier), "department_name": name} for identifier, name in rows]

    @staticmethod
    def read(tenant_id: int) -> dict:
        directory = DirectoryRepository.scope_sync(tenant_id)
        with tenant_execution_scope(directory.storage_tenant_id), strict_tenant_filter():
            statement = select(Department).where(
                Department.path.like(f"{directory.root_path}%"),
                Department.is_deleted == 0,
                Department.status == "active",
            )
            for excluded in directory.excluded_paths:
                statement = statement.where(~Department.path.like(f"{excluded}%"))
            statement = apply_strict_tenant_filter(statement, Department.tenant_id)
            with get_sync_db_session() as session:
                departments = list(session.exec(statement.order_by(Department.id)).all())
                department_ids = {row.id for row in departments}
                affiliations: dict[str, list[str]] = {}
                ids = sorted(department_ids)
                for offset in range(0, len(ids), 500):
                    rows = session.exec(
                        select(UserDepartment.user_id, UserDepartment.department_id).where(
                            UserDepartment.department_id.in_(ids[offset : offset + 500])
                        )
                    ).all()
                    for user_id, department_id in rows:
                        affiliations.setdefault(str(user_id), []).append(str(department_id))
        # This list is only a *current* display/denominator source. It must
        # never become the authorization filter for historical ES facts.
        with tenant_execution_scope(tenant_id), strict_tenant_filter():
            statement = (
                select(UserTenant.user_id, User.user_name)
                .join(User, User.user_id == UserTenant.user_id)
                .where(UserTenant.is_active == 1, UserTenant.status == "active")
            )
            statement = apply_strict_tenant_filter(statement, UserTenant.tenant_id)
            with get_sync_db_session() as session:
                members = session.exec(statement.order_by(UserTenant.user_id)).all()
        return {
            "members": [
                {
                    "user_id": str(user_id),
                    "user_name": name,
                    "department_ids": sorted(set(affiliations.get(str(user_id), []))),
                }
                for user_id, name in members
            ],
            "departments": [
                {
                    "department_id": str(row.id),
                    "parent_id": str(row.parent_id) if row.parent_id in department_ids else None,
                    "department_name": row.name,
                }
                for row in departments
            ],
        }
