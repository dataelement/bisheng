"""Tenant-scoped workbench metadata and import tasks."""

import re

from sqlalchemy import false, func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from .models import MarketWorkbench, MarketWorkbenchImport, MarketWorkbenchStar, MarketWorkbenchVersion, now
from .workbench_bundle import (
    MAX_SCREENSHOT_BYTES,
    MAX_SCREENSHOT_DIMENSION,
    MAX_SCREENSHOT_PIXELS,
    MAX_SCREENSHOTS,
    MAX_SCREENSHOTS_BYTES,
    WorkbenchBundleError,
    _screenshot_path,
    compare_semver,
    screenshot_id,
)


class WorkbenchDisableRequiredError(ValueError):
    """A cloud workbench must be disabled before deletion (F005)."""


class WorkbenchConflictError(ValueError):
    pass


class WorkbenchArtifactError(ValueError):
    pass


def screenshot_metadata(manifest, artifact_digest):
    if not isinstance(manifest, dict) or not isinstance(manifest.get("screenshots", []), list):
        raise WorkbenchArtifactError("Invalid workbench screenshot metadata")
    images = manifest.get("screenshots", [])
    if len(images) > MAX_SCREENSHOTS:
        raise WorkbenchArtifactError("Invalid workbench screenshot metadata")
    seen_ids, seen_paths, total = set(), set(), 0
    for image in images:
        if (
            not isinstance(image, dict)
            or any(not isinstance(image.get(key), str) for key in ("id", "path", "sha256", "media_type", "alt"))
            or any(type(image.get(key)) is not int or image[key] <= 0 for key in ("width", "height", "bytes"))
        ):
            raise WorkbenchArtifactError("Invalid workbench screenshot metadata")
        path, alt = image["path"], image["alt"]
        if any(0xD800 <= ord(char) <= 0xDFFF for char in path + alt):
            raise WorkbenchArtifactError("Invalid workbench screenshot metadata")
        try:
            normalized, expected = _screenshot_path(path, "screenshot.path")
        except WorkbenchBundleError as exc:
            raise WorkbenchArtifactError("Invalid workbench screenshot metadata") from exc
        total += image["bytes"]
        if (
            not isinstance(artifact_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", artifact_digest)
            or not re.fullmatch(r"[0-9a-f]{64}", image["sha256"])
            or not re.fullmatch(r"[0-9a-f]{64}", image["id"])
            or normalized != path
            or image["media_type"] != expected[1]
            or image["id"] != screenshot_id(artifact_digest, path, image["sha256"])
            or image["id"] in seen_ids
            or path in seen_paths
            or image["width"] > MAX_SCREENSHOT_DIMENSION
            or image["height"] > MAX_SCREENSHOT_DIMENSION
            or image["width"] * image["height"] > MAX_SCREENSHOT_PIXELS
            or image["bytes"] > MAX_SCREENSHOT_BYTES
            or total > MAX_SCREENSHOTS_BYTES
            or len(alt) > 256
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in alt)
        ):
            raise WorkbenchArtifactError("Invalid workbench screenshot metadata")
        seen_ids.add(image["id"])
        seen_paths.add(path)
    return images


class WorkbenchRepository:
    def __init__(self, session_factory):
        self.sessions = session_factory

    @staticmethod
    def _candidate(db, tenant, manifest, digest, lock=False):
        identity = manifest["identity_key"]
        package_name = manifest["package_name"]
        query = select(MarketWorkbench).where(
            MarketWorkbench.tenant_id == tenant,
            or_(MarketWorkbench.identity_key == identity, MarketWorkbench.package_name == package_name),
        )
        rows = db.exec(query.with_for_update() if lock else query).all()
        conflict = any(row.identity_key != identity or row.package_name != package_name for row in rows)
        workbench = next((row for row in rows if row.identity_key == identity), None)
        versions = (
            db.exec(
                select(MarketWorkbenchVersion).where(
                    MarketWorkbenchVersion.tenant_id == tenant,
                    MarketWorkbenchVersion.workbench_id == workbench.id,
                )
            ).all()
            if workbench
            else []
        )
        same = next((row for row in versions if row.version == manifest["version"]), None)
        current = next((row for row in versions if row.id == workbench.current_version_id), None) if workbench else None
        reason = "identity_conflict" if conflict else ""
        # A deleted workbench can be restored with equivalent build metadata.
        # Exact reimports of its restored current version remain allowed.
        check_equivalent = (
            workbench
            and workbench.current_version_id is not None
            and (current is None or current.version != manifest["version"])
        )
        if (
            not reason
            and check_equivalent
            and any(
                row.version != manifest["version"] and compare_semver(manifest["version"], row.version) == 0
                for row in versions
            )
        ):
            reason = "version_conflict"
        if not reason and versions and any(compare_semver(manifest["version"], row.version) < 0 for row in versions):
            reason = "lower_version"
        return (
            workbench,
            same,
            {
                "package_name": package_name,
                "identity_kind": manifest["identity_kind"],
                "workbench_key": manifest["workbench_key"],
                "legacy_id": manifest["legacy_id"],
                "incoming_version": manifest["version"],
                "current_version": current.version if current else None,
                "suggested_display_name": manifest["display_name"],
                "allowed": not reason,
                "duplicate": bool(same and same.digest == digest),
                "overwrite": bool(not reason and same and same.digest != digest),
                "reason": reason,
                "warnings": manifest["warnings"],
            },
        )

    def preview(self, tenant, manifest, digest):
        with self.sessions() as db:
            return self._candidate(db, tenant, manifest, digest)[2]

    def import_candidates(self, tenant, manifest):
        return self.by_identity_or_package_name(tenant, manifest["identity_key"], manifest["package_name"])

    def create_import(self, tenant, actor, digest, display_name):
        with self.sessions() as db:

            def reset_existing(row):
                if row.status in {"failed", "completed"}:
                    row.status, row.error, row.error_code = "validating", "", ""
                    row.actor_id, row.display_name, row.created_at = actor, display_name, now()
                    db.add(row)
                    db.commit()
                    db.refresh(row)
                return row.model_dump()

            query = select(MarketWorkbenchImport).where(
                MarketWorkbenchImport.tenant_id == tenant, MarketWorkbenchImport.digest == digest
            )
            existing = db.exec(query.with_for_update()).first()
            if existing:
                return reset_existing(existing)
            task = MarketWorkbenchImport(tenant_id=tenant, actor_id=actor, digest=digest, display_name=display_name)
            db.add(task)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                # Only retry the expected concurrent digest insert. Other
                # integrity failures must surface instead of recursing forever.
                winner = db.exec(query.with_for_update()).first()
                if winner is None:
                    raise
                return reset_existing(winner)
            db.refresh(task)
            return task.model_dump()

    def imports(self, tenant, actor_id=None):
        """Recent import tasks; ``actor_id`` narrows them to one importer (F003 managers)."""
        with self.sessions() as db:
            clauses = [MarketWorkbenchImport.tenant_id == tenant]
            if actor_id is not None:
                clauses.append(MarketWorkbenchImport.actor_id == actor_id)
            return [
                row.model_dump()
                for row in db.exec(
                    select(MarketWorkbenchImport)
                    .where(*clauses)
                    .order_by(MarketWorkbenchImport.created_at.desc(), MarketWorkbenchImport.id)
                    .limit(100)
                ).all()
            ]

    def get_import(self, tenant, task_id):
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbenchImport).where(
                    MarketWorkbenchImport.tenant_id == tenant, MarketWorkbenchImport.id == task_id
                )
            ).first()
            return row.model_dump() if row else None

    def retry_import(self, tenant, task_id):
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbenchImport)
                .where(MarketWorkbenchImport.tenant_id == tenant, MarketWorkbenchImport.id == task_id)
                .with_for_update()
            ).first()
            if row is None:
                raise LookupError("Workbench import not found")
            if row.status == "failed":
                row.status, row.error, row.error_code = "validating", "", ""
                db.add(row)
                db.commit()
                db.refresh(row)
            return row.model_dump()

    def finish_import(
        self, tenant, task_id, manifest=None, size=0, error="", *, review_required=False, allowed_resource_ids=None
    ):
        with self.sessions() as db:
            task = db.exec(
                select(MarketWorkbenchImport)
                .where(MarketWorkbenchImport.tenant_id == tenant, MarketWorkbenchImport.id == task_id)
                .with_for_update()
            ).one()
            if task.status != "validating":
                return task.model_dump()
            if error:
                task.status, task.error = "failed", error[:512]
                task.error_code = error.split(":", 1)[0][:32]
            else:
                workbench, version, preview = self._candidate(db, tenant, manifest, task.digest, lock=True)
                if (
                    workbench is not None
                    and allowed_resource_ids is not None
                    and workbench.id not in allowed_resource_ids
                ):
                    raise LookupError("Workbench not found")
                if not preview["allowed"]:
                    task.status, task.error_code, task.error = "failed", preview["reason"], preview["reason"]
                else:
                    if workbench is None:
                        workbench = MarketWorkbench(
                            tenant_id=tenant,
                            identity_key=manifest["identity_key"],
                            identity_kind=manifest["identity_kind"],
                            workbench_key=manifest["workbench_key"],
                            legacy_id=manifest["legacy_id"],
                            package_name=manifest["package_name"],
                            display_name=task.display_name or manifest["display_name"],
                            description=manifest["description"],
                        )
                        db.add(workbench)
                        try:
                            db.flush()
                        except IntegrityError as exc:
                            db.rollback()
                            raise WorkbenchConflictError("Concurrent workbench import; refresh and retry") from exc
                    if version is None:
                        version = MarketWorkbenchVersion(
                            tenant_id=tenant,
                            workbench_id=workbench.id,
                            version=manifest["version"],
                            digest=task.digest,
                            size=size,
                            manifest=manifest,
                        )
                        db.add(version)
                    changed = version.digest != task.digest or version.size != size or version.manifest != manifest
                    version.digest, version.size, version.manifest = task.digest, size, manifest
                    db.add(version)
                    display_name = task.display_name or (
                        workbench.display_name if preview["duplicate"] else manifest["display_name"]
                    )
                    changed = (
                        changed
                        or workbench.current_version_id != version.id
                        or workbench.display_name != display_name
                        or workbench.description != manifest["description"]
                    )
                    if changed:
                        workbench.current_version_id = version.id
                        workbench.display_name = display_name
                        workbench.description = manifest["description"]
                        workbench.updated_at = now()
                        workbench.revision += 1
                        db.add(workbench)
                    state = "pending" if review_required else "approved"
                    if workbench.review_state != state or workbench.review_instance_id is not None or review_required:
                        workbench.review_state, workbench.review_reason, workbench.review_instance_id = (
                            state,
                            None,
                            None,
                        )
                        if review_required:
                            workbench.publisher_user_id = task.actor_id
                        if not changed:
                            workbench.revision += 1
                        db.add(workbench)
                    task.status, task.version_id = "completed", version.id
            db.add(task)
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                raise WorkbenchConflictError("Concurrent workbench import; refresh and retry") from exc
            db.refresh(task)
            return task.model_dump()

    @staticmethod
    def _view(db, tenant, workbench, detail=False, user_id=None):
        version = db.exec(
            select(MarketWorkbenchVersion).where(
                MarketWorkbenchVersion.tenant_id == tenant,
                MarketWorkbenchVersion.workbench_id == workbench.id,
                MarketWorkbenchVersion.id == workbench.current_version_id,
            )
        ).first()
        if version is None:
            raise LookupError("Current workbench version not found")
        current = {"id": version.id, "version": version.version}
        if detail:
            current.update(
                sha256=version.digest,
                size_bytes=version.size,
                artifact_url=f"/api/v1/dsh/market/workbenches/{workbench.id}/versions/{version.id}/artifact",
            )
        screenshots = [
            {
                **{key: image[key] for key in ("id", "sha256", "media_type", "width", "height", "bytes", "alt")},
                "url": f"/api/v1/dsh/market/workbenches/{workbench.id}/versions/{version.id}/screenshots/{image['id']}",
            }
            for image in screenshot_metadata(version.manifest, version.digest)
        ]
        result = {
            "screenshots": screenshots,
            "cover": screenshots[0] if screenshots else None,
            "id": workbench.id,
            "revision": workbench.revision,
            "identity_kind": workbench.identity_kind,
            "workbench_key": workbench.workbench_key,
            "legacy_id": workbench.legacy_id,
            "package_name": workbench.package_name,
            "display_name": workbench.display_name,
            "description": workbench.description,
            "current_version": current,
            "verification_level": "static",
            "updated_at": workbench.updated_at,
            # F005: where the record came from and, for a cloud workbench, its service.
            "source": workbench.source,
            "publisher_user_id": workbench.publisher_user_id,
            "publisher_name": WorkbenchRepository._publisher_name(db, workbench.publisher_user_id),
            "disabled": bool(workbench.disabled),
            "review_state": workbench.review_state,
            "review_reason": workbench.review_reason,
            "cloud": WorkbenchRepository._cloud(db, workbench),
            "star_count": max(int(workbench.star_count or 0), 0),
            "download_count": max(int(workbench.download_count or 0), 0),
            "starred_by_me": (
                db.exec(
                    select(MarketWorkbenchStar.id).where(
                        MarketWorkbenchStar.tenant_id == tenant,
                        MarketWorkbenchStar.workbench_id == workbench.id,
                        MarketWorkbenchStar.user_id == int(user_id),
                    )
                ).first()
                is not None
                if user_id is not None
                else False
            ),
        }
        if detail:
            result["package_metadata"] = version.manifest["package_metadata"]
        return result

    @staticmethod
    def _listed(tenant, *, include_disabled=True, source=None):
        # F005: a disabled workbench stays in the management list (to re-enable
        # it) but is invisible to employees. F007: the management list filters by source.
        clauses = (MarketWorkbench.tenant_id == tenant, MarketWorkbench.current_version_id.is_not(None))
        if source:
            clauses = (*clauses, MarketWorkbench.source == source)
        if include_disabled:
            return clauses
        # Employees only see approved records (F008: pending / rejected imports stay hidden).
        return (*clauses, MarketWorkbench.disabled == false(), MarketWorkbench.review_state == "approved")

    @staticmethod
    def _publisher_name(db, user_id):
        """Display name of the publisher / importer (F007), ``None`` for administrator records."""
        if not user_id:
            return None
        from bisheng.user.domain.models.user import User

        return db.exec(select(User.user_name).where(User.user_id == int(user_id))).first()

    def set_disabled(self, tenant, workbench_id, revision, disabled):
        """Disable / enable a workbench (F005); the revision guards concurrent edits."""
        with self.sessions() as db:
            result = db.execute(
                update(MarketWorkbench)
                .where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id.is_not(None),
                    MarketWorkbench.revision == revision,
                )
                .values(disabled=bool(disabled), revision=MarketWorkbench.revision + 1, updated_at=now())
            )
            if result.rowcount != 1:
                db.rollback()
                raise WorkbenchConflictError("Workbench changed; refresh and retry")
            db.commit()
            row = db.exec(
                select(MarketWorkbench).where(MarketWorkbench.tenant_id == tenant, MarketWorkbench.id == workbench_id)
            ).one()
            return row.model_dump()

    @staticmethod
    def _cloud(db, workbench):
        """``cloud: {app_id, slug, state, current_version_id}`` of a published cloud workbench (F005), else ``None``.

        ``current_version_id`` (F009) lets the Desktop submit a project that has no local
        publish record as an update of the employee's own application: the deploy
        endpoint requires exactly the version that is online as the base.
        """
        if workbench.source != "cloud" or not workbench.app_id:
            return None
        from bisheng.database.models.app import App

        app = db.exec(select(App.slug, App.state, App.current_version_id).where(App.id == workbench.app_id)).first()
        if app is None:
            return {"app_id": workbench.app_id, "slug": None, "state": None, "current_version_id": None}
        return {"app_id": workbench.app_id, "slug": app[0], "state": app[1], "current_version_id": app[2]}

    def list(self, tenant, page=1, size=20, source=None, user_id=None):
        with self.sessions() as db:
            clauses = self._listed(tenant, source=source)
            total = db.exec(select(func.count()).select_from(MarketWorkbench).where(*clauses)).one()
            rows = db.exec(
                select(MarketWorkbench)
                .where(*clauses)
                .order_by(MarketWorkbench.updated_at.desc(), MarketWorkbench.id)
                .offset((page - 1) * size)
                .limit(size)
            ).all()
            return {"data": [self._view(db, tenant, row, user_id=user_id) for row in rows], "total": total}

    # Authorization reads (F022). They report records whatever their business
    # status; callers keep applying the status filters above.
    @staticmethod
    def _permission_records(rows):
        return [
            {
                "id": row[0],
                "tenant_id": row[1],
                "revision": row[2],
                "publisher_user_id": row[3] if len(row) > 3 else None,
            }
            for row in rows
        ]

    def employee_candidates(self, tenant):
        """Listed workbenches in display order, before authorization."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench.id, MarketWorkbench.tenant_id, MarketWorkbench.revision)
                .where(*self._listed(tenant, include_disabled=False))
                .order_by(MarketWorkbench.updated_at.desc(), MarketWorkbench.id)
            ).all()
            return self._permission_records(rows)

    def admin_candidates(self, tenant, source=None):
        """Management rows in display order, before the manager-level filter (F003)."""
        with self.sessions() as db:
            rows = db.exec(
                select(
                    MarketWorkbench.id,
                    MarketWorkbench.tenant_id,
                    MarketWorkbench.revision,
                    MarketWorkbench.publisher_user_id,
                )
                .where(*self._listed(tenant, source=source))
                .order_by(MarketWorkbench.updated_at.desc(), MarketWorkbench.id)
            ).all()
            return self._permission_records(rows)

    # -- F008: employee imports go through approval ---------------------------

    @staticmethod
    def _review_snapshot(row, version):
        permissions = []
        warnings = list((version.manifest or {}).get("warnings") or []) if version else []
        return {
            "id": row.id,
            "name": row.package_name,
            "display_name": row.display_name,
            "version": version.version if version else None,
            "version_id": version.id if version else None,
            "digest": version.digest if version else None,
            "revision": row.revision,
            "publisher_user_id": row.publisher_user_id,
            "review_instance_id": row.review_instance_id,
            "review_state": row.review_state,
            "permissions": permissions,
            "warnings": warnings,
        }

    def _review_rows(self, db, tenant, resource_id, *, lock=False):
        statement = select(MarketWorkbench).where(
            MarketWorkbench.tenant_id == tenant, MarketWorkbench.id == resource_id
        )
        row = db.exec(statement.with_for_update() if lock else statement).first()
        version = (
            db.exec(
                select(MarketWorkbenchVersion).where(
                    MarketWorkbenchVersion.tenant_id == tenant,
                    MarketWorkbenchVersion.id == row.current_version_id,
                    MarketWorkbenchVersion.workbench_id == row.id,
                )
            ).first()
            if row
            else None
        )
        return row, version

    def review_snapshot(self, tenant, resource_id):
        with self.sessions() as db:
            row, version = self._review_rows(db, tenant, resource_id)
            return self._review_snapshot(row, version) if row else None

    @staticmethod
    def _review_matches(row, version, snapshot):
        return bool(
            row
            and version
            and snapshot
            and row.current_version_id == snapshot.get("version_id")
            and version.digest == snapshot.get("digest")
            and row.revision == snapshot.get("revision")
            and row.publisher_user_id == snapshot.get("importer_user_id", snapshot.get("publisher_user_id"))
        )

    def mark_pending_review(self, tenant, resource_id, publisher_user_id, *, version_id=None, digest=None):
        with self.sessions() as db:
            row, version = self._review_rows(db, tenant, resource_id, lock=True)
            if (
                row is None
                or version is None
                or (version_id is not None and version.id != version_id)
                or (digest is not None and version.digest != digest)
            ):
                raise LookupError("Market import changed; refresh and retry")
            if row.review_state != "pending" or row.publisher_user_id != int(publisher_user_id):
                row.review_state, row.review_reason, row.review_instance_id = "pending", None, None
                row.publisher_user_id = int(publisher_user_id)
                row.revision += 1
                row.updated_at = now()
                db.add(row)
            snapshot = self._review_snapshot(row, version)
            db.commit()
            return snapshot

    def set_review_instance(self, tenant, resource_id, instance_id, *, snapshot=None, states=None):
        with self.sessions() as db:
            row, version = self._review_rows(db, tenant, resource_id, lock=True)
            if (
                row is None
                or (states is not None and row.review_state not in states)
                or (snapshot is not None and not self._review_matches(row, version, snapshot))
            ):
                return False
            if row.review_instance_id == int(instance_id):
                return True
            if row.review_state != "pending" or row.review_instance_id is not None:
                return False
            row.review_instance_id = int(instance_id)
            db.add(row)
            db.commit()
            return True

    def set_review_state(self, tenant, resource_id, state, reason=None, *, instance_id, snapshot):
        with self.sessions() as db:
            row, version = self._review_rows(db, tenant, resource_id, lock=True)
            if not self._review_matches(row, version, snapshot) or row.review_instance_id != int(instance_id):
                return False
            if row.review_state == state:
                return True
            if row.review_state != "pending":
                return False
            row.review_state, row.review_reason = state, (reason or None) and str(reason)[:512]
            row.updated_at = now()
            db.add(row)
            db.commit()
            return True

    def review_state_of(self, workbench_id):
        with self.sessions() as db:
            return db.exec(select(MarketWorkbench.review_state).where(MarketWorkbench.id == workbench_id)).first()

    def admin_views(self, tenant, workbench_ids):
        """Management views of the given ids, in the given order (disabled ones included)."""
        return self._views(tenant, workbench_ids, include_disabled=True)

    def employee_views(self, tenant, workbench_ids, user_id=None):
        """List views of authorized ids, in the given order."""
        return self._views(tenant, workbench_ids, include_disabled=False, user_id=user_id)

    def _views(self, tenant, workbench_ids, *, include_disabled, user_id=None):
        if not workbench_ids:
            return []
        with self.sessions() as db:
            rows = {
                row.id: row
                for row in db.exec(
                    select(MarketWorkbench).where(
                        *self._listed(tenant, include_disabled=include_disabled),
                        MarketWorkbench.id.in_(workbench_ids),
                    )
                ).all()
            }
            return [self._view(db, tenant, rows[item], user_id=user_id) for item in workbench_ids if item in rows]

    def cloud_binding(self, tenant, app_id):
        """The enterprise workbench record bound to ``app_id`` (F005), or ``None``."""
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbench).where(MarketWorkbench.tenant_id == tenant, MarketWorkbench.app_id == app_id)
            ).first()
            return row.model_dump() if row else None

    def by_identity_or_package_name(self, tenant, identity_key, package_name):
        """Every record in this tenant that shares the identity key or the package name (F009 conflict check)."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench).where(
                    MarketWorkbench.tenant_id == tenant,
                    or_(MarketWorkbench.identity_key == identity_key, MarketWorkbench.package_name == package_name),
                )
            ).all()
            return [row.model_dump() for row in rows]

    def by_package_name(self, tenant, package_name):
        """The record using ``package_name`` in this tenant (F005 conflict check), or ``None``."""
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbench).where(
                    MarketWorkbench.tenant_id == tenant, MarketWorkbench.package_name == package_name
                )
            ).first()
            return row.model_dump() if row else None

    def bind_cloud(self, tenant, workbench_id, *, app_id, publisher_user_id):
        """Mark an imported record as the enterprise face of a cloud workbench (F005).

        The record was just created or upgraded by the import transaction; the
        caller checked beforehand that the package name was free or already
        bound to this app. Re-publishing the same app keeps the binding.
        """
        with self.sessions() as db:
            from bisheng.database.models.app import App

            app = db.exec(select(App).where(App.tenant_id == tenant, App.id == app_id).with_for_update()).first()
            if app is None:
                raise WorkbenchConflictError("Cloud application not found")
            binding = db.exec(
                select(MarketWorkbench).where(MarketWorkbench.tenant_id == tenant, MarketWorkbench.app_id == app_id)
            ).first()
            if binding is not None and binding.id != workbench_id:
                raise WorkbenchConflictError("WB-08: This application is already bound to another workbench")
            row = db.exec(
                select(MarketWorkbench)
                .where(MarketWorkbench.tenant_id == tenant, MarketWorkbench.id == workbench_id)
                .with_for_update()
            ).one()
            if row.app_id not in (None, app_id):
                raise WorkbenchConflictError("WB-08: This package name belongs to another cloud workbench")
            row.source = "cloud"
            row.app_id = app_id
            if row.publisher_user_id is None:
                row.publisher_user_id = publisher_user_id
            row.disabled = False
            row.review_state = "approved"
            db.add(row)
            db.commit()
            db.refresh(row)
            return row.model_dump()

    def permission_record_for_app(self, tenant, app_id):
        """The enterprise workbench bound to a cloud workbench's hosted app (F005)."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench.id, MarketWorkbench.tenant_id, MarketWorkbench.revision).where(
                    MarketWorkbench.tenant_id == tenant, MarketWorkbench.app_id == app_id
                )
            ).all()
            return next(iter(self._permission_records(rows)), None)

    def permission_record(self, workbench_id):
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench.id, MarketWorkbench.tenant_id, MarketWorkbench.revision).where(
                    MarketWorkbench.id == workbench_id
                )
            ).all()
            return next(iter(self._permission_records(rows)), None)

    def permission_records(self, tenant, workbench_ids):
        if not workbench_ids:
            return []
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench.id, MarketWorkbench.tenant_id, MarketWorkbench.revision).where(
                    MarketWorkbench.tenant_id == tenant, MarketWorkbench.id.in_(workbench_ids)
                )
            ).all()
            return self._permission_records(rows)

    def all_permission_records(self):
        """Historical system imports, including deleted ones; caller bypasses the tenant filter."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketWorkbench.id, MarketWorkbench.tenant_id, MarketWorkbench.revision)
                .where(
                    MarketWorkbench.source == "import",
                    MarketWorkbench.publisher_user_id.is_(None),
                    MarketWorkbench.review_state == "approved",
                )
                .order_by(MarketWorkbench.tenant_id, MarketWorkbench.id)
            ).all()
            return self._permission_records(rows)

    def item_for_version(self, tenant, version_id):
        with self.sessions() as db:
            return db.exec(
                select(MarketWorkbenchVersion.workbench_id).where(
                    MarketWorkbenchVersion.tenant_id == tenant, MarketWorkbenchVersion.id == version_id
                )
            ).first()

    def get(self, tenant, workbench_id, user_id=None):
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbench).where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id.is_not(None),
                )
            ).first()
            return self._view(db, tenant, row, detail=True, user_id=user_id) if row else None

    def set_starred(self, tenant, workbench_id, user_id, starred):
        """Set one tenant/user Star state and keep the aggregate count consistent."""
        with self.sessions() as db:
            workbench = db.exec(
                select(MarketWorkbench)
                .where(
                    *self._listed(tenant, include_disabled=False),
                    MarketWorkbench.id == workbench_id,
                )
                .with_for_update()
            ).first()
            if workbench is None:
                raise LookupError("Workbench not found")

            relation = db.exec(
                select(MarketWorkbenchStar)
                .where(
                    MarketWorkbenchStar.tenant_id == tenant,
                    MarketWorkbenchStar.workbench_id == workbench_id,
                    MarketWorkbenchStar.user_id == user_id,
                )
                .with_for_update()
            ).first()
            desired = bool(starred)
            if desired and relation is None:
                db.add(MarketWorkbenchStar(tenant_id=tenant, workbench_id=workbench_id, user_id=user_id))
                workbench.star_count = max(int(workbench.star_count or 0), 0) + 1
            elif not desired and relation is not None:
                db.delete(relation)
                workbench.star_count = max(int(workbench.star_count or 0) - 1, 0)
            db.add(workbench)
            db.commit()
            return {
                "workbench_id": workbench_id,
                "starred": desired,
                "star_count": max(int(workbench.star_count or 0), 0),
            }

    def increment_download_count(self, tenant, workbench_id):
        """Atomically increment employee artifact downloads for a visible workbench."""
        with self.sessions() as db:
            result = db.execute(
                update(MarketWorkbench)
                .where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id.is_not(None),
                )
                .values(download_count=MarketWorkbench.download_count + 1)
            )
            if result.rowcount != 1:
                db.rollback()
                raise LookupError("Workbench not found")
            db.commit()
            return db.exec(
                select(MarketWorkbench.download_count).where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                )
            ).one()

    def delete(self, tenant, workbench_id, revision):
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbench).where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id.is_not(None),
                )
            ).first()
            if row is None:
                raise LookupError("Workbench not found")
            if row.source == "cloud" and not row.disabled:
                # F005: the cloud service keeps running until the workbench is disabled;
                # deleting an enabled one would leave a service nobody can reach.
                raise WorkbenchDisableRequiredError("Disable the cloud workbench before deleting it")
            result = db.execute(
                update(MarketWorkbench)
                .where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id.is_not(None),
                    MarketWorkbench.revision == revision,
                )
                .values(current_version_id=None, revision=MarketWorkbench.revision + 1, updated_at=now())
            )
            if result.rowcount != 1:
                db.rollback()
                raise WorkbenchConflictError("Workbench changed; refresh and retry")
            db.commit()
            return {"id": workbench_id, "deleted": True}

    def current_version(self, tenant, workbench_id, version_id):
        snapshot = self.current_version_snapshot(tenant, workbench_id, version_id)
        return snapshot[0] if snapshot else None

    def current_version_snapshot(self, tenant, workbench_id, version_id):
        with self.sessions() as db:
            row = db.exec(
                select(MarketWorkbenchVersion, MarketWorkbench.revision)
                .join(MarketWorkbench, MarketWorkbench.id == MarketWorkbenchVersion.workbench_id)
                .where(
                    MarketWorkbench.tenant_id == tenant,
                    MarketWorkbenchVersion.tenant_id == tenant,
                    MarketWorkbench.id == workbench_id,
                    MarketWorkbench.current_version_id == version_id,
                    MarketWorkbench.disabled == false(),
                    MarketWorkbench.review_state == "approved",
                    MarketWorkbenchVersion.id == version_id,
                )
            ).first()
            return (row[0].model_dump(), row[1]) if row else None
