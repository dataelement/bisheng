"""Exercise signature, update metadata and target boundaries without real signing material."""

import json
from base64 import b64encode
from hashlib import sha512
from io import BytesIO
from zipfile import ZipFile

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from bisheng.dsh.domain.services.update_archive import extract_release


def digest(data):
    return b64encode(sha512(data).digest()).decode()


@pytest.fixture
def bundle(monkeypatch):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setenv("BISHENG_UPDATE_PUBLIC_KEY", public.decode())

    def make(arch="x64", mac=False, change=None, version="1.7.1", feed_version="1.7.1", size=4):
        installer = f"bisheng-mac-{arch}.dmg" if mac else "bisheng-windows-x64-setup.exe"
        upgrade = f"bisheng-mac-{arch}.zip" if mac else installer
        manifest = "latest-mac.yml" if mac else "latest.yml"
        data = {installer: b"installer", upgrade: b"test", upgrade + ".blockmap": b"delta"}
        checksum = digest(data[upgrade])
        feed = {
            "version": feed_version,
            "path": upgrade,
            "files": [{"url": upgrade, "sha512": checksum, "size": size}],
            "sha512": checksum,
            "releaseNotes": "修复文件预览",
        }
        data[manifest] = yaml.safe_dump(feed).encode()
        info = {
            "edition": "sample",
            "version": version,
            "platform": "macos" if mac else "windows",
            "arch": arch,
            "sha512": {name: digest(value) for name, value in data.items()},
        }
        data["release.json"] = json.dumps(info).encode()
        data["release.sig"] = key.sign(data["release.json"])
        if change:
            change(data)
        file = BytesIO()
        with ZipFile(file, "w") as archive:
            for name, value in data.items():
                archive.writestr(name, value)
        file.seek(0)
        return file

    return make


@pytest.mark.parametrize(("mac", "arch"), [(False, "x64"), (True, "arm64"), (True, "x64")])
def test_release(bundle, tmp_path, mac, arch):
    info = extract_release(bundle(arch=arch, mac=mac), tmp_path, "sample")
    assert info["note"] == "修复文件预览"
    assert (tmp_path / info["upgrade"]).read_bytes() == b"test"
    assert (tmp_path / info["installer"]).read_bytes() == (b"installer" if mac else b"test")
    assert (tmp_path / info["blockmap"]).read_bytes() == b"delta"
    assert (tmp_path / info["manifest"]).is_file()
    assert not (tmp_path / "release.sig").exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"version": "1.7.1-beta"},
        {"feed_version": "1.7.0"},
        {"arch": "arm64"},
        {"size": 9},
        {"change": lambda files: files.pop("release.sig")},
        {"change": lambda files: files.update({"release.sig": b"fake"})},
        {"change": lambda files: files.update({"release.json": b"{}"})},
        {"change": lambda files: files.update({"bisheng-windows-x64-setup.exe": b"edit"})},
        {"change": lambda files: files.update({"../outside": b"x"})},
        {"change": lambda files: files.update({"latest.yml": b"version: 2.0.0"})},
        {"change": lambda files: files.update({"unexpected.exe": b"x"})},
        {"mac": True, "change": lambda files: files.pop("bisheng-mac-x64.zip")},
        {"mac": True, "change": lambda files: files.pop("bisheng-mac-x64.dmg")},
    ],
)
def test_reject_invalid_delivery(bundle, tmp_path, kwargs):
    with pytest.raises(ValueError):
        extract_release(bundle(**kwargs), tmp_path, "sample")


def test_edition_and_trust_required(bundle, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="发行版"):
        extract_release(bundle(), tmp_path, "other")
    monkeypatch.delenv("BISHENG_UPDATE_PUBLIC_KEY")
    with pytest.raises(ValueError, match="公钥"):
        extract_release(bundle(), tmp_path, "sample")
    with pytest.raises(ValueError, match="损坏"):
        extract_release(BytesIO(b"invalid"), tmp_path, "sample")


def test_runtime_key_overrides_image_trust(bundle, tmp_path, monkeypatch):
    other = Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    # An explicit override must never retry against the image publisher's key.
    monkeypatch.setenv("BISHENG_UPDATE_PUBLIC_KEY", other.decode())
    with pytest.raises(ValueError, match="签名校验失败"):
        extract_release(bundle(), tmp_path, "sample")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("value", ["", "not a public key"])
def test_bad_runtime_key_rejects_upload(bundle, tmp_path, monkeypatch, value):
    monkeypatch.setenv("BISHENG_UPDATE_PUBLIC_KEY", value)
    with pytest.raises(ValueError, match="公钥"):
        extract_release(bundle(), tmp_path, "sample")
    assert not list(tmp_path.iterdir())
