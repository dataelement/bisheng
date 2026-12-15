"""A cloud application keeps exactly one enterprise workbench identity."""

import io
import json
import tarfile
from unittest.mock import AsyncMock

import pytest

from bisheng.app_publish.domain.services import package_service
from bisheng.dsh_market.domain import cloud_workbench_publish as module
from test.dsh_market.test_cloud_workbench_publish import publish as publish
from test.dsh_market.test_cloud_workbench_publish import service as service
from test.dsh_market.test_workbench import archive


async def test_same_application_cannot_acquire_a_second_workbench_binding(service, publish, monkeypatch):
    first = await publish()
    with tarfile.open(fileobj=io.BytesIO(archive()), mode="r:gz") as tar:
        package = json.load(tar.extractfile("package/package.json"))
    package["name"] = "dsh-renamed-workbench"
    package["repository"] = "git+https://github.com/other/renamed-workbench.git"
    changed = archive(
        "1.1.0",
        extra={
            "package/package.json": json.dumps(package).encode(),
            "package/cordis.patch.yml": b"- insert:\n    - id: renamed-workbench\n      name: dsh-renamed-workbench\n",
        },
    )
    monkeypatch.setattr(package_service, "fetch_package", AsyncMock(return_value=changed))
    with pytest.raises(module.CloudWorkbenchRegistrationError, match="package name cannot change"):
        await module.register_release(
            tenant_id=2, app_id="app-1", version_id="v-2", publisher_user_id=30, display_name="Renamed"
        )
    records = service.repository.list(2)["data"]
    assert [record["id"] for record in records] == [first["id"]]
