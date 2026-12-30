"""The one assistant graph execution path for applications and workflow nodes."""

import asyncio
import hashlib
import inspect
import json
from dataclasses import asdict, dataclass, replace
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, messages_from_dict
from loguru import logger

from bisheng.assistant.domain.schemas.runtime import AssistantFile
from bisheng.assistant.domain.services.artifact_service import ArtifactService
from bisheng.assistant.domain.services.attachment_service import AttachmentService
from bisheng.assistant.domain.services.executor_bridge import (
    NO_EXECUTOR_NOTICE,
    AssistantCodeTool,
    ExecutorBridge,
    bind_assistant_executor,
)
from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.linsight.application.assistant_skills import AssistantSkillsPort
from bisheng.linsight.domain.services.agent_factory import create_assistant_agent
from bisheng.tool.domain.services.mcp_turn import McpPause


@dataclass
class AssistantRuntimeResult:
    messages: list
    files: list[AssistantFile]
    warnings: list[str]
    workspace_id: str
    workflow_deliverables: str = ""


class AssistantRuntimeService:
    def __init__(self, *, workspace=None, skills=None):
        self.workspace = workspace or WorkspaceService()
        self.skills = skills or AssistantSkillsPort()

    async def execute(
        self,
        *,
        context,
        model,
        tools,
        system_prompt,
        messages,
        bindings=(),
        input_files=(),
        upstream_files=(),
        supports_vision=False,
        context_window=None,
        callbacks=None,
        batch_key="default",
        code_executor_loader=None,
        on_chunk=None,
        mcp_continuation=None,
        image_run_id=None,
    ):
        snapshots = (
            await self.skills.resolve_bindings(bindings, source_tenant_id=context.source_tenant_id) if bindings else []
        )
        run = await self.workspace.begin(context, batch_key=batch_key)
        logger.info(
            "assistant_runtime_begin tenant_id={} source={} app_id={} node_id={} chat_id={} workspace_id={} run_id={} epoch={} batch={} model_id={} skills={}",
            context.execution_tenant_id,
            context.source_channel,
            context.app_id,
            context.node_id,
            context.chat_id,
            run.workspace_id,
            run.run_id,
            run.epoch,
            batch_key,
            getattr(model, "model_id", None),
            [{"id": item.skill_id, "hash": item.content_hash} for item in snapshots],
        )
        backend = None
        heartbeat = asyncio.create_task(self._heartbeat(run))
        graph_task = None
        warnings = []
        outcome, delivered = "failed", 0
        try:
            backend = await self.workspace.backend(run)
            original_run = replace(run, run_id=image_run_id) if image_run_id else run
            if mcp_continuation:
                saved, answers = mcp_continuation
                restored = await asyncio.to_thread(self._restore_mcp_turn, backend, saved, answers)
                # Preserve the operation scope without reusing the old workspace lease.
                original_run = replace(run, run_id=saved["run_id"])
                messages, input_files, upstream_files = (), (), ()
            await self.skills.materialize_bindings(snapshots, backend)
            if snapshots:
                await self._runtime_log(
                    "assistant_skills",
                    json.dumps(
                        [{"skill_id": item.skill_id, "name": item.display_name} for item in snapshots],
                        ensure_ascii=False,
                    ),
                    callbacks,
                )
            bound_tools = list(tools)
            auto_bound = False
            if snapshots and not any(item.name == "bisheng_code_interpreter" for item in bound_tools):
                code_tool = await code_executor_loader() if code_executor_loader else None
                if code_tool is not None:
                    bound_tools.append(code_tool)
                    auto_bound = True
                else:
                    warnings.append(NO_EXECUTOR_NOTICE)
                    bound_tools.append(AssistantCodeTool(executor=None, bridge=ExecutorBridge(backend)))
            bound_tools = [
                bind_assistant_executor(item, backend)
                if item.name == "bisheng_code_interpreter" and not isinstance(item, AssistantCodeTool)
                else item
                for item in bound_tools
            ]
            if auto_bound:
                await self._runtime_log("assistant_runtime", "已自动绑定代码执行器。", callbacks)
            has_attachments = (
                input_files
                or upstream_files
                or any(
                    isinstance(item, HumanMessage)
                    and isinstance(item.content, list)
                    and any(isinstance(block, dict) and block.get("type") == "image_url" for block in item.content)
                    for item in messages
                )
            )
            attachment_service = AttachmentService(
                backend,
                maximum_bytes=await AttachmentService.current_maximum_bytes() if has_attachments else 50 * 1024 * 1024,
            )
            inputs, embedded_files = await self._image_inputs(messages, attachment_service, supports_vision)
            from bisheng.tool.domain.services.image_runtime import is_image_tool

            image_enabled = any(is_image_tool(tool) for tool in bound_tools)
            upstream = []
            for source in upstream_files:
                from pathlib import Path

                from bisheng.core.cache.utils import async_file_download

                name = source.get("file_name") if isinstance(source, dict) else ""
                try:
                    reference = (
                        source
                        if isinstance(source, str)
                        else source.get("file_url") or source.get("file_path") or source.get("filepath")
                    )
                    if image_enabled and context.source_channel.startswith("workflow_"):
                        from bisheng.core.storage.minio.signed_reference import verify_signed_reference

                        verify_signed_reference(reference, await get_minio_storage())
                    path, downloaded_name = await async_file_download(reference)
                    data = await asyncio.to_thread(Path(path).read_bytes)
                    if (
                        isinstance(source, dict)
                        and source.get("content_hash")
                        and (hashlib.sha256(data).hexdigest() != source["content_hash"])
                    ):
                        raise ValueError("Upstream file version changed")
                    upstream.append(
                        await asyncio.to_thread(attachment_service.add_bytes, name or downloaded_name, data)
                    )
                except Exception as exc:
                    logger.warning("assistant upstream input unavailable error={}", type(exc).__name__)
                    warnings.append(f"{name or 'input'} 文件无法读取，已跳过")
            originals = await asyncio.to_thread(self._input_files, input_files, backend, attachment_service)
            files = [*originals, *upstream, *embedded_files]
            missing = len(upstream) != len(upstream_files)
            if mcp_continuation:
                inputs, files, missing = restored, saved["files"], saved["missing"]
            image_session = None
            if context.mode != "ephemeral":
                from bisheng.assistant.domain.services.image_files import assistant_session

                if image_enabled:
                    text = next((message.text for message in reversed(inputs) if isinstance(message, HumanMessage)), "")
                    image_session = assistant_session(
                        original_run,
                        backend,
                        context.subject.compatibility_user_id,
                        files,
                        text,
                        missing=missing,
                    )
                    bound_tools = [image_session.bind(tool) for tool in bound_tools]
            if files and not mcp_continuation:
                view = await attachment_service.read(
                    files,
                    user_id=context.subject.compatibility_user_id,
                    supports_vision=supports_vision,
                    has_code_interpreter=any(item.name == "bisheng_code_interpreter" for item in bound_tools),
                )
                warnings.extend(view.warnings)
                extra = "\n\n".join(filter(None, [view.listing, view.file_context]))
                # OpenAI image blocks were already placed in their original
                # position. Browser attachments are appended to the latest input.
                embedded_urls = {
                    block["image_url"]["url"]
                    for message in inputs
                    if isinstance(message.content, list)
                    for block in message.content
                    if isinstance(block, dict) and block.get("type") == "image_url"
                }
                images = [image for image in view.images if image not in embedded_urls]
                if inputs and (extra or images):
                    last = inputs[-1]
                    blocks = (
                        [{"type": "text", "text": last.content}]
                        if isinstance(last.content, str)
                        else list(last.content)
                    )
                    if extra:
                        blocks.append({"type": "text", "text": extra})
                    blocks.extend({"type": "image_url", "image_url": {"url": item}} for item in images)
                    inputs[-1] = last.model_copy(update={"content": blocks})
            if warnings:
                await self._warning_logs(warnings, callbacks)
            graph = await create_assistant_agent(
                model=model,
                tools=bound_tools,
                backend=backend,
                system_prompt=system_prompt,
                context_window=context_window,
                skills=snapshots,
                supports_vision=supports_vision,
            )

            async def invoke():
                if on_chunk is None:
                    return await graph.ainvoke({"messages": inputs}, config={"callbacks": callbacks or []})
                final = None
                async for mode, event in graph.astream(
                    {"messages": inputs}, config={"callbacks": callbacks or []}, stream_mode=["messages", "values"]
                ):
                    if mode == "values":
                        final = event
                    elif isinstance(event[0], AIMessage) and event[1].get("langgraph_node") == "model":
                        await on_chunk(event[0])
                return final

            graph_task = asyncio.create_task(invoke())
            done, _ = await asyncio.wait((graph_task, heartbeat), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                await heartbeat
            result = await graph_task
            selected = ArtifactService.select(list(backend.writes.values()), backend.baseline)
            selected_paths = {item.relative_path for item in selected}
            if image_session:
                # A restored result can already match the workspace baseline.
                for image in image_session.results:
                    path = "output/" + image["file_name"]
                    if path not in backend.writes or backend.writes[path].content_hash != image["content_hash"]:
                        from bisheng.tool.domain.services.image_runtime import ImageGenerationError

                        raise ImageGenerationError("成图不完整或已更改，请核对已保存结果。")
                    selected_paths.add(path)
            published = await self.workspace.publish(run, backend)
            deliveries = (
                [item for item in published if item.relative_path in selected_paths]
                if context.mode != "ephemeral"
                else []
            )
            artifacts = [
                AssistantFile(
                    file_id=item.id,
                    file_name=item.filename,
                    file_url=f"/api/v2/workflow/{context.app_id}/files/{item.id}"
                    if context.source_channel == "workflow_openapi"
                    else f"/api/v1/assistant/runtime/files/{item.id}",
                    content_hash=item.content_hash,
                    size=item.size,
                    warning=item.warning,
                )
                for item in deliveries
            ]
            workflow_deliverables = ""
            if deliveries and context.source_channel.startswith("workflow_"):
                # Only the workflow output variable carries these download capabilities.
                storage = await get_minio_storage()
                lines = []
                for item in deliveries:
                    url = await storage.get_share_link(item.object_key, clear_host=False, expire_days=7)
                    lines.append(f"{item.filename} {url}")
                workflow_deliverables = "\n".join(lines)
            final_messages = list(result["messages"])
            outcome, delivered = "completed", len(artifacts)
            return AssistantRuntimeResult(
                final_messages, artifacts, warnings, run.workspace_id, workflow_deliverables=workflow_deliverables
            )
        except McpPause as pause:
            # Only the encrypted workflow checkpoint can hold this continuation.
            pause.assistant.update(
                workspace_id=run.workspace_id,
                run_id=original_run.run_id,
                batch=run.batch_key,
                baseline=backend.baseline,
                files=files,
                missing=missing,
                writes=[asdict(item) for item in backend.writes.values()],
            )
            outcome = "waiting"
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            heartbeat.cancel()
            if graph_task is not None and not graph_task.done():
                graph_task.cancel()
            settled = await asyncio.gather(
                *(task for task in (heartbeat, graph_task) if task is not None), return_exceptions=True
            )
            for result in settled:
                if isinstance(result, BaseException) and not isinstance(result, (asyncio.CancelledError, McpPause)):
                    logger.opt(exception=result).warning("assistant runtime task failed during finalization")
            try:
                if context.mode == "ephemeral":
                    await self.workspace.close(run.workspace_id)
                else:
                    await self.workspace.finish(run)
            except BaseException:
                outcome = "cleanup_failed"
                raise
            finally:
                if backend is not None:
                    backend.cleanup()
                logger.info(
                    "assistant_runtime_end workspace_id={} run_id={} epoch={} outcome={} deliverable_count={} warning_count={}",
                    run.workspace_id,
                    run.run_id,
                    run.epoch,
                    outcome,
                    delivered,
                    len(warnings),
                )

    @staticmethod
    def _restore_mcp_turn(backend, saved, answers):
        from bisheng.common.errcode.tool import McpOAuthError

        if (
            saved["workspace_id"] != backend.run.workspace_id
            or saved["batch"] != backend.run.batch_key
            or saved["baseline"] != backend.baseline
            or set(answers) != set(saved["waits"].values())
        ):
            raise McpOAuthError("stale")
        messages = messages_from_dict(saved["messages"])
        waits = dict(saved["waits"])
        for message in messages:
            if isinstance(message, ToolMessage) and message.id in waits:
                message.content = answers[waits.pop(message.id)]
        if waits:
            raise McpOAuthError("stale")
        # Immutable writes are still private until the resumed run publishes.
        for item in saved["writes"]:
            if not item["object_key"].startswith(backend.workspace_prefix + "/runs/"):
                raise McpOAuthError("stale")
            content = backend.store.get(item["object_key"])
            if content is None or hashlib.sha256(content).hexdigest() != item["content_hash"]:
                raise McpOAuthError("stale")
            backend.put_file(item["relative_path"], content, role=item["role"], trusted=True)
        return messages

    async def _heartbeat(self, run):
        while True:
            await asyncio.sleep(30)
            await self.workspace.renew(run)

    @staticmethod
    def _input_files(requested, backend, attachment_service=None):
        from pathlib import PurePosixPath

        from bisheng.common.errcode.assistant import AssistantAttachmentInvalidError
        from bisheng.tool.domain.services.image_runtime import image_filename

        records = {**backend.committed, **backend.writes}
        result = []
        for value in requested:
            identifier = value if isinstance(value, str) else value.get("file_id")
            expected_hash = value.get("content_hash") if isinstance(value, dict) else None
            if not isinstance(identifier, str) or not identifier:
                raise AssistantAttachmentInvalidError()
            output = next(
                (
                    path
                    for path, row in backend.committed.items()
                    if row.role == "output" and image_filename(path) and row.id == identifier
                ),
                None,
            )
            if output and attachment_service:
                from hashlib import sha256

                if expected_hash and expected_hash != backend.committed[output].content_hash:
                    raise AssistantAttachmentInvalidError()
                raw = backend._materialize(output)
                if not raw or sha256(raw).hexdigest() != backend.committed[output].content_hash:
                    raise AssistantAttachmentInvalidError()
                result.append(attachment_service.add_bytes(PurePosixPath(output).name, raw))
                continue
            found = next(
                (
                    (path, row)
                    for path, row in records.items()
                    if row.role == "input"
                    and path.startswith("uploads/")
                    and identifier in {getattr(row, "id", None), path.split("/")[1]}
                ),
                None,
            )
            if found is None:
                raise AssistantAttachmentInvalidError()
            path, row = found
            if expected_hash and expected_hash != row.content_hash:
                raise AssistantAttachmentInvalidError()
            result.append(
                {"file_id": path.split("/")[1], "file_name": PurePosixPath(path).name, "workspace_path": path}
            )
        return result

    @staticmethod
    async def _image_inputs(messages, attachment_service, supports_vision):
        inputs, files = [], []
        current = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
        for message in messages:
            if not isinstance(message, HumanMessage) or isinstance(message.content, str):
                inputs.append(message)
                continue
            blocks = []
            for block in message.content:
                text, added = await attachment_service.openai_content([block])
                # Older vision messages are context, not a new selection of originals.
                if message is current:
                    files.extend(added)
                if added and supports_vision is True:
                    file = added[0]
                    data = attachment_service.backend._materialize(file["workspace_path"])
                    import base64
                    import mimetypes

                    mime = mimetypes.guess_type(file["file_name"])[0] or "image/png"
                    blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"},
                        }
                    )
                elif text:
                    blocks.append({"type": "text", "text": text})
            inputs.append(message.model_copy(update={"content": blocks}))
        return inputs, files

    @staticmethod
    async def _warning_logs(warnings, callbacks):
        for warning in warnings:
            await AssistantRuntimeService._runtime_log("assistant_runtime", warning, callbacks)

    @staticmethod
    async def _runtime_log(name, output, callbacks):
        for callback in getattr(callbacks, "handlers", callbacks) or []:
            try:
                run_id = uuid4()
                started = callback.on_tool_start({"name": name}, input_str="", run_id=run_id)
                if inspect.isawaitable(started):
                    await started
                ended = callback.on_tool_end(output=output, name=name, run_id=run_id)
                if inspect.isawaitable(ended):
                    await ended
            except Exception:
                # Diagnostic callbacks must never abort the application turn.
                logger.exception("assistant runtime diagnostic callback failed")
