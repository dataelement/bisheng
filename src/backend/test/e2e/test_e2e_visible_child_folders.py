"""Read-only F014 release checks for a dedicated tenant with pre-provisioned fixtures."""

import os

import httpx
import pytest

from test.e2e.helpers.api import API_BASE, assert_resp_200
from test.e2e.helpers.auth import auth_headers

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not os.getenv("F014_SPACE_ID"), reason="requires dedicated F014 deployment and identities"),
]


@pytest.mark.parametrize("role", ["member", "admin"])
async def test_visible_folders_match_expansion(role):
    """AC-01, AC-02, AC-03, AC-04: one root folder containing a child hidden from the member."""
    assert os.environ["E2E_API_BASE"]
    space_id = int(os.environ["F014_SPACE_ID"])
    headers = auth_headers(os.environ[f"F014_{role.upper()}_TOKEN"])
    base = f"{API_BASE}/knowledge/space"
    async with httpx.AsyncClient(headers=headers, timeout=30) as client:
        data = assert_resp_200(await client.get(f"{base}/list", params={"keyword": "e2e-f014-"}))
        root = next(row for row in data["data"] if row["id"] == space_id)
        assert root["name"].startswith("e2e-f014-") and root["tenant_id"] == int(os.environ["F014_TENANT_ID"])
        assert root["has_child_folders"] is True
        url = f"{base}/{space_id}/children"
        [folder] = assert_resp_200(await client.get(url, params={"file_type": 0}))["data"]
        visible = assert_resp_200(await client.get(url, params={"file_type": 0, "parent_id": folder["id"]}))
        assert folder["has_child_folders"] is bool(visible["data"]) is (role == "admin")
