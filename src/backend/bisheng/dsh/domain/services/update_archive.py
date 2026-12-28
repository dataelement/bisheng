"""Validate one CI delivery ZIP. Only materialise files covered by the trusted release signature."""

import hashlib
import json
import os
import re
import stat
from base64 import b64encode
from pathlib import Path
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

import yaml
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

MAX_SIZE = 4 * 1024**3
MAX_METADATA = 128 * 1024


def load_update_public_key() -> Ed25519PublicKey:
    """Use the same trust configuration at image build time and during upload."""
    try:
        key = load_pem_public_key(os.environ.get("BISHENG_UPDATE_PUBLIC_KEY", "").replace("\\n", "\n").encode())
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
    except (ValueError, UnsupportedAlgorithm) as exc:
        raise ValueError("请联系平台发布人员检查发布包验签公钥 BISHENG_UPDATE_PUBLIC_KEY") from exc
    return key


def _identity(archive: ZipFile, edition: str) -> dict:
    key = load_update_public_key()
    data = archive.read("release.json")
    try:
        key.verify(archive.read("release.sig"), data)
    except InvalidSignature as exc:
        raise ValueError("发布包签名校验失败。请重新获取原始交付包") from exc
    info = json.loads(data)
    if not isinstance(info, dict) or info.get("edition") != edition:
        raise ValueError("发布包与当前企业发行版不匹配")
    if not re.fullmatch(r"(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}", str(info.get("version")), re.ASCII):
        raise ValueError("无效版本号。请使用正式版 x.y.z")
    return info


def _read_verified(archive: ZipFile, dest: Path, edition: str) -> dict:
    entries = archive.infolist()
    names = set(archive.namelist())
    if len(entries) != len(names) or len(entries) > 6 or sum(i.file_size for i in entries) > MAX_SIZE:
        raise ValueError("请上传单个设备的完整发布包。不能包含重复文件或超过 4 GiB")
    for entry in entries:
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,160}", entry.orig_filename)
            or entry.flag_bits & 1
            or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
            or not entry.file_size
            or (entry.filename.endswith((".json", ".sig", ".yml")) and entry.file_size > MAX_METADATA)
        ):
            raise ValueError("发布包包含无效文件。请原样上传流水线生成的 ZIP")
    if not {"release.json", "release.sig"} <= names:
        raise ValueError("缺少 release.json 或 release.sig。请上传流水线生成的签名发布包")
    info = _identity(archive, edition)
    platform, arch = info.get("platform"), info.get("arch")
    if (platform, arch) == ("windows", "x64"):
        installer = upgrade = "bisheng-windows-x64-setup.exe"
        manifest = "latest.yml"
    elif platform == "macos" and arch in ("arm64", "x64"):
        installer, upgrade = f"bisheng-mac-{arch}.dmg", f"bisheng-mac-{arch}.zip"
        manifest = "latest-mac.yml"
    else:
        raise ValueError("暂不支持该系统或架构")
    blockmap = upgrade + ".blockmap"
    required = {installer, upgrade, manifest}
    if missing := required - names:
        raise ValueError("缺少文件 " + "、".join(sorted(missing)))
    payload = names - {"release.json", "release.sig"}
    hashes = info.get("sha512")
    if payload - required - {blockmap} or not isinstance(hashes, dict) or set(hashes) != payload:
        raise ValueError("文件列表与签名清单不符")
    for name in payload:
        digest = hashlib.sha512()
        with archive.open(name) as source, (dest / name).open("xb") as output:
            while chunk := source.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
        if hashes[name] != b64encode(digest.digest()).decode("ascii"):
            raise ValueError(f"{name} 摘要校验失败。请重新获取发布包")
    feed = yaml.safe_load((dest / manifest).read_bytes())
    if not isinstance(feed, dict) or feed.get("version") != info["version"]:
        raise ValueError("更新清单与发布包版本不一致")
    files = feed.get("files")
    if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
        raise ValueError("更新清单应包含一个应用内升级文件")
    item = files[0]
    if (
        item.get("url") != upgrade
        or feed.get("path") != upgrade
        or item.get("size") != (dest / upgrade).stat().st_size
        or feed.get("sha512") != hashes[upgrade]
        or item.get("sha512") != hashes[upgrade]
    ):
        raise ValueError("升级文件的名称、大小或摘要与更新清单不符")
    note = feed.get("releaseNotes")
    return {
        "version": info["version"],
        "platform": platform,
        "arch": arch,
        "installer": installer,
        "upgrade": upgrade,
        "manifest": manifest,
        "blockmap": blockmap if blockmap in payload else None,
        "note": note if isinstance(note, str) else "",
        "sha512": hashes[upgrade],
    }


def extract_release(file: BinaryIO, dest: Path, edition: str) -> dict:
    """dest is a fresh, private TemporaryDirectory owned by the caller."""
    try:
        with ZipFile(file) as archive:
            return _read_verified(archive, dest, edition)
    except (
        BadZipFile,
        EOFError,
        NotImplementedError,
        RecursionError,
        ZlibError,
        yaml.YAMLError,
        json.JSONDecodeError,
        UnicodeError,
    ) as exc:
        raise ValueError("发布包或更新清单损坏。请重新上传完整 ZIP") from exc
