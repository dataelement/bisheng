"""Run inside the dedicated test API container after normal API guest-link setup.

HTTP/WS assertions use anonymous clients. The finalizer uses owner services only
to remove the explicitly journaled test workspaces/session; it is not API proof.
No nonce, receipt, credentials, provider response or configuration is printed.
"""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import httpx
import websockets

from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.assistant import AssistantDao
from bisheng.database.models.session import MessageSessionDao


def data(response):
    assert response.status_code == 200, response.status_code
    body = response.json()
    assert body["status_code"] == 200, body["status_code"]
    return body["data"]


async def probe(args):
    assert args.tenant_id > 1
    origin = args.base_url.rstrip("/")
    journal = Path("/tmp/e2e-assistant-public-" + args.assistant_id + ".json")
    workspace = WorkspaceService()
    receipt = {
        "channel": "public_v3",
        "ac": [40, 41, 53, 55, 56, 60, 61, 66, 68],
        "checks": {},
    }

    async def cleanup(state):
        for identifier in state["contexts"]:
            async with workspace.sessions() as session:
                row = await workspace.repository.aget_workspace(session, identifier)
                assert (
                    row is not None
                    and row.owner_id == args.assistant_id
                    and row.subject_type == "public_v3"
                )
            await workspace.close(identifier)
        chat = await MessageSessionDao.async_get_one(state["chat_id"])
        if chat is not None:
            assert (
                chat.tenant_id == args.tenant_id and chat.flow_id == args.assistant_id
            )
            assert chat.api_subject_type == "public_v3"
            await MessageSessionDao.delete_session(chat.chat_id)
            await workspace.close_chat(chat.chat_id)
            assert (await MessageSessionDao.async_get_one(chat.chat_id)).is_delete
        await workspace.maintain_tenant()
        for identifier in state["contexts"]:
            async with workspace.sessions() as session:
                row = await workspace.repository.aget_workspace(session, identifier)
                assert (
                    row.state == "closed"
                    and not row.cleanup_pending
                    and row.cleanup_error is None
                )
        journal.unlink()

    with tenant_execution_scope(args.tenant_id):
        app = await AssistantDao.aget_one_assistant(args.assistant_id)
        assert (
            app is not None
            and app.tenant_id == args.tenant_id
            and app.name.startswith("e2e-assistant-")
        )
        if journal.exists():
            await cleanup(json.loads(journal.read_text()))
        state = {"contexts": [], "chat_id": uuid4().hex}
        journal.write_text(json.dumps(state))
        try:
            async with (
                httpx.AsyncClient(timeout=180) as first,
                httpx.AsyncClient(timeout=180) as second,
            ):
                info = data(await first.get(f"{origin}/api/v3/assistant/info/{app.id}"))
                assert info["id"] == app.id
                contexts = []
                for client in (first, second):
                    context = data(
                        await client.post(
                            f"{origin}/api/v3/assistant/{app.id}/contexts",
                            json={"assistant_id": app.id},
                        )
                    )
                    contexts.append(context)
                    state["contexts"].append(context["context_id"])
                    journal.write_text(json.dumps(state))
                assert first.cookies.get("assistant_guest_nonce") != second.cookies.get(
                    "assistant_guest_nonce"
                )
                original = b"PUBLIC_FIRST_TURN_ORIGINAL_109\n" * 400
                filename = "e2e-assistant-public-original.txt"
                uploaded = []
                for client, context in zip((first, second), contexts, strict=True):
                    uploaded.append(
                        data(
                            await client.post(
                                f"{origin}/api/v3/assistant/{app.id}/contexts/{context['context_id']}/attachments",
                                headers={
                                    "X-Assistant-Upload-Receipt": context[
                                        "upload_receipt"
                                    ]
                                },
                                files={"file": (filename, original, "text/plain")},
                            )
                        )
                    )
                assert uploaded[0]["file_id"] != uploaded[1]["file_id"]
                for client, context, upload_receipt in (
                    (second, contexts[0], contexts[0]["upload_receipt"]),
                    (first, contexts[1], contexts[0]["upload_receipt"]),
                    (first, contexts[0], contexts[0]["upload_receipt"] + "invalid"),
                ):
                    denied = await client.post(
                        f"{origin}/api/v3/assistant/{app.id}/contexts/{context['context_id']}/attachments",
                        headers={"X-Assistant-Upload-Receipt": upload_receipt},
                        files={"file": (filename, b"forbidden", "text/plain")},
                    )
                    assert denied.json()["status_code"] == 10427
                for suffix in ("", "/metadata"):
                    denied = await first.get(
                        origin + uploaded[0]["file_url"] + suffix,
                        headers={
                            "X-Assistant-Upload-Receipt": contexts[0]["upload_receipt"]
                        },
                    )
                    assert denied.status_code == 401
                receipt["checks"].update(
                    nonce_receipt_isolation=True,
                    unauthenticated_file_access_denied=True,
                )
                result_name = "e2e-assistant-public-" + uuid4().hex[:8] + ".txt"
                uri = origin.replace("http://", "ws://").replace("https://", "wss://")
                uri += f"/api/v3/assistant/chat/{app.id}?chat_id={state['chat_id']}"
                headers = {
                    "Cookie": "assistant_guest_nonce="
                    + first.cookies.get("assistant_guest_nonce")
                }
                frames, files = [], []
                async with websockets.connect(
                    uri, additional_headers=headers, proxy=None, open_timeout=30
                ) as socket:
                    await asyncio.sleep(60)
                    await socket.send(
                        json.dumps(
                            {
                                "flow_id": app.id,
                                "chat_id": state["chat_id"],
                                "chatHistory": [],
                                "inputs": {
                                    "input": "Call bisheng_code_interpreter to copy the uploaded original file "
                                    f"into output/{result_name} without changing any bytes. Return the actual file.",
                                    "context_id": contexts[0]["context_id"],
                                    "files": [uploaded[0]],
                                },
                            }
                        )
                    )
                    async with asyncio.timeout(180):
                        while True:
                            frame = json.loads(await socket.recv())
                            frames.append(frame)
                            assert frame.get("category") != "error", str(
                                frame.get("message")
                            )[:300]
                            files.extend(frame.get("files") or [])
                            if frame.get("type") == "close":
                                break
                result = next(
                    file for file in files if file["file_name"] == result_name
                )
                assert any(
                    f.get("category") == "tool"
                    and "bisheng_code_interpreter" in json.dumps(f)
                    for f in frames
                )
                assert result["content_hash"] == hashlib.sha256(original).hexdigest()
                rows = await workspace.files(contexts[0]["context_id"])
                for descriptor in (uploaded[0], result):
                    row = next(row for row in rows if row.id == descriptor["file_id"])
                    assert workspace.store.get(row.object_key) == original
                    assert (
                        await first.get(origin + descriptor["file_url"])
                    ).status_code == 401
                receipt["checks"].update(
                    first_turn_original_copy=True,
                    native_executor=True,
                    stored_bytes_match=True,
                )
                receipt["file"] = {
                    k: result[k]
                    for k in ("file_id", "file_name", "size", "content_hash")
                }
                receipt["frame_count"] = len(frames)
                receipt["chat_id"] = state["chat_id"]
        finally:
            await cleanup(state)
            receipt["cleanup"] = {
                "workspace_ids": state["contexts"],
                "closed": True,
                "method": "bounded owner services",
            }
            print(json.dumps(receipt))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--assistant-id", required=True)
    parser.add_argument("--tenant-id", required=True, type=int)
    asyncio.run(probe(parser.parse_args()))
