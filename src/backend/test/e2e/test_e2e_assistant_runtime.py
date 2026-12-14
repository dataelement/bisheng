"""Opt-in live assistant acceptance; requires a dedicated tenant and prefixed apps.

Set ASSISTANT_E2E_PROFILE to a private JSON profile described in the feature's
validation/main-flow.md. Credentials are read from files, never printed.
The suite closes owned contexts/sessions and restores the test app's publication status.
"""

import hashlib
import json
import os
from pathlib import Path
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
