"""Dedicated-container workflow API acceptance; bootstrap JSON arrives on stdin.

Keys remain in memory. API calls prove admission and downloads; bounded owner
services remove only the journaled test API session because v2 has no delete API.
"""

import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx

from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.session import MessageSessionDao

PREFIX = "e2e-assistant-open-flow-"


def data(response):
    assert response.status_code in (200, 201), response.status_code
    body = response.json()
    assert body["status_code"] == 200, body["status_code"]
    return body["data"]


def descriptors(value):
    if isinstance(value, dict):
        if {"file_id", "file_name", "file_url", "content_hash"} <= value.keys():
            yield value
        for item in value.values():
            yield from descriptors(item)
    elif isinstance(value, list):
        for item in value:
            yield from descriptors(item)
    elif isinstance(value, str) and value.startswith(("{", "[")):
        try:
            decoded = json.loads(value)
        except ValueError:
            return
        yield from descriptors(decoded)


async def probe(bootstrap):
    assert bootstrap["tenant_id"] == 2
    origin = bootstrap["base_urls"][0].rstrip("/")
    owner = {
        "Authorization": "Bearer " + bootstrap["owner_token"],
        "X-Management-Tenant": "2",
    }
    journal = Path("/tmp/e2e-assistant-open-workflow.json")
    workspace = WorkspaceService()
    receipt = {
        "channel": "workflow_openapi",
        "ac": [12, 35, 36, 40, 41, 53, 55, 65, 66, 68],
        "checks": {},
    }
    async with httpx.AsyncClient(timeout=240) as client:

        async def cleanup(state):
            with tenant_execution_scope(2):
                if state.get("chat_id"):
                    chat = await MessageSessionDao.async_get_one(state["chat_id"])
                    if chat is not None:
                        assert chat.tenant_id == 2 and chat.flow_id == state["flow_id"]
                        assert (
                            chat.api_subject_type == "service_account"
                            and chat.api_subject_id in state["accounts"]
                        )
                        await MessageSessionDao.delete_session(chat.chat_id)
                        await workspace.close_chat(chat.chat_id)
                        assert (
                            await MessageSessionDao.async_get_one(chat.chat_id)
                        ).is_delete
                await workspace.maintain_tenant()
            if state.get("flow_id"):
                url = f"{origin}/api/v1/flows/{state['flow_id']}"
                response = await client.get(url, headers=owner)
                if response.json()["status_code"] != 404:
                    assert data(response)["name"].startswith(PREFIX)
                    data(await client.delete(url, headers=owner))
                assert (await client.get(url, headers=owner)).json()[
                    "status_code"
                ] == 404
            for identifier in state["accounts"]:
                url = f"{origin}/api/v1/service-accounts/{identifier}"
                response = await client.get(url, headers=owner)
                if response.json()["status_code"] != 26020:
                    row = data(response)
                    assert row["name"].startswith(PREFIX) and row["tenant_id"] == 2
                    data(await client.delete(url, headers=owner))
                assert (await client.get(url, headers=owner)).json()[
                    "status_code"
                ] == 26020
            journal.unlink()

        if journal.exists():
            await cleanup(json.loads(journal.read_text()))
        state = {"accounts": []}
        journal.write_text(json.dumps(state))
        try:
            name = PREFIX + uuid4().hex[:8] + ".txt"
            expected = b"WORKFLOW_OPENAPI_BYTES_109"
            params = {
                "start_e2e": {
                    "guide_word": "",
                    "guide_question": [],
                    "chat_history": 10,
                    "preset_question": [],
                    "custom_variables": [],
                },
                "agent_e2e": {
                    "model_id": bootstrap["model_id"],
                    "temperature": 0,
                    "system_prompt": "Execute the requested tool and return the generated file.",
                    "user_prompt": f"Call bisheng_code_interpreter to write output/{name} containing exactly {expected.decode()}. Return the actual file.",
                    "chat_history_flag": {"value": 0},
                    "tool_list": [{"key": bootstrap["code_tool_id"]}],
                    "knowledge_id": {"type": "knowledge", "value": []},
                    "output_user": True,
                    "output": [],
                },
                "output_e2e": {
                    "message": {
                        "msg": "{{#agent_e2e.output_deliverables#}}",
                        "files": [],
                    },
                    "output_result": {"type": "", "value": ""},
                },
                "end_e2e": {},
            }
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
                            "tab": {"value": "single"},
                            "group_params": [
                                {
                                    "name": "parameters",
                                    "params": [
                                        {"key": key, "value": value}
                                        for key, value in values.items()
                                    ],
                                }
                            ],
                        },
                    }
                    for identifier, values in params.items()
                ],
                "edges": [
                    {
                        "id": f"e{index}",
                        "source": source,
                        "target": target,
                        "sourceHandle": "right_handle",
                        "targetHandle": "left_handle",
                    }
                    for index, (source, target) in enumerate(
                        zip(list(params)[:-1], list(params)[1:], strict=True)
                    )
                ],
            }
            created = data(
                await client.post(
                    f"{origin}/api/v1/workflow/create",
                    headers=owner,
                    json={"name": PREFIX + uuid4().hex[:8], "data": graph},
                )
            )
            state["flow_id"] = created["id"]
            journal.write_text(json.dumps(state))
            saved = data(
                await client.get(
                    f"{origin}/api/v1/flows/{created['id']}", headers=owner
                )
            )
            assert saved["name"].startswith(PREFIX)
            data(
                await client.patch(
                    f"{origin}/api/v1/workflow/status",
                    headers=owner,
                    json={
                        "flow_id": created["id"],
                        "version_id": created["version_id"],
                        "status": 2,
                    },
                )
            )
            assert (
                data(
                    await client.get(
                        f"{origin}/api/v1/flows/{created['id']}", headers=owner
                    )
                )["status"]
                == 2
            )
            callers = {}
            for label in ("allowed", "denied"):
                account = data(
                    await client.post(
                        f"{origin}/api/v1/service-accounts",
                        headers=owner,
                        json={
                            "name": PREFIX + label + "-" + uuid4().hex[:8],
                            "resource_owner_user_id": bootstrap["owner_user_id"],
                        },
                    )
                )
                state["accounts"].append(account["id"])
                journal.write_text(json.dumps(state))
                key = data(
                    await client.post(
                        f"{origin}/api/v1/service-accounts/{account['id']}/keys",
                        headers=owner,
                        json={
                            "name": PREFIX + label,
                            "scopes": ["workflow:invoke", "workflow:read"],
                            "expires_at": (
                                datetime.now(UTC) + timedelta(hours=1)
                            ).isoformat(),
                        },
                    )
                )
                callers[label] = {
                    "id": account["id"],
                    "key_id": key["id"],
                    "headers": {
                        "Authorization": "Bearer " + key["plaintext"],
                        "X-End-User": PREFIX + "owner",
                    },
                }
            allowed = callers["allowed"]
            for resource_type, resource_id in (
                ("workflow", created["id"]),
                ("tool", bootstrap["code_tool_type_id"]),
            ):
                context = data(
                    await client.get(
                        f"{origin}/api/v1/permissions/resources/{resource_type}/{resource_id}/context",
                        headers=owner,
                    )
                )
                data(
                    await client.post(
                        f"{origin}/api/v1/service-accounts/{allowed['id']}/resource-grants:mutate",
                        params={
                            "resource_type": resource_type,
                            "resource_id": resource_id,
                        },
                        headers=owner,
                        json={
                            "idempotency_key": uuid4().hex,
                            "expected_resource_version": context["resource_version"],
                            "expected_catalog_release_id": context[
                                "catalog_release_id"
                            ],
                            "changes": [
                                {
                                    "op": "ADD",
                                    "model_key": "viewer",
                                    "subject": {
                                        "type": "service_account",
                                        "id": str(allowed["id"]),
                                    },
                                }
                            ],
                        },
                    )
                )
            grants = data(
                await client.get(
                    f"{origin}/api/v1/service-accounts/{allowed['id']}/resource-grants",
                    headers=owner,
                )
            )
            assert created["id"] in json.dumps(grants)
            denied = await client.post(
                f"{origin}/api/v2/workflow/invoke",
                headers=callers["denied"]["headers"],
                json={"workflow_id": created["id"], "stream": False},
            )
            assert denied.status_code == 403 and denied.json()["status_code"] == 403
            state["chat_id"] = uuid4().hex
            journal.write_text(json.dumps(state))
            receipt["flow_id"] = created["id"]
            receipt["chat_id"] = state["chat_id"]
            receipt["caller"] = {key: allowed[key] for key in ("id", "key_id")}
            await asyncio.sleep(60)
            output = data(
                await client.post(
                    f"{origin}/api/v2/workflow/invoke",
                    headers=allowed["headers"],
                    json={
                        "workflow_id": created["id"],
                        "session_id": state["chat_id"] + "_async_task_id",
                        "stream": False,
                    },
                )
            )
            receipt["checks"]["ungranted_account_denied"] = True
            if "currently overloaded" in json.dumps(output):
                raise RuntimeError("third_party_model_overloaded")
            file = next(
                file for file in descriptors(output) if file["file_name"] == name
            )
            assert file["content_hash"] == hashlib.sha256(expected).hexdigest()
            for node in bootstrap["base_urls"]:
                response = await client.get(
                    node.rstrip("/") + file["file_url"], headers=allowed["headers"]
                )
                assert response.status_code == 200 and response.content == expected
                ranged = await client.get(
                    node.rstrip("/") + file["file_url"],
                    headers={**allowed["headers"], "Range": "bytes=0-3"},
                )
                assert ranged.status_code == 206 and ranged.content == expected[:4]
                foreign = await client.get(
                    node.rstrip("/") + file["file_url"],
                    headers={**allowed["headers"], "X-End-User": PREFIX + "other"},
                )
                assert foreign.json()["status_code"] == 10427
                foreign = await client.get(
                    node.rstrip("/") + file["file_url"],
                    headers=callers["denied"]["headers"],
                )
                assert (
                    foreign.status_code == 403 and foreign.json()["status_code"] == 403
                )
            with tenant_execution_scope(2):
                chat = await MessageSessionDao.async_get_one(state["chat_id"])
                assert (
                    chat.api_subject_type == "service_account"
                    and chat.api_subject_id == allowed["id"]
                )
                assert chat.tenant_id == 2 and chat.flow_id == created["id"]
                await MessageSessionDao.delete_session(chat.chat_id)
                await workspace.close_chat(chat.chat_id)
            for node in bootstrap["base_urls"]:
                denied = await client.get(
                    node.rstrip("/") + file["file_url"], headers=allowed["headers"]
                )
                assert denied.json()["status_code"] == 10427
            receipt["checks"].update(
                real_worker_file_delivery=True,
                cross_node_bytes=True,
                range=True,
                end_user_isolation=True,
                other_account_denied=True,
                owner_service_close_revokes_download=True,
            )
            receipt["file"] = file
            receipt["status"] = "passed"
        except Exception as exc:
            receipt["status"] = "failed"
            receipt["failure_classification"] = (
                "third_party_model_overloaded"
                if str(exc) == "third_party_model_overloaded"
                else type(exc).__name__
            )
            raise
        finally:
            await cleanup(state)
            receipt["cleanup"] = {
                "closed_and_deleted": True,
                "method": "normal management APIs; bounded owner-service API-session deletion",
            }
            print(json.dumps(receipt))


if __name__ == "__main__":
    asyncio.run(probe(json.load(sys.stdin)))
