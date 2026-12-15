"""Live assistant skill boundaries; never alter the original Office packages."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
import websockets

from test.e2e.helpers.api import assert_resp_200, assert_resp_error
from test.e2e.test_e2e_assistant_runtime import live as live

pytestmark = pytest.mark.skipif(not os.environ.get("ASSISTANT_E2E_PROFILE"), reason="ASSISTANT_E2E_PROFILE is required")


@pytest_asyncio.fixture(loop_scope="class")
async def skill_pair(live):
    profile, client, origin, headers, _ = live
    app_url = origin + "/api/v1/assistant/info/" + profile["assistant_id"]
    skill_url = origin + "/api/v1/linsight/skill"
    journal = Path(os.environ.get("ASSISTANT_E2E_JOURNAL_DIR", "/tmp")) / (
        "e2e-assistant-skills-" + hashlib.sha256(app_url.encode()).hexdigest()[:20] + ".json"
    )

    async def cleanup(state):
        assert_resp_200(
            await client.put(origin + "/api/v1/assistant", headers=headers["owner"], json=state["original"])
        )
        restored = assert_resp_200(await client.get(app_url, headers=headers["owner"]))
        assert restored["skill_bindings"] == state["bindings"]
        for key in ("model_name", "prompt", "temperature", "max_token"):
            assert restored[key] == state["original"][key]
        personal = state.get("personal_id")
        if not personal:
            found = await client.get(skill_url + "/personal/import/" + state["import_id"], headers=headers["owner"])
            if found.json()["status_code"] == 200:
                personal = assert_resp_200(found)["id"]
            else:
                assert_resp_error(found, 11053)
        for url in [skill_url + "/" + state["name"], *([skill_url + f"/personal/{personal}"] if personal else [])]:
            found = await client.get(url, headers=headers["owner"])
            if found.json()["status_code"] == 200:
                assert assert_resp_200(found)["name"] == state["name"]
                assert_resp_200(await client.delete(url, headers=headers["owner"]))
            else:
                assert_resp_error(found, 11053)
            assert_resp_error(await client.get(url, headers=headers["owner"]), 11053)
        journal.unlink()

    if journal.exists():
        await cleanup(json.loads(journal.read_text()))
    before = assert_resp_200(await client.get(app_url, headers=headers["owner"]))
    assert before["status"] == 1 and before["name"].startswith("e2e-assistant-")
    name = "e2e-assistant-skill-" + uuid4().hex[:8]
    state = {
        "name": name,
        "import_id": name + "-import",
        "bindings": before["skill_bindings"],
        "original": {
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
        },
    }
    state["original"]["skill_ids"] = [item["skill_id"] for item in state["bindings"]]
    journal.write_text(json.dumps(state))
    journal.chmod(0o600)

    async def select(ids, role="owner"):
        assert_resp_200(
            await client.put(
                origin + "/api/v1/assistant", headers=headers[role], json={**state["original"], "skill_ids": ids}
            )
        )
        saved = assert_resp_200(await client.get(app_url, headers=headers["owner"]))
        assert [item["skill_id"] for item in saved["skill_bindings"]] == ids
        return saved

    try:
        tenant = assert_resp_200(
            await client.post(
                skill_url,
                headers=headers["owner"],
                data={
                    "name": name,
                    "display_name": name,
                    "description": "Synthetic tenant fixture",
                    "content": "TENANT_VERSION_109",
                },
            )
        )
        state["tenant_id"] = tenant["id"]
        journal.write_text(json.dumps(state))
        manifest = f"---\nname: {name}\ndescription: Synthetic personal fixture\nmetadata:\n  display-name: {name}\n---\nPERSONAL_VERSION_ONE_109\n"
        personal = assert_resp_200(
            await client.post(
                skill_url + "/personal",
                headers=headers["owner"],
                data={"import_id": state["import_id"]},
                files={"file": (name + ".md", manifest.encode(), "text/markdown")},
            )
        )
        state["personal_id"] = personal["id"]
        journal.write_text(json.dumps(state))
        assert tenant["id"] != personal["id"]
        for url in [skill_url + "/" + name, skill_url + f"/personal/{personal['id']}"]:
            assert assert_resp_200(await client.get(url, headers=headers["owner"]))["name"] == name
        yield state, select, skill_url, manifest
    finally:
        await cleanup(state)


class TestAssistantSkills:
    async def test_same_name_identity_and_collaborator_retention(self, live, skill_pair, record_property):
        """AC-16/18: both IDs remain distinct; retaining another owner's skill does not grant new selection."""
        profile, client, origin, headers, _ = live
        state, select, skill_url, _ = skill_pair
        selected = [state["tenant_id"], state["personal_id"]]
        options_url = origin + "/api/v1/assistant/runtime/skills"
        params = {"assistant_id": profile["assistant_id"]}
        owner = assert_resp_200(await client.get(options_url, params=params, headers=headers["owner"]))
        assert set(selected) <= {item["skill_id"] for item in owner["candidates"]}
        other = assert_resp_200(await client.get(options_url, params=params, headers=headers["collaborator"]))
        assert state["personal_id"] not in {item["skill_id"] for item in other["candidates"]}
        assert_resp_error(
            await client.get(skill_url + f"/personal/{state['personal_id']}", headers=headers["collaborator"]), 11053
        )
        saved = await select(selected)
        personal = next(item for item in saved["skill_bindings"] if item["skill_id"] == state["personal_id"])
        assert personal["kind"] == "personal" and personal["owner_user_id"] > 0
        original_owner = personal["owner_user_id"]
        kept = await select(selected, "collaborator")
        assert kept["skill_bindings"] == saved["skill_bindings"]
        await select([state["tenant_id"]], "collaborator")
        denied = await client.put(
            origin + "/api/v1/assistant",
            headers=headers["collaborator"],
            json={**state["original"], "skill_ids": selected},
        )
        assert_resp_error(denied, 10426)
        current = assert_resp_200(await client.get(options_url, params=params, headers=headers["collaborator"]))
        assert [item["skill_id"] for item in current["selected"]] == [state["tenant_id"]]
        record_property(
            "skill_identity",
            json.dumps(
                {
                    "name": state["name"],
                    "tenant_skill_id": state["tenant_id"],
                    "personal_skill_id": state["personal_id"],
                    "original_owner_user_id": original_owner,
                    "foreign_detail_denied": 11053,
                    "removed_reference_readd_denied": 10426,
                }
            ),
        )

    @pytest.mark.parametrize(
        "kind,status",
        [("tenant", "disabled"), ("tenant", "deleted"), ("personal", "disabled"), ("personal", "deleted")],
    )
    async def test_skill_lifecycle_rejected_before_model(self, live, skill_pair, record_property, kind, status):
        """AC-25/26/27/28: a configured unavailable ID fails with its kind/status; never substitute the same name."""
        profile, client, origin, headers, context = live
        state, select, skill_url, _ = skill_pair
        identifier = state["personal_id"] if kind == "personal" else state["tenant_id"]
        await select([identifier])
        target = skill_url + (f"/personal/{identifier}" if kind == "personal" else "/" + state["name"])
        if status == "disabled":
            assert_resp_200(await client.patch(target + "/status", headers=headers["owner"], json={"enabled": False}))
            assert assert_resp_200(await client.get(target, headers=headers["owner"]))["enabled"] is False
        else:
            assert_resp_200(await client.delete(target, headers=headers["owner"]))
            assert_resp_error(await client.get(target, headers=headers["owner"]), 11053)
        options = assert_resp_200(
            await client.get(
                origin + "/api/v1/assistant/runtime/skills",
                params={"assistant_id": profile["assistant_id"]},
                headers=headers["owner"],
            )
        )
        # Saved selection summaries preserve identity; runtime validates current availability.
        assert len(options["selected"]) == 1
        assert {key: options["selected"][0][key] for key in ("skill_id", "name", "kind")} == {
            "skill_id": identifier,
            "name": state["name"],
            "kind": kind,
        }
        context_id = await context()
        uri = (
            origin.replace("http://", "ws://").replace("https://", "wss://")
            + "/api/v1/assistant/chat/"
            + profile["assistant_id"]
        )
        frames = []
        async with websockets.connect(uri, additional_headers=headers["owner"], proxy=None, open_timeout=30) as socket:
            await socket.send(
                json.dumps(
                    {
                        "flow_id": profile["assistant_id"],
                        "chat_id": "",
                        "chatHistory": [],
                        "inputs": {
                            "input": "Do not execute any model for an unavailable skill.",
                            "context_id": context_id,
                        },
                    }
                )
            )
            async with asyncio.timeout(40):
                while True:
                    frame = json.loads(await socket.recv())
                    frames.append(frame)
                    if frame.get("category") == "error":
                        break
        error = frames[-1]["message"]
        if isinstance(error, str):
            error = json.loads(error)
        assert error["status_code"] == 10426
        assert {key: error["data"][key] for key in ("kind", "status", "skill_name")} == {
            "kind": kind,
            "status": status,
            "skill_name": state["name"],
        }
        assert not any(frame.get("category") == "tool" for frame in frames)
        record_property(
            "skill_lifecycle",
            json.dumps(
                {
                    "skill_id": identifier,
                    "kind": kind,
                    "status": status,
                    "context_id": context_id,
                    "error_code": 10426,
                    "error_data": {key: error["data"][key] for key in ("kind", "status", "skill_name")},
                    "frame_count": len(frames),
                }
            ),
        )
