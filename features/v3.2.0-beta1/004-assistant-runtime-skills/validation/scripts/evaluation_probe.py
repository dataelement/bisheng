"""Single-row real-model evaluation acceptance in the dedicated API container.

Bootstrap credentials arrive on stdin and stay in memory. Scores are not an
acceptance threshold; this checks execution, ephemeral storage and ownership.
"""

import asyncio
import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from uuid import uuid4

import httpx
from sqlmodel import select

from bisheng.assistant.domain.models.runtime import (
    AssistantWorkspace,
    AssistantWorkspaceFile,
)
from bisheng.assistant.domain.services.workspace_service import WorkspaceService
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.evaluation.domain.models.evaluation import Evaluation
from bisheng.evaluation.domain.services.answer_correctness import CORRECTNESS_PROMPT

PREFIX = "e2e-assistant-evaluation-"


def data(response):
    assert response.status_code == 200, response.status_code
    body = response.json()
    assert body["status_code"] == 200, body["status_code"]
    return body["data"]


async def probe(bootstrap):
    assert bootstrap["tenant_id"] == 2 and bootstrap["owner_user_id"] == 2
    origin = bootstrap["base_url"].rstrip("/")
    owner = {
        "Authorization": "Bearer " + bootstrap["owner_token"],
        "X-Management-Tenant": "2",
    }
    consumer = {"Authorization": "Bearer " + bootstrap["consumer_token"]}
    journal = Path("/tmp/e2e-assistant-evaluation-probe.json")
    receipt = {
        "channel": "assistant_evaluation",
        "model_kind": "real",
        "ac": [12, 42, 46, 53, 66, 68],
        "checks": {},
    }
    workspace = WorkspaceService()
    async with httpx.AsyncClient(timeout=180) as client:

        async def list_rows(headers):
            return data(
                await client.get(
                    origin + "/api/v1/evaluation",
                    headers=headers,
                    params={"limit": 100},
                )
            )["data"]

        async def cleanup(state):
            if not state.get("evaluation_id"):
                journal.unlink()
                return
            with tenant_execution_scope(2):
                async with get_async_db_session() as session:
                    row = (
                        await session.execute(
                            select(Evaluation).where(
                                Evaluation.tenant_id == 2,
                                Evaluation.id == state["evaluation_id"],
                            )
                        )
                    ).scalar_one()
                    assert row.user_id == 2 and row.file_name.startswith(PREFIX)
                    assert row.status in (2, 3), (
                        "running evaluation must finish before cleanup"
                    )
                    paths = [
                        path for path in (row.file_path, row.result_file_path) if path
                    ]
                data(
                    await client.delete(
                        origin + f"/api/v1/evaluation/{row.id}", headers=owner
                    )
                )
                assert row.id not in {item["id"] for item in await list_rows(owner)}
                storage = await get_minio_storage()
                for path in paths:
                    assert path.startswith(
                        ("evaluation/dataset/", "evaluation/result/")
                    )
                    await asyncio.to_thread(
                        storage.minio_client_sync.remove_object, storage.bucket, path
                    )
                await workspace.maintain_tenant()
            journal.unlink()

        if journal.exists():
            await cleanup(json.loads(journal.read_text()))
        state = {}
        journal.write_text(json.dumps(state))
        try:
            app = data(
                await client.get(
                    origin + "/api/v1/assistant/info/" + bootstrap["assistant_id"],
                    headers=owner,
                )
            )
            assert app["name"].startswith("e2e-assistant-") and str(
                app["model_name"]
            ) == str(bootstrap["real_model_id"])
            grader = data(
                await client.get(origin + "/api/v1/llm/evaluation", headers=owner)
            )["data"]["model_id"]
            assert grader in bootstrap["allowed_real_model_ids"]
            with tenant_execution_scope(2), workspace.sync_sessions() as session:
                before = {
                    row.id
                    for row in session.exec(
                        select(AssistantWorkspace).where(
                            AssistantWorkspace.tenant_id == 2,
                            AssistantWorkspace.owner_id == app["id"],
                            AssistantWorkspace.subject_type == "user",
                            AssistantWorkspace.subject_id == 2,
                            AssistantWorkspace.mode == "ephemeral",
                        )
                    ).all()
                }
            name = PREFIX + uuid4().hex[:8]
            question = f"Call bisheng_code_interpreter to write output/{name}.txt containing EVALUATION_EPHEMERAL_109. Then answer only EVAL_DONE_109."
            csv_text = io.StringIO()
            writer = csv.writer(csv_text)
            writer.writerow(["question", "ground_truth"])
            writer.writerow([question, "EVAL_DONE_109"])
            await asyncio.sleep(60)
            created = data(
                await client.post(
                    origin + "/api/v1/evaluation",
                    headers=owner,
                    data={
                        "prompt": CORRECTNESS_PROMPT.prompt.template,
                        "exec_type": "assistant",
                        "unique_id": app["id"],
                        "version": "0",
                    },
                    files={
                        "file": (
                            name + ".csv",
                            csv_text.getvalue().encode(),
                            "text/csv",
                        )
                    },
                )
            )
            state["evaluation_id"] = created["id"]
            journal.write_text(json.dumps(state))
            receipt.update(
                evaluation_id=created["id"],
                assistant_model_id=app["model_name"],
                grader_model_id=grader,
            )
            assert created["id"] not in {
                item["id"] for item in await list_rows(consumer)
            }
            denied = await client.get(
                origin + "/api/v1/evaluation/result/file/download",
                headers=consumer,
                params={"file_url": created["file_path"]},
            )
            assert denied.json()["status_code"] == 403
            for _ in range(80):
                row = next(
                    item
                    for item in await list_rows(owner)
                    if item["id"] == created["id"]
                )
                if row["status"] in (2, 3):
                    break
                await asyncio.sleep(3)
            else:
                raise RuntimeError("evaluation still running; owned journal retained")
            receipt["task_status"] = row["status"]
            if row["status"] == 2:
                description = row.get("description", "")
                receipt["failure_classification"] = (
                    "third_party_model_overloaded"
                    if "currently overloaded" in description
                    else "evaluation_task_failed"
                )
                raise RuntimeError(receipt["failure_classification"])
            allowed = data(
                await client.get(
                    origin + "/api/v1/evaluation/result/file/download",
                    headers=owner,
                    params={"file_url": row["result_file_path"]},
                )
            )
            assert allowed["url"]
            denied = await client.get(
                origin + "/api/v1/evaluation/result/file/download",
                headers=consumer,
                params={"file_url": row["result_file_path"]},
            )
            assert denied.json()["status_code"] == 403
            with tenant_execution_scope(2):
                storage = await get_minio_storage()
                result = await asyncio.to_thread(
                    storage.get_object_sync,
                    bucket_name=storage.bucket,
                    object_name=row["result_file_path"],
                )
                downloaded = await client.get(allowed["url"])
                assert downloaded.status_code == 200 and downloaded.content == result
                parsed = list(csv.DictReader(io.StringIO(result.decode())))
                assert len(parsed) == 2 and parsed[0]["answer"].strip()
                async with workspace.sessions() as session:
                    rows = (
                        (
                            await session.execute(
                                select(AssistantWorkspace).where(
                                    AssistantWorkspace.tenant_id == 2,
                                    AssistantWorkspace.owner_id == app["id"],
                                    AssistantWorkspace.subject_type == "user",
                                    AssistantWorkspace.subject_id == 2,
                                    AssistantWorkspace.mode == "ephemeral",
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    new = [item for item in rows if item.id not in before]
                    assert len(new) == 1 and new[0].state == "closed"
                    files = (
                        (
                            await session.execute(
                                select(AssistantWorkspaceFile).where(
                                    AssistantWorkspaceFile.tenant_id == 2,
                                    AssistantWorkspaceFile.workspace_id == new[0].id,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert any(item.filename == name + ".txt" for item in files)
                    receipt["workspace"] = {
                        "id": new[0].id,
                        "mode": "ephemeral",
                        "state": "closed",
                        "subject_type": new[0].subject_type,
                        "subject_id": new[0].subject_id,
                    }
            receipt["checks"].update(
                single_real_model_question=True,
                normal_default_grading_prompt=True,
                result_csv=True,
                owner_download_admitted=True,
                other_user_hidden_and_denied=True,
                native_executor_created_file=True,
                ephemeral_workspace_closed=True,
            )
            receipt["result"] = {
                "sha256": hashlib.sha256(result).hexdigest(),
                "bytes": len(result),
                "rows_including_totals": len(parsed),
                "scores_used_as_threshold": False,
            }
            receipt["status"] = "passed"
        finally:
            await cleanup(state)
            receipt["cleanup"] = {
                "evaluation_deleted": True,
                "owned_dataset_and_result_objects_removed": True,
            }
            print(json.dumps(receipt))


if __name__ == "__main__":
    asyncio.run(probe(json.load(sys.stdin)))
