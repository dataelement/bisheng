"""覆盖 AC: AC-01、AC-03、AC-04、AC-05、AC-54、AC-55、AC-56、AC-57、AC-58。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def section(name):
    text = (ROOT / "docker/docker-compose.yml").read_text()
    start = text.index("  " + name + ":")
    end = text.find("\n  ", start + 3)
    while end >= 0 and text[end + 3 : end + 4] == " ":
        end = text.find("\n  ", end + 1)
    return text[start : end if end >= 0 else len(text)]


def test_formal_compose_uses_published_images_without_manager_minio():
    for name in ["runtime-manager", "egress-proxy", "app-proxy"]:
        body = section(name)
        assert "image:" in body and "build:" not in body
    assert "RTM_MINIO_" not in section("runtime-manager")
    assert "/app-data" not in section("egress-proxy")
    assert "RTM_DOCKER_HOST" not in section("egress-proxy")
    assert "APP_PROXY_MANAGER_SECRET" not in section("app-proxy")


def test_native_jobs_and_frozen_sdk_are_in_delivery():
    workflow = (ROOT / ".github/workflows/runtime-images.yml").read_text()
    assert "ubuntu-22.04-arm" in workflow and "arch: amd64" in workflow
    dockerfile = (ROOT / "src/app-runtime/python3.11/Dockerfile").read_text()
    assert "bisheng_sdk-0.1.1" in dockerfile and "AS preparer" in dockerfile
    assert "docker.sock" not in section("runtime-manager")


def test_release_publishes_configurable_application_image_tags():
    workflow = (ROOT / ".github/workflows/release.yml").read_text()
    loops = [line for line in workflow.splitlines() if "for service in " in line]
    configured = {
        line.split("=", 1)[1].rsplit("/", 1)[-1].split(":", 1)[0].removeprefix("bisheng-")
        for line in (ROOT / "docker/.env.example").read_text().splitlines()
        if line.startswith("BISHENG_APP_") and "_IMAGE=" in line
    }
    assert len(loops) == 3  # Hub manifest, CR sync, and published-tag pull checks.
    assert len(configured) >= 5
    assert all(configured <= set(line.replace(";", "").split()) for line in loops)
