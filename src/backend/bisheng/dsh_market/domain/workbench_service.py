"""Workbench upload and authenticated artifact delivery."""

import hashlib

from loguru import logger
from sqlalchemy.exc import SQLAlchemyError

from .workbench_bundle import (
    WorkbenchBundleError,
    read_workbench_screenshot,
    screenshot_id,
    validate_workbench_bundle,
)
from .workbench_repository import WorkbenchArtifactError, screenshot_metadata


class WorkbenchService:
    def __init__(self, repository, storage):
        self.repository = repository
        self.storage = storage

    def preview(self, tenant, data):
        manifest = validate_workbench_bundle(data)
        return self.repository.preview(tenant, manifest, hashlib.sha256(data).hexdigest())

    def import_bundle(
        self,
        tenant,
        actor,
        data,
        display_name=None,
        *,
        review_required=False,
        allowed_resource_ids=None,
        allow_package_identity=False,
    ):
        manifest = validate_workbench_bundle(data, allow_package_identity=allow_package_identity)
        if display_name is not None:
            display_name = display_name.strip()
            if not display_name or len(display_name) > 128:
                raise WorkbenchBundleError("WB-05: Invalid display name")
        digest = hashlib.sha256(data).hexdigest()
        self.storage.put(tenant, digest, data)
        task = self.repository.create_import(tenant, actor, digest, display_name)
        if task["status"] == "completed":
            return task
        return self.repository.finish_import(
            tenant,
            task["id"],
            manifest,
            len(data),
            review_required=review_required,
            allowed_resource_ids=allowed_resource_ids,
        )

    def resume(self, tenant, task_id, *, review_required=False, allowed_resource_ids=None):
        task = self.repository.retry_import(tenant, task_id)
        if task["status"] == "completed":
            return task
        try:
            data = self.storage.get(tenant, task["digest"])
        except FileNotFoundError as exc:
            raise WorkbenchArtifactError("Workbench import archive missing") from exc
        try:
            if data is None or hashlib.sha256(data).hexdigest() != task["digest"]:
                raise WorkbenchBundleError("WB-01: Artifact digest mismatch")
            # A retried task was admitted once already; a cloud workbench's package identity stays valid.
            manifest = validate_workbench_bundle(data, allow_package_identity=True)
        except WorkbenchBundleError as exc:
            return self.repository.finish_import(tenant, task_id, error=str(exc))
        return self.repository.finish_import(
            tenant,
            task_id,
            manifest,
            len(data),
            review_required=review_required,
            allowed_resource_ids=allowed_resource_ids,
        )

    def imports(self, tenant, actor_id=None):
        return self.repository.imports(tenant, actor_id)

    def list(self, tenant, page=1, size=20, source=None, user_id=None):
        return self.repository.list(tenant, page, size, source=source, user_id=user_id)

    def detail(self, tenant, workbench_id, user_id=None):
        result = self.repository.get(tenant, workbench_id, user_id=user_id)
        if result is None:
            raise LookupError("Workbench not found")
        return result

    def delete(self, tenant, actor, workbench_id, revision):
        return self.repository.delete(tenant, workbench_id, revision)

    def set_disabled(self, tenant, workbench_id, revision, disabled):
        """Disable / enable the workbench record (F005); the cloud service is linked by the caller."""
        return self.repository.set_disabled(tenant, workbench_id, revision, disabled)

    def download(self, tenant, workbench_id, version_id, *, count_download=False):
        snapshot = self.repository.current_version_snapshot(tenant, workbench_id, version_id)
        if snapshot is None:
            raise LookupError("Current workbench version not found")
        data, digest = self._download_snapshot(tenant, workbench_id, version_id, snapshot)
        if count_download:
            # A statistics failure must not turn a validated artifact into a failed download.
            try:
                self.repository.increment_download_count(tenant, workbench_id)
            except (LookupError, SQLAlchemyError) as exc:
                logger.opt(exception=exc).warning(
                    "Workbench download count update failed tenant_id={} workbench_id={}", tenant, workbench_id
                )
        return data, digest

    def set_starred(self, tenant, workbench_id, user_id, starred):
        return self.repository.set_starred(tenant, workbench_id, user_id, starred)

    def _check_snapshot(self, tenant, workbench_id, version_id, snapshot):
        current = self.repository.current_version_snapshot(tenant, workbench_id, version_id)
        version, revision = snapshot
        if (
            current is None
            or current[1] != revision
            or any(current[0][key] != version[key] for key in ("id", "digest"))
        ):
            raise WorkbenchArtifactError("Workbench version changed")

    def _download_snapshot(self, tenant, workbench_id, version_id, snapshot):
        version, _revision = snapshot
        try:
            data = self.storage.get(tenant, version["digest"])
        except FileNotFoundError as exc:
            raise WorkbenchArtifactError("Workbench artifact missing") from exc
        if data is None or len(data) != version["size"] or hashlib.sha256(data).hexdigest() != version["digest"]:
            raise WorkbenchArtifactError("Workbench artifact digest mismatch")
        self._check_snapshot(tenant, workbench_id, version_id, snapshot)
        return data, version["digest"]

    def screenshot(self, tenant, workbench_id, version_id, image_id):
        snapshot = self.repository.current_version_snapshot(tenant, workbench_id, version_id)
        if snapshot is None:
            raise LookupError("Current workbench version not found")
        version, _revision = snapshot
        metadata = next(
            (image for image in screenshot_metadata(version["manifest"], version["digest"]) if image["id"] == image_id),
            None,
        )
        if metadata is None:
            raise LookupError("Workbench screenshot not found")
        if screenshot_id(version["digest"], metadata["path"], metadata["sha256"]) != image_id:
            raise WorkbenchArtifactError("Workbench screenshot binding mismatch")
        data, _digest = self._download_snapshot(tenant, workbench_id, version_id, snapshot)
        try:
            raw = read_workbench_screenshot(data, metadata)
        except WorkbenchBundleError as exc:
            raise WorkbenchArtifactError("Workbench screenshot unavailable or invalid") from exc
        # Decoding can take time. Recheck after decoding as well as after storage IO.
        self._check_snapshot(tenant, workbench_id, version_id, snapshot)
        return raw, metadata
