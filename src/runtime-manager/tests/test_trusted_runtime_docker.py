"""Opt-in Linux Engine acceptance for prebuilt bases, rootfs limits and SQLite.

Set RTM_RUN_DOCKER_TESTS=1 and F003_BASE_PYTHON/F003_BASE_NODE/F003_BASE_STATIC
to locally built runtime image references. Uses only its own prefixed resources;
the fixture's local tags are not represented as published catalog evidence.
"""

import os
import subprocess
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime_manager.bundle_inputs import archive_directory
from runtime_manager.bundle_launch import BundleLauncher
from runtime_manager.config import Config, set_config
from runtime_manager.docker_backend import _RealDockerBackend
from runtime_manager.legacy_prepare import prepare_image

pytestmark = pytest.mark.docker


@pytest.mark.parametrize(
    "language,variable",
    [
        ("python3.11", "F003_BASE_PYTHON"),
        ("node20", "F003_BASE_NODE"),
        ("static", "F003_BASE_STATIC"),
    ],
)
def test_native_profile_build_start_restart_and_persistent_data(tmp_path, language, variable):
    import docker

    base_ref = os.environ.get(variable)
    python_ref = os.environ.get("F003_BASE_PYTHON")
    if not base_ref or not python_ref:
        pytest.skip("requires explicit F003 native base image fixtures")
    endpoint = subprocess.check_output(
        [
            "docker",
            "context",
            "inspect",
            "--format",
            '{{(index .Endpoints "docker").Host}}',
        ],
        text=True,
    ).strip()
    assert endpoint.startswith("unix://"), "native acceptance never targets a remote Engine"
    engine = docker.APIClient(base_url=endpoint)
    info = engine.info()
    assert info["OSType"] == "linux"
    base = engine.inspect_image(base_ref)
    platform = "linux/" + base["Architecture"]
    prefix = "codex-vibe-f003-" + uuid4().hex[:10]
    network = engine.create_network(prefix, driver="bridge", internal=True)["Id"]
    config = Config(
        data_root=tmp_path / "state",
        network=prefix,
        build_network=prefix,
        image_prefix="codex/" + prefix,
        image_pull_policy="never",
        node_id=prefix,
    )
    set_config(config)
    backend = _RealDockerBackend(endpoint)
    profile = {
        "profile_id": prefix,
        "language": language,
        "platform": platform,
        "runtime_image": base_ref,
        "runtime_image_id": base["Id"],
        "uid": 10001,
        "gid": 10001,
    }
    data = config.app_data_dir(prefix)
    data.mkdir(parents=True, mode=0o777)
    data.chmod(0o777)
    containers, images = [], []
    sentinel = uuid4().hex

    def probe(name):
        command = [
            "docker",
            "run",
            "--rm",
            "--network",
            prefix,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--entrypoint",
            "python",
            python_ref,
            "-c",
            "import urllib.request; print(urllib.request.urlopen('http://"
            + name
            + ":8080',timeout=2).read().decode())",
        ]
        for _ in range(20):
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            if result.returncode == 0:
                return result.stdout.strip()
            time.sleep(0.2)
        pytest.fail("native application did not become reachable")

    def build(version):
        source = tmp_path / ("source-" + str(version))
        source.mkdir()
        (source / "bisheng-app.yaml").write_text("manifest_version: 1\n")
        if language == "python3.11":
            (source / "main.py").write_text(
                "import sqlite3\nfrom http.server import BaseHTTPRequestHandler,HTTPServer\n"
                "db=sqlite3.connect('/data/app.db')\n"
                "db.execute('CREATE TABLE IF NOT EXISTS state (value TEXT)')\n"
                "if not db.execute('SELECT value FROM state').fetchone():\n"
                f" db.execute('INSERT INTO state VALUES (?)', ('{sentinel}',)); db.commit()\n"
                "value=db.execute('SELECT value FROM state').fetchone()[0]\n"
                "class Handler(BaseHTTPRequestHandler):\n"
                " def do_GET(self):\n"
                f"  self.send_response(200); self.end_headers(); self.wfile.write(('v{version}:'+value).encode())\n"
                "HTTPServer(('0.0.0.0',8080),Handler).serve_forever()\n"
            )
        elif language == "node20":
            (source / "server.js").write_text(
                "require('http').createServer((req,res)=>res.end('node-ok')).listen(8080,'0.0.0.0');\n"
            )
        else:
            (source / "index.html").write_text("static-ok")
        archive = archive_directory(source, tmp_path / ("source-" + str(version) + ".tar.gz"))

        def download(operation, artifact, path, **kwargs):
            path.write_bytes(archive.read_bytes())

        op = {
            "operation_id": prefix + "-" + str(version),
            "app_id": prefix,
            "version_id": str(version),
            "generation": version,
            "owner_epoch": 1,
            "payload": {
                "source_artifact_id": "source",
                "runtime": language,
                "platform": platform,
                "profile": profile,
                "port": 8080,
                "offline": True,
                "delivery": {"mode": "source-image"},
                "tier": {"memory_mb": 512},
            },
        }
        images.append(config.image_prefix + ":operation-" + op["operation_id"])
        delivery = prepare_image(
            config,
            SimpleNamespace(download=download),
            backend,
            op,
            checkpoint=lambda: None,
            report=lambda *args, **kwargs: None,
        )
        return op, delivery

    def start(op, delivery, suffix):
        name = prefix + suffix
        payload = BundleLauncher(config, docker=backend).payload(op, delivery, data_dir=data)
        assert payload["User"] == "10001:10001"
        assert payload["HostConfig"]["ReadonlyRootfs"] is True
        assert payload["HostConfig"]["CapDrop"] == ["ALL"]
        assert not payload["HostConfig"]["PortBindings"]
        ref = backend.create_container(name, payload)
        containers.append(ref)
        backend.start_container(ref)
        return ref, probe(name)

    try:
        op, delivery = build(1)
        first, result = start(op, delivery, "-v1")
        assert result == (
            "v1:" + sentinel if language == "python3.11" else {"node20": "node-ok", "static": "static-ok"}[language]
        )
        backend.stop_container(first)
        if language == "python3.11":
            op, delivery = build(2)
            second, result = start(op, delivery, "-v2")
            assert result == "v2:" + sentinel
            backend.stop_container(second)
        _, restarted = start(op, delivery, "-restart")
        assert restarted == result
    finally:
        for ref in reversed(containers):
            engine.remove_container(ref, force=True, v=False)
        for image in images:
            try:
                engine.remove_image(image)
            except docker.errors.ImageNotFound:
                pass  # A failed build may not have produced this fixture tag.
        engine.remove_network(network)
        engine.close()
        set_config(None)
