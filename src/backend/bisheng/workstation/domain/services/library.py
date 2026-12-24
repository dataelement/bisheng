"""Web read model. No changes to the desktop directory, device protocol or chat originals."""

import asyncio
import re
import time
from datetime import UTC, datetime

from fastapi import HTTPException
from loguru import logger

from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Copy
from bisheng.dsh.domain.services.work_files import WorkFileService, digest
from bisheng.dsh.infrastructure.work_files import WorkObjects
from bisheng.workstation.domain.models.library import LibraryChatItem
from bisheng.workstation.domain.services.library_copy import chat_copy_task, copy_chat_file, copy_result
from bisheng.workstation.domain.services.library_history import history_state, resolve_chat_items

ENTRY = r"[cw]_[0-9a-f]{32}"


def require(ok, status=404):
    if not ok:
        raise HTTPException(status, "Library item unavailable")


def _after(cursor, context):
    try:
        key = decode_cursor(cursor, expected_key_len=2, expected_context=context)
    except (CursorDecodeError, AttributeError, ValueError) as exc:
        raise HTTPException(400, "Invalid library cursor") from exc
    if key is not None:
        stamp, name = key
        require(type(stamp) is int and 0 <= stamp < 2**63 and isinstance(name, str) and re.fullmatch(ENTRY, name), 400)
    return key


class LibraryObjects(WorkObjects):
    async def exists(self, key):
        # A network failure must never look like an expired file. Do not probe any other tenant's bucket.
        try:
            await asyncio.to_thread(self.storage.minio_client_sync.stat_object, self.bucket, key)
        except Exception as exc:
            if getattr(exc, "code", None) in ("NoSuchKey", "NoSuchObject", "NotFound"):
                return False
            logger.warning("Library object metadata unavailable ({})", type(exc).__name__)
            raise HTTPException(503, "Cannot check file availability") from exc
        return True


class LibraryService:
    def __init__(self, user, repo, objects, capacity, *, clock=time.time):
        self.user, self.repo, self.objects = user, repo, objects
        self.now = lambda: int(clock())
        self.work = (
            WorkFileService(
                WorkFiles(user.tenant_id, user.user_id, repo.sessions), objects, tenant_limit=capacity, clock=clock
            )
            if capacity > 0
            else None
        )

    def _work(self):
        require(self.work, 503)
        return self.work

    async def _visible(self, rows):
        chats = [x.record for x in rows if isinstance(x.record, LibraryChatItem)]
        verified = await resolve_chat_items(self.user, chats) if chats else {}
        semaphore = asyncio.Semaphore(8)

        async def check(row):
            record = row.record
            chat = isinstance(record, LibraryChatItem)
            key = verified.get(record.item_id) if chat else record.object_key
            if not key:
                return None
            async with semaphore:
                if not await self.objects.exists(key):
                    return None
            timestamp = datetime.fromtimestamp(row.modified / 1000, tz=UTC)
            data = {
                "entry_id": row.entry_id,
                "name": record.name if chat else record.filename,
                "source": "chat" if chat else "work",
                "size_bytes": record.size,
                "revision": record.revision if chat else record.version_id,
                "modified_at": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            }
            if chat:
                data.update(
                    conversation_id=record.chat_id,
                    conversation_kind=row.conversation_kind,
                    actions=["download", "open_conversation", "copy", "hide"],
                )
            else:
                data["actions"] = ["download", "copy", "remove"]
            return data

        return await asyncio.gather(*(check(row) for row in rows))

    async def list_items(self, *, q="", source="all", order="desc", cursor=None, limit=50):
        keyword = q.strip().lower()
        context = digest(self.user.tenant_id, self.user.user_id, source, order, keyword)
        after = _after(cursor, context)
        result = []
        state = await history_state(self.user) if source != "work" else "complete"
        # Refill pages containing revoked/expired entries. Limit parallel metadata probes.
        batch = max(16, limit + 1)

        def page(key=None):
            return {
                "items": result,
                "history_state": state,
                "next_cursor": encode_cursor(key, context=context) if key else None,
            }

        last = None
        batches = 0
        while True:
            batches += 1
            rows = await self.repo.candidates(
                source=source,
                keyword=keyword,
                asc=order == "asc",
                after=after,
                limit=batch,
                now=self.now(),
                work_enabled=self.work is not None,
            )
            if not rows:
                return page()
            for row, item in zip(rows, await self._visible(rows), strict=True):
                if item is not None:
                    if len(result) == limit:
                        return page(last)
                    result.append(item)
                    last = row.key
            if len(rows) < batch:
                return page()
            after = rows[-1].key
            # Only resume from an authorized entry. A long revoked prefix is not a storage outage.
            if batches >= 4 and last:
                return page(last)

    async def _chat(self, ident, revision):
        async with self.repo.chat(ident) as (item, hidden, _):
            require(item and not hidden and item.availability == "ready")
            require(item.revision == revision, 409)
        key = (await resolve_chat_items(self.user, [item])).get(ident)
        require(key and await self.objects.exists(key))
        return item, key

    async def download(self, entry_id, revision):
        ident = entry_id[2:]
        if entry_id.startswith("w_"):
            result = await self._work().download(ident, revision)
            return {"url": result["url"], "expires_at": result["expires_at"]}
        original, key = await self._chat(ident, revision)
        async with self.repo.transaction() as db:
            # Match reconciliation lock order: live source and session, then projection and hide marker.
            verified = await resolve_chat_items(self.user, [original], lock_db=db)
            require(verified.get(ident) == key)
            item, hidden = await self.repo.read_chat(db, ident, lock=True)
            require(item and not hidden and item.availability == "ready")
            require(item.revision == revision and item.identity_key == original.identity_key, 409)
            return {"url": await self.objects.sign(key, 300), "expires_at": str(self.now() + 300)}

    async def remove(self, entry_id, revision, request_id):
        ident = entry_id[2:]
        if entry_id.startswith("w_"):
            receipt = await self._work().remove(ident, revision, request_id)
            return {"removed_at": receipt["removed_at"]}
        receipt_key = digest(ident, revision, request_id)
        async with self.repo.chat(ident) as (item, hidden, db):
            if not item:
                stamp = await self.repo.hidden_receipt(db, receipt_key)
                require(stamp is not None)
                return {"removed_at": str(stamp)}
            require(item.revision == revision, 409)
            if hidden:
                return {"removed_at": str(hidden.hidden_at)}
        original, _ = await self._chat(ident, revision)
        async with self.repo.chat(ident, lock=True) as (item, hidden, db):
            require(item and item.availability == "ready")
            require(item.revision == revision and item.identity_key == original.identity_key, 409)
            if hidden:
                return {"removed_at": str(hidden.hidden_at)}
            now = self.now()
            self.repo.hide(db, item, now, receipt_key)
            return {"removed_at": str(now)}

    @staticmethod
    def _task(prefix, receipt):
        return copy_result(receipt, prefix)

    async def copy(self, entry_id, body, space):
        if entry_id.startswith("w_"):
            command = Copy(
                version_id=body.revision, request_id=body.request_id, space_id=body.space_id, parent_id=body.parent_id
            )
            return self._task("w_", await self._work().copy(entry_id[2:], command, space))
        receipt = await copy_chat_file(self.user, space, body, lambda: self._chat(entry_id[2:], body.revision))
        return self._task("c_", receipt)

    async def task(self, task_id):
        ident = task_id[2:]
        if task_id.startswith("w_"):
            require(re.fullmatch("[0-9a-f]{64}", ident) and await self.repo.is_copy(ident))
            return self._task("w_", await self._work().task(ident))
        require(task_id.startswith("c_"))
        return self._task("c_", await chat_copy_task(self.user, ident))
