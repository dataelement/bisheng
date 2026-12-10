"""Tenant predicates are explicit on reads and writes, including CAS updates."""

from sqlalchemy import false, func, or_, true, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from .models import MarketAudit, MarketDevice, MarketImport, MarketInstallPolicy, MarketPlugin, MarketVersion, now


class ConflictError(ValueError):
    pass


class MarketRepository:
    def __init__(self, session_factory):
        self.sessions = session_factory

    def install_policy(self, tenant):
        with self.sessions() as db:
            row = db.get(MarketInstallPolicy, tenant)
            return self._install_policy_data(row, tenant)

    @staticmethod
    def _install_policy_data(row, tenant):
        if row is None:
            return {"tenant_id": tenant, "allow_third_party_plugins": False, "allow_third_party_workbenches": False}
        return row.model_dump()

    def set_install_policy(self, tenant, field, allowed):
        if field not in {"allow_third_party_plugins", "allow_third_party_workbenches"}:
            raise ValueError("Unknown installation policy field")
        with self.sessions() as db:
            row = db.exec(
                select(MarketInstallPolicy).where(MarketInstallPolicy.tenant_id == tenant).with_for_update()
            ).first()
            if row is None:
                try:
                    with db.begin_nested():
                        row = MarketInstallPolicy(tenant_id=tenant)
                        db.add(row)
                        db.flush()
                except IntegrityError:
                    row = db.exec(
                        select(MarketInstallPolicy).where(MarketInstallPolicy.tenant_id == tenant).with_for_update()
                    ).one()
            setattr(row, field, allowed)
            db.add(row)
            db.commit()
            db.refresh(row)
            return self._install_policy_data(row, tenant)

    def create_import(self, tenant, actor, digest):
        with self.sessions() as db:
            query = (
                select(MarketImport)
                .where(MarketImport.tenant_id == tenant, MarketImport.digest == digest)
                .with_for_update()
            )
            existing = db.exec(query).first()
            if existing:
                if existing.status in {"failed", "completed"}:
                    existing.status, existing.error = "validating", ""
                    existing.actor_id, existing.created_at = actor, now()
                    db.add(existing)
                    db.commit()
                    db.refresh(existing)
                return existing.model_dump()
            task = MarketImport(tenant_id=tenant, actor_id=actor, digest=digest)
            db.add(task)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                # A concurrent creator may already have completed and then been overwritten.
                # Reuse through the same digest/state checks instead of returning stale success.
                db.exec(query).one()
                db.rollback()
                return self.create_import(tenant, actor, digest)
            db.refresh(task)
            return task.model_dump()

    def imports(self, tenant, actor_id=None):
        """Recent import tasks; ``actor_id`` narrows them to one importer (F003 managers)."""
        with self.sessions() as db:
            clauses = [MarketImport.tenant_id == tenant]
            if actor_id is not None:
                clauses.append(MarketImport.actor_id == actor_id)
            return [
                v.model_dump()
                for v in db.exec(
                    select(MarketImport)
                    .where(*clauses)
                    .order_by(MarketImport.created_at.desc(), MarketImport.id)
                    .limit(100)
                ).all()
            ]

    def get_import(self, tenant, task_id):
        with self.sessions() as db:
            row = db.exec(
                select(MarketImport).where(MarketImport.tenant_id == tenant, MarketImport.id == task_id)
            ).first()
            return row.model_dump() if row else None

    @staticmethod
    def version_preview(db, tenant, meta, digest):
        plugin = db.exec(
            select(MarketPlugin).where(MarketPlugin.tenant_id == tenant, MarketPlugin.name == meta["name"])
        ).first()
        versions = (
            list(
                db.exec(
                    select(MarketVersion).where(MarketVersion.tenant_id == tenant, MarketVersion.plugin_id == plugin.id)
                ).all()
            )
            if plugin
            else []
        )
        from functools import cmp_to_key

        from .community_bundle import compare_semver

        highest = max(
            versions,
            key=cmp_to_key(lambda left, right: compare_semver(left.version, right.version)),
            default=None,
        )
        current = next((row for row in versions if row.id == plugin.current_version_id), None) if plugin else None
        same = next((row for row in versions if row.version == meta["version"]), None)
        reason = ""
        if highest and compare_semver(meta["version"], highest.version) < 0:
            reason = "lower_version"
        return {
            "name": meta["name"],
            "display_name": meta["display_name"],
            "current_version": current.version if current else None,
            "incoming_version": meta["version"],
            "allowed": not reason,
            "reason": reason,
            "duplicate": bool(same and same.digest == digest),
            "overwrite": bool(not reason and same and same.digest != digest),
        }

    def preview(self, tenant, manifest, digest):
        with self.sessions() as db:
            return self.version_preview(db, tenant, manifest["plugin"], digest)

    def import_candidates(self, tenant, manifest):
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin).where(
                    MarketPlugin.tenant_id == tenant, MarketPlugin.name == manifest["plugin"]["name"]
                )
            ).all()
            return [row.model_dump() for row in rows]

    def finish_import(
        self, tenant, task_id, manifest=None, size=0, error="", *, review_required=False, allowed_resource_ids=None
    ):
        with self.sessions() as db:
            task = db.exec(
                select(MarketImport)
                .where(MarketImport.tenant_id == tenant, MarketImport.id == task_id)
                .with_for_update()
            ).one()
            if task.status != "validating":
                return task.model_dump()
            if error:
                task.status, task.error = "failed", error[:512]
            else:
                meta = manifest["plugin"]
                plugin = db.exec(
                    select(MarketPlugin)
                    .where(MarketPlugin.tenant_id == tenant, MarketPlugin.name == meta["name"])
                    .with_for_update()
                ).first()
                if plugin is not None and allowed_resource_ids is not None and plugin.id not in allowed_resource_ids:
                    raise LookupError("Market item not found")
                if plugin is None:
                    plugin = MarketPlugin(
                        tenant_id=tenant,
                        name=meta["name"],
                        display_name=meta["display_name"],
                        description=meta["description"],
                    )
                    db.add(plugin)
                    db.flush()
                version = db.exec(
                    select(MarketVersion).where(
                        MarketVersion.tenant_id == tenant,
                        MarketVersion.plugin_id == plugin.id,
                        MarketVersion.version == meta["version"],
                    )
                ).first()
                preview = self.version_preview(db, tenant, meta, task.digest)
                if not preview["allowed"]:
                    task.status, task.error = "failed", preview["reason"]
                else:
                    before = {
                        "current_version_id": plugin.current_version_id,
                        "disabled": plugin.disabled,
                        "deleted": plugin.deleted,
                        "digest": version.digest if version else None,
                    }
                    fresh = version is None
                    overwrite = bool(version and version.digest != task.digest)
                    if fresh:
                        version = MarketVersion(
                            tenant_id=tenant,
                            plugin_id=plugin.id,
                            version=meta["version"],
                            digest=task.digest,
                            size=size,
                            manifest=manifest,
                            published_once=True,
                        )
                        db.add(version)
                    elif overwrite:
                        version.digest, version.size, version.manifest = task.digest, size, manifest
                        db.add(version)
                    changed = (
                        fresh or overwrite or plugin.deleted or plugin.disabled or plugin.current_version_id is None
                    )
                    if changed:
                        plugin.deleted = False
                        version.published_once = True
                        db.add(version)
                        plugin.current_version_id = version.id
                        plugin.disabled = False
                        plugin.display_name = meta["display_name"]
                        plugin.description = meta["description"]
                        plugin.revision += 1
                        plugin.updated_at = now()
                        db.add(plugin)
                        db.add(
                            MarketAudit(
                                tenant_id=tenant,
                                actor_id=task.actor_id,
                                plugin_id=plugin.id,
                                version_id=version.id,
                                action="import",
                                revision=plugin.revision,
                                before=before,
                                after={
                                    "current_version_id": version.id,
                                    "disabled": False,
                                    "deleted": False,
                                    "digest": version.digest,
                                },
                            )
                        )
                    state = "pending" if review_required else "approved"
                    if plugin.review_state != state or plugin.review_instance_id is not None or review_required:
                        plugin.review_state, plugin.review_reason, plugin.review_instance_id = state, None, None
                        if review_required:
                            plugin.publisher_user_id = task.actor_id
                        if not changed:
                            plugin.revision += 1
                        db.add(plugin)
                    task.status, task.version_id = "completed", version.id
            db.add(task)
            db.commit()
            db.refresh(task)
            return task.model_dump()

    @staticmethod
    def _list_clauses(tenant, query="", status="all", employee=False):
        clauses = [MarketPlugin.tenant_id == tenant, MarketPlugin.deleted == false()]
        if query:
            escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            clauses.append(
                or_(
                    func.lower(MarketPlugin.display_name).like(f"%{escaped}%", escape="\\"),
                    func.lower(MarketPlugin.description).like(f"%{escaped}%", escape="\\"),
                )
            )
        if employee or status == "published":
            clauses += [MarketPlugin.disabled == false(), MarketPlugin.current_version_id.is_not(None)]
        if employee:
            # F008: pending / rejected employee imports never reach the catalog.
            clauses.append(MarketPlugin.review_state == "approved")
        elif status == "unpublished":
            clauses.append(or_(MarketPlugin.disabled == true(), MarketPlugin.current_version_id.is_(None)))
        return clauses

    def list(self, tenant, query="", status="all", page=1, size=20, employee=False):
        with self.sessions() as db:
            clauses = self._list_clauses(tenant, query, status, employee)
            total = db.exec(select(func.count()).select_from(MarketPlugin).where(*clauses)).one()
            rows = db.exec(
                select(MarketPlugin)
                .where(*clauses)
                .order_by(MarketPlugin.updated_at.desc(), MarketPlugin.id)
                .offset((page - 1) * size)
                .limit(size)
            ).all()
            return {"data": [self._view(db, tenant, row, employee) for row in rows], "total": total}

    def _view(self, db, tenant, plugin, employee=False):
        result = plugin.model_dump()
        clauses = [MarketVersion.tenant_id == tenant, MarketVersion.plugin_id == plugin.id]
        if employee:
            clauses.append(MarketVersion.id == plugin.current_version_id)
        # Sort scalar identifiers, then hydrate manifests outside the database sort buffer.
        version_ids = db.exec(
            select(MarketVersion.id).where(*clauses).order_by(MarketVersion.created_at.desc(), MarketVersion.id)
        ).all()
        versions = (
            {
                version.id: version
                for version in db.exec(select(MarketVersion).where(*clauses, MarketVersion.id.in_(version_ids))).all()
            }
            if version_ids
            else {}
        )
        result["versions"] = [
            {**v.model_dump(), "manifest": {**v.manifest, "targets": {target: {} for target in v.manifest["targets"]}}}
            for version_id in version_ids
            if (v := versions.get(version_id)) is not None
        ]
        result["status"] = "published" if plugin.current_version_id and not plugin.disabled else "unpublished"
        # F007: who imported it, for the management table's 「来源」 column.
        result["publisher_name"] = None
        if plugin.publisher_user_id:
            from bisheng.user.domain.models.user import User

            result["publisher_name"] = db.exec(
                select(User.user_name).where(User.user_id == int(plugin.publisher_user_id))
            ).first()
        return result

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

    # -- F008: employee imports go through approval ---------------------------

    @staticmethod
    def _review_snapshot(row, version):
        metadata = ((version.manifest or {}).get("plugin") or {}) if version else {}
        permissions, warnings = list(metadata.get("permissions") or []), []
        return {
            "id": row.id,
            "name": row.name,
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
        statement = select(MarketPlugin).where(MarketPlugin.tenant_id == tenant, MarketPlugin.id == resource_id)
        row = db.exec(statement.with_for_update() if lock else statement).first()
        version = (
            db.exec(
                select(MarketVersion).where(
                    MarketVersion.tenant_id == tenant,
                    MarketVersion.id == row.current_version_id,
                    MarketVersion.plugin_id == row.id,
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

    def review_state_of(self, plugin_id):
        with self.sessions() as db:
            return db.exec(select(MarketPlugin.review_state).where(MarketPlugin.id == plugin_id)).first()

    def employee_candidates(self, tenant, query=""):
        """Employee catalog rows in display order, before authorization."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin.id, MarketPlugin.tenant_id, MarketPlugin.revision)
                .where(*self._list_clauses(tenant, query, employee=True))
                .order_by(MarketPlugin.updated_at.desc(), MarketPlugin.id)
            ).all()
            return self._permission_records(rows)

    def admin_candidates(self, tenant, query="", status="all"):
        """Management rows in display order, before the manager-level filter (F003)."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin.id, MarketPlugin.tenant_id, MarketPlugin.revision, MarketPlugin.publisher_user_id)
                .where(*self._list_clauses(tenant, query, status))
                .order_by(MarketPlugin.updated_at.desc(), MarketPlugin.id)
            ).all()
            return self._permission_records(rows)

    def admin_views(self, tenant, plugin_ids):
        """Management views of the given ids, in the given order."""
        if not plugin_ids:
            return []
        with self.sessions() as db:
            rows = {
                row.id: row
                for row in db.exec(
                    select(MarketPlugin).where(*self._list_clauses(tenant), MarketPlugin.id.in_(plugin_ids))
                ).all()
            }
            return [self._view(db, tenant, rows[plugin_id]) for plugin_id in plugin_ids if plugin_id in rows]

    def employee_views(self, tenant, plugin_ids):
        """Employee views of authorized ids, in the given order."""
        if not plugin_ids:
            return []
        with self.sessions() as db:
            rows = {
                row.id: row
                for row in db.exec(
                    select(MarketPlugin).where(
                        *self._list_clauses(tenant, employee=True), MarketPlugin.id.in_(plugin_ids)
                    )
                ).all()
            }
            return [self._view(db, tenant, rows[plugin_id], True) for plugin_id in plugin_ids if plugin_id in rows]

    def permission_record(self, plugin_id):
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin.id, MarketPlugin.tenant_id, MarketPlugin.revision).where(
                    MarketPlugin.id == plugin_id
                )
            ).all()
            return next(iter(self._permission_records(rows)), None)

    def permission_records(self, tenant, plugin_ids):
        if not plugin_ids:
            return []
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin.id, MarketPlugin.tenant_id, MarketPlugin.revision).where(
                    MarketPlugin.tenant_id == tenant, MarketPlugin.id.in_(plugin_ids)
                )
            ).all()
            return self._permission_records(rows)

    def all_permission_records(self):
        """Historical system imports, including deleted ones; caller bypasses the tenant filter."""
        with self.sessions() as db:
            rows = db.exec(
                select(MarketPlugin.id, MarketPlugin.tenant_id, MarketPlugin.revision)
                .where(MarketPlugin.publisher_user_id.is_(None), MarketPlugin.review_state == "approved")
                .order_by(MarketPlugin.tenant_id, MarketPlugin.id)
            ).all()
            return self._permission_records(rows)

    def item_for_version(self, tenant, version_id):
        with self.sessions() as db:
            return db.exec(
                select(MarketVersion.plugin_id).where(MarketVersion.tenant_id == tenant, MarketVersion.id == version_id)
            ).first()

    def get(self, tenant, plugin_id):
        with self.sessions() as db:
            plugin = db.exec(
                select(MarketPlugin).where(
                    MarketPlugin.tenant_id == tenant, MarketPlugin.id == plugin_id, MarketPlugin.deleted == false()
                )
            ).first()
            return self._view(db, tenant, plugin) if plugin else None

    def transition(self, tenant, actor, plugin_id, revision, action, version_id=None):
        with self.sessions() as db:
            plugin = db.exec(
                select(MarketPlugin)
                .where(
                    MarketPlugin.tenant_id == tenant,
                    MarketPlugin.id == plugin_id,
                    MarketPlugin.revision == revision,
                    MarketPlugin.deleted == false(),
                )
                .with_for_update()
            ).first()
            if plugin is None:
                raise ConflictError("Plugin state changed; refresh and retry")
            before = {
                "current_version_id": plugin.current_version_id,
                "disabled": plugin.disabled,
                "deleted": plugin.deleted,
            }
            values = {"revision": revision + 1, "updated_at": now()}
            if action == "publish":
                version = db.exec(
                    select(MarketVersion).where(
                        MarketVersion.tenant_id == tenant,
                        MarketVersion.plugin_id == plugin_id,
                        MarketVersion.id == version_id,
                    )
                ).one()
                values.update(
                    current_version_id=version.id,
                    disabled=False,
                    display_name=version.manifest["plugin"]["display_name"],
                    description=version.manifest["plugin"]["description"],
                )
                version.published_once = True
                db.add(version)
            elif action == "unpublish":
                values["current_version_id"] = None
            elif action == "delete":
                values.update(deleted=True, current_version_id=None)
            elif action == "disable":
                values.update(disabled=True, current_version_id=None)
            changed = db.execute(
                update(MarketPlugin)
                .where(
                    MarketPlugin.tenant_id == tenant, MarketPlugin.id == plugin_id, MarketPlugin.revision == revision
                )
                .values(**values)
            )
            if changed.rowcount != 1:
                raise ConflictError("Plugin state changed; refresh and retry")
            db.add(
                MarketAudit(
                    tenant_id=tenant,
                    actor_id=actor,
                    plugin_id=plugin_id,
                    version_id=version_id,
                    action=action,
                    revision=revision + 1,
                    before=before,
                    after={key: values.get(key, value) for key, value in before.items()},
                )
            )
            db.commit()
        return {"id": plugin_id, "deleted": True} if action == "delete" else self.get(tenant, plugin_id)

    def audits(self, tenant, plugin_id):
        with self.sessions() as db:
            return [
                v.model_dump()
                for v in db.exec(
                    select(MarketAudit)
                    .where(MarketAudit.tenant_id == tenant, MarketAudit.plugin_id == plugin_id)
                    .order_by(MarketAudit.created_at.desc(), MarketAudit.id)
                    .limit(200)
                ).all()
            ]

    def policies(self, tenant):
        with self.sessions() as db:
            return [
                {
                    "plugin_id": p.id,
                    "name": p.name,
                    "disabled": p.disabled,
                    "revision": p.revision,
                    "current_version_id": p.current_version_id,
                    "versions": [
                        {"id": v.id, "digest": v.digest}
                        for v in db.exec(
                            select(MarketVersion).where(
                                MarketVersion.tenant_id == tenant,
                                MarketVersion.plugin_id == p.id,
                                MarketVersion.published_once == true(),
                            )
                        ).all()
                    ],
                }
                # F008: an import under review (or rejected) never reaches a Desktop sync.
                for p in db.exec(
                    select(MarketPlugin).where(
                        MarketPlugin.tenant_id == tenant, MarketPlugin.review_state == "approved"
                    )
                ).all()
            ]

    def report(self, tenant, user, device, plugins):
        with self.sessions() as db:
            row = db.exec(
                select(MarketDevice)
                .where(MarketDevice.tenant_id == tenant, MarketDevice.user_id == user, MarketDevice.device_id == device)
                .with_for_update()
            ).first()
            if row is None:
                row = MarketDevice(tenant_id=tenant, user_id=user, device_id=device, plugins=plugins)
            row.plugins, row.synced_at = plugins, now()
            db.add(row)
            db.commit()

    def devices(self, tenant):
        with self.sessions() as db:
            return [
                v.model_dump()
                for v in db.exec(
                    select(MarketDevice)
                    .where(MarketDevice.tenant_id == tenant)
                    .order_by(MarketDevice.synced_at.desc())
                    .limit(500)
                ).all()
            ]
