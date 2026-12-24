"""Whose permissions a query runs with, and what a rule can know about that person."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

QueryIdentity = Literal["user", "creator"]


class IdentityRefusedError(Exception):
    """``reason``: login_required, user_required or creator_unavailable."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class QueryCaller:
    """Who is asking and through which application.

    ``user_id`` is set only for a signed-in person. The compatibility user of a
    service-account or guest session is the resource owner, and must not be put
    here: the owner's data would then go to an outside caller.
    """

    asker_type: Literal["user", "service_account", "guest"]
    user_id: int | None = None
    service_account_id: int | None = None
    app_type: str = ""
    app_id: str = ""
    app_name: str = ""

    @classmethod
    def from_subject(cls, subject, **app) -> QueryCaller:
        if subject.subject_type == "user":
            return cls("user", user_id=subject.subject_id, **app)
        if subject.subject_type == "service_account":
            return cls("service_account", service_account_id=subject.subject_id, **app)
        return cls("guest", **app)


def effective_user_id(caller: QueryCaller, identity: QueryIdentity, creator_id: int | None) -> int:
    if identity == "creator":
        if not creator_id:
            raise IdentityRefusedError("creator_unavailable")
        return creator_id
    if caller.asker_type == "user" and caller.user_id:
        return caller.user_id
    raise IdentityRefusedError("login_required" if caller.asker_type == "guest" else "user_required")


@dataclass(frozen=True, slots=True)
class PersonFacts:
    """Everything a rule may match on, read fresh for each query."""

    user_id: int
    department_ids: frozenset[int] = frozenset()
    # The departments above the person's own ones.
    ancestor_ids: frozenset[int] = frozenset()
    group_ids: frozenset[int] = frozenset()
    attributes: dict[str, tuple[str, ...]] = field(default_factory=dict)


def build_person(user, departments, groups) -> PersonFacts:
    own = frozenset(department.id for department in departments)
    ancestors = {int(part) for department in departments for part in (department.path or "").split("/") if part}

    def values(items):
        return tuple(dict.fromkeys(str(item) for item in items if item not in (None, "")))

    return PersonFacts(
        user_id=user.user_id,
        department_ids=own,
        ancestor_ids=frozenset(ancestors) - own,
        group_ids=frozenset(group.id for group in groups),
        attributes={
            "employee_id": values([user.external_id]),
            "user_name": values([user.user_name]),
            "department_name": values(department.name for department in departments),
            "department_code": values(department.external_id or department.dept_id for department in departments),
            "group_name": values(group.group_name for group in groups),
        },
    )


async def load_person(user_id: int) -> PersonFacts | None:
    """None when the person no longer exists or is disabled."""
    from bisheng.database.models.department import DepartmentDao, UserDepartmentDao
    from bisheng.database.models.group import GroupDao
    from bisheng.database.models.user_group import UserGroupDao
    from bisheng.user.domain.models.user import UserDao

    user = await UserDao.aget_user(user_id)
    if user is None or user.delete:
        return None
    memberships = await UserDepartmentDao.aget_user_departments(user_id)
    departments = await DepartmentDao.aget_by_ids([row.department_id for row in memberships]) if memberships else []
    links = await UserGroupDao.aget_user_group(user_id)
    groups = await GroupDao.aget_group_by_ids([row.group_id for row in links]) if links else []
    return build_person(user, [item for item in departments if item.status == "active"], groups)
