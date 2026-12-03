"""Reads the CLI build artifacts that travel inside the backend package.

``scripts/pack_cli_wheel.sh`` builds the wheel from ``src/bisheng-cli/`` and
stages it here together with a ``manifest.json``. It has to live inside the
package — the backend image's build context is only ``src/backend/``
(``ci.yml`` + ``Dockerfile``'s ``COPY ./ ./``), so ``src/bisheng-cli/`` is not
in the image at all. Same judgement as ``linsight/builtin_skills/``: keeping it
inside the package means every deployment shape (docker COPY, rsync, pip
install) carries it automatically.

**Missing artifacts are a normal branch, not a failure.** A checkout that never
ran the packing script has no wheel and no manifest, and so does a release where
someone forgot to commit the build output. Both are release problems, and both
must read like one: this module answers ``None`` and lets the endpoints degrade
readably. Raising instead would dress "the artifact was not committed" up as
"the platform is broken", and a traceback in the logs would send whoever is on
call looking in the wrong place entirely.

Nothing here touches the database. The version numbers are a property of the
build, not of any tenant, which is what lets the endpoints stay anonymous.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

# ``bisheng/dev_toolkit/artifacts/`` — resolved from this file so it follows the
# package wherever it is installed. The directory name must stay ``artifacts``:
# ``.gitignore`` carries ``build/``, ``lib/``, ``wheels/`` and ``sdist/`` without
# a leading slash, so those names are ignored at every depth and ``git add``
# would fail silently on the very artifact the image needs.
ARTIFACTS_DIR = Path(__file__).resolve().parents[2] / "artifacts"

MANIFEST_NAME = "manifest.json"

# ``bisheng/dev_toolkit/skills/`` — the developer skill packs (F053 DEV-03).
# Unlike the CLI wheel these are plain committed source under a normal dir name,
# so they ride the same in-package pattern with no packing step and no
# ``.gitignore`` trap. Served over HTTP by ``read_skill_pack`` for ``skills
# sync`` — a **single source** shared with any in-platform consumer (AC-15).
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"

# ``bisheng/dev_toolkit/guides/`` — plain-text markdown guides an AI coding tool
# fetches and executes (F053 DEV-03, "复制提示词给 AI" flow). Same in-package
# pattern as the skills: committed source under a normal dir name, so it rides
# every deployment shape with no packing step. Served over HTTP by
# ``read_install_guide`` for the tutorial's copy-paste install prompt.
GUIDES_DIR = Path(__file__).resolve().parents[2] / "guides"

# The one guide shipped today: how an AI agent installs and logs in the CLI. A
# fixed name (not a path param) because there is exactly one, and an unknown
# name must not become a filesystem lookup.
INSTALL_GUIDE_NAME = "install-guide.md"

# F009: how a workbench package and its cloud service fit together (cloud
# workbench plan v1.4 §4.9.6). Fetched by the Desktop's publish tool (``guide``)
# and by external AI tools from the copied prompt; fixed name for the same reason.
CLOUD_WORKBENCH_GUIDE_NAME = "cloud-workbench-guide.md"

# The pack whose SKILL.md doubles as the SDK developer guide (F057 决议-7). A
# fixed name for the same reason the install guide's is: there is exactly one,
# and no caller-supplied segment may reach the disk.
SDK_GUIDE_PACK = "platform-wiring"

# A pack name is a URL path segment that becomes a filesystem lookup, so it is
# validated the same way F055 validates a manifest ``slug`` before it ever
# touches the disk — no dots, no slashes, nothing that could climb out of
# ``SKILLS_DIR``.
_PACK_SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# Members skipped when packing a pack: build noise that must never reach a
# developer's machine and would also make the archive non-reproducible.
_PACK_EXCLUDE_NAMES = frozenset({"__pycache__", ".eval-workspace", ".DS_Store"})


@dataclass(frozen=True)
class CliArtifact:
    """One installable CLI wheel plus the metadata a client needs before downloading."""

    version: str
    min_compatible: str
    filename: str
    sha256: str
    path: Path


@dataclass(frozen=True)
class SdkArtifact:
    """One installable ``bisheng-sdk`` wheel plus the metadata pip and the SDK need.

    Same shape as :class:`CliArtifact`, separate class because the two are
    independent releases: ``min_compatible`` here is the *platform's* declared
    floor for applications' pinned SDK (F057 决议-6 / ``dev_toolkit.sdk_compat``),
    not a statement about this platform's own version.
    """

    version: str
    min_compatible: str
    filename: str
    sha256: str
    path: Path


@dataclass(frozen=True)
class DistributionSnapshot:
    """Everything the distribution endpoints know, read in one pass over the disk.

    ``cli`` and ``sdk`` are ``None`` when their artifacts were never packed or
    never committed — independently of each other, because the two wheels come
    off two scripts and every deployment upgrading from F053 carries the CLI
    alone until someone runs ``pack_sdk_wheel.sh``.
    ``platform_version`` comes from the manifest as well, deliberately *not* from
    ``bisheng.__version__`` — that one is a hardcoded literal in source and would
    make every compatibility comparison meaningless.
    """

    cli: CliArtifact | None
    platform_version: str | None
    sdk: SdkArtifact | None = None
    sdk_history: tuple[SdkArtifact, ...] = ()


def _read_manifest() -> dict | None:
    """Parsed ``manifest.json``, or ``None`` when it is absent or unreadable."""
    manifest_path = ARTIFACTS_DIR / MANIFEST_NAME
    if not manifest_path.is_file():
        return None
    try:
        content = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        # A corrupt manifest is the same class of problem as a missing one — the
        # build output is not usable — so it degrades the same way instead of
        # 500ing. Logged at exception level because, unlike "never packed", this
        # one is genuinely unexpected and worth a traceback.
        logger.exception("dev_toolkit manifest at {} is unreadable; serving the degraded payload", manifest_path)
        return None
    return content if isinstance(content, dict) else None


def _staged_wheel(manifest: dict, section: str) -> tuple[dict, Path] | None:
    """The manifest section and its wheel on disk, or ``None`` if either is missing.

    One judgement shared by both wheels: a section without a file (a partial
    checkout or a partial rsync) is as unusable as a file without a section, and
    either way the caller must not advertise a download path that fails on the
    first byte. Each wheel is judged on its own — a missing SDK never withdraws
    the CLI.
    """
    meta = manifest.get(section) or {}
    filename = meta.get("filename")
    version = meta.get("version")
    if not filename or not version:
        return None

    wheel_path = ARTIFACTS_DIR / Path(filename).name
    if not wheel_path.is_file():
        logger.warning(
            "dev_toolkit manifest advertises {} for '{}' but the file is not in {}; serving the degraded payload",
            filename,
            section,
            ARTIFACTS_DIR,
        )
        return None
    return meta, wheel_path


def read_snapshot() -> DistributionSnapshot:
    """Read the staged artifacts. Never raises for a missing or partial staging area."""
    manifest = _read_manifest()
    if manifest is None:
        return DistributionSnapshot(cli=None, platform_version=None, sdk=None)

    platform_version = (manifest.get("platform") or {}).get("version")

    cli = None
    staged_cli = _staged_wheel(manifest, "cli")
    if staged_cli is not None:
        cli_meta, cli_path = staged_cli
        cli = CliArtifact(
            version=cli_meta["version"],
            # A release that predates the min_compatible key is compatible with
            # itself and nothing older, which is what falling back to `version`
            # expresses.
            min_compatible=cli_meta.get("min_compatible") or cli_meta["version"],
            filename=cli_path.name,
            sha256=cli_meta.get("sha256") or "",
            path=cli_path,
        )

    sdk = None
    staged_sdk = _staged_wheel(manifest, "sdk")
    if staged_sdk is not None:
        sdk_meta, sdk_path = staged_sdk
        sdk = SdkArtifact(
            version=sdk_meta["version"],
            min_compatible=sdk_meta.get("min_compatible") or sdk_meta["version"],
            filename=sdk_path.name,
            sha256=sdk_meta.get("sha256") or "",
            path=sdk_path,
        )

    historical = []
    history = manifest.get("sdk_history")
    for meta in history if isinstance(history, list) else []:
        if not isinstance(meta, dict):
            continue
        filename, digest, version = meta.get("filename", ""), meta.get("sha256", ""), meta.get("version")
        if not isinstance(filename, str) or not re.fullmatch(
            r"bisheng_sdk-[a-zA-Z0-9_.!+-]+-py3-none-any\.whl", filename
        ):
            continue
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) or not isinstance(version, str):
            continue
        path = ARTIFACTS_DIR / filename
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            continue
        if sdk is None or filename != sdk.filename:
            historical.append(SdkArtifact(version, meta.get("min_compatible") or version, filename, digest, path))
    return DistributionSnapshot(cli=cli, platform_version=platform_version, sdk=sdk, sdk_history=tuple(historical))


@dataclass(frozen=True)
class SkillPackArchive:
    """One developer skill pack, packed into a gzip tarball in memory.

    The packs are small text bundles (a SKILL.md, a runnable example, a
    self-check script), so building the archive in memory on each request is
    cheaper than staging a second copy on disk and keeps the served bytes
    identical to the single committed source (AC-15). ``version`` is the
    platform version the pack shipped with, read from the same manifest the CLI
    wheel uses; it is ``None`` only when the artifacts were never staged, which
    is a release problem the caller surfaces readably rather than a reason to
    withhold the pack.
    """

    pack: str
    version: str | None
    filename: str
    content: bytes


def _pack_dir(pack: str) -> Path | None:
    """Resolve a pack slug to its source dir, or ``None`` if it is not a real pack.

    Rejects anything that is not a bare slug before touching the disk, then
    confirms the resolved path stays inside ``SKILLS_DIR`` (defence in depth
    against a slug that slips through) and actually holds a ``SKILL.md``.
    """
    if not _PACK_SLUG_RE.match(pack or ""):
        return None
    skills_root = SKILLS_DIR.resolve()
    pack_dir = (skills_root / pack).resolve()
    if pack_dir.parent != skills_root:
        return None
    if not pack_dir.is_dir() or not (pack_dir / "SKILL.md").is_file():
        return None
    return pack_dir


def _pack_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Drop build noise and normalise member metadata.

    Zeroing mtime/owner means an unchanged pack unpacks to byte-identical files
    with stable timestamps, so a re-sync is a genuine no-op on the developer's
    disk instead of touching every file's mtime.
    """
    parts = set(Path(info.name).parts)
    if parts & _PACK_EXCLUDE_NAMES or info.name.endswith(".pyc"):
        return None
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def read_skill_pack(pack: str) -> SkillPackArchive | None:
    """Pack a developer skill bundle for download, or ``None`` if it does not exist.

    Never raises for an unknown pack — the endpoint turns ``None`` into a real
    404 the same way the missing-wheel branch does, so ``skills sync`` can tell
    "no such pack" apart from a transport error.
    """
    pack_dir = _pack_dir(pack)
    if pack_dir is None:
        return None

    buffer = io.BytesIO()
    # ``mtime=0`` on gzip pins the archive header clock; the filter pins every
    # member's, so unchanged source packs to the same unpacked files each time.
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        tar.add(pack_dir, arcname=pack, filter=_pack_filter)

    manifest = _read_manifest() or {}
    version = (manifest.get("platform") or {}).get("version")
    return SkillPackArchive(pack=pack, version=version, filename=f"{pack}.tar.gz", content=buffer.getvalue())


def read_install_guide() -> str | None:
    """The CLI install-and-login guide an AI agent fetches, or ``None`` if absent.

    Missing reads like every other artifact here: ``None`` so the endpoint can
    degrade to a readable 404 instead of a traceback. The name is fixed, so
    there is no path-traversal surface to guard — unlike the skill packs, no
    caller-supplied segment reaches the disk.
    """
    path = GUIDES_DIR / INSTALL_GUIDE_NAME
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        logger.exception("dev_toolkit install guide at {} is unreadable; serving the degraded 404", path)
        return None


def read_cloud_workbench_guide() -> str | None:
    """The「云端工作台」guide (F009), or ``None`` if this deployment shipped none."""
    path = GUIDES_DIR / CLOUD_WORKBENCH_GUIDE_NAME
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        logger.exception("dev_toolkit cloud workbench guide at {} is unreadable; serving the degraded 404", path)
        return None


def read_sdk_guide() -> str | None:
    """The SDK developer guide, or ``None`` if absent.

    It is the「平台能力接线」pack's own ``SKILL.md`` — not a copy (F057 决议-7).
    The guide (read by people) and the pack (read by an agent) teach the same
    three calls, and two files would drift within a release. Serving the pack's
    file over HTTP costs nothing and makes the drift structurally impossible.
    """
    path = SKILLS_DIR / SDK_GUIDE_PACK / "SKILL.md"
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        logger.exception("dev_toolkit sdk guide at {} is unreadable; serving the degraded 404", path)
        return None
