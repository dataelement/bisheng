"""Current display context for telemetry; the caller supplies the verified tenant."""

from bisheng.common.schemas.telemetry.base_telemetry_schema import (
    UserContext,
    UserDepartmentInfo,
    UserGroupInfo,
    UserRoleInfo,
)
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.department.application.statistics_directory import (
    statistics_member_departments,
    statistics_member_departments_sync,
)
from bisheng.user.domain.repositories.implementations.user_repository_impl import UserRepositoryImpl


class UserTelemetryContextProvider:
    @staticmethod
    def _with_departments(context: UserContext, records: list[dict]) -> UserContext:
        return context.model_copy(
            update={
                "user_department_infos": [
                    UserDepartmentInfo(department_id=record["department_id"], department_name=record["department_name"])
                    for record in records
                ]
            }
        )

    @staticmethod
    def _context(tenant_id, user_id, user):
        if user is None:
            return UserContext(tenant_id=tenant_id, user_id=user_id, user_name=str(user_id))
        return UserContext(
            tenant_id=tenant_id,
            user_id=user.user_id,
            user_name=user.user_name or str(user_id),
            user_group_infos=[
                UserGroupInfo(user_group_id=g.id, user_group_name=g.group_name or str(g.id)) for g in user.groups or []
            ],
            user_role_infos=[
                UserRoleInfo(role_id=r.id, role_name=r.role_name or str(r.id), group_id=r.group_id)
                for r in user.roles or []
            ],
            user_department_infos=[
                UserDepartmentInfo(department_id=d.id, department_name=d.name or str(d.id))
                for d in user.departments or []
            ],
        )

    async def load(self, tenant_id: int, user_id: int) -> UserContext:
        with tenant_execution_scope(tenant_id), strict_tenant_filter():
            async with get_async_db_session() as session:
                user = await UserRepositoryImpl(session).get_user_with_groups_and_roles_by_user_id(user_id)
                context = self._context(tenant_id, user_id, user)
            # Release the user connection before the directory opens its own;
            # mounted departments may physically belong to another storage tenant.
            departments = await statistics_member_departments(tenant_id, user_id) if user is not None else []
            return self._with_departments(context, departments)

    def load_sync(self, tenant_id: int, user_id: int) -> UserContext:
        with tenant_execution_scope(tenant_id), strict_tenant_filter():
            with get_sync_db_session() as session:
                user = UserRepositoryImpl(session).get_user_with_groups_and_roles_by_user_id_sync(user_id)
                context = self._context(tenant_id, user_id, user)
            departments = statistics_member_departments_sync(tenant_id, user_id) if user is not None else []
            return self._with_departments(context, departments)
