"""Release metadata gates. All image references are fictitious local fixtures."""

import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "package_helm", Path(__file__).parents[1] / "package_helm.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def artifacts():
    source = "b" * 40
    ref = "example.invalid/component@sha256:" + "a" * 64
    return {
        "schema_version": 1,
        "release": "3.2.0-alpha2",
        "source_revision": source,
        "runtime_contract": 2,
        "gateway_sql_contract": "2.0.0",
        "execution_trust_model": "trusted-code",
        "images": {
            name: {
                "reference": ref,
                "platforms": sorted(mod.ARCHITECTURES),
                "source_revision": source,
            }
            for name in set(mod.IMAGE_PATHS) | mod.RUNTIME_IMAGES
        },
        "app_images": {
            name: "example.invalid/" + name.lower() + ":beta1"
            for name in (
                "BISHENG_APP_PYTHON_IMAGE",
                "BISHENG_APP_PYTHON_PREPARER_IMAGE",
                "BISHENG_APP_NODE_IMAGE",
                "BISHENG_APP_NODE_PREPARER_IMAGE",
                "BISHENG_APP_STATIC_IMAGE",
            )
        },
    }


def test_complete_metadata_needs_no_catalog():
    assert len(mod.validate(artifacts(), version="3.2.0-alpha2")) == 20


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "tag",
        "arch",
        "source",
        "contract",
        "trust",
        "app_missing",
        "app_invalid",
    ],
)
def test_incomplete_or_mixed_release_refused(change):
    image_set = artifacts()
    if change == "missing":
        del image_set["images"]["helper"]
    elif change == "tag":
        image_set["images"]["backend"]["reference"] = "example.invalid/backend:latest"
    elif change == "arch":
        image_set["images"]["sandbox"]["platforms"] = ["linux/amd64"]
    elif change == "source":
        image_set["images"]["manager"]["source_revision"] = "c" * 40
    elif change == "contract":
        image_set["runtime_contract"] = 1
    elif change == "trust":
        image_set.pop("execution_trust_model")
    elif change == "app_missing":
        image_set["app_images"].pop("BISHENG_APP_STATIC_IMAGE")
    elif change == "app_invalid":
        image_set["app_images"]["BISHENG_APP_PYTHON_IMAGE"] = "https://host/image:tag"
    with pytest.raises(ValueError):
        mod.validate(image_set, version="3.2.0-alpha2")


def test_package_without_catalog_files(tmp_path, monkeypatch):
    import os
    import shutil
    import tarfile
    import yaml

    image_set = artifacts()
    image_file = tmp_path / "image-set.json"
    image_file.write_text(json.dumps(image_set))
    helm = os.environ.get("HELM_BIN") or shutil.which("helm")
    assert helm
    monkeypatch.setattr(mod, "source_gate", lambda _image_set: None)
    artifact = mod.package(image_file, tmp_path / "out", helm=helm)
    with tarfile.open(artifact) as archive:
        assert not any("runtime-catalog" in name for name in archive.getnames())
        values = yaml.safe_load(archive.extractfile("bisheng/values.yaml").read())
        assert values["config"]["appImages"] == image_set["app_images"]
        assert values["backend"]["image"]["digest"] == "sha256:" + "a" * 64
    assert artifact.with_suffix(".tgz.sha256").is_file()


def test_release_source_must_match_checkout_before_staging(monkeypatch):
    image_set = artifacts()
    monkeypatch.setattr(
        mod.subprocess, "check_output", lambda *_args, **_kwargs: "c" * 40
    )
    with pytest.raises(ValueError, match="not_this_checkout"):
        mod.source_gate(image_set)
    monkeypatch.setattr(
        mod.subprocess,
        "check_output",
        lambda command, **_kwargs: (
            image_set["source_revision"] if "rev-parse" in command else " M source.py"
        ),
    )
    with pytest.raises(ValueError, match="must_be_clean"):
        mod.source_gate(image_set)


def test_ignored_local_deployment_values_are_not_packaged(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("private-values.yaml\n")
    chart = tmp_path / "docker/helm/bisheng"
    chart.mkdir(parents=True)
    (chart / "values.yaml").write_text("public: example\n")
    (chart / "private-values.yaml").write_text("not-for-release: local-fixture\n")
    assert list(mod.chart_sources(tmp_path)) == ["docker/helm/bisheng/values.yaml"]
