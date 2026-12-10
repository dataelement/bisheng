"""Live smoke test for the personal-token upload and tag flow.

Use a disposable space with file upload approval off and an employee token
issued after enabling tenant write access. Set F089_E2E=1, F089_E2E_BASE_URL,
F089_E2E_SPACE_ID, and F089_E2E_PAT. Remove the test space after the run.
"""

import asyncio
import os
import time
from uuid import uuid4

import httpx
import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("F089_E2E") != "1", reason="requires a dedicated F089 test space"),
]


async def call(client: httpx.AsyncClient, method: str, route: str, **kwargs):
    response = await client.request(method, route, **kwargs)
    assert response.status_code == 200, response.text
    envelope = response.json()
    assert envelope["status_code"] == 200, envelope
    assert "status_message" in envelope
    return envelope["data"]


@pytest.mark.asyncio
async def test_confirmed_upload_and_tags_through_public_filelib():
    base_url = os.environ["F089_E2E_BASE_URL"].rstrip("/")
    space_id = int(os.environ["F089_E2E_SPACE_ID"])
    token = os.environ["F089_E2E_PAT"]
    name = f"e2e-f089-{uuid4().hex[:12]}"

    async with httpx.AsyncClient(
        base_url=f"{base_url}/api/v2/filelib/",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        folder = await call(client, "POST", f"folder/{space_id}", json={"name": name})
        upload = await call(
            client, "POST", f"file/{space_id}",
            data={"parent_id": folder["id"]},
            files={"file": (f"{name}.txt", b"Onboarding reference for the file library smoke test.")},
        )
        assert upload["decision"] == "direct", upload
        file_id = upload["file_id"]
        assert file_id

        deadline = time.monotonic() + 60
        params = {"knowledge_id": space_id, "file_ids": file_id}
        while True:
            page = await call(client, "GET", "file/list", params=params)
            assert len(page["data"]) == 1, page
            file = page["data"][0]
            assert file["parent_id"] == folder["id"], file
            if file["status"] == 2:
                break
            assert file["status"] in {1, 4, 5} and time.monotonic() < deadline, file
            await asyncio.sleep(2)

        tag = await call(client, "POST", f"tag/{space_id}", json={"tag_name": name})
        tagged = await call(
            client, "POST", "file/tags",
            json={
                "knowledge_id": space_id, "file_id": file_id, "tag_ids": [tag["id"]],
                "expected_tag_ids": [item["id"] for item in file["tags"]],
            },
        )
        assert tagged["tag_ids"] == [tag["id"]]
        updated = await call(client, "GET", "file/list", params=params)
        assert updated["data"][0]["tags"] == [{"id": tag["id"], "name": name}]
