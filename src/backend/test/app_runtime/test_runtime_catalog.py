"""F003: release metadata cannot depend on mounted platform settings."""

import hashlib
import json
import os
import subprocess
import sys

import pytest

from bisheng.app_runtime.domain.schemas import runtime_catalog as metadata
from test.app_runtime.test_runtime_profiles import definition
from test.app_runtime.test_system_profiles import catalog


@pytest.fixture
def bundled(tmp_path, monkeypatch):
    documents = []
    for language in ("python3.11", "node20", "static"):
        document = definition()
        document.update(code=language.replace(".", ""), language=language)
        documents.append(document)
    fingerprints = {}
    for registry in ("cr", "dockerhub"):
        root = tmp_path / registry
        root.mkdir()
        catalog(root, documents)
        lock = json.loads((root / "catalog.lock.json").read_text())
        lock.update(release="3.2.0-beta1", source_revision="source")
        (root / "catalog.lock.json").write_text(json.dumps(lock))
        fingerprints[registry] = lock["catalog_sha256"]
    monkeypatch.setattr(metadata, "bundled_catalog_root", lambda: tmp_path / "cr")
    return tmp_path, fingerprints


@pytest.mark.parametrize("invalid", [None, "release", "source", "fingerprint", "coverage", "tampered"])
def test_embedded_release_build_gate(bundled, invalid):
    root, fingerprints = bundled
    release, source = "v3.2.0-beta1", "source"
    if invalid == "release":
        release = "v3.1.0"
    elif invalid == "source":
        source = "other"
    elif invalid == "fingerprint":
        fingerprints["cr"] = "0" * 64
    elif invalid == "coverage":
        del fingerprints["dockerhub"]
    elif invalid == "tampered":
        (root / "dockerhub" / "catalog.json").write_text("{}")
    if invalid:
        with pytest.raises(ValueError, match=r"runtime_catalog|official_catalog"):
            metadata.verify_bundled_catalogs(release, source, fingerprints)
    else:
        metadata.verify_bundled_catalogs(release, source, fingerprints)


def test_metadata_module_import_without_platform_settings(tmp_path):
    environment = dict(os.environ, config=str(tmp_path / "absent.yaml"))
    result = subprocess.run(
        [sys.executable, "-c", "from bisheng.app_runtime.domain.schemas.runtime_catalog import load_official_catalog"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_bundled_registry_is_explicit_and_rejects_paths(monkeypatch):
    monkeypatch.setenv("BISHENG_RUNTIME_CATALOG_REGISTRY", "dockerhub")
    assert metadata.bundled_catalog_root().name == "dockerhub"
    monkeypatch.setenv("BISHENG_RUNTIME_CATALOG_REGISTRY", "../other")
    with pytest.raises(ValueError, match="registry_invalid"):
        metadata.bundled_catalog_root()


def test_missing_language_defaults_fail_build_even_with_valid_hash(bundled):
    root, fingerprints = bundled
    path = root / "cr" / "catalog.json"
    document = json.loads(path.read_text())
    del document["defaults"]["static"]
    path.write_text(json.dumps(document))
    fingerprints["cr"] = hashlib.sha256(path.read_bytes()).hexdigest()
    lock = root / "cr" / "catalog.lock.json"
    lock.write_text(json.dumps({**json.loads(lock.read_text()), "catalog_sha256": fingerprints["cr"]}))
    with pytest.raises(ValueError, match="metadata_mismatch"):
        metadata.verify_bundled_catalogs("3.2.0-beta1", "source", fingerprints)
