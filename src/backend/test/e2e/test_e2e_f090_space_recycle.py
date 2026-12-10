"""Live recycle round trip for a disposable parsed file in a writable space."""

import asyncio
import os
import time

import httpx
import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("F090_E2E") != "1", reason="requires a disposable F090 file"),
]


@pytest.mark.asyncio
async def test_trash_and_restore_the_same_file_via_open_api():
    space_id = int(os.environ["F090_E2E_SPACE_ID"])
    file_id = int(os.environ["F090_E2E_FILE_ID"])
    base_url = os.environ["F090_E2E_BASE_URL"].rstrip("/")
    token = os.environ["F090_E2E_PAT"]
    query = {"knowledge_id": space_id, "file_ids": file_id}
    selection = {"knowledge_id": space_id, "ids": [file_id]}

    async with httpx.AsyncClient(
        base_url=f"{base_url}/api/v2/filelib/",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        async def call(method, endpoint, **kwargs):
            response = await client.request(method, endpoint, **kwargs)
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["status_code"] == 200, payload
            return payload["data"]

        original = (await call("GET", "file/list", params=query))["data"]
        assert len(original) == 1 and original[0]["status"] == 2
        moved = await call("POST", "recycle_bin/trash", json=selection)
        assert moved["items"][0]["decision"] == "direct", moved

        try:
            hidden = await call("GET", "file/list", params=query)
            assert not hidden["data"], hidden
            trash = await call("GET", "recycle_bin", params={
                "knowledge_id": space_id, "keyword": original[0]["file_name"],
            })
            assert any(item["resource_id"] == file_id and item["can_restore"] for item in trash["data"])
        finally:
            restored = await call("POST", "recycle_bin/restore", json=selection)
            assert restored["items"][0]["decision"] in {"direct", "queued"}, restored
            deadline = time.monotonic() + 90
            while True:
                live = (await call("GET", "file/list", params=query))["data"]
                if live:
                    assert live[0]["id"] == file_id
                    assert live[0]["parent_id"] == original[0]["parent_id"]
                    break
                assert time.monotonic() < deadline, restored
                await asyncio.sleep(2)
