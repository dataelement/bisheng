"""Exercise runtime guards with provider calls and telemetry isolated."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.tool.domain.services.executor import ToolExecutor


class ToolAvailabilityRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.availability = SimpleNamespace(ensure_opened=AsyncMock(), ensure_opened_sync=Mock())
        self.service = patch(
            "bisheng.tool.domain.services.executor.UserToolAvailabilityService", return_value=self.availability
        )
        self.service.start()
        self.addCleanup(self.service.stop)
        self.tool = SimpleNamespace(
            _require_current_use=AsyncMock(),
            _current_mcp_call=AsyncMock(return_value=None),
            tool_id=7,
            tool_key="example",
            tool_is_preset=1,
            user_id=42,
            app_type=ApplicationTypeEnum.DAILY_CHAT,
            require_personal_switch=True,
            tool_instance=SimpleNamespace(_run=Mock(return_value="ok"), _arun=AsyncMock(return_value="ok")),
        )

    async def test_all_tool_kinds_recheck_account_state_on_every_call(self):
        for app in (ApplicationTypeEnum.DAILY_CHAT, ApplicationTypeEnum.LINSIGHT, ApplicationTypeEnum.DSH_DESKTOP):
            for kind in (0, 1, 2):
                with self.subTest(app=app, kind=kind):
                    self.tool.app_type, self.tool.tool_is_preset = app, kind
                    self.availability.ensure_opened.side_effect = None
                    self.availability.ensure_opened_sync.side_effect = None
                    self.assertEqual(await ToolExecutor._arun.__wrapped__(self.tool, config={}), "ok")
                    self.assertEqual(await asyncio.to_thread(ToolExecutor._run.__wrapped__, self.tool, config={}), "ok")
                    self.tool.tool_instance._run.reset_mock()
                    self.tool.tool_instance._arun.reset_mock()
                    self.availability.ensure_opened.side_effect = PermissionError("disabled")
                    self.availability.ensure_opened_sync.side_effect = PermissionError("disabled")
                    with self.assertRaises(PermissionError):
                        await ToolExecutor._arun.__wrapped__(self.tool, config={})
                    with self.assertRaises(PermissionError):
                        await asyncio.to_thread(ToolExecutor._run.__wrapped__, self.tool, config={})
                    self.tool.tool_instance._run.assert_not_called()
                    self.tool.tool_instance._arun.assert_not_awaited()

    async def test_revoked_enterprise_grant_blocks_existing_tool_instance(self):
        self.tool._require_current_use.side_effect = PermissionError("revoked")
        with self.assertRaises(PermissionError):
            await ToolExecutor._arun.__wrapped__(self.tool, config={})
        with self.assertRaises(PermissionError):
            await asyncio.to_thread(ToolExecutor._run.__wrapped__, self.tool, config={})
        self.tool.tool_instance._arun.assert_not_awaited()
        self.tool.tool_instance._run.assert_not_called()

    async def test_published_apps_keep_their_own_configuration(self):
        self.availability.ensure_opened.side_effect = PermissionError("disabled")
        self.availability.ensure_opened_sync.side_effect = PermissionError("disabled")
        for app in (ApplicationTypeEnum.WORKFLOW, ApplicationTypeEnum.ASSISTANT):
            self.tool.app_type = app
            self.assertEqual(await ToolExecutor._arun.__wrapped__(self.tool, config={}), "ok")
            self.assertEqual(await asyncio.to_thread(ToolExecutor._run.__wrapped__, self.tool, config={}), "ok")
        self.availability.ensure_opened.assert_not_awaited()
        self.availability.ensure_opened_sync.assert_not_called()

    def test_disabled_selection_is_rejected_before_provider_initialization(self):
        self.availability.ensure_opened_sync.side_effect = PermissionError("disabled")
        with patch.object(ToolExecutor, "_init_by_tool_and_type") as initialize:
            with self.assertRaises(PermissionError):
                ToolExecutor._init_by_tool_and_type_with_context(
                    SimpleNamespace(id=7, is_preset=2),
                    SimpleNamespace(),
                    app_id="test",
                    app_name="test",
                    app_type=ApplicationTypeEnum.DSH_DESKTOP,
                    user_id=42,
                )
            initialize.assert_not_called()

    async def test_exempt_instance_skips_only_the_personal_switch(self):
        """F006 AC-35/45/46: the switch is skipped; use permission is still rechecked per call."""
        self.tool.require_personal_switch = False
        self.availability.ensure_opened.side_effect = PermissionError("disabled")
        self.availability.ensure_opened_sync.side_effect = PermissionError("disabled")
        self.assertEqual(await ToolExecutor._arun.__wrapped__(self.tool, config={}), "ok")
        self.assertEqual(await asyncio.to_thread(ToolExecutor._run.__wrapped__, self.tool, config={}), "ok")
        self.availability.ensure_opened.assert_not_awaited()
        self.tool._require_current_use.side_effect = PermissionError("revoked")
        with self.assertRaises(PermissionError):
            await ToolExecutor._arun.__wrapped__(self.tool, config={})

    def test_exempt_initialization_and_preset_constructor_kwargs(self):
        self.availability.ensure_opened_sync.side_effect = PermissionError("disabled")
        tool = SimpleNamespace(id=7, is_preset=1, tool_key="get_current_time", name="t", type=3, extra=None)
        group = SimpleNamespace(id=3, extra=None)
        base = SimpleNamespace(name="get_current_time", description="d", args_schema=None)
        with (
            patch.object(ToolExecutor, "_init_preset_tool", return_value=base) as preset,
            patch.object(ToolExecutor, "init_by_tool_instance", return_value="built") as build,
        ):
            built = ToolExecutor._init_by_tool_and_type_with_context(
                tool,
                group,
                app_id="test",
                app_name="test",
                app_type=ApplicationTypeEnum.LINSIGHT,
                user_id=42,
                require_personal_switch=False,
            )
        self.assertEqual(built, "built")
        self.assertNotIn("require_personal_switch", preset.call_args.kwargs)
        self.assertIs(build.call_args.kwargs["require_personal_switch"], False)

    def test_batch_initialization_reads_switches_once(self):
        tools = [SimpleNamespace(id=i, is_preset=1, type=3) for i in range(1, 11)]
        group = SimpleNamespace(id=3, default_checked=1, auto_enabled=0)
        self.availability.explicit_states_sync = Mock(return_value={2: False})
        self.availability.is_opened_sync = lambda tool_id, g, explicit, migrated: explicit.get(tool_id) is not False
        with (
            patch("bisheng.tool.domain.services.user_availability.usage_modes_migrated_sync", return_value=True),
            patch("bisheng.tool.domain.models.gpts_tools.assert_tool_ready"),
            patch.object(ToolExecutor, "_init_by_tool_and_type_with_context", side_effect=lambda **kw: kw) as init,
        ):
            built = ToolExecutor._init_tools(
                tools,
                {3: group},
                app_id="t",
                app_name="t",
                app_type=ApplicationTypeEnum.DAILY_CHAT,
                user_id=42,
                enforce_permission=False,
            )
        self.availability.explicit_states_sync.assert_called_once_with()
        self.assertEqual([item["tool"].id for item in built], [1, 3, 4, 5, 6, 7, 8, 9, 10])
        self.assertTrue(all(item["pre_checked"] for item in init.call_args_list and built))


if __name__ == "__main__":
    unittest.main()
