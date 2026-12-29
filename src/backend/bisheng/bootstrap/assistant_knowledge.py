"""Knowledge management composition for authenticated internal assistants.

The selected spaces restrict targets; they never grant resource permissions.
Identity is closure-bound by the server and is not part of a model's arguments.
"""

# ruff: noqa: RUF001 - Chinese tool prompts intentionally use full-width punctuation.

from langchain_core.tools import StructuredTool
from starlette.requests import Request

from bisheng.core.context.tenant import get_current_tenant_id


def _bind_native_tool(adapter, tool_name, schema):
    """Expose a plain coroutine for ToolNode's type-hint introspection."""

    async def invoke(**arguments):
        return await adapter.invoke(tool_name, schema, **arguments)

    return invoke


async def build_assistant_space_tools(*, user_id: int, tenant_id: int, space_ids: list[int]):
    if not user_id or not tenant_id or get_current_tenant_id() != tenant_id or not space_ids:
        return []
    from bisheng.knowledge.domain.services.space_flow_retrieval import abuild_scoped_login_user

    operator = await abuild_scoped_login_user(user_id, tenant_id)
    if operator is None or operator.user_id != user_id or operator.tenant_id != tenant_id:
        return []
    from bisheng.open_mcp.contracts import (
        KnowledgeFileListInput,
        KnowledgeFileRenameInput,
        UploadCapabilitiesInput,
    )

    adapter = AssistantSpaceAdapter(operator, frozenset(space_ids))
    definitions = (
        (
            "bisheng_knowledge_file_list",
            KnowledgeFileListInput,
            "查找本助手已关联知识空间内可见的文件和目录。继续读取cursor直到需要的范围查完，不能将一页当全部结果。",
        ),
        (
            "bisheng_knowledge_file_rename",
            KnowledgeFileRenameInput,
            "重命名已关联空间中的文件或文件夹。先列出候选，请用户确认对象、原位置和完整新名，再提交confirmed=true；保留文件后缀。待审批、排队、结果不明不是已改名，不自动重试。",
        ),
        (
            "bisheng_knowledge_upload_capabilities",
            UploadCapabilitiesInput,
            "上传前查询目标当前支持类型。查询失败须暂停，不得说所有类型均不支持；已知不支持的文件直接跳过，分别汇总每个来源文件。",
        ),
    )
    return [
        StructuredTool(
            name=name,
            description=description,
            args_schema=schema,
            coroutine=_bind_native_tool(adapter, name, schema),
        )
        for name, schema, description in definitions
    ]


class AssistantSpaceAdapter:
    def __init__(self, operator, space_ids: frozenset[int]):
        self.operator = operator
        self.tenant_id = operator.tenant_id
        self.space_ids = space_ids

    async def invoke(self, tool_name, schema, **arguments):
        command = schema.model_validate(arguments)
        if (
            get_current_tenant_id() != self.tenant_id
            or command.knowledge_id not in self.space_ids
            or self.operator.tenant_id != self.tenant_id
        ):
            raise PermissionError("Knowledge management target is outside the authenticated assistant scope")
        return await self._execute(tool_name, command)

    async def _execute(self, tool_name, command):
        from bisheng.knowledge.domain.services.knowledge_upload_capability_service import get_target_upload_capabilities
        from bisheng.open_mcp.application import _space_service, knowledge_repositories

        # This is an internal invocation, not a fabricated user's HTTP request.
        # The principal is supplied explicitly to every business service.
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/internal/assistant/knowledge",
                "headers": [],
                "query_string": b"",
                "state": {},
            }
        )
        async with knowledge_repositories() as repos:
            owner = _space_service(request, self.operator, repos.version, repos.document, repos.file)
            if tool_name == "bisheng_knowledge_file_rename":
                from bisheng.bootstrap.open_api_knowledge import build_knowledge_space_rename_service

                result = await build_knowledge_space_rename_service(
                    request=request,
                    login_user=self.operator,
                    knowledge_file_repo=repos.file,
                    version_repo=repos.version,
                    doc_repo=repos.document,
                ).rename(command)
                return result.model_dump(mode="json")
            if tool_name == "bisheng_knowledge_upload_capabilities":
                return await get_target_upload_capabilities(
                    login_user=self.operator,
                    knowledge_id=command.knowledge_id,
                    parent_id=command.parent_id,
                    space_service_factory=lambda: owner,
                )
            if tool_name == "bisheng_knowledge_file_list":
                if command.keyword:
                    page = await owner.asearch_space_children_cursor(
                        command.knowledge_id,
                        parent_id=command.parent_id,
                        keyword=command.keyword,
                        file_status=command.status,
                        page_size=command.page_size,
                        cursor=command.cursor,
                    )
                else:
                    page = await owner.list_space_children(
                        command.knowledge_id,
                        parent_id=command.parent_id,
                        file_status=command.status,
                        page_size=command.page_size,
                        cursor=command.cursor,
                    )
                return page.model_dump(mode="json")
        raise ValueError("Unsupported assistant knowledge operation")
