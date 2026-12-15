"""Trusted release-bundled official catalog seed. Not an API management identity."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeProfile, RuntimeProfileDefault
from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import (
    RuntimeConflict,
    RuntimeDeliveryRepository,
)
from bisheng.app_runtime.domain.schemas.runtime_catalog import load_official_catalog as read_official_catalog
from bisheng.app_runtime.domain.schemas.runtime_images import default_profiles
from bisheng.app_runtime.domain.services.runtime_protocol import content_digest


def load_official_catalog(root=None):
    if root is None:
        definitions = default_profiles()
        defaults = {value["language"]: f"{value['code']}@1" for value in definitions}
        return {}, definitions, defaults
    try:
        lock, definitions, defaults = read_official_catalog(root)
        return lock, [value.model_dump(mode="json") for value in definitions], defaults
    except ValueError as error:
        raise RuntimeConflict(str(error)) from None


async def seed_official_catalog(root=None, *, repository=None):
    repo = repository or RuntimeDeliveryRepository()
    # A concurrent installer can win an insert on the global unique keys.
    # Retry only after its transaction committed; immutable contents are rechecked.
    try:
        return await _seed_official_catalog(root, repo)
    except IntegrityError:
        return await _seed_official_catalog(root, repo)


async def _seed_official_catalog(root, repo):
    lock, definitions, defaults = load_official_catalog(root)
    selected = {}
    # Immutable profiles and insert-only defaults use unique keys rather than
    # gap locks, which can deadlock concurrent first installs on MySQL.
    async with repo.transaction():
        for definition in definitions:
            body = definition
            digest = content_digest(body)
            existing = await repo.find(RuntimeProfile, code=definition["code"], revision=definition["revision"])
            if existing:
                row = existing[0]
                if row.content_digest != digest:
                    raise RuntimeConflict("immutable_profile_conflict")
            else:
                row = await repo.insert(
                    RuntimeProfile(
                        id=digest[:32],
                        code=definition["code"],
                        revision=definition["revision"],
                        language=definition["language"],
                        contract_version=definition.get("contract_version", 1),
                        created_by=None,
                        origin="system",
                        release_version=lock.get("release"),
                        catalog_digest=lock.get("catalog_sha256"),
                        content_digest=digest,
                        definition=body,
                    )
                )
            selected[f"{definition['code']}@{definition['revision']}"] = row
        for language, reference in defaults.items():
            rows = await repo.find(RuntimeProfileDefault, language=language)
            if not rows:
                await repo.insert(RuntimeProfileDefault(language=language, profile_id=selected[reference].id))
            elif root is None and rows[0].profile_id != selected[reference].id:
                previous = await repo.get(RuntimeProfile, rows[0].profile_id)
                # Operator-selected custom environments keep their defaults.
                if previous is not None and previous.origin == "system":
                    rows[0].profile_id = selected[reference].id
                    rows[0].generation += 1
                    await repo.save(rows[0])
    return len(definitions)


async def official_catalog_ready(root=None, *, repository=None):
    _, definitions, _ = load_official_catalog(root)
    repo = repository or RuntimeDeliveryRepository()
    for definition in definitions:
        existing = await repo.find(RuntimeProfile, code=definition["code"], revision=definition["revision"])
        if not existing or existing[0].content_digest != content_digest(definition):
            return False
    return True


async def initialize_enabled_runtime():
    """Compose startup after Alembic; owns and closes its database pool."""
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.manager import app_context
    from bisheng.core.database.manager import DatabaseManager

    if not settings.app_runtime.enabled:
        return
    database = DatabaseManager(
        database_url=settings.database_url,
        engine_config=settings.database_pool.as_engine_kwargs(),
    )
    try:
        app_context.register_context(database)
        await app_context.async_get_instance(DatabaseManager.name)
        await seed_official_catalog()
    finally:
        await database.async_close()


if __name__ == "__main__":
    import asyncio

    asyncio.run(initialize_enabled_runtime())
