"""Exercise the FT profile with Compose config only. No GPU, pulls or daemon."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


DOCKER = Path(__file__).resolve().parents[3] / "docker"


def test_ft_profile(tmp_path):
    """AC-01: only FT is added and it uses the prebuilt single-card contract."""
    if (
        not shutil.which("docker")
        or subprocess.run(
            ["docker", "compose", "version"], capture_output=True
        ).returncode
    ):
        pytest.skip("Docker Compose unavailable")
    (tmp_path / "openfga.env").write_text("OPENFGA_DATASTORE_ENGINE=mysql\n")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(Path.home()),
        "BISHENG_CREDENTIALS_DIR": str(tmp_path),
        "BISHENG_SECRET_KEYS_FILE": str(tmp_path / "keys.json"),
        "BISHENG_CREDENTIAL_REVISION": "0" * 32,
        "BISHENG_SECRET_FILE_GID": "1000",
        "SANDBOX_TOKEN": "render-fixture-only",
    }

    def services(profiles, **overrides):
        result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                ".env.example",
                "-f",
                "docker-compose.yml",
                "config",
                "--format",
                "json",
            ],
            cwd=DOCKER,
            text=True,
            capture_output=True,
            check=True,
            env={**env, "COMPOSE_PROFILES": profiles, **overrides},
        )
        return json.loads(result.stdout)["services"]

    base = services("app-runtime")
    enabled = services("app-runtime,ft")
    assert "ft_server" not in base
    ft = enabled.pop("ft_server")
    assert enabled == base
    assert ft["image"] == "cr.dataelem.com/dataelement/bisheng-ft:v1.0.0"
    assert not any(ft.get(k) for k in ("build", "entrypoint", "command", "depends_on"))
    assert ft["ports"][0]["host_ip"] == "127.0.0.1"
    assert ft["healthcheck"]["test"][:3] == ["CMD", "python", "-c"]
    assert "/health" in ft["healthcheck"]["test"][3]
    volumes = {v["target"]: v for v in ft["volumes"]}
    assert set(volumes) == {"/models", "/data/jobs"}
    assert volumes["/models"]["read_only"] and not volumes["/data/jobs"].get(
        "read_only"
    )
    assert ft["deploy"]["resources"]["reservations"]["devices"][0]["device_ids"] == [
        "0"
    ]
    combined = services(
        "gateway,ft",
        BISHENG_FT_GPU_ID="2",
        BISHENG_FT_MODELS="Qwen3-0.6B",
        BISHENG_FT_PORT="18000",
        BISHENG_FT_IMAGE="mirror.example/ft:custom",
    )
    gateway = combined["gateway"]
    assert (
        gateway["environment"]["SPRING_CONFIG_LOCATION"]
        == "file:/application.yml,file:/gateway-routes.yml"
    )
    mounts = {v["target"]: v for v in gateway["volumes"]}
    assert mounts["/application.yml"]["source"].endswith("/gateway-application.yml")
    assert mounts["/gateway-routes.yml"]["source"].endswith(
        "/gateway/config/routes.yml"
    )
    assert all(
        mounts[path]["read_only"]
        for path in ("/application.yml", "/gateway-routes.yml")
    )
    assert combined["backend"]["ports"][0]["published"] == "7860"
    assert [p["published"] for p in combined["frontend"]["ports"]] == ["3001"]
    override = combined["ft_server"]
    assert override["image"] == "mirror.example/ft:custom"
    assert override["deploy"]["resources"]["reservations"]["devices"][0][
        "device_ids"
    ] == ["2"]
    assert override["environment"]["BISHENG_FT_MODELS"] == "Qwen3-0.6B"
    assert override["ports"][0]["published"] == "18000"
