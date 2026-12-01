import os

from bisheng.database.models.department import DepartmentDao, UserDepartmentDao


async def can_access_procurement_center(user_id: int) -> bool:
    # The configured IDs identify the exact departments, including in an organization
    # where a department is mounted as a tenant. Secondary memberships count.
    configured = [value.strip() for value in os.getenv("BISHENG_ZHGYL_PROCUREMENT_DEPARTMENT_IDS", "").split(",")]
    if not all(value.isascii() and value.isdecimal() and len(value) <= 10 for value in configured):
        return False

    department_ids = {int(value) for value in configured}
    if len(department_ids) != 2 or 0 in department_ids:
        return False

    memberships = await UserDepartmentDao.aget_user_departments(user_id)
    matching_ids = department_ids.intersection(item.department_id for item in memberships)
    if not matching_ids:
        return False
    departments = await DepartmentDao.aget_by_ids(sorted(matching_ids))
    return any(department.status == "active" and not department.is_deleted for department in departments)
