"""Resolve the enabled code tool through its existing permission/billing owner."""

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor


async def assistant_code_executor(*, app_id, app_name, user_id, llm, app_type=ApplicationTypeEnum.ASSISTANT):
    row = await GptsToolsDao.aget_tool_by_tool_key("bisheng_code_interpreter")
    if row is None or row.is_delete:
        return None
    tools = await ToolExecutor.init_by_tool_ids(
        [row.id],
        app_id=app_id,
        app_name=app_name,
        app_type=app_type,
        user_id=user_id,
        llm=llm,
        skip_unauthorized=True,
    )
    return tools[0] if tools else None
