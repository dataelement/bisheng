"""Department traffic-control API.

The department-level limit is stored on ``department.concurrent_session_limit``.
Per-resource limits are intentionally returned as an empty page until the
department-resource limit table is introduced.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import resp_200
from bisheng.department.api.dependencies import bind_directory_scope
from bisheng.department.domain.services.directory_scope import department_session_limit, require_limit_target

router = APIRouter(dependencies=[Depends(UserPayload.get_admin_user), Depends(bind_directory_scope)])


class DepartmentLimitSaveRequest(BaseModel):
    department_id: int
    dept_limit: int = Field(default=0, ge=0)
    assistant: list[dict[str, Any]] = Field(default_factory=list)
    skill: list[dict[str, Any]] = Field(default_factory=list)
    work_flows: list[dict[str, Any]] = Field(default_factory=list)


@router.get("/detail/{department_id}")
async def get_department_limit_detail(department_id: int):
    limit = await department_session_limit(department_id)
    return resp_200({"department_id": department_id, "dept_limit": limit})


@router.get("/resources")
async def get_department_limit_resources(
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    resourceType: str | None = None,
    departmentId: int | None = None,
    name: str | None = None,
):
    if departmentId is not None:
        await require_limit_target(departmentId)
    return resp_200({"data": [], "total": 0})


@router.post("/save")
async def save_department_limit(data: DepartmentLimitSaveRequest):
    await department_session_limit(data.department_id, new_limit=data.dept_limit)
    return resp_200()
