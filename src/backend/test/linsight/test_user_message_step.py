"""A message sent into a deep-research run becomes a step on the run's timeline.

The client splits the timeline at this step (``steerRows.ts`` / ``stepTree.ts``):
it matches ``step_type="user_message"`` and reads the inbox id from the
``steer-<message_id>`` call id, so both are a contract with the frontend.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

from bisheng.linsight.domain.task_exec import LinsightWorkflowTask

SVID = "sv-steer"


def _task() -> LinsightWorkflowTask:
    task = LinsightWorkflowTask.__new__(LinsightWorkflowTask)
    task.session_version_id = SVID
    task._state_manager = AsyncMock()
    task._unified = None
    return task


async def test_step_is_stored_on_the_session_timeline_and_pushed():
    task = _task()

    await task._push_user_message_step("m-1", "末尾加风险提示")

    task._state_manager.add_execution_task_step.assert_awaited_once()
    task_id = task._state_manager.add_execution_task_step.await_args.args[0]
    step = task._state_manager.add_execution_task_step.await_args.kwargs["step"]
    # Session bucket: the same ordered history as the run's thinking and tool steps.
    assert task_id == SVID and step.task_id == SVID
    assert step.call_id == "steer-m-1"
    assert step.step_type == "user_message"
    assert step.status == "end"
    assert step.output == "末尾加风险提示"
    assert step.params == {"text": "末尾加风险提示"}
    assert step.extra_info == {"tool_type": "user_message", "message_id": "m-1"}
    task._state_manager.push_message.assert_awaited_once()
