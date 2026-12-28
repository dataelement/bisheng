"""Task infrastructure is authorized and workspace-bound independently of UI selection.

F006: deep research binds its tools through ``assemble_tools`` with a run plan
(``assemble_planned_tools`` is gone). ``_bind`` pins the session's selection the
way ``plan_run_tools`` does; a tool that fails is reported, not raised (AC-40).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.api.v1.schemas import ToolConfig
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion
from bisheng.linsight.domain.services.tool_assembly import (
    CODE_INTERPRETER_TOOL_KEY,
    PinnedTool,
    RunToolPlan,
    ToolAssemblyRequest,
    assemble_tools,
)
from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor

CODE_TOOL_ID = 6


def _session_with_tools(tool_ids: list[int] | None = None) -> LinsightSessionVersion:
    return LinsightSessionVersion(
        id="SV-1",
        session_id="chat-1",
        user_id=42,
        question="帮我写周报",
        tenant_id=7,
        tools=[{"children": [{"id": tid} for tid in (tool_ids or [100])]}],
    )


async def _assemble(session: LinsightSessionVersion, file_dir: str):
    ids = LinsightWorkbenchImpl._extract_tool_ids(session.tools or [])
    plan = RunToolPlan(
        pinned=[PinnedTool(i, True, CODE_INTERPRETER_TOOL_KEY if i == CODE_TOOL_ID else None) for i in ids]
    )
    return await assemble_tools(
        ToolAssemblyRequest(
            user_id=session.user_id,
            plan=plan,
            file_dir=file_dir,
            session_version_id=session.id,
            app_type=ApplicationTypeEnum.LINSIGHT,
        )
    )


async def _bind(session: LinsightSessionVersion, file_dir: str) -> list:
    return (await _assemble(session, file_dir)).tools


def _by_id_calls(init_one) -> list:
    """Tool ids initialised one by one (the code interpreter is built from its row)."""
    return [c.kwargs["tool_id"] for c in init_one.await_args_list if c.kwargs.get("tool_id")]


def _row_calls(init_one) -> list:
    return [c for c in init_one.await_args_list if c.kwargs.get("tool") is not None]


def _fake_code_tool_row() -> GptsTools:
    return GptsTools(id=CODE_TOOL_ID, type=6, tool_key="bisheng_code_interpreter", extra=None)


@pytest.fixture(autouse=True)
def authorized_container(monkeypatch):
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=_fake_code_tool_row()))
    monkeypatch.setattr(
        GptsToolsDao,
        "aget_one_tool_type",
        AsyncMock(return_value=SimpleNamespace(id=6, tenant_id=7, extra={"type": "container"})),
    )
    monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock())


async def test_code_interpreter_automatically_bound_when_not_selected(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """The hidden task capability binds alongside the selected optional tool."""
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=_fake_code_tool_row()))
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    init_many = AsyncMock(return_value=[object()])
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", init_many)

    tools = await _bind(_session_with_tools([100]), str(tmp_path))

    assert len(_row_calls(init_one)) == 1
    assert len(tools) == 2
    assert _by_id_calls(init_one) == [100]


async def test_code_interpreter_bound_once_when_selected(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Selected -> bound with the workspace dir, and never built a second time."""
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=_fake_code_tool_row()))
    code_tool = object()
    init_one = AsyncMock(return_value=code_tool)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    init_many = AsyncMock(return_value=[object()])
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", init_many)

    tools = await _bind(_session_with_tools([100, CODE_TOOL_ID]), str(tmp_path))

    # Built once, through the workspace-aware path, and carrying the sync path.
    (row_call,) = _row_calls(init_one)
    bound_row = row_call.kwargs["tool"]
    assert bound_row.extra["config"]["container"]["local_sync_path"] == str(tmp_path)
    assert code_tool in tools
    # The generic pass no longer sees the code-interpreter id -> no duplicate.
    assert _by_id_calls(init_one) == [100]


async def test_empty_selection_binds_authorized_interpreter(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Tasks need executable infrastructure with an empty composer selection."""
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)

    session = _session_with_tools()
    session.tools = []

    tools = await _bind(session, str(tmp_path))

    assert tools == [init_one.return_value]
    init_one.assert_awaited_once()


def test_extract_tool_ids_tolerates_pydantic_models():
    """Daily config tools come back as ToolConfig models, not raw dicts."""
    model_tools = [ToolConfig(id=1, name="grp", children=[{"id": 11}, {"id": 12}])]
    assert LinsightWorkbenchImpl._extract_tool_ids(model_tools) == [11, 12]
    # raw-dict shape (session_version.tools / linsight config) still works
    assert LinsightWorkbenchImpl._extract_tool_ids([{"children": [{"id": 21}]}]) == [21]


# Legacy local_file tools (list_files / read_text_file / add_text_to_file / ...)
# are retired in task mode: deepagents' FilesystemMiddleware already provides
# ls/read_file/write_file/edit_file over the same WorkspaceBackend, so injecting
# the old ones duplicated the file toolset and confused the model.
_LEGACY_LOCAL_FILE_TOOL_NAMES = {
    "list_files",
    "get_file_details",
    "search_files",
    "read_text_file",
    "add_text_to_file",
    "replace_file_lines",
}


async def test_get_linsight_tools_drops_file_operation_group():
    """The frontend tool tree must no longer advertise the legacy file-op group."""
    from bisheng.tool.domain.services.tool import ToolServices

    groups = await ToolServices.get_linsight_tools()
    child_keys = {child.tool_key for grp in groups for child in (grp.children or [])}

    assert not (child_keys & _LEGACY_LOCAL_FILE_TOOL_NAMES)
    assert "search_knowledge_bases" in child_keys


async def test_e2b_file_list_honours_autopush_ceiling(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """E2bCodeExecutor reads every file_list entry fully into worker memory and
    pushes it into the sandbox up front; E2B's own contract caps that at
    SIZE_AUTOPUSH. The dual-track ingest keeps originals up to 50MB because
    LocalExecutor serves those for free — so the ceiling belongs on this side only.
    """
    from bisheng_langchain.gpts.tools.code_interpreter.e2b_executor import SIZE_AUTOPUSH

    monkeypatch.setattr(
        GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=SimpleNamespace(id=6, extra={"type": "e2b"}))
    )
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "small.xlsx").write_bytes(b"x" * 1024)
    (tmp_path / "uploads" / "huge.xlsx").write_bytes(b"x" * (SIZE_AUTOPUSH + 1))

    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=_fake_code_tool_row()))
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", AsyncMock(return_value=[]))

    await _bind(_session_with_tools([CODE_TOOL_ID]), str(tmp_path))

    bound_row = init_one.await_args.kwargs["tool"]
    pushed = {entry.path for entry in bound_row.extra["config"]["e2b"]["file_list"]}
    assert "./uploads/small.xlsx" in pushed
    assert "./uploads/huge.xlsx" not in pushed
    assert bound_row.extra["config"]["e2b"]["local_sync_path"] == str(tmp_path)
    assert bound_row.extra["config"]["e2b"]["workspace_prefix"] == "workspace/SV-1"


async def test_container_binds_workspace_without_e2b_file_list(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Container copy-in happens at run(); do not pre-scan file_list (AC-11)."""
    from bisheng_langchain.gpts.tools.code_interpreter.e2b_executor import SIZE_AUTOPUSH

    (tmp_path / "skills" / "demo").mkdir(parents=True)
    (tmp_path / "skills" / "demo" / "SKILL.md").write_text("hi")
    (tmp_path / "uploads").mkdir()
    (tmp_path / "uploads" / "huge.bin").write_bytes(b"x" * (SIZE_AUTOPUSH + 1))

    row = GptsTools(
        id=CODE_TOOL_ID,
        tool_key="bisheng_code_interpreter",
        type=6,
        extra=json.dumps({"type": "container"}),
    )
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=row))
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", AsyncMock(return_value=[]))

    await _bind(_session_with_tools([CODE_TOOL_ID]), str(tmp_path))

    bound_row = init_one.await_args.kwargs["tool"]
    container = bound_row.extra["config"]["container"]
    assert container["local_sync_path"] == str(tmp_path)
    assert container["keep_session"] is True
    assert "workspace_prefix" in container
    assert "file_list" not in bound_row.extra["config"].get("e2b", {})
    tool = ToolExecutor._init_preset_tool(bound_row, SimpleNamespace(extra=None))
    assert "skills/" in tool.description
    assert tool.executor.local_sync_path == str(tmp_path)
    assert row.extra == json.dumps({"type": "container"})


async def test_empty_tool_extra_falls_back_to_category_container(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Built-in-tool UI writes type.extra and NULLs the row; Linsight must still isolate."""
    row = GptsTools(
        id=CODE_TOOL_ID,
        tool_key="bisheng_code_interpreter",
        extra=None,
        type=CODE_TOOL_ID,
    )
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=row))
    monkeypatch.setattr(
        GptsToolsDao,
        "aget_one_tool_type",
        AsyncMock(return_value=SimpleNamespace(id=CODE_TOOL_ID, extra=json.dumps({"type": "container"}))),
    )
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", AsyncMock(return_value=[]))

    await _bind(_session_with_tools([CODE_TOOL_ID]), str(tmp_path))

    bound_row = init_one.await_args.kwargs["tool"]
    assert bound_row.extra["type"] == "container"
    assert "file_list" not in bound_row.extra["config"].get("e2b", {})
    assert bound_row.extra["config"]["container"]["local_sync_path"] == str(tmp_path)


async def test_tool_row_extra_wins_over_category(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """A non-empty tool row is exclusive, same as parse_preset_tool_params."""
    row = GptsTools(
        id=CODE_TOOL_ID,
        tool_key="bisheng_code_interpreter",
        extra=json.dumps({"type": "e2b"}),
        type=CODE_TOOL_ID,
    )
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=row))
    monkeypatch.setattr(
        GptsToolsDao,
        "aget_one_tool_type",
        AsyncMock(return_value=SimpleNamespace(id=CODE_TOOL_ID, extra=json.dumps({"type": "container"}))),
    )
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", AsyncMock(return_value=[]))

    await _bind(_session_with_tools([CODE_TOOL_ID]), str(tmp_path))

    bound_row = init_one.await_args.kwargs["tool"]
    assert bound_row.extra["type"] == "e2b"
    # E2B pre-scans its copy-in set using the tool-level configuration.
    assert "file_list" in bound_row.extra["config"]["e2b"]


@pytest.mark.parametrize("executor_type", ["local", "container", "e2b"])
@pytest.mark.parametrize("explicit", [False, True])
async def test_permission_denial_preserves_optional_tools(monkeypatch, tmp_path, explicit, executor_type):
    monkeypatch.setattr(
        GptsToolsDao,
        "aget_one_tool_type",
        AsyncMock(return_value=SimpleNamespace(id=6, tenant_id=7, extra={"type": executor_type})),
    )
    monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock(side_effect=PermissionError("denied")))
    other = object()

    async def by_key(tool_key):
        return _fake_code_tool_row() if tool_key == CODE_INTERPRETER_TOOL_KEY else None

    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", by_key)
    session = _session_with_tools([100, CODE_TOOL_ID] if explicit else [100])
    init_one = AsyncMock(return_value=other)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    assembly = await _assemble(session, str(tmp_path))
    # The optional tool binds either way; an explicitly selected interpreter is
    # reported as a failure (AC-40), an implicit one is skipped silently.
    assert assembly.tools == [other]
    assert [f["tool_key"] for f in assembly.failures] == (["bisheng_code_interpreter"] if explicit else [])
    assert _row_calls(init_one) == []


async def test_initialization_failure_is_reported_and_the_task_goes_on(monkeypatch, tmp_path):
    """F006 AC-40: a tool that fails to initialise is a failure entry, not a failed task."""
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", AsyncMock(side_effect=RuntimeError("sandbox unavailable")))
    assembly = await _assemble(_session_with_tools(), str(tmp_path))
    assert assembly.tools == []
    assert {f["tool_key"] for f in assembly.failures} == {"bisheng_code_interpreter", "100"}


@pytest.mark.parametrize("executor_type", ["local", None, ""])
@pytest.mark.parametrize("selected", [[], [CODE_TOOL_ID], [100, CODE_TOOL_ID]])
async def test_local_executor_binds_task_workspace(monkeypatch, tmp_path, executor_type, selected):
    from bisheng_langchain.gpts.tools.code_interpreter.local_executor import LocalExecutor

    extra = {"type": executor_type} if executor_type is not None else {}
    category = SimpleNamespace(id=6, tenant_id=7, extra=extra)
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=category))
    other = SimpleNamespace(name="other")

    async def init_one_impl(tool=None, tool_id=None, **kwargs):
        return ToolExecutor._init_preset_tool(tool, category) if tool is not None else other

    init_one = AsyncMock(side_effect=init_one_impl)
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    session = _session_with_tools()
    session.tools = [{"children": [{"id": tid} for tid in selected]}]

    tools = [t for t in await _bind(session, str(tmp_path)) if t is not other]

    assert len(_row_calls(init_one)) == 1
    assert len(tools) == 1
    assert isinstance(tools[0].executor, LocalExecutor)
    assert tools[0].executor.local_sync_path == str(tmp_path)
    assert tools[0].executor.workspace_prefix == "workspace/SV-1"
    assert _row_calls(init_one)[0].kwargs["tool"].extra["config"] == {
        "local": {"local_sync_path": str(tmp_path), "workspace_prefix": "workspace/SV-1", "keep_run_dir": True}
    }
    assert category.extra == extra
    assert _by_id_calls(init_one) == ([100] if 100 in selected else [])


async def test_local_workspace_binding_preserves_admin_options(monkeypatch, tmp_path):
    extra = {
        "type": "local",
        "config": {
            "local": {
                "local_sync_path": "/previous/task",
                "workspace_prefix": "workspace/previous",
                "timeout": 90,
            }
        },
    }
    row = GptsTools(id=CODE_TOOL_ID, type=6, tool_key="bisheng_code_interpreter", extra=json.dumps(extra))
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=row))
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)

    # Local execution uses the workspace directly, including large input files.
    def unexpected_scan(*args, **kwargs):
        pytest.fail("Local initialization should use the task directory directly")

    monkeypatch.setattr("bisheng.linsight.domain.services.workbench_impl.os.walk", unexpected_scan)

    await LinsightWorkbenchImpl._init_bisheng_code_tool([], str(tmp_path), 42, "current")

    assert init_one.await_args.kwargs["tool"].extra["config"] == {
        "local": {
            "local_sync_path": str(tmp_path),
            "workspace_prefix": "workspace/current",
            "keep_run_dir": True,
            "timeout": 90,
        }
    }
    assert json.loads(row.extra) == extra


async def test_unknown_executor_type_reports_configuration_error(monkeypatch, tmp_path):
    from bisheng.common.errcode.sandbox import SandboxConfigurationError

    monkeypatch.setattr(
        GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=SimpleNamespace(id=6, extra={"type": "unknown"}))
    )
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", AsyncMock(return_value=SimpleNamespace(name="other")))
    with pytest.raises(SandboxConfigurationError):
        await LinsightWorkbenchImpl._init_bisheng_code_tool([], str(tmp_path), 42, "SV-1")
    # F006 AC-40: through the assembly the configuration error is a failure entry.
    assembly = await _assemble(_session_with_tools(), str(tmp_path))
    assert [f["tool_key"] for f in assembly.failures] == ["bisheng_code_interpreter"]


async def test_lumicage_workspace_binding_uses_cloud_sandbox_options(monkeypatch, tmp_path):
    (tmp_path / "input.txt").write_text("hello", encoding="utf-8")
    extra = {
        "type": "lumicage",
        "config": {
            "lumicage": {
                "api_key": "lc-key",
                "domain": "",
            }
        },
    }
    row = GptsTools(id=CODE_TOOL_ID, type=6, tool_key="bisheng_code_interpreter", extra=json.dumps(extra))
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=row))
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)

    await LinsightWorkbenchImpl._init_bisheng_code_tool([], str(tmp_path), 42, "current")

    cfg = init_one.await_args.kwargs["tool"].extra["config"]["lumicage"]
    assert cfg["api_key"] == "lc-key"
    assert cfg["keep_sandbox"] is True
    assert cfg["local_sync_path"] == str(tmp_path)
    assert cfg["workspace_prefix"] == "workspace/current"
    assert [entry.path for entry in cfg["file_list"]] == ["input.txt"]


async def test_missing_interpreter_keeps_optional_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", AsyncMock(return_value=None))
    other = object()
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", AsyncMock(return_value=other))
    assert await _bind(_session_with_tools(), str(tmp_path)) == [other]


def test_task_metadata_uses_host_runner_credentials(monkeypatch, tmp_path):
    from bisheng.common.services.config_service import settings
    from bisheng.core.config.settings import SandboxConf

    monkeypatch.setattr(
        "bisheng.tool.domain.services.executor.settings",
        SimpleNamespace(
            sandbox_conf=SandboxConf(endpoints=["http://trusted:8080"], token="host-only"),
            get_minio_conf=settings.get_minio_conf,
        ),
    )
    monkeypatch.setattr(
        "bisheng_langchain.gpts.tools.code_interpreter.factory.load_sandbox_conf",
        lambda: SandboxConf(endpoints=["http://trusted:8080"], token="host-only"),
    )
    row = GptsTools(
        tool_key="bisheng_code_interpreter",
        extra={
            "type": "container",
            "config": {
                "container": {
                    "local_sync_path": str(tmp_path),
                    "endpoints": ["http://untrusted:8080"],
                    "token": "task-value",
                }
            },
        },
    )
    tool = ToolExecutor._init_preset_tool(row, SimpleNamespace(extra=None))
    assert tool.executor.endpoints == ["http://trusted:8080"]
    assert tool.executor.token == "host-only"


async def test_image_view_config_row_is_not_initialized(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """A saved Image View selection is skipped. Loading it as a tool aborts the task."""
    image_view_id = 39

    async def by_key(tool_key: str):
        if tool_key == "image_view":
            return SimpleNamespace(id=image_view_id, tool_key="image_view")
        return _fake_code_tool_row()

    monkeypatch.setattr(GptsToolsDao, "aget_tool_by_tool_key", by_key)
    init_one = AsyncMock(return_value=object())
    monkeypatch.setattr(ToolExecutor, "init_by_tool_id", init_one)
    init_many = AsyncMock(return_value=[object()])
    monkeypatch.setattr(ToolExecutor, "init_by_tool_ids", init_many)

    tools = await _bind(_session_with_tools([100, image_view_id]), str(tmp_path))

    assert len(_row_calls(init_one)) == 1
    assert _by_id_calls(init_one) == [100]
    assert len(tools) == 2
