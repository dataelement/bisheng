"""Resolve configured tags at build time; retain actual images for retries and launch."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from runtime_manager.config import Config
from runtime_manager.container_runner import ExecutionError
from runtime_manager.executors.docker import DockerExecutor
from runtime_manager.image_check import check_images
from runtime_manager.operations import OperationExecutor
from tests.test_operations_v2 import Platform


def profile():
    return {
        "runtime_image": "private.example/python:beta1",
        "runtime_image_id": "",
        "preparer_image": "private.example/preparer:beta1",
        "preparer_image_id": "",
        "platform": "linux/amd64",
        "language": "python3.11",
    }


@pytest.mark.parametrize("architecture", ["amd64", "arm64"])
def test_docker_resolves_tags_before_build_and_refuses_wrong_architecture(tmp_path, architecture):
    identities = {
        "private.example/python:beta1": "sha256:" + "a" * 64,
        "private.example/preparer:beta1": "sha256:" + "b" * 64,
    }
    images, pulled = {}, []

    def inspect(reference):
        if reference not in images:
            raise KeyError(reference)
        return deepcopy(images[reference])

    def pull(reference):
        pulled.append(reference)
        image = {
            "Id": identities[reference],
            "Os": "linux",
            "Architecture": architecture,
            "RepoDigests": [reference.rsplit(":", 1)[0] + "@sha256:" + "c" * 64],
        }
        images[reference] = images[image["Id"]] = image

    docker = SimpleNamespace(inspect_image=inspect, pull_image=pull)
    runtime = DockerExecutor(Config(data_root=tmp_path, image_pull_policy="if-not-present"), None, docker)
    op = {"payload": {"profile": profile()}}
    if architecture == "arm64":
        with pytest.raises(ExecutionError, match="platform_mismatch"):
            runtime.resolve_profile(op)
        return
    resolved = runtime.resolve_profile(op)
    assert pulled == list(identities)
    assert resolved["runtime_image_id"] == identities["private.example/python:beta1"]
    assert "@sha256:" in resolved["runtime_image"]
    # Moving a tag later cannot change this operation's frozen identity.
    images["private.example/python:beta1"] = {"Id": "sha256:" + "d" * 64}
    frozen = images[resolved["runtime_image_id"]]
    frozen["Id"] = resolved["runtime_image_id"]
    assert (
        runtime._runner(op).ensure_image(
            resolved["runtime_image"], platform="linux/amd64", expected_id=resolved["runtime_image_id"]
        )
        == resolved["runtime_image_id"]
    )


def test_kubernetes_checker_resolves_tag_once_and_reads_config_by_digest():
    import hashlib

    calls = []
    config = b'{"os":"linux","architecture":"amd64"}'
    digest = "sha256:" + "c" * 64

    def run(args, **kwargs):
        calls.append(args)
        return digest.encode() if "digest" in args else config

    result = check_images(
        {
            "platform": "linux/amd64",
            "targets": [
                {"role": "runtime", "reference": "private.example/python:beta1", "image_id": ""},
            ],
        },
        run=run,
    )
    assert result["images"] == [
        {
            "role": "runtime",
            "reference": "private.example/python@" + digest,
            "image_id": "sha256:" + hashlib.sha256(config).hexdigest(),
        }
    ]
    assert calls[0][-2:] == ["digest", "private.example/python:beta1"]
    assert all(args[-1].endswith("@" + digest) for args in calls[1:])


def test_operation_persists_resolution_before_preparing_and_reuses_it(tmp_path):
    platform = Platform("prepare")
    platform.op["payload"] = {"profile": profile()}
    resolved = {**profile(), "runtime_image_id": "sha256:" + "a" * 64, "preparer_image_id": "sha256:" + "b" * 64}
    calls = []
    original_fact = platform.fact

    def fact(operation, sequence, phase, **kwargs):
        detail = kwargs.get("detail", {})
        if "resolved_profile" in detail:
            platform.op["payload"]["profile"] = deepcopy(detail["resolved_profile"])
            calls.append("saved")
        return original_fact(operation, sequence, phase, **kwargs)

    platform.fact = fact

    def resolve(operation):
        calls.append("resolved")
        return resolved

    def prepare(operation):
        assert platform.op["payload"]["profile"] == resolved
        assert operation["payload"]["profile"] == resolved
        calls.append("prepared")
        return {"mode": "bundle", "profile": resolved}

    runtime = SimpleNamespace(resolve_profile=resolve, prepare=prepare)
    executor = OperationExecutor(Config(data_root=tmp_path), platform, runtime=runtime)
    try:
        executor._prepared_delivery(platform.operation("operation-a"))
        assert calls == ["resolved", "saved", "prepared"]
        executor._prepared_delivery(platform.operation("operation-a"))
        assert calls == ["resolved", "saved", "prepared"]
    finally:
        executor.close()
