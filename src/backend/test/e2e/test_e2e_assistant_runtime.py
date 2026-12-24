"""Opt-in live assistant acceptance; requires a dedicated tenant and prefixed apps.

Set ASSISTANT_E2E_PROFILE to a private JSON profile described in the feature's
validation/main-flow.md. Credentials are read from files, never printed.
The suite closes owned contexts/sessions and restores the test app's publication status.
"""

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from test.e2e.helpers.api import assert_resp_200, assert_resp_error
from test.e2e.helpers.auth import auth_headers

pytestmark = pytest.mark.skipif(
    not os.environ.get("ASSISTANT_E2E_PROFILE"), reason="live environment deferred; ASSISTANT_E2E_PROFILE is required"
)
PREFIX = "e2e-assistant-"


@pytest.fixture
def model_turn_pause():
    async def pause():
        import asyncio

        # Keep live model diagnostics infrequent even when the suite runs quickly.
        await asyncio.sleep(60)

    return pause


@pytest_asyncio.fixture(scope="class", loop_scope="class")
async def live():
    profile = json.loads(Path(os.environ["ASSISTANT_E2E_PROFILE"]).read_text())
    assert type(profile["tenant_id"]) is int and profile["tenant_id"] > 1
    origin = profile["base_urls"][0].rstrip("/")
    headers = {
        role: {**auth_headers(Path(path).read_text().strip()), "X-Management-Tenant": str(profile["tenant_id"])}
        for role, path in profile["token_files"].items()
    }
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        PREFIX
        + hashlib.sha256(f"{origin}:{profile['tenant_id']}:{profile['assistant_id']}".encode()).hexdigest()[:20]
        + ".json"
    )
    async with httpx.AsyncClient(timeout=180) as client:
        info = assert_resp_200(
            await client.get(f"{origin}/api/v1/assistant/info/{profile['assistant_id']}", headers=headers["owner"])
        )
        assert info["name"].startswith(PREFIX), "Only explicitly prefixed test applications may be used"
        owned = json.loads(journal.read_text()) if journal.exists() else []

        async def cleanup():
            remaining = []
            for identifier in owned:
                response = await client.delete(
                    f"{origin}/api/v1/assistant/runtime/contexts/{identifier}", headers=headers["owner"]
                )
                body = response.json()
                if body.get("status_code") not in (200, 10427):
                    remaining.append(identifier)
            owned[:] = remaining
            journal.write_text(json.dumps(owned))
            assert not remaining, "A previous owned debug context still needs cleanup"

        await cleanup()

        async def context(*, workflow_id=None, node_id=None):
            body = (
                {"workflow_id": workflow_id, "node_id": node_id, "debug": True}
                if workflow_id
                else {"assistant_id": profile["assistant_id"], "debug": True}
            )
            receipt = assert_resp_200(
                await client.post(f"{origin}/api/v1/assistant/runtime/contexts", json=body, headers=headers["owner"])
            )
            owned.append(receipt["context_id"])
            journal.write_text(json.dumps(owned))
            status = assert_resp_200(
                await client.get(
                    f"{origin}/api/v1/assistant/runtime/contexts/{receipt['context_id']}", headers=headers["owner"]
                )
            )
            assert status["state"] == "open"
            return receipt["context_id"]

        yield profile, client, origin, headers, context
        await cleanup()


@pytest_asyncio.fixture(loop_scope="class")
async def consumer_session(live):
    profile, client, origin, headers, _ = live
    if "consumer" not in headers:
        pytest.skip("a consumer token is required for the published-app permission pair")
    info_url = f"{origin}/api/v1/assistant/info/{profile['assistant_id']}"
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        PREFIX + hashlib.sha256(f"{origin}:{profile['assistant_id']}:consumer".encode()).hexdigest()[:20] + ".json"
    )

    async def cleanup(state):
        for chat_id in state["chats"]:
            assert_resp_200(await client.delete(f"{origin}/api/v1/chat/{chat_id}", headers=headers["consumer"]))
            assert (
                assert_resp_200(
                    await client.get(
                        f"{origin}/api/v1/chat/info", params={"chat_id": chat_id}, headers=headers["consumer"]
                    )
                )
                is None
            )
        for identifier in state.get("contexts", []):
            response = await client.delete(
                f"{origin}/api/v1/assistant/runtime/contexts/{identifier}", headers=headers["consumer"]
            )
            assert response.json()["status_code"] in (200, 10427)
        assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/status",
                json={"id": profile["assistant_id"], "status": state["status"]},
                headers=headers["owner"],
            )
        )
        assert assert_resp_200(await client.get(info_url, headers=headers["owner"]))["status"] == state["status"]
        journal.unlink()

    if journal.exists():
        await cleanup(json.loads(journal.read_text()))
    before = assert_resp_200(await client.get(info_url, headers=headers["owner"]))
    chat_id = uuid4().hex
    state = {"status": before["status"], "chats": [chat_id], "contexts": []}
    journal.write_text(json.dumps(state))
    try:
        assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/status",
                json={"id": profile["assistant_id"], "status": 2},
                headers=headers["owner"],
            )
        )
        assert assert_resp_200(await client.get(info_url, headers=headers["consumer"]))["status"] == 2
        receipt = assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts",
                json={"assistant_id": profile["assistant_id"], "debug": False, "chat_id": chat_id},
                headers=headers["consumer"],
            )
        )
        state["contexts"].append(receipt["context_id"])
        journal.write_text(json.dumps(state))
        yield chat_id, receipt["context_id"]
    finally:
        await cleanup(state)


@pytest_asyncio.fixture(loop_scope="class")
async def workflow(live):
    profile, client, origin, headers, _ = live
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        PREFIX + hashlib.sha256(f"{origin}:{profile['tenant_id']}:workflow".encode()).hexdigest()[:20] + ".json"
    )

    async def cleanup():
        if not journal.exists():
            return
        state = json.loads(journal.read_text())
        if state.get("context_id"):
            response = await client.delete(
                f"{origin}/api/v1/assistant/runtime/contexts/{state['context_id']}", headers=headers["owner"]
            )
            assert response.json()["status_code"] in (200, 10427)
        response = await client.get(f"{origin}/api/v1/flows/{state['flow_id']}", headers=headers["owner"])
        if response.json()["status_code"] != 404:
            assert assert_resp_200(response)["name"].startswith(PREFIX)
            assert_resp_200(await client.delete(f"{origin}/api/v1/flows/{state['flow_id']}", headers=headers["owner"]))
        assert_resp_error(await client.get(f"{origin}/api/v1/flows/{state['flow_id']}", headers=headers["owner"]), 404)
        journal.unlink()

    await cleanup()

    async def create(graph):
        response = await client.post(
            f"{origin}/api/v1/workflow/create",
            headers=headers["owner"],
            json={"name": PREFIX + "worker-" + uuid4().hex[:8], "data": graph},
        )
        assert response.status_code == 201 and response.json()["status_code"] == 200
        flow_id = response.json()["data"]["id"]
        state = {"flow_id": flow_id}
        journal.write_text(json.dumps(state))
        saved = assert_resp_200(await client.get(f"{origin}/api/v1/flows/{flow_id}", headers=headers["owner"]))
        assert saved["name"].startswith(PREFIX)
        receipt = assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts",
                headers=headers["owner"],
                json={"workflow_id": flow_id, "node_id": "agent_e2e", "debug": True},
            )
        )
        state["context_id"] = receipt["context_id"]
        journal.write_text(json.dumps(state))
        return flow_id, receipt["context_id"], saved["data"]

    try:
        yield create
    finally:
        await cleanup()


@pytest.mark.asyncio(loop_scope="class")
class TestAssistantRuntime:
    async def test_retained_hidden_model_matches_collaborative_policy(self, live):
        """AC-49, AC-50, AC-52: a collaborator retains the configured hidden model."""
        profile, client, origin, headers, _ = live
        params = {"assistant_id": profile["assistant_id"]}
        owner = assert_resp_200(
            await client.get(f"{origin}/api/v1/assistant/runtime/models", params=params, headers=headers["owner"])
        )
        collaborator = assert_resp_200(
            await client.get(
                f"{origin}/api/v1/assistant/runtime/models", params=params, headers=headers["collaborator"]
            )
        )
        selected = str(profile["hidden_model_id"])
        assert selected in {row["id"] for row in owner["candidates"]}
        assert selected not in {row["id"] for row in collaborator["candidates"]}
        assert collaborator["current"]["id"] == selected
        assert collaborator["current"]["valid"] and not collaborator["current"]["visible"]

    async def test_collaborator_saves_retained_hidden_model(self, live):
        """AC-49, AC-52: saving the configured hidden model keeps its ID and temperature."""
        profile, client, origin, headers, _ = live
        url = f"{origin}/api/v1/assistant/info/{profile['assistant_id']}"
        before = assert_resp_200(await client.get(url, headers=headers["collaborator"]))
        payload = {
            key: before[key]
            for key in (
                "id",
                "desc",
                "prompt",
                "guide_word",
                "guide_question",
                "model_name",
                "temperature",
                "max_token",
            )
        }
        assert str(payload["model_name"]) == str(profile["hidden_model_id"])
        assert_resp_200(await client.put(f"{origin}/api/v1/assistant", json=payload, headers=headers["collaborator"]))
        after = assert_resp_200(await client.get(url, headers=headers["owner"]))
        assert after["model_name"] == before["model_name"] and after["temperature"] == before["temperature"]

    async def test_consumer_without_models_cannot_edit_or_debug(self, live):
        """AC-52, AC-56: app visibility does not grant configuration or debugger access."""
        profile, client, origin, headers, _ = live
        if "consumer" not in headers:
            pytest.skip("a consumer token is required for the no-model permission pair")
        config = assert_resp_200(await client.get(f"{origin}/api/v1/llm/workbench", headers=headers["consumer"]))
        assert not config["data"]["models"]
        info = assert_resp_200(
            await client.get(f"{origin}/api/v1/assistant/info/{profile['assistant_id']}", headers=headers["consumer"])
        )
        assert info["id"] == profile["assistant_id"]
        denied = await client.put(
            f"{origin}/api/v1/assistant",
            json={"id": info["id"], "model_name": info["model_name"], "temperature": info["temperature"]},
            headers=headers["consumer"],
        )
        assert_resp_error(denied, 403)
        denied = await client.post(
            f"{origin}/api/v1/assistant/runtime/contexts",
            json={"assistant_id": profile["assistant_id"], "debug": True},
            headers=headers["consumer"],
        )
        assert_resp_error(denied, 403)

    async def test_debug_upload_range_and_cross_node_authorization(self, live):
        """AC-40, AC-42, AC-44, AC-56: owned bytes survive node changes; peers are refused."""
        profile, client, origin, headers, create_context = live
        identifier = await create_context()
        uploaded = assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/attachments",
                files={"file": (PREFIX + "original.txt", b"original bytes", "text/plain")},
                headers=headers["owner"],
            )
        )
        metadata = assert_resp_200(
            await client.get(origin + uploaded["file_url"] + "/metadata", headers=headers["owner"])
        )
        assert metadata["content_hash"] == hashlib.sha256(b"original bytes").hexdigest()
        allowed = await client.get(origin + uploaded["file_url"], headers={**headers["owner"], "Range": "bytes=0-7"})
        assert allowed.status_code == 206 and allowed.content == b"original"
        assert allowed.headers["content-range"] == "bytes 0-7/14"
        denied = await client.get(origin + uploaded["file_url"] + "/metadata", headers=headers["collaborator"])
        assert_resp_error(denied, 10427)
        if len(profile["base_urls"]) < 2:
            pytest.skip("cross-node proof requires two service addresses without a shared local volume")
        second = profile["base_urls"][1].rstrip("/")
        assert second != origin
        content = await client.get(second + uploaded["file_url"], headers=headers["owner"])
        assert content.status_code == 200 and content.content == b"original bytes"

    async def test_debug_close_revokes_files_and_isolates_windows(self, live):
        """AC-44, AC-56: another editor cannot close a window; owner close revokes its bytes."""
        _, client, origin, headers, create_context = live
        first, second = await create_context(), await create_context()
        files = []
        for identifier, content in [(first, b"first window"), (second, b"second window")]:
            files.append(
                assert_resp_200(
                    await client.post(
                        f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/attachments",
                        files={"file": (PREFIX + "same-name.txt", content, "text/plain")},
                        headers=headers["owner"],
                    )
                )
            )
        assert files[0]["file_id"] != files[1]["file_id"]
        denied = await client.delete(
            f"{origin}/api/v1/assistant/runtime/contexts/{first}", headers=headers["collaborator"]
        )
        assert_resp_error(denied, 10427)
        assert_resp_200(
            await client.delete(f"{origin}/api/v1/assistant/runtime/contexts/{first}", headers=headers["owner"])
        )
        for path in [files[0]["file_url"], files[0]["file_url"] + "/metadata"]:
            assert_resp_error(await client.get(origin + path, headers=headers["owner"]), 10427)
        content = await client.get(origin + files[1]["file_url"], headers=headers["owner"])
        assert content.status_code == 200 and content.content == b"second window"

    async def test_debug_lost_heartbeat_expires_files(self, live, record_property):
        """AC-45: a lost debugger heartbeat revokes bytes across nodes after the lease and sweep window."""
        import asyncio

        profile, client, origin, headers, create_context = live
        identifier = await create_context()
        file = assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/attachments",
                files={"file": (PREFIX + "lost-heartbeat.txt", b"heartbeat expiry fixture", "text/plain")},
                headers=headers["owner"],
            )
        )
        content = await client.get(origin + file["file_url"], headers=headers["owner"])
        assert content.status_code == 200 and content.content == b"heartbeat expiry fixture"
        started = asyncio.get_running_loop().time()
        # No heartbeat or file reads during the 120-second lease plus minute sweep.
        await asyncio.sleep(190)
        nodes = list(dict.fromkeys([*profile["base_urls"], profile.get("api_probe_base_url", origin)]))
        for node in nodes:
            for suffix in ("", "/metadata"):
                assert_resp_error(
                    await client.get(node.rstrip("/") + file["file_url"] + suffix, headers=headers["owner"]), 10427
                )
        record_property(
            "heartbeat_expiry",
            json.dumps(
                {
                    "context_id": identifier,
                    "file": file,
                    "elapsed_seconds": asyncio.get_running_loop().time() - started,
                    "nodes": nodes,
                    "denied_code": 10427,
                }
            ),
        )

    async def test_upload_racing_cross_node_close_cannot_publish_accessible_bytes(self, live):
        """AC-42, AC-44, AC-65: an upload racing close never leaves a readable file."""
        import asyncio

        profile, client, origin, headers, create_context = live
        if len(profile["base_urls"]) < 2:
            pytest.skip("the upload/close race requires two service addresses")
        second = profile["base_urls"][1].rstrip("/")
        identifier = await create_context()
        upload, closed = await asyncio.gather(
            client.post(
                f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/attachments",
                files={"file": (PREFIX + "close-race.txt", b"race fixture\n" * 8192, "text/plain")},
                headers=headers["owner"],
            ),
            client.delete(f"{second}/api/v1/assistant/runtime/contexts/{identifier}", headers=headers["owner"]),
        )
        assert_resp_200(closed)
        if upload.json()["status_code"] == 200:
            file = assert_resp_200(upload)
            for node in (origin, second):
                assert_resp_error(await client.get(node + file["file_url"], headers=headers["owner"]), 10427)
        else:
            assert_resp_error(upload, 10427)
        assert_resp_error(
            await client.get(f"{second}/api/v1/assistant/runtime/contexts/{identifier}", headers=headers["owner"]),
            10427,
        )

    async def test_real_model_delivers_and_overwrites_stable_file(self, live, record_property, model_turn_pause):
        """AC-01, AC-35, AC-38, AC-41: verify bytes and stable IDs across real graph turns."""
        import asyncio

        import websockets

        profile, client, origin, headers, create_context = live
        identifier = await create_context()
        filename = PREFIX + uuid4().hex[:8] + ".txt"
        uri = (
            origin.replace("https://", "wss://").replace("http://", "ws://")
            + f"/api/v1/assistant/chat/{profile['assistant_id']}"
        )
        previous = None
        heartbeat_count = 0

        async def heartbeat():
            nonlocal heartbeat_count
            while True:
                await asyncio.sleep(30)
                assert_resp_200(
                    await client.post(
                        f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/heartbeat", headers=headers["owner"]
                    )
                )
                heartbeat_count += 1

        async with (
            asyncio.TaskGroup() as tasks,
            websockets.connect(uri, additional_headers=headers["owner"], proxy=None, open_timeout=30) as socket,
        ):
            renewal = tasks.create_task(heartbeat())
            for text in ("FIRST_CONTENT", "SECOND_CONTENT"):
                prompt = (
                    f"Use the file tools to write output/{filename} containing exactly {text}. Return the actual file."
                )
                if profile.get("require_executor"):
                    prompt = f"Call bisheng_code_interpreter to write output/{filename} containing exactly {text}. Return the actual file."
                await model_turn_pause()
                await socket.send(
                    json.dumps(
                        {
                            "flow_id": profile["assistant_id"],
                            "chat_id": "",
                            "chatHistory": [],
                            "inputs": {"input": prompt, "context_id": identifier, "files": []},
                        }
                    )
                )
                frames, files = [], []
                async with asyncio.timeout(180):
                    while True:
                        frame = json.loads(await socket.recv())
                        frames.append(frame)
                        assert frame.get("category") != "error", frame.get("message")
                        files.extend(frame.get("files") or [])
                        if frame.get("type") == "close":
                            break
                result = next(file for file in files if file["file_name"] == filename)
                content = await client.get(origin + result["file_url"], headers=headers["owner"])
                assert content.status_code == 200 and content.content.decode().strip() == text
                assert hashlib.sha256(content.content).hexdigest() == result["content_hash"]
                if previous is not None:
                    assert (
                        previous["file_id"] == result["file_id"] and previous["content_hash"] != result["content_hash"]
                    )
                    assert (
                        await client.get(origin + previous["file_url"], headers=headers["owner"])
                    ).content == content.content
                if profile.get("require_executor"):
                    assert any(
                        frame.get("category") == "tool" and "bisheng_code_interpreter" in json.dumps(frame)
                        for frame in frames
                    )
                record_property(text, json.dumps({**result, "frame_count": len(frames)}))
                previous = result
            renewal.cancel()
        record_property("debug_heartbeat_count", heartbeat_count)

    async def test_real_graph_uses_original_word_and_ppt_skills(self, live, model_turn_pause, record_property):
        """AC-21/22/23/24/30/34/39: original configured skills create real Office files."""
        import ast
        import asyncio
        import io
        import zipfile

        import websockets

        profile, client, origin, headers, create_context = live
        skill_ids = profile.get("office_skill_ids")
        if not skill_ids or len(skill_ids) != 2:
            pytest.skip("office_skill_ids must identify the fixture's original Word and PPT skill packages")
        identifier = await create_context()
        stem = PREFIX + uuid4().hex[:8]
        marker = "OFFICE_ORIGINAL_SKILLS_109"
        prompt = (
            f"Use read_file to read the original SKILL.md under skills/by-id/{skill_ids[0]} and "
            f"skills/by-id/{skill_ids[1]}. Follow those Word and PPT skills to create two real files: "
            f"output/{stem}.docx with a paragraph '{marker}' and a 2x2 table, and "
            f"output/{stem}.pptx with at least one slide containing '{marker}'. "
            "Execute with bisheng_code_interpreter and the corresponding skill_id for each skill. "
            "Do not change skill package files. Return both actual files."
        )
        uri = origin.replace("https://", "wss://").replace("http://", "ws://")
        uri += f"/api/v1/assistant/chat/{profile['assistant_id']}"
        frames, files = [], []

        async def heartbeat():
            while True:
                await asyncio.sleep(30)
                assert_resp_200(
                    await client.post(
                        f"{origin}/api/v1/assistant/runtime/contexts/{identifier}/heartbeat", headers=headers["owner"]
                    )
                )

        async with (
            asyncio.TaskGroup() as tasks,
            websockets.connect(uri, additional_headers=headers["owner"], proxy=None, open_timeout=30) as socket,
        ):
            renewal = tasks.create_task(heartbeat())
            await model_turn_pause()
            await socket.send(
                json.dumps(
                    {
                        "flow_id": profile["assistant_id"],
                        "chat_id": "",
                        "chatHistory": [],
                        "inputs": {"input": prompt, "context_id": identifier},
                    }
                )
            )
            async with asyncio.timeout(240):
                while True:
                    frame = json.loads(await socket.recv())
                    frames.append(frame)
                    assert frame.get("category") != "error", frame.get("message")
                    files.extend(frame.get("files") or [])
                    if frame.get("type") == "close":
                        break
            renewal.cancel()
        starts = [
            json.loads(frame["message"])
            for frame in frames
            if frame.get("category") == "tool" and frame.get("type") == "start"
        ]
        for skill_id in skill_ids:
            assert any(
                item.get("tool_key") == "read_file"
                and f"skills/by-id/{skill_id}/" in item.get("input_str", "")
                and "SKILL.md" in item.get("input_str", "")
                for item in starts
            ), f"The graph did not read original skill {skill_id}"
            assert any(
                item.get("tool_key") == "bisheng_code_interpreter"
                and ast.literal_eval(item["input_str"]).get("skill_id") == skill_id
                for item in starts
            ), f"The graph did not execute with original skill {skill_id}"
        delivered = []
        for extension, xml_path in (("docx", "word/document.xml"), ("pptx", "ppt/slides/slide1.xml")):
            file = next(file for file in files if file["file_name"] == stem + "." + extension)
            content = None
            for node in [*profile["base_urls"], profile.get("api_probe_base_url", origin)]:
                response = await client.get(node.rstrip("/") + file["file_url"], headers=headers["owner"])
                assert response.status_code == 200
                assert hashlib.sha256(response.content).hexdigest() == file["content_hash"]
                assert len(response.content) == file["size"]
                assert content is None or content == response.content
                content = response.content
                assert_resp_error(
                    await client.get(node.rstrip("/") + file["file_url"], headers=headers["collaborator"]), 10427
                )
            with zipfile.ZipFile(io.BytesIO(content)) as package:
                assert "[Content_Types].xml" in package.namelist()
                xml = package.read(xml_path).decode()
                assert marker in xml
                if extension == "docx":
                    assert "<w:tbl>" in xml
            delivered.append(file)
        record_property("office_files", json.dumps(delivered))
        record_property("skill_ids", json.dumps(skill_ids))

    async def test_consumer_runs_published_hidden_model_and_owns_session_files(
        self, live, consumer_session, record_property, model_turn_pause
    ):
        """AC-34, AC-39, AC-43, AC-52: a consumer runs the app without personal model access."""
        import asyncio

        import websockets

        profile, client, origin, headers, _ = live
        chat_id, context_id = consumer_session
        config = assert_resp_200(await client.get(f"{origin}/api/v1/llm/workbench", headers=headers["consumer"]))
        assert not config["data"]["models"]
        assert_resp_error(
            await client.post(
                f"{origin}/api/v1/assistant/status",
                json={"id": profile["assistant_id"], "status": 2},
                headers=headers["collaborator"],
            ),
            403,
        )
        original = b"CONSUMER_OWNED_ORIGINAL_109"
        uploaded = assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts/{context_id}/attachments",
                files={"file": (PREFIX + "consumer-original.txt", original, "text/plain")},
                headers=headers["consumer"],
            )
        )
        filename = PREFIX + uuid4().hex[:8] + ".txt"
        tool_instruction = "Call bisheng_code_interpreter" if profile.get("require_executor") else "Use the file tools"
        uri = (
            origin.replace("https://", "wss://").replace("http://", "ws://")
            + f"/api/v1/assistant/chat/{profile['assistant_id']}?chat_id={chat_id}"
        )
        frames, files = [], []
        async with websockets.connect(
            uri, additional_headers=headers["consumer"], proxy=None, open_timeout=30
        ) as socket:
            await model_turn_pause()
            await socket.send(
                json.dumps(
                    {
                        "flow_id": profile["assistant_id"],
                        "chat_id": chat_id,
                        "chatHistory": [],
                        "inputs": {
                            "input": f"{tool_instruction} to copy the uploaded original file into output/{filename} without changing its bytes. Return the actual file.",
                            "context_id": context_id,
                            "files": [uploaded],
                        },
                    }
                )
            )
            async with asyncio.timeout(180):
                while True:
                    frame = json.loads(await socket.recv())
                    frames.append(frame)
                    assert frame.get("category") != "error", frame.get("message")
                    files.extend(frame.get("files") or [])
                    if frame.get("type") == "close":
                        break
        result = next(file for file in files if file["file_name"] == filename)
        assert result["content_hash"] == hashlib.sha256(original).hexdigest()
        if profile.get("require_executor"):
            assert any(
                frame.get("category") == "tool" and "bisheng_code_interpreter" in json.dumps(frame) for frame in frames
            )
        for node in profile["base_urls"]:
            for file in (uploaded, result):
                content = await client.get(node.rstrip("/") + file["file_url"], headers=headers["consumer"])
                assert content.status_code == 200 and content.content == original
                assert_resp_error(
                    await client.get(node.rstrip("/") + file["file_url"], headers=headers["collaborator"]), 10427
                )
        history = assert_resp_200(
            await client.get(
                f"{origin}/api/v1/chat/history",
                params={"chat_id": chat_id, "flow_id": profile["assistant_id"]},
                headers=headers["consumer"],
            )
        )
        assert uploaded["file_id"] in json.dumps(history) and result["file_id"] in json.dumps(history)
        assert_resp_200(await client.delete(f"{origin}/api/v1/chat/{chat_id}", headers=headers["consumer"]))
        for node in profile["base_urls"]:
            for file in (uploaded, result):
                assert_resp_error(
                    await client.get(node.rstrip("/") + file["file_url"], headers=headers["consumer"]), 10427
                )
        record_property("consumer_session", json.dumps({"chat_id": chat_id, "input": uploaded, "output": result}))

    @pytest.mark.parametrize(
        ("output_user", "execution"),
        [(True, "worker"), (False, "worker"), (False, "api"), (True, "batch_worker")],
    )
    async def test_workflow_worker_executes_sandbox_and_passes_deliverables(
        self, live, workflow, record_property, model_turn_pause, output_user, execution
    ):
        """AC-04/05/12/35/36/37/40: real API/Celery runs, batch isolation, output switch and files."""
        import asyncio

        import websockets

        profile, client, origin, headers, _ = live
        api_origin = profile.get("api_probe_base_url", origin).rstrip("/")
        record_property(
            "model_environment",
            json.dumps({"kind": profile.get("model_kind", "real"), "model_id": profile["hidden_model_id"]}),
        )
        filename = PREFIX + "worker-" + uuid4().hex[:8] + ".txt"
        expected = b"REAL_WORKFLOW_WORKER_SANDBOX_109"
        expected_outputs = {"output": expected}
        parameters = {
            "start_e2e": {
                "guide_word": "",
                "guide_question": [],
                "chat_history": 10,
                "preset_question": [],
                "custom_variables": [],
            },
            "agent_e2e": {
                "model_id": profile["hidden_model_id"],
                "temperature": 0,
                "system_prompt": "Execute the requested tool and return the generated file.",
                "user_prompt": f"Call bisheng_code_interpreter to write output/{filename} containing exactly {expected.decode()}. Return the actual file.",
                "chat_history_flag": {"value": 0},
                "tool_list": [{"key": profile["code_tool_id"]}],
                "knowledge_id": {"type": "knowledge", "value": []},
                "output_user": output_user,
                "output": [],
            },
            "output_e2e": {
                "message": {"msg": "{{#agent_e2e.output#}}\n{{#agent_e2e.output_deliverables#}}", "files": []},
                "output_result": {"type": "", "value": ""},
            },
            "end_e2e": {},
        }
        if execution == "batch_worker":
            expected_outputs = {"first": b"BATCH_FIRST_109", "second": b"BATCH_SECOND_109"}
            parameters["start_e2e"]["custom_variables"] = [
                {"key": key, "value": value.decode()} for key, value in expected_outputs.items()
            ]
            parameters["agent_e2e"].update(
                {
                    "batch_variable": [f"start_e2e.custom_variables#{key}" for key in expected_outputs],
                    "output": [{"key": key} for key in expected_outputs],
                    "user_prompt": f"Call bisheng_code_interpreter to write output/{filename} containing exactly "
                    "{{#agent_e2e.batch_variable#}}. Return the actual file.",
                }
            )
            parameters["output_e2e"]["message"]["msg"] = "\n".join(
                "{{#agent_e2e." + key + "_deliverables#}}" for key in expected_outputs
            )
        graph = {
            "nodes": [
                {
                    "id": identifier,
                    "type": "flowNode",
                    "data": {
                        "id": identifier,
                        "type": identifier.split("_")[0],
                        "name": identifier,
                        "v": 3 if identifier.startswith("start_") else 2,
                        "tab": {
                            "value": "batch" if execution == "batch_worker" and identifier == "agent_e2e" else "single"
                        },
                        "group_params": [
                            {"name": "parameters", "params": [{"key": k, "value": v} for k, v in values.items()]}
                        ],
                    },
                }
                for identifier, values in parameters.items()
            ],
            "edges": [
                {
                    "id": f"e{index}",
                    "source": source,
                    "target": target,
                    "sourceHandle": "right_handle",
                    "targetHandle": "left_handle",
                }
                for index, (source, target) in enumerate(zip(list(parameters)[:-1], list(parameters)[1:], strict=True))
            ],
        }
        flow_id, context_id, saved = await workflow(graph)
        assert_resp_error(
            await client.post(
                f"{origin}/api/v1/assistant/runtime/contexts",
                headers=headers["consumer"],
                json={"workflow_id": flow_id, "node_id": "agent_e2e", "debug": True},
            ),
            403,
        )

        async def heartbeat():
            while True:
                await asyncio.sleep(30)
                assert_resp_200(
                    await client.post(
                        f"{origin}/api/v1/assistant/runtime/contexts/{context_id}/heartbeat", headers=headers["owner"]
                    )
                )

        frames = []
        batch_logs = []
        node_execution_id = None
        uri = origin.replace("http://", "ws://").replace("https://", "wss://") + f"/api/v1/workflow/chat/{flow_id}"
        async with asyncio.TaskGroup() as tasks:
            renewal = tasks.create_task(heartbeat())
            await model_turn_pause()
            if execution == "api":
                payload = {
                    "workflow_id": flow_id,
                    "node_data": next(node for node in saved["nodes"] if node["id"] == "agent_e2e"),
                    "node_input": {},
                    "context_id": context_id,
                }
                assert_resp_error(
                    await client.post(
                        f"{api_origin}/api/v1/workflow/run_once", headers=headers["consumer"], json=payload
                    ),
                    403,
                )
                batches = assert_resp_200(
                    await client.post(f"{api_origin}/api/v1/workflow/run_once", headers=headers["owner"], json=payload)
                )
                batch_logs = batches
                log = [item for group in batches for item in group]
            else:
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
                    async with asyncio.timeout(240):
                        while True:
                            frame = json.loads(await socket.recv())
                            frames.append(frame)
                            assert frame.get("category") != "error", frame.get("message")
                            if frame.get("type") == "close":
                                break
                finished = [f["message"] for f in frames if f.get("category") == "node_run" and f.get("type") == "end"]
                agent = next(item for item in finished if item["node_id"] == "agent_e2e")
                assert not agent.get("reason"), agent.get("reason")
                node_execution_id = agent["unique_id"]
                batch_logs = agent["log_data"]
                log = [item for group in agent["log_data"] for item in group]
            renewal.cancel()
        assert any(item["key"] == "bisheng_code_interpreter" and item["type"] == "tool" for item in log)
        results = {}
        direct_links = {}
        for key, group in zip(expected_outputs, batch_logs, strict=True):
            files = next(item["value"] for item in group if item["type"] == "assistant_files")
            assert len(files) == 1 and files[0]["file_name"] == filename
            results[key] = files[0]
            value = next(item["value"] for item in group if item["key"] == f"agent_e2e.{key}_deliverables")
            name, direct_url = value.split(" ", 1)
            assert name == filename
            signed_url = urlsplit(direct_url)
            assert signed_url.scheme in {"http", "https"} and signed_url.netloc
            assert parse_qs(signed_url.query)["X-Amz-Expires"] == ["604800"]
            direct_links[key] = direct_url
            response = await client.get(direct_url)
            assert response.status_code == 200 and response.content.strip() == expected_outputs[key]
        assert len({item["file_id"] for item in results.values()}) == len(expected_outputs)
        if execution != "api":
            output = next(f["message"]["msg"] for f in frames if f.get("category") == "output_msg")
            assert all(direct_url in output for direct_url in direct_links.values()) and "{{#" not in output
            streamed = [
                f
                for f in frames
                if f.get("category") == "stream_msg" and (f.get("message") or {}).get("node_id") == "agent_e2e"
            ]
            assert bool(streamed) == output_user
            if output_user:
                for key, result in results.items():
                    emitted = [
                        item for f in streamed if f["message"].get("output_key") == key for item in f.get("files") or []
                    ]
                    assert len(emitted) == 1 and emitted[0]["file_id"] == result["file_id"]
            assert any(item["node_id"] == "end_e2e" and not item.get("reason") for item in finished)
        nodes = list(dict.fromkeys([*profile["base_urls"], api_origin]))
        for node in nodes:
            for key, result in results.items():
                response = await client.get(node.rstrip("/") + result["file_url"], headers=headers["owner"])
                assert response.status_code == 200 and response.content.strip() == expected_outputs[key]
                assert hashlib.sha256(response.content).hexdigest() == result["content_hash"]
                assert_resp_error(
                    await client.get(node.rstrip("/") + result["file_url"], headers=headers["consumer"]), 10427
                )
        assert_resp_200(
            await client.delete(f"{origin}/api/v1/assistant/runtime/contexts/{context_id}", headers=headers["owner"])
        )
        for node in nodes:
            for result in results.values():
                assert_resp_error(
                    await client.get(node.rstrip("/") + result["file_url"], headers=headers["owner"]), 10427
                )
        record_property(
            "workflow_sandbox",
            json.dumps(
                {
                    "flow_id": flow_id,
                    "context_id": context_id,
                    "output_user": output_user,
                    "execution": execution,
                    "node_execution_id": node_execution_id,
                    "outputs": results,
                    "frame_count": len(frames),
                }
            ),
        )
