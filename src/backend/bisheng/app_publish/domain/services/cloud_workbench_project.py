"""A cloud workbench project inside a publish package (v3.1.0 F005, plan §4.2 / §4.3).

The package the CLI or Desktop uploads holds, next to ``bisheng-app.yaml``, a
workbench package directory (the part employees install into the Desktop) and a
cloud service directory (the part the platform builds and runs). This module
keeps the two apart on the synchronous leg:

* the workbench directory is packed the way an enterprise workbench import is
  (``package/...`` entries) and run through the same validator, so a broken
  workbench package is refused as a precheck failure before any row exists;
* the service directory plus the manifest are re-packed as an ordinary hosted
  app snapshot, so the asynchronous leg builds only the service and the source
  browser shows only the service.
"""

from __future__ import annotations

import io
import tarfile
from dataclasses import dataclass
from pathlib import Path

from bisheng.app_publish.domain.services import package_service
from bisheng.common.errcode.app_publish import AppPackageInvalidError
from bisheng.dsh_market.domain.workbench_bundle import (
    MAX_WORKBENCH_UPLOAD_BYTES,
    WorkbenchBundleError,
    validate_workbench_bundle,
)

#: Object key of the workbench package next to the code snapshot (F054 layout).
WORKBENCH_PACKAGE_FILENAME = "workbench.tgz"


@dataclass(frozen=True)
class CloudWorkbenchProject:
    workbench_package: bytes
    workbench_manifest: dict
    service_root: Path


def workbench_package_key(app_id: str, version_id: str) -> str:
    return f"apps/{app_id}/versions/{version_id}/{WORKBENCH_PACKAGE_FILENAME}"


def _invalid(reason: str, message: str, hint: str) -> AppPackageInvalidError:
    return AppPackageInvalidError(msg=message, details={"reason": reason}, hints=[hint])


def _pack_directory(directory: Path, prefix: str) -> bytes:
    """A deterministic gzip tar of ``directory`` with every entry under ``prefix``."""
    stream = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for path in sorted(directory.rglob("*")):
            if path.is_symlink():
                raise _invalid("workbench_symlink", f"工作台包里不能有符号链接: {path.name}", "删除符号链接后重新发布")
            relative = path.relative_to(directory).as_posix()
            info = tarfile.TarInfo(f"{prefix}/{relative}")
            info.mtime = 0
            if path.is_dir():
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
                continue
            data = path.read_bytes()
            total += len(data)
            if total > MAX_WORKBENCH_UPLOAD_BYTES:
                raise _invalid("workbench_too_large", "工作台包超过 100 MiB", "精简工作台目录后重新发布")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def inspect_project(root: Path, manifest) -> CloudWorkbenchProject:
    """Locate and validate the two directories of a ``kind: workbench`` package."""
    section = manifest.workbench
    package_dir = root / section.package
    service_dir = root / section.service
    if not package_dir.is_dir():
        raise _invalid(
            "workbench_package_missing",
            f"应用包里没有工作台目录 {section.package}/",
            f"确认 bisheng-app.yaml 的 workbench.package 指向工作台包目录 (当前: {section.package})",
        )
    if not service_dir.is_dir():
        raise _invalid(
            "workbench_service_missing",
            f"应用包里没有云端服务目录 {section.service}/",
            f"确认 bisheng-app.yaml 的 workbench.service 指向云端服务目录 (当前: {section.service})",
        )
    package = _pack_directory(package_dir, "package")
    try:
        # F009: the client-made package has no repository; its npm name is its identity.
        workbench_manifest = validate_workbench_bundle(package, allow_package_identity=True)
    except WorkbenchBundleError as exc:
        raise _invalid(
            "workbench_package_invalid", f"工作台包校验失败: {exc}", "按企业工作台包规范修正后重新发布"
        ) from exc
    return CloudWorkbenchProject(
        workbench_package=package, workbench_manifest=workbench_manifest, service_root=service_dir
    )


def with_package_identity(manifest, project: CloudWorkbenchProject):
    """The manifest to record for this release: ``workbench.package_name`` and
    ``workbench.package_version`` taken from the validated package, replacing
    whatever the project file carried (F009; the version record shows them)."""
    section = manifest.workbench.model_copy(
        update={
            "package_name": project.workbench_manifest.get("package_name"),
            "package_version": project.workbench_manifest.get("version"),
        }
    )
    return manifest.model_copy(update={"workbench": section})


def repack_service(root: Path, project: CloudWorkbenchProject, destination: Path) -> Path:
    """Write the snapshot the build sees: the manifest plus the service directory at the root."""
    with tarfile.open(destination, mode="w:gz") as tar:
        tar.add(root / package_service.MANIFEST_FILENAME, arcname=package_service.MANIFEST_FILENAME)
        for path in sorted(project.service_root.rglob("*")):
            if path.is_symlink():
                raise _invalid(
                    "service_symlink", f"云端服务目录里不能有符号链接: {path.name}", "删除符号链接后重新发布"
                )
            tar.add(path, arcname=path.relative_to(project.service_root).as_posix(), recursive=False)
    return destination


async def store_workbench_package(project: CloudWorkbenchProject, *, app_id: str, version_id: str) -> str:
    from bisheng.core.storage.minio.minio_manager import get_minio_storage

    await package_service._ensure_bucket()
    key = workbench_package_key(app_id, version_id)
    storage = await get_minio_storage()
    await storage.put_object(
        bucket_name=package_service.APPS_BUCKET,
        object_name=key,
        file=project.workbench_package,
        content_type="application/gzip",
    )
    return key
