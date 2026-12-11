"""Release-owned Vibe metadata; no database, credentials or platform settings imports."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from bisheng.app_runtime.domain.schemas.runtime_delivery import RuntimeProfileDefinition


def bundled_catalog_root():
    registry = os.getenv("BISHENG_RUNTIME_CATALOG_REGISTRY", "cr")
    if registry not in {"cr", "dockerhub"}:
        raise ValueError("official_catalog_registry_invalid")
    return Path(__file__).resolve().parents[2] / "data" / "runtime-catalog" / registry


def load_official_catalog(root=None):
    try:
        root = Path(root) if root is not None else bundled_catalog_root()
        raw = (root / "catalog.json").read_bytes()
        lock = json.loads((root / "catalog.lock.json").read_text())
        if (
            len(raw) > 4 * 1024 * 1024
            or lock.get("schema_version") != 1
            or not isinstance(lock.get("release"), str)
            or not lock["release"]
            or hashlib.sha256(raw).hexdigest() != lock.get("catalog_sha256")
        ):
            raise ValueError()
        document = json.loads(raw)
        profiles = [RuntimeProfileDefinition.model_validate(value) for value in document["profiles"]]
        if not profiles or any(not value.official for value in profiles):
            raise ValueError()
        identities = [f"{value.code}@{value.revision}" for value in profiles]
        if len(identities) != len(set(identities)) or not isinstance(document.get("defaults"), dict):
            raise ValueError()
        for language, reference in document["defaults"].items():
            if reference not in identities or profiles[identities.index(reference)].language != language:
                raise ValueError()
        return lock, profiles, document["defaults"]
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        raise ValueError("official_catalog_invalid") from None


def verify_bundled_catalogs(release, source_revision, fingerprints):
    """Build gate: labels and embedded metadata must describe the same artifacts."""
    if not release or not source_revision or set(fingerprints) != {"cr", "dockerhub"}:
        raise ValueError("runtime_catalog_build_metadata_required")
    for registry, fingerprint in fingerprints.items():
        lock, profiles, defaults = load_official_catalog(bundled_catalog_root().parent / registry)
        if (
            not fingerprint
            or lock.get("release") != release.removeprefix("v")
            or lock.get("source_revision") != source_revision
            or lock["catalog_sha256"] != fingerprint
            or {profile.language for profile in profiles} != {"python3.11", "node20", "static"}
            or set(defaults) != {"python3.11", "node20", "static"}
        ):
            raise ValueError("runtime_catalog_build_metadata_mismatch")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Read image-bundled Vibe metadata without loading platform settings")
    parser.add_argument("--images-for-platform", choices=("linux/amd64", "linux/arm64"))
    args = parser.parse_args()
    if args.images_for_platform:
        _, profiles, _ = load_official_catalog()
        images = {}
        for profile in profiles:
            environment = profile.platforms[args.images_for_platform]
            images[environment.runtime_image] = environment.runtime_image_id
            images[environment.preparer_image] = environment.preparer_image_id
        for reference, identity in sorted(images.items()):
            print(reference, identity)
