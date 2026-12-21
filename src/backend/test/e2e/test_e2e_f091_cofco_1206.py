"""Read-only smoke tests for a deployed 1206 image and disposable fixtures."""

import os

import httpx
import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("F091_E2E") != "1", reason="requires deployed 1206 test fixtures"),
]


def response_envelope(response: httpx.Response) -> dict:
    body = response.json()
    assert {"status_code", "status_message", "data"} <= body.keys()
    return body


async def test_folder_manifest_and_authorized_file_stream():
    """AC-01 and AC-02: enumerate a known tree and recheck access while streaming."""
    space_id = int(os.environ["F091_E2E_SPACE_ID"])
    folder_id = int(os.environ["F091_E2E_FOLDER_ID"])
    file_id = int(os.environ["F091_E2E_PDF_ID"])
    base_url = os.environ["F091_E2E_BASE_URL"].rstrip("/")
    manifest_route = f"/api/v1/knowledge/space/{space_id}/files/download-manifest"
    download_route = f"/api/v1/knowledge/space/{space_id}/files/{file_id}/download"
    selection = {"file_ids": [], "folder_ids": [folder_id]}
    async with httpx.AsyncClient(
        base_url=base_url, headers={"Cookie": os.environ["F091_E2E_ALLOWED_COOKIE"]}
    ) as client:
        cursor = None
        visited = set()
        entries = []
        while True:
            response = await client.post(manifest_route, json={**selection, "cursor": cursor})
            assert response.status_code == 200
            page = response_envelope(response)
            assert page["status_code"] == 200
            entries.extend(page["data"]["entries"])
            cursor = page["data"]["next_cursor"]
            if cursor is None:
                break
            assert cursor not in visited
            visited.add(cursor)

        chosen = [entry for entry in entries if entry["file_id"] == file_id]
        assert len(chosen) == 1
        assert len(chosen[0]["path"]) > 1
        query = {"revision": chosen[0]["revision"]}
        async with client.stream("GET", download_route, params=query) as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"] == "application/octet-stream"
            assert (await anext(stream.aiter_bytes())).startswith(b"%PDF-")

    async with httpx.AsyncClient(
        base_url=base_url, headers={"Cookie": os.environ["F091_E2E_OTHER_TENANT_COOKIE"]}
    ) as client:
        denied = response_envelope(await client.get(download_route, params=query))
        assert denied["status_code"] == 18000


async def test_processed_pdf_reports_terminal_status_to_assistant():
    """AC-03 and AC-04: a newly parsed PDF has page count and no active estimate."""
    base_url = os.environ["F091_E2E_BASE_URL"].rstrip("/")
    file_id = int(os.environ["F091_E2E_PDF_ID"])
    space_id = int(os.environ["F091_E2E_SPACE_ID"])
    headers = {"Authorization": f"Bearer {os.environ['F091_E2E_PAT']}"}
    async with httpx.AsyncClient(base_url=base_url, headers=headers) as client:
        response = await client.get("/api/v2/filelib/file/list", params={"knowledge_id": space_id, "file_ids": file_id})
        assert response.status_code == 200
        result = response_envelope(response)
        assert result["status_code"] == 200
        (row,) = result["data"]["data"]
        assert row["id"] == file_id and row["status"] == 2
        assert row["pdf_parse"]["phase"] == "terminal"
        assert row["pdf_parse"]["page_count"] > 0
        assert row["pdf_parse"].get("estimated_completion_at") is None
