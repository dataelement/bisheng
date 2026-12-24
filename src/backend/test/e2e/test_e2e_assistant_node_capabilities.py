"""Preserve the workflow assistant's existing SQL path through the real Worker."""

import asyncio
import json
import os

import pytest
import websockets

from test.e2e.test_e2e_assistant_runtime import live as live
from test.e2e.test_e2e_assistant_runtime import model_turn_pause as model_turn_pause
from test.e2e.test_e2e_assistant_runtime import workflow as workflow

pytestmark = pytest.mark.skipif(not os.environ.get("ASSISTANT_E2E_PROFILE"), reason="ASSISTANT_E2E_PROFILE is required")


class TestAssistantNodeCapabilities:
    async def test_sql_agent_preserves_actual_query_and_text_variable(
        self, live, workflow, model_turn_pause, record_property
    ):
        """AC-04/13: the assistant's SQL tool queries an isolated read-only fixture; downstream text survives."""
        profile, client, origin, headers, _ = live
        sql = profile.get("sql_fixture")
        if not sql:
            pytest.skip("a dedicated SELECT-only SQL fixture is required")
        assert sql["db_name"].startswith("e2e_assistant_sql_")
        params = {
            "start_e2e": {"guide_word": "", "guide_question": [], "chat_history": 10, "preset_question": []},
            "agent_e2e": {
                "model_id": profile["hidden_model_id"],
                "temperature": 0,
                "system_prompt": "Use the configured SQL tool to query the actual database before answering.",
                "user_prompt": "Call sql_agent to compute SUM(quantity) over the actual fixture_metrics table. Report SQL_TOTAL=<sum>. Do not create files.",
                "chat_history_flag": {"value": 0},
                "tool_list": [],
                "knowledge_id": {"type": "knowledge", "value": []},
                "sql_agent": sql,
                "output_user": False,
                "output": [],
            },
            "output_e2e": {
                "message": {"msg": "{{#agent_e2e.output#}}", "files": []},
                "output_result": {"type": "", "value": ""},
            },
            "end_e2e": {},
        }
        graph = {
            "nodes": [
                {
                    "id": key,
                    "type": "flowNode",
                    "data": {
                        "id": key,
                        "type": key.split("_")[0],
                        "name": key,
                        "v": 3 if key.startswith("start_") else 2,
                        "tab": {"value": "single"},
                        "group_params": [
                            {"name": "parameters", "params": [{"key": k, "value": v} for k, v in values.items()]}
                        ],
                    },
                }
                for key, values in params.items()
            ],
            "edges": [
                {
                    "id": f"e{index}",
                    "source": source,
                    "target": target,
                    "sourceHandle": "right_handle",
                    "targetHandle": "left_handle",
                }
                for index, (source, target) in enumerate(zip(list(params)[:-1], list(params)[1:], strict=True))
            ],
        }
        flow_id, context_id, saved = await workflow(graph)

        async def heartbeat():
            from test.e2e.helpers.api import assert_resp_200

            while True:
                await asyncio.sleep(30)
                assert_resp_200(
                    await client.post(
                        origin + f"/api/v1/assistant/runtime/contexts/{context_id}/heartbeat", headers=headers["owner"]
                    )
                )

        uri = origin.replace("http://", "ws://").replace("https://", "wss://") + "/api/v1/workflow/chat/" + flow_id
        frames = []
        overloaded = False
        async with asyncio.TaskGroup() as tasks:
            renewal = tasks.create_task(heartbeat())
            try:
                await model_turn_pause()
                async with websockets.connect(
                    uri, additional_headers=headers["owner"], proxy=None, open_timeout=30
                ) as socket:
                    await socket.send(
                        json.dumps(
                            {
                                "action": "init_data",
                                "flow_id": flow_id,
                                "execution_mode": "preview",
                                "assistant_context_ids": {"agent_e2e": context_id},
                                "data": saved,
                            }
                        )
                    )
                    async with asyncio.timeout(300):
                        while True:
                            frame = json.loads(await socket.recv())
                            frames.append(frame)
                            if frame.get("category") == "error":
                                if "currently overloaded" in json.dumps(frame):
                                    record_property(
                                        "sql_result",
                                        json.dumps(
                                            {
                                                "status": "external_overload_ignored",
                                                "flow_id": flow_id,
                                                "model_id": profile["hidden_model_id"],
                                            }
                                        ),
                                    )
                                    overloaded = True
                                    break
                                pytest.fail("workflow error; inspect private frames")
                            if frame.get("type") == "close":
                                break
            finally:
                renewal.cancel()
        if overloaded:
            pytest.xfail("third-party model overload ignored per user instruction")
        finished = [f["message"] for f in frames if f.get("category") == "node_run" and f.get("type") == "end"]
        agent = next(item for item in finished if item["node_id"] == "agent_e2e")
        assert not agent.get("reason"), agent.get("reason")
        tools = [item for group in agent["log_data"] for item in group if item["type"] == "tool"]
        sql_calls = [item for item in tools if item["key"] == "sql_agent"]
        assert sql_calls and "40" in json.dumps(sql_calls)
        text = "\n".join(f["message"]["msg"] for f in frames if f.get("category") == "output_msg")
        assert "SQL_TOTAL=40" in text and "{{#" not in text
        assert not any(f.get("files") for f in frames)
        record_property(
            "sql_result",
            json.dumps(
                {
                    "status": "passed",
                    "flow_id": flow_id,
                    "context_id": context_id,
                    "node_execution_id": agent["unique_id"],
                    "model_id": profile["hidden_model_id"],
                    "actual_tool": "sql_agent",
                    "tool_result_contains_actual_total": True,
                    "downstream_text": text,
                    "files": [],
                    "sql_fixture_read_only": True,
                }
            ),
        )
