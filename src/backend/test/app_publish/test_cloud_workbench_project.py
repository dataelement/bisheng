"""F005: a kind=workbench package is split into a validated workbench package and a service snapshot."""

import json
import tarfile

import pytest

from bisheng.app_publish.domain.schemas.app_manifest import AppManifest
from bisheng.app_publish.domain.services import cloud_workbench_project as module
from bisheng.common.errcode.app_publish import AppPackageInvalidError

PATCH = "- insert:\n    - id: example-workbench\n      name: dsh-example-workbench\n"


def _manifest(**overrides):
    body = {
        "manifest_version": 2,
        "kind": "workbench",
        "workbench": {},
        "name": "bidread",
        "slug": "bidread",
        "runtime": "python3.11",
        "port": 8080,
    }
    body.update(overrides)
    return AppManifest.model_validate(body)


def _project(tmp_path, *, workbench=True, service=True, valid=True):
    root = tmp_path / "project"
    root.mkdir()
    (root / "bisheng-app.yaml").write_text("manifest_version: 2\nkind: workbench\nname: bidread\n")
    if workbench:
        wb = root / "workbench"
        wb.mkdir()
        if valid:
            package = {
                "name": "dsh-example-workbench",
                "version": "1.2.0",
                "main": "./desktop.js",
                "exports": {".": "./desktop.js", "./client": "./client.js"},
                "repository": "git+https://github.com/example/dsh-example-workbench.git",
                "dsh": {
                    "bundle": {"patch": "./cordis.patch.yml"},
                    "client": {"platform": "web", "inject": ["dsh-desktop-workbenches"]},
                },
            }
            (wb / "package.json").write_text(json.dumps(package))
            (wb / "desktop.js").write_text("export const apply = () => null")
            (wb / "client.js").write_text("export const client = true")
            (wb / "cordis.patch.yml").write_text(PATCH)
        else:
            (wb / "README.md").write_text("no package.json here")
    if service:
        svc = root / "service"
        (svc / "lib").mkdir(parents=True)
        (svc / "main.py").write_text("print('hi')")
        (svc / "lib" / "util.py").write_text("x = 1")
    return root


def test_inspect_validates_the_workbench_package_and_locates_the_service(tmp_path):
    root = _project(tmp_path)
    project = module.inspect_project(root, _manifest())
    assert project.service_root == root / "service"
    assert project.workbench_manifest["package_name"] == "dsh-example-workbench"
    assert project.workbench_manifest["version"] == "1.2.0"
    with tarfile.open(fileobj=__import__("io").BytesIO(project.workbench_package), mode="r:gz") as tar:
        names = sorted(member.name for member in tar.getmembers() if member.isfile())
    assert names == [
        "package/client.js",
        "package/cordis.patch.yml",
        "package/desktop.js",
        "package/package.json",
    ]


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"workbench": False}, "workbench_package_missing"),
        ({"service": False}, "workbench_service_missing"),
        ({"valid": False}, "workbench_package_invalid"),
    ],
)
def test_inspect_refuses_a_broken_project_as_a_precheck_failure(tmp_path, kwargs, reason):
    root = _project(tmp_path, **kwargs)
    with pytest.raises(AppPackageInvalidError) as refused:
        module.inspect_project(root, _manifest())
    assert refused.value.kwargs["details"]["reason"] == reason
    assert refused.value.code == 16202


def test_repack_keeps_only_the_manifest_and_the_service(tmp_path):
    root = _project(tmp_path)
    project = module.inspect_project(root, _manifest())
    snapshot = module.repack_service(root, project, tmp_path / "snapshot.tar.gz")
    with tarfile.open(snapshot, mode="r:gz") as tar:
        names = sorted(member.name for member in tar.getmembers() if member.isfile())
    assert names == ["bisheng-app.yaml", "lib/util.py", "main.py"]


def test_workbench_package_key_sits_beside_the_code_snapshot():
    assert module.workbench_package_key("app-1", "v-1") == "apps/app-1/versions/v-1/workbench.tgz"


def test_with_package_identity_records_the_validated_package_and_ignores_the_file(tmp_path):
    """F009: the stored manifest carries the package name / version from the
    validated workbench package, replacing whatever the project file claimed."""
    project = module.inspect_project(_project(tmp_path), _manifest())
    claimed = _manifest(workbench={"package_name": "dsh-other", "package_version": "9.9.9"})
    recorded = module.with_package_identity(claimed, project)
    assert recorded.workbench.package_name == "dsh-example-workbench"
    assert recorded.workbench.package_version == "1.2.0"
    assert recorded.workbench.package == "workbench" and recorded.workbench.service == "service"
    # The original manifest is untouched and the record still validates as a manifest.
    assert claimed.workbench.package_name == "dsh-other"
    dumped = recorded.model_dump()
    assert dumped["workbench"]["package_version"] == "1.2.0"
    assert AppManifest.model_validate(dumped).workbench.package_name == "dsh-example-workbench"
