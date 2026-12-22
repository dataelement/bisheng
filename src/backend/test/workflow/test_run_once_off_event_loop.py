"""Single-node debug runs execute the sync node off the request's event loop.

A tool node builds its tool through run_async_safe, which refuses to run on a
running event loop. run_once used to call the node inline from the async
endpoint, so every tool node's debug run failed with that error.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bisheng.api.services import workflow as workflow_service
from bisheng.api.services.workflow import WorkFlowService
from bisheng.core.context.tenant import current_tenant_id, get_current_tenant_id


class _FakeToolNode:
    def __init__(self) -> None:
        self.seen: dict = {}

    def handle_input(self, user_input: dict) -> None:
        self.seen["input"] = user_input

    def _run(self, exec_id: str) -> dict:
        try:
            asyncio.get_running_loop()
            self.seen["on_loop"] = True
        except RuntimeError:
            self.seen["on_loop"] = False
        self.seen["tenant"] = get_current_tenant_id()
        return {"output": "page"}

    def parse_log(self, exec_id: str, result: dict) -> list:
        return [[{"key": "output", "value": result["output"], "type": "variable"}]]


async def test_a_tool_node_runs_in_a_worker_thread_with_the_request_context():
    node = _FakeToolNode()
    token = current_tenant_id.set(7)
    identity = SimpleNamespace(user_id=1)
    node_data = {"id": "tool_1", "data": {"id": "tool_1", "type": "tool", "name": "web_fetch", "description": ""}}
    node_input = {"url": "https://example.com"}
    admitted = AsyncMock(return_value=SimpleNamespace(node_data=node_data, node_input=node_input))
    try:
        with (
            patch.object(
                workflow_service.FlowDao,
                "get_flow_by_id",
                return_value=SimpleNamespace(id="w1", name="wf", tenant_id=7, user_id=1),
            ),
            patch.object(workflow_service, "require_business_action", AsyncMock()),
            patch.object(workflow_service.NodeFactory, "instance_node", return_value=node),
            patch.object(workflow_service, "prepare_node_preview", admitted),
        ):
            result = await WorkFlowService.run_once(
                identity,
                node_input,
                node_data,
                "w1",
            )
    finally:
        current_tenant_id.reset(token)

    admitted.assert_awaited_once_with(identity, "w1", node_data, node_input, version_hint=None)
    assert node.seen == {"input": {"url": "https://example.com"}, "on_loop": False, "tenant": 7}
    assert result == [[{"key": "output", "value": "page", "type": "variable"}]]


async def test_agent_preview_keeps_file_descriptors_and_filters_internal_prompt_logs():
    file = {"file_id": "f1", "file_name": "report.txt", "file_url": "/api/v1/assistant/runtime/files/f1"}
    exposed = [
        {"key": "bisheng_code_interpreter", "type": "tool", "value": "executed"},
        {"key": "agent_1.output", "type": "variable", "value": "report"},
        {"key": "deliverables", "type": "assistant_files", "value": [file]},
        {
            "key": "agent_1.output_deliverables",
            "type": "variable",
            "value": f"{file['file_name']} {file['file_url']}",
        },
    ]
    node = Mock()
    node.parse_log.return_value = [[{"key": "system_prompt", "type": "params", "value": "private"}, *exposed]]
    data = {"id": "agent_1", "data": {"id": "agent_1", "type": "agent", "name": "Assistant"}}
    with (
        patch.object(
            workflow_service.FlowDao,
            "get_flow_by_id",
            return_value=SimpleNamespace(id="w1", name="wf", tenant_id=7, user_id=1),
        ),
        patch.object(workflow_service, "require_business_action", AsyncMock()),
        patch.object(workflow_service.NodeFactory, "instance_node", return_value=node),
        patch.object(
            workflow_service,
            "prepare_node_preview",
            AsyncMock(return_value=SimpleNamespace(node_data=data, node_input={})),
        ),
    ):
        result = await WorkFlowService.run_once(SimpleNamespace(user_id=1), {}, data, "w1", context_id="ctx1")

    assert result == [exposed]
