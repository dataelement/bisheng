"""Trusted deployment still validates the real Engine network and image identity."""

from types import SimpleNamespace

import pytest

from runtime_manager.docker_backend import _RealDockerBackend
from runtime_manager.errors import BackendUnavailableError


@pytest.mark.parametrize("network", ["bisheng-apps", "bisheng-build", "none"])
def test_engine_create_start_and_build_need_no_host_report(rtm_config, monkeypatch, network):
    from runtime_manager import host_isolation

    def forbidden(*args, **kwargs):
        raise AssertionError("default runtime must not read host proofs")

    from runtime_manager import docker_backend

    monkeypatch.setattr(docker_backend, "get_config", lambda: rtm_config.with_overrides(build_network="bisheng-build"))
    monkeypatch.setattr(host_isolation, "manager_proof", forbidden)
    calls = []
    backend = _RealDockerBackend()
    backend._api = SimpleNamespace(
        inspect_network=lambda name: {"Driver": "bridge", "Internal": True},
        create_container_from_config=lambda payload, name: {"Id": "container"},
        inspect_container=lambda container: {"HostConfig": {"NetworkMode": network}},
        start=lambda container: calls.append(container),
        build=lambda **kwargs: iter([{"stream": "built"}]),
    )
    assert backend.create_container("app", {"HostConfig": {"NetworkMode": network}}) == "container"
    backend.start_container("container")
    assert calls == ["container"]
    assert list(
        backend.build_image(
            context_dir="fixture",
            dockerfile="Dockerfile",
            tag="app:1",
            buildargs={},
            memory_bytes=1024,
            network_mode=network,
        )
    ) == [{"stream": "built"}]


@pytest.mark.parametrize(
    "network,actual",
    [
        ("host", {}),
        ("bridge", {}),
        ("", {}),
        ("bisheng-apps", {"Driver": "bridge", "Internal": False}),
        ("bisheng-apps", {"Driver": "host", "Internal": True}),
    ],
)
def test_unconfigured_or_non_internal_network_is_refused(rtm_config, network, actual):
    backend = _RealDockerBackend()
    backend._api = SimpleNamespace(inspect_network=lambda name: actual)
    with pytest.raises(BackendUnavailableError):
        backend.create_container("app", {"HostConfig": {"NetworkMode": network}})


@pytest.mark.parametrize("language", ["python3.11", "node20", "static"])
def test_prebuilt_profile_bases_preserve_numeric_user_without_recreating_accounts(language, tmp_path):
    from runtime_manager.builder import render_build_context
    from runtime_manager.source_facts import source_facts

    (tmp_path / "index.html").write_text("<html/>")
    files = render_build_context(
        language,
        {
            **source_facts(language, tmp_path),
            "port": 8080,
            "base_image": "sha256:" + "a" * 64,
            "prebuilt_runtime": True,
            "app_uid": 10001,
            "app_gid": 10001,
        },
    )
    dockerfile = files["Dockerfile"]
    assert "USER root\n" in dockerfile
    assert "USER 10001:10001\n" in dockerfile
    assert "chown 10001:10001 /data" in dockerfile
    assert not any(command in dockerfile for command in ("groupadd", "useradd", "addgroup", "adduser"))


def test_heartbeat_advertises_the_trusted_execution_contract(rtm_config):
    from runtime_manager.executors.docker import DockerExecutor

    seen = []
    engine = SimpleNamespace(
        info=lambda: {"ID": "engine", "OSType": "linux", "Architecture": "arm64", "MemTotal": 16 * 1024**3, "NCPU": 4},
        list_containers=lambda **kwargs: [],
    )
    DockerExecutor(rtm_config, SimpleNamespace(heartbeat=seen.append), docker=engine).heartbeat()
    assert seen[0]["capabilities"]["execution_trust_model"] == "trusted-code"
