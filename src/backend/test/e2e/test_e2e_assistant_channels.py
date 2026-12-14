"""Opt-in channel acceptance using temporary, narrowly granted service accounts."""

import base64
import hashlib
import io
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
import pytest_asyncio
from PIL import Image

from test.e2e.helpers import retrieval_sample
from test.e2e.helpers.api import assert_resp_200, assert_resp_error
from test.e2e.helpers.auth import auth_headers
from test.e2e.test_e2e_assistant_runtime import live as live
from test.e2e.test_e2e_assistant_runtime import model_turn_pause as model_turn_pause

pytestmark = pytest.mark.skipif(not os.environ.get("ASSISTANT_E2E_PROFILE"), reason="ASSISTANT_E2E_PROFILE is required")
PREFIX = "e2e-assistant-channels-"


@pytest_asyncio.fixture(loop_scope="class")
async def vision_model(live):
    profile, client, origin, headers, _ = live
    url = f"{origin}/api/v1/dsh/admin/models/{profile['hidden_model_id']}/vision"
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        PREFIX + hashlib.sha256(f"{origin}:vision:{profile['hidden_model_id']}".encode()).hexdigest()[:20] + ".json"
    )
    current = assert_resp_200(await client.get(url, headers=headers["owner"]))
    assert current["owner_tenant_id"] == profile["tenant_id"] and current["can_edit"]
    if journal.exists():
        saved = json.loads(journal.read_text())
        assert_resp_200(await client.put(url, headers=headers["owner"], json={"vision": saved["vision"]}))
        journal.unlink()
        current = assert_resp_200(await client.get(url, headers=headers["owner"]))
    journal.write_text(json.dumps({"vision": current["vision"]}))
    try:
        assert_resp_200(await client.put(url, headers=headers["owner"], json={"vision": True}))
        assert assert_resp_200(await client.get(url, headers=headers["owner"]))["vision"] is True
        yield
    finally:
        assert_resp_200(await client.put(url, headers=headers["owner"], json={"vision": current["vision"]}))
        assert assert_resp_200(await client.get(url, headers=headers["owner"]))["vision"] == current["vision"]
        journal.unlink()


@pytest_asyncio.fixture(scope="class", loop_scope="class")
async def channel_accounts(live):
    profile, client, origin, headers, _ = live
    info_url = f"{origin}/api/v1/assistant/info/{profile['assistant_id']}"
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        PREFIX + hashlib.sha256(f"{origin}:{profile['tenant_id']}".encode()).hexdigest()[:20] + ".json"
    )

    async def cleanup():
        if not journal.exists():
            return
        state = json.loads(journal.read_text())
        for identifier in state["accounts"]:
            url = f"{origin}/api/v1/service-accounts/{identifier}"
            response = await client.get(url, headers=headers["owner"])
            if response.json()["status_code"] != 26020:
                account = assert_resp_200(response)
                assert account["name"].startswith(PREFIX) and account["tenant_id"] == profile["tenant_id"]
                assert_resp_200(await client.delete(url, headers=headers["owner"]))
            assert_resp_error(await client.get(url, headers=headers["owner"]), 26020)
        assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/status",
                json={"id": profile["assistant_id"], "status": state["status"]},
                headers=headers["owner"],
            )
        )
        assert assert_resp_200(await client.get(info_url, headers=headers["owner"]))["status"] == state["status"]
        journal.unlink()

    await cleanup()
    before = assert_resp_200(await client.get(info_url, headers=headers["owner"]))
    state = {"accounts": [], "status": before["status"]}
    journal.write_text(json.dumps(state))
    accounts = {}
    try:
        assert_resp_200(
            await client.post(
                f"{origin}/api/v1/assistant/status",
                json={"id": profile["assistant_id"], "status": 2},
                headers=headers["owner"],
            )
        )
        for label in ("allowed", "denied"):
            account = assert_resp_200(
                await client.post(
                    f"{origin}/api/v1/service-accounts",
                    headers=headers["owner"],
                    json={"name": PREFIX + label + "-" + uuid4().hex[:8], "resource_owner_user_id": before["user_id"]},
                )
            )
            identifier = account["id"]
            state["accounts"].append(identifier)
            journal.write_text(json.dumps(state))
            detail = assert_resp_200(
                await client.get(f"{origin}/api/v1/service-accounts/{identifier}", headers=headers["owner"])
            )
            assert detail["tenant_id"] == profile["tenant_id"]
            issued = assert_resp_200(
                await client.post(
                    f"{origin}/api/v1/service-accounts/{identifier}/keys",
                    headers=headers["owner"],
                    json={
                        "name": PREFIX + label,
                        "scopes": ["assistant:invoke", "assistant:read", "workflow:invoke", "workflow:read"],
                        "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
                    },
                )
            )
            accounts[label] = {"id": identifier, "key_id": issued["id"], "headers": auth_headers(issued["plaintext"])}
        with patch.object(retrieval_sample, "API_BASE", origin + "/api/v1"):
            await retrieval_sample.grant_subject(
                client,
                Path(profile["token_files"]["owner"]).read_text().strip(),
                resource_type="assistant",
                resource_id=profile["assistant_id"],
                subject_type="service_account",
                subject_id=str(accounts["allowed"]["id"]),
                model_key="viewer",
            )
        yield accounts
    finally:
        await cleanup()


@pytest.mark.asyncio(loop_scope="class")
class TestAssistantChannels:
    async def test_service_account_resource_grants_are_enforced(self, live, channel_accounts, record_property):
        """AC-12/40/53/55/68: scoped admission uses the actual application grant and identity."""
        profile, client, origin, _, _ = live
        url = f"{origin}/api/v2/assistant/info/{profile['assistant_id']}"
        allowed = assert_resp_200(await client.get(url, headers=channel_accounts["allowed"]["headers"]))
        assert allowed["id"] == profile["assistant_id"]
        denied = await client.get(url, headers=channel_accounts["denied"]["headers"])
        assert denied.status_code == 403
        assert_resp_error(denied, 403)
        record_property(
            "accounts",
            json.dumps({label: {k: row[k] for k in ("id", "key_id")} for label, row in channel_accounts.items()}),
        )

    async def test_openapi_websocket_uses_a_fresh_workspace_each_turn(
        self, live, channel_accounts, model_turn_pause, record_property
    ):
        """AC-12/42/46/68: one SAK WebSocket cannot retain a previous turn's files."""
        import asyncio

        import websockets

        profile, client, origin, _, _ = live
        if not profile.get("code_tool_type_id"):
            pytest.skip("code_tool_type_id must identify the dedicated fixture's executor category")
        with patch.object(retrieval_sample, "API_BASE", origin + "/api/v1"):
            await retrieval_sample.grant_subject(
                client,
                Path(profile["token_files"]["owner"]).read_text().strip(),
                resource_type="tool",
                resource_id=profile["code_tool_type_id"],
                subject_type="service_account",
                subject_id=str(channel_accounts["allowed"]["id"]),
                model_key="viewer",
            )
        uri = origin.replace("https://", "wss://").replace("http://", "ws://")
        uri += f"/api/v2/assistant/chat/{profile['assistant_id']}"
        name = PREFIX + uuid4().hex[:8] + ".txt"
        scripts = [
            f"from pathlib import Path; p=Path('output/{name}'); "
            "p.parent.mkdir(parents=True, exist_ok=True); p.write_text('ONE_TURN_ONLY'); print('CREATED_109')",
            f"from pathlib import Path; print('LEAK_109' if Path('output/{name}').exists() else 'EMPTY_109')",
        ]
        observations = []
        async with websockets.connect(
            uri, additional_headers=channel_accounts["allowed"]["headers"], proxy=None, open_timeout=30
        ) as socket:
            for script, expected in zip(scripts, ("CREATED_109", "EMPTY_109"), strict=True):
                await model_turn_pause()
                await socket.send(
                    json.dumps(
                        {
                            "flow_id": profile["assistant_id"],
                            "chat_id": "",
                            "chatHistory": [],
                            "inputs": {"input": "Call bisheng_code_interpreter with this exact Python: " + script},
                        }
                    )
                )
                frames = []
                async with asyncio.timeout(180):
                    while True:
                        frame = json.loads(await socket.recv())
                        frames.append(frame)
                        assert frame.get("category") != "error", frame.get("message")
                        assert not frame.get("files"), "Assistant Open API must not expose artifact cards"
                        if frame.get("type") == "close":
                            break
                outputs = [
                    json.loads(frame["message"])
                    for frame in frames
                    if frame.get("category") == "tool" and frame.get("type") == "end"
                ]
                assert any(
                    output.get("tool_key") == "bisheng_code_interpreter" and expected in output.get("output", "")
                    for output in outputs
                ), f"The real executor did not confirm the expected workspace state: {outputs}"
                observations.append({"executor_sentinel": expected, "frames": len(frames), "artifact_cards": 0})
        record_property("caller", json.dumps({k: channel_accounts["allowed"][k] for k in ("id", "key_id")}))
        record_property("code_tool_type_id", profile["code_tool_type_id"])
        record_property("turns", json.dumps(observations))

    @pytest.mark.parametrize(("image_source", "stream"), [("url", False), ("base64", True)])
    async def test_openai_images_keep_stream_and_text_contract(
        self, live, channel_accounts, vision_model, model_turn_pause, record_property, image_source, stream
    ):
        """AC-12/42/53/62/65: real URL/base64 images and stream/nonstream text-only responses."""
        profile, client, origin, _, _ = live
        if image_source == "base64":
            data = io.BytesIO()
            Image.new("RGB", (32, 32), (255, 0, 0)).save(data, format="PNG")
            image_bytes = data.getvalue()
            image_url = "data:image/png;base64," + base64.b64encode(image_bytes).decode()
        else:
            image_url = "https://www.baidu.com/img/bd_logo1.png"
            image_bytes = None
        payload = {
            "model": profile["assistant_id"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "This is an image transport check."},
                        {"type": "image_url", "image_url": {"url": image_url}},
                        {"type": "text", "text": "Reply briefly with CHANNEL_ACCEPTANCE_109."},
                    ],
                }
            ],
            "temperature": 0,
            "stream": stream,
        }
        denied = await client.post(
            f"{origin}/api/v2/assistant/chat/completions",
            headers=channel_accounts["denied"]["headers"],
            json=payload,
        )
        assert denied.status_code == 403
        assert_resp_error(denied, 403)
        await model_turn_pause()
        response = await client.post(
            f"{origin}/api/v2/assistant/chat/completions",
            headers=channel_accounts["allowed"]["headers"],
            json=payload,
        )
        assert response.status_code == 200, response.text[:500]
        record_property("caller", json.dumps({k: channel_accounts["allowed"][k] for k in ("id", "key_id")}))
        record_property(
            "image",
            json.dumps(
                {
                    "source": image_source,
                    "url": image_url if image_source == "url" else None,
                    "sha256": hashlib.sha256(image_bytes).hexdigest() if image_bytes else None,
                    "bytes": len(image_bytes) if image_bytes else None,
                }
            ),
        )
        if stream:
            events = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
            assert events[-1] == "[DONE]"
            chunks = [json.loads(line) for line in events[:-1]]
            assert not any("error" in item for item in chunks)
            text = "".join(str(item["choices"][0].get("delta", {}).get("content") or "") for item in chunks)
            assert text.strip() and all("files" not in item for item in chunks)
            record_property(
                "completion",
                json.dumps(
                    {"stream": True, "chunks": len(chunks), "text_sha256": hashlib.sha256(text.encode()).hexdigest()}
                ),
            )

        else:
            body = response.json()
            assert body["object"] == "chat.completion"
            assert isinstance(body["choices"][0]["message"]["content"], str)
            assert "files" not in body and "files" not in body["choices"][0]["message"]
            record_property(
                "completion",
                json.dumps(
                    {
                        "stream": False,
                        "object": body["object"],
                        "text_sha256": hashlib.sha256(body["choices"][0]["message"]["content"].encode()).hexdigest(),
                    }
                ),
            )

    @pytest.mark.parametrize("image_url", ["file:///etc/passwd", "data:image/png;base64,!!!"])
    async def test_openai_invalid_image_is_rejected_before_execution(self, live, channel_accounts, image_url):
        """AC-12/65/66: invalid image references have a typed error without a model call."""
        profile, client, origin, _, _ = live
        response = await client.post(
            f"{origin}/api/v2/assistant/chat/completions",
            headers=channel_accounts["allowed"]["headers"],
            json={
                "model": profile["assistant_id"],
                "stream": False,
                "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": image_url}}]}],
            },
        )
        assert response.status_code == 400
        assert_resp_error(response, 10429)
