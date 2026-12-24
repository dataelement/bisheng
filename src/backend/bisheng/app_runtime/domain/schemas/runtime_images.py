"""Default application images from deployment environment; no Registry or DB IO."""

import hashlib
import json
import os
import re

IMAGE_VARIABLES = {
    "python3.11": (
        "BISHENG_APP_PYTHON_IMAGE",
        "BISHENG_APP_PYTHON_PREPARER_IMAGE",
        "app-python",
        "app-python-preparer",
    ),
    "node20": ("BISHENG_APP_NODE_IMAGE", "BISHENG_APP_NODE_PREPARER_IMAGE", "app-node", "app-node-preparer"),
    "static": ("BISHENG_APP_STATIC_IMAGE", "BISHENG_APP_NODE_PREPARER_IMAGE", "app-static", "app-node-preparer"),
}
IMAGE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}|@sha256:[a-f0-9]{64})")


def image_references():
    result = {}
    for runtime, preparer, runtime_name, preparer_name in IMAGE_VARIABLES.values():
        for variable, name in ((runtime, runtime_name), (preparer, preparer_name)):
            reference = os.getenv(variable, f"cr.dataelem.com/dataelement/bisheng-{name}:v3.2.0-alpha2")
            if (
                len(reference) > 512
                or "://" in reference
                or "//" in reference
                or not IMAGE_REFERENCE.fullmatch(reference)
                or ("@sha256:" not in reference and ":" not in reference.rsplit("/", 1)[-1])
            ):
                raise ValueError(f"{variable}: expected an image address with tag or sha256 digest")
            result[variable] = reference
    return result


def default_profiles():
    references = image_references()
    definitions = []
    for language, (runtime, preparer, *_names) in IMAGE_VARIABLES.items():
        platforms = {
            platform: {
                "runtime_image": references[runtime],
                "runtime_image_id": "",
                "preparer_image": references[preparer],
                "preparer_image_id": "",
                "abi": f"{language}-{platform}",
                "toolchain": {},
                "uid": 10001,
                "gid": 10001,
            }
            for platform in ("linux/amd64", "linux/arm64")
        }
        identity = hashlib.sha256(json.dumps(platforms, sort_keys=True).encode()).hexdigest()[:24]
        definitions.append(
            {
                "code": f"env-{language.replace('.', '')}-{identity}",
                "revision": 1,
                "language": language,
                "contract_version": 1,
                "official": True,
                "platforms": platforms,
            }
        )
    return definitions
