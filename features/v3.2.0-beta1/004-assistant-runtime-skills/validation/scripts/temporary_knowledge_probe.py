"""Real Worker input ingestion, assistant retrieval and original-file delivery.

Run in the dedicated API container. Bootstrap credentials arrive on stdin;
only fixture IDs, hashes and check results are exported. Cleanup uses normal
APIs, plus bounded storage-owner operations for temporary vectors and uploads.
"""

import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import websockets
from pymilvus import Collection, connections, utility

from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.services.preview_source_service import (
    PreviewSourceService,
)


def data(response):
    assert response.status_code in (200, 201), response.status_code
    body = response.json()
    assert body["status_code"] == 200, body["status_code"]
    return body["data"]


def graph(model_id, tool_id):
    params = {
        "start_e2e": {
            "guide_word": "",
            "guide_question": [],
            "chat_history": 10,
            "preset_question": [],
        },
        "input_e2e": {
            "form_input": [
                {
                    "key": "source_file",
                    "type": "file",
                    "value": "Source document",
                    "required": True,
                    "file_type": ["txt"],
                    "file_parse_mode": "ingest_to_temp_kb",
                    "file_content_size": 15000,
                    "file_content": "source_content",
                    "file_path": "source_paths",
                    "image_file": "source_images",
                }
            ]
        },
        "agent_e2e": {
            "model_id": model_id,
            "temperature": 0,
            "system_prompt": "Use the temporary document retrieval tool to answer from the uploaded document. Also execute the requested original-file copy.",
            "user_prompt": "Retrieve the delivery code for Aster from the uploaded temporary document. Report TEMP_CODE=<code>. Then call bisheng_code_interpreter to copy the actual uploaded original bytes to output/e2e-assistant-temp-copy.txt without changes. Return the real copied file.",
            "chat_history_flag": {"value": 0},
            "tool_list": [{"key": tool_id}],
            "knowledge_id": {
                "type": "file",
                "value": [{"key": "input_e2e.source_file"}],
            },
            "input_files": ["input_e2e.source_paths"],
            "output_user": True,
            "output": [],
        },
        "output_e2e": {
            "message": {
                "msg": "{{#agent_e2e.output#}}\n{{#agent_e2e.output_deliverables#}}",
                "files": [],
            },
            "output_result": {"type": "", "value": ""},
        },
        "end_e2e": {},
    }
    return {
        "nodes": [
            {
                "id": key,
                "type": "flowNode",
                "data": {
                    "id": key,
                    "type": key.split("_")[0],
                    "name": key,
                    "v": 3 if key.startswith("start_") else 2,
                    "tab": {
                        "value": "form_input" if key.startswith("input_") else "single"
                    },
                    "group_params": [
                        {
                            "name": "parameters",
                            "params": [
                                {
                                    "key": k,
                                    "value": v,
                                    **(
                                        {"tab": "form_input"}
                                        if key.startswith("input_")
                                        and k == "form_input"
                                        else {}
                                    ),
                                }
                                for k, v in values.items()
                            ],
                        }
                    ],
                },
            }
            for key, values in params.items()
        ],
        "edges": [
            {
                "id": f"e{i}",
                "source": source,
                "target": target,
                "sourceHandle": "right_handle",
                "targetHandle": "left_handle",
            }
            for i, (source, target) in enumerate(
                zip(list(params)[:-1], list(params)[1:], strict=True)
            )
        ],
    }


async def probe(bootstrap):
    assert bootstrap["tenant_id"] == 2 and bootstrap["owner_user_id"] == 2
    origin = bootstrap["base_url"].rstrip("/")
    owner = {
        "Authorization": "Bearer " + bootstrap["owner_token"],
        "X-Management-Tenant": "2",
    }
    consumer = {"Authorization": "Bearer " + bootstrap["consumer_token"]}
    journal = Path("/tmp/e2e-assistant-temp-knowledge.json")
    receipt = {
        "channel": "workflow_assistant_temp_knowledge",
        "model_kind": "real",
        "checks": {},
    }
    async with httpx.AsyncClient(timeout=180) as client:

        async def cleanup(state):
            if not state.get("flow_id"):
                journal.unlink()
                return
            flow_id = state["flow_id"]
            assert re.fullmatch(r"[0-9a-f]{32}", flow_id) and state["name"].startswith(
                "e2e-assistant-temp-"
            )
            if state.get("context_id"):
                response = await client.delete(
                    origin
                    + "/api/v1/assistant/runtime/contexts/"
                    + state["context_id"],
                    headers=owner,
                )
                assert response.json()["status_code"] in (200, 10427)
            with tenant_execution_scope(2):
                removed_vectors = 0
                removed_es = 0
                collection = None
                alias = "e2e_temp_cleanup_" + flow_id[:8]
                if state.get("context_id"):
                    config = settings.get_vectors_conf().milvus.connection_args.copy()
                    await asyncio.to_thread(connections.connect, alias=alias, **config)
                    name = "tmp_workflow_data_new_" + str(state["embedding_model_id"])
                    if await asyncio.to_thread(
                        utility.has_collection, name, using=alias
                    ):
                        collection = Collection(name, using=alias)
                if collection is not None:
                    expr = f'knowledge_id == "{flow_id}"'
                    primary = collection.schema.primary_field.name
                    rows = await asyncio.to_thread(
                        collection.query,
                        expr=expr,
                        output_fields=[primary],
                        consistency_level="Strong",
                    )
                    removed_vectors = len(rows)
                    if rows:
                        await asyncio.to_thread(collection.delete, expr=expr)
                        await asyncio.to_thread(collection.flush)
                    assert not await asyncio.to_thread(
                        collection.query,
                        expr=expr,
                        output_fields=[primary],
                        consistency_level="Strong",
                    )
                es = KnowledgeRag.init_es_vectorstore_sync("tmp_workflow_data_new")
                if state.get("context_id") and await asyncio.to_thread(
                    es.client.indices.exists, index="tmp_workflow_data_new"
                ):
                    query = {"term": {"metadata.knowledge_id.keyword": flow_id}}
                    removed_es = (
                        await asyncio.to_thread(
                            es.client.count, index="tmp_workflow_data_new", query=query
                        )
                    )["count"]
                    if removed_es:
                        await asyncio.to_thread(
                            es.client.delete_by_query,
                            index="tmp_workflow_data_new",
                            query=query,
                            refresh=True,
                        )
                    assert (
                        await asyncio.to_thread(
                            es.client.count, index="tmp_workflow_data_new", query=query
                        )
                    )["count"] == 0
                if state.get("context_id"):
                    await asyncio.to_thread(connections.disconnect, alias)
                if state.get("upload_ref"):
                    redis = await get_redis_client()
                    key = "knowledge_preview_upload:" + state["upload_ref"]
                    source = await redis.aget(key)
                    if source is not None:
                        assert source["tenant_id"] == 2 and source["user_id"] == 2
                        object_name = source["object_name"]
                    else:
                        object_name = state["object_name"]
                    assert object_name.startswith("uploads/2/2/")
                    storage = await get_minio_storage()
                    await asyncio.to_thread(
                        storage.minio_client_sync.remove_object,
                        storage.tmp_bucket,
                        object_name,
                    )
                    await redis.adelete(key)
                    await redis.adelete(
                        PreviewSourceService._owned_key(storage.tmp_bucket, object_name)
                    )
            response = await client.get(
                origin + "/api/v1/flows/" + flow_id, headers=owner
            )
            if response.json()["status_code"] != 404:
                assert data(response)["name"] == state["name"]
                data(
                    await client.delete(
                        origin + "/api/v1/flows/" + flow_id, headers=owner
                    )
                )
            assert (
                await client.get(origin + "/api/v1/flows/" + flow_id, headers=owner)
            ).json()["status_code"] == 404
            receipt["cleanup"] = {
                "flow_deleted": True,
                "context_closed": True,
                "removed_vector_rows": removed_vectors,
                "removed_es_rows": removed_es,
                "owned_upload_removed": bool(state.get("upload_ref")),
                "remaining_fixture_vectors": 0,
            }
            journal.unlink()

        if journal.exists():
            await cleanup(json.loads(journal.read_text()))
        knowledge = data(
            await client.get(origin + "/api/v1/llm/knowledge", headers=owner)
        )["data"]
        state = {
            "name": "e2e-assistant-temp-" + uuid4().hex[:8],
            "embedding_model_id": knowledge["embedding_model_id"],
        }
        journal.write_text(json.dumps(state))
        journal.chmod(0o600)
        try:
            created = data(
                await client.post(
                    origin + "/api/v1/workflow/create",
                    headers=owner,
                    json={
                        "name": state["name"],
                        "data": graph(bootstrap["model_id"], bootstrap["code_tool_id"]),
                    },
                )
            )
            state["flow_id"] = created["id"]
            journal.write_text(json.dumps(state))
            saved = data(
                await client.get(
                    origin + "/api/v1/flows/" + created["id"], headers=owner
                )
            )
            assert saved["name"] == state["name"]
            path = origin + "/api/v1/upload/" + created["id"]
            text = b"Project Aster delivery code is ORBIT-731.\n" * 40
            denied = await client.post(
                path,
                headers=consumer,
                files={"file": (state["name"] + ".txt", text, "text/plain")},
            )
            assert denied.json()["status_code"] == 403
            uploaded = data(
                await client.post(
                    path,
                    headers=owner,
                    files={"file": (state["name"] + ".txt", text, "text/plain")},
                )
            )
            state["upload_ref"] = uploaded["preview_upload_ref"]
            journal.write_text(json.dumps(state))
            with tenant_execution_scope(2):
                redis = await get_redis_client()
                upload_source = await redis.aget(
                    "knowledge_preview_upload:" + state["upload_ref"]
                )
                assert upload_source["tenant_id"] == 2 and upload_source["user_id"] == 2
                state["object_name"] = upload_source["object_name"]
                journal.write_text(json.dumps(state))
            context = data(
                await client.post(
                    origin + "/api/v1/assistant/runtime/contexts",
                    headers=owner,
                    json={
                        "workflow_id": created["id"],
                        "node_id": "agent_e2e",
                        "debug": True,
                    },
                )
            )
            state["context_id"] = context["context_id"]
            journal.write_text(json.dumps(state))
            receipt.update(
                flow_id=created["id"],
                context_id=context["context_id"],
                input_sha256=hashlib.sha256(text).hexdigest(),
                input_bytes=len(text),
                model_id=bootstrap["model_id"],
            )

            async def heartbeat():
                while True:
                    await asyncio.sleep(30)
                    data(
                        await client.post(
                            origin
                            + "/api/v1/assistant/runtime/contexts/"
                            + context["context_id"]
                            + "/heartbeat",
                            headers=owner,
                        )
                    )

            renewal = asyncio.create_task(heartbeat())
            frames = []
            try:
                await asyncio.sleep(60)
                uri = (
                    origin.replace("http://", "ws://").replace("https://", "wss://")
                    + "/api/v1/workflow/chat/"
                    + created["id"]
                )
                async with websockets.connect(
                    uri, additional_headers=owner, proxy=None
                ) as socket:
                    await socket.send(
                        json.dumps(
                            {
                                "action": "init_data",
                                "flow_id": created["id"],
                                "execution_mode": "preview",
                                "data": saved["data"],
                                "assistant_context_ids": {
                                    "agent_e2e": context["context_id"]
                                },
                            }
                        )
                    )
                    async with asyncio.timeout(300):
                        while True:
                            frame = json.loads(await socket.recv())
                            frames.append(frame)
                            if frame.get("category") == "input":
                                schema = frame["message"]["input_schema"]
                                assert (
                                    schema["key"] == "form_input"
                                    and schema["tab"] == "form_input"
                                    and len(schema["value"]) == 1
                                )
                                key = schema["value"][0]["key"]
                                await socket.send(
                                    json.dumps(
                                        {
                                            "action": "input",
                                            "flow_id": created["id"],
                                            "data": {
                                                "input_e2e": {
                                                    "data": {
                                                        key: [uploaded["file_path"]]
                                                    },
                                                    "message_id": frame.get(
                                                        "message_id"
                                                    ),
                                                    "message": "Synthetic temporary document",
                                                }
                                            },
                                        }
                                    )
                                )
                            if frame.get("category") == "error":
                                receipt["failure"] = frame["message"]
                                if "currently overloaded" in json.dumps(frame):
                                    receipt["status"] = "external_overload_ignored"
                                    return receipt
                                raise AssertionError(
                                    "workflow error; inspect private probe log"
                                )
                            if frame.get("type") == "close":
                                break
            finally:
                renewal.cancel()
                renewed = (await asyncio.gather(renewal, return_exceptions=True))[0]
                if isinstance(renewed, BaseException) and not isinstance(
                    renewed, asyncio.CancelledError
                ):
                    raise renewed
            finished = [
                f["message"]
                for f in frames
                if f.get("category") == "node_run" and f.get("type") == "end"
            ]
            agent = next(item for item in finished if item["node_id"] == "agent_e2e")
            assert not agent.get("reason")
            log = [item for group in agent["log_data"] for item in group]
            assert any(
                item["type"] == "tool" and "knowledge" in item["key"] for item in log
            )
            assert any(
                item["type"] == "tool" and item["key"] == "bisheng_code_interpreter"
                for item in log
            )
            files = next(
                item["value"] for item in log if item["type"] == "assistant_files"
            )
            assert (
                len(files) == 1
                and files[0]["file_name"] == "e2e-assistant-temp-copy.txt"
            )
            for base in bootstrap["peer_base_urls"]:
                downloaded = await client.get(
                    base.rstrip("/") + files[0]["file_url"], headers=owner
                )
                assert downloaded.status_code == 200 and downloaded.content == text
                assert (
                    await client.get(
                        base.rstrip("/") + files[0]["file_url"], headers=consumer
                    )
                ).json()["status_code"] == 10427
            output = "\n".join(
                f["message"]["msg"] for f in frames if f.get("category") == "output_msg"
            )
            assert "TEMP_CODE=ORBIT-731" in output and "{{#" not in output
            receipt.update(
                status="passed",
                node_execution_id=agent["unique_id"],
                file=files[0],
                tool_keys=[item["key"] for item in log if item["type"] == "tool"],
            )
            receipt["checks"].update(
                real_input_node_ingestion=True,
                actual_temporary_knowledge_tool=True,
                original_bytes_copied=True,
                downstream_variables=True,
                cross_node_download=True,
                unauthorized_upload_and_download_denied=True,
            )
        finally:
            await cleanup(state)
            print(json.dumps(receipt, ensure_ascii=False), flush=True)
    return receipt


if __name__ == "__main__":
    asyncio.run(probe(json.load(sys.stdin)))
