"""Durable per-account availability, scoped by the authenticated tenant.

A record means the user switched the item (``"true"`` / ``"false"``); no record
means the usage mode decides (F006 design decision 3). A key ends in a tool id, or in
``group-<id>`` for the switch of a whole tool group (F030).
"""

from datetime import datetime

from sqlalchemy import delete, insert, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from bisheng.common.models.config import Config
from bisheng.core.context.tenant import get_current_tenant_id, is_tenant_filter_bypassed
from bisheng.core.database import get_async_db_session, get_sync_db_session

_PAGE = 1000
_GROUP = "group-"


def group_key(group_id: int) -> str:
    """The record suffix, and the ``explicit_states`` key, of a whole tool group's switch."""
    return f"{_GROUP}{group_id}"


def _states(prefix: str, rows) -> dict[int | str, bool]:
    states: dict[int | str, bool] = {}
    for key, value in rows:
        suffix = key[len(prefix) :]
        if suffix.isdecimal():
            states[int(suffix)] = value != "false"
        elif suffix.startswith(_GROUP):
            states[suffix] = value != "false"
    return states


class UserToolAvailabilityRepository:
    @staticmethod
    def prefix(user_id: int) -> str:
        tenant_id = get_current_tenant_id()
        if type(tenant_id) is not int or tenant_id < 1 or user_id < 1 or is_tenant_filter_bypassed():
            raise PermissionError("Authenticated tenant and user are required")
        return f"user-tool-availability:{tenant_id}:{user_id}:"

    def tenant_prefix(self) -> str:
        """``user-tool-availability:{T}:``; the trailing colon keeps tenant 1 from matching tenant 12."""
        user_prefix = self.prefix(1)
        return user_prefix[: -len("1:")]

    async def explicit_states(self, user_id: int) -> dict[int | str, bool]:
        prefix = self.prefix(user_id)
        async with get_async_db_session() as session:
            rows = await session.exec(select(Config.key, Config.value).where(Config.key.startswith(prefix)))
            return _states(prefix, rows)

    def explicit_states_sync(self, user_id: int) -> dict[int | str, bool]:
        prefix = self.prefix(user_id)
        with get_sync_db_session() as session:
            return _states(prefix, session.exec(select(Config.key, Config.value).where(Config.key.startswith(prefix))))

    def explicit_state_sync(self, user_id: int, tool_id: int) -> bool | None:
        key = f"{self.prefix(user_id)}{tool_id}"
        with get_sync_db_session() as session:
            value = session.exec(select(Config.value).where(Config.key == key)).first()
        return None if value is None else value != "false"

    async def save(self, user_id: int, item: int | str, enabled: bool):
        key = f"{self.prefix(user_id)}{item}"
        async with get_async_db_session() as session:
            for attempt in range(2):
                row = (await session.exec(select(Config).where(Config.key == key).with_for_update())).first()
                if row is None:
                    row = Config(key=key, value="true")
                row.value = "true" if enabled else "false"
                session.add(row)
                try:
                    await session.commit()
                    return
                except IntegrityError:
                    await session.rollback()
                    if attempt:
                        raise

    # --- upgrade backfill (F006 decision 10). Callers pass the session so the writes share one transaction. ---

    @staticmethod
    async def existing_keys(session, user_prefixes: list[str]) -> set[str]:
        """Every record key under the given per-user prefixes, one query."""
        if not user_prefixes:
            return set()
        rows = await session.exec(select(Config.key).where(or_(*(Config.key.startswith(p) for p in user_prefixes))))
        return set(rows)

    @staticmethod
    async def ainsert_missing(session, values: dict[str, str]) -> int:
        """Insert records whose key does not exist yet, as one multi-row INSERT per page.

        A key inserted concurrently by another executor is skipped on the retry."""
        keys, inserted = list(values), 0
        for offset in range(0, len(keys), _PAGE):
            page = keys[offset : offset + _PAGE]
            try:
                async with session.begin_nested():
                    await session.execute(insert(Config), [{"key": key, "value": values[key]} for key in page])
                inserted += len(page)
                continue
            except IntegrityError:
                pass  # another executor inserted some of these keys first; insert the rest below
            existing = set(await session.exec(select(Config.key).where(Config.key.in_(page))))
            rest = [{"key": key, "value": values[key]} for key in page if key not in existing]
            if rest:
                async with session.begin_nested():
                    await session.execute(insert(Config), rest)
            inserted += len(rest)
        return inserted

    async def adelete_true_where(
        self, session, tool_ids: set[int], started_at: datetime, user_id_ceiling: int, *, apply: bool = True
    ) -> int:
        """Delete this tenant's ``"true"`` tool records for ``tool_ids`` written before ``started_at``
        by users up to ``user_id_ceiling``; ``apply=False`` only counts. Pages by ``config.id``; deletes by id."""
        if not tool_ids:
            return 0
        prefix = self.tenant_prefix()
        matched, cursor = 0, 0
        while True:
            rows = (
                await session.exec(
                    select(Config.id, Config.key, Config.value)
                    .where(Config.key.startswith(prefix), Config.update_time < started_at, Config.id > cursor)
                    .order_by(Config.id)
                    .limit(_PAGE)
                )
            ).all()
            if not rows:
                return matched
            cursor = rows[-1][0]
            ids = []
            # The value is a CLOB on DM8; compare it here instead of in SQL.
            for row_id, key, value in rows:
                user, _, tool = key[len(prefix) :].partition(":")
                if (
                    value == "true"
                    and user.isdecimal()
                    and tool.isdecimal()
                    and int(user) <= user_id_ceiling
                    and int(tool) in tool_ids
                ):
                    ids.append(row_id)
            if ids and apply:
                await session.execute(delete(Config).where(Config.id.in_(ids)))
            matched += len(ids)
