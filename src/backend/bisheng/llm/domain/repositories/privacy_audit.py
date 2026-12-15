import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlmodel import select

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.org_snapshot import build_dept_predicate
from bisheng.database.models.session import MessageSession
from bisheng.llm.domain.models.privacy_redaction_audit import PrivacyRedactionAudit


async def list_privacy_audit(
    tenant_id: int,
    *,
    scope,
    offset: int,
    limit: int,
    days=7,
    action=None,
    scene=None,
    user_id=None,
    chat_id=None,
    start=None,
    end=None,
):
    model = PrivacyRedactionAudit
    cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
    query = select(model).where(model.tenant_id == tenant_id, model.create_time >= cutoff)
    department = build_dept_predicate(MessageSession.operator_dept_id, scope)
    if department is not None:
        allowed = select(MessageSession.chat_id).where(MessageSession.tenant_id == tenant_id, department)
        query = query.where(model.chat_id.in_(allowed))
    if start:
        query = query.where(model.create_time >= start)
    if end:
        query = query.where(model.create_time < end + timedelta(days=1))
    if scene:
        query = query.where(model.scene == scene)
    if user_id is not None:
        query = query.where(model.user_id == user_id)
    if chat_id:
        query = query.where(model.chat_id == chat_id)
    query = query.order_by(model.create_time.desc(), model.request_id.desc())
    async with get_async_db_session() as session:
        # JSON arrays differ between DM8 and MySQL. Keep only one page of rows in memory.
        result = await session.stream_scalars(query.execution_options(yield_per=100))
        return await summarize(result, action, offset, limit)


async def summarize(rows, action, offset, limit):
    counts = Counter()
    types = Counter()
    page = []
    async for row in rows:
        actions = {hit["action"] for hit in row.hits}
        if action and action not in actions:
            continue
        if offset <= counts["total"] < offset + limit:
            page.append(row)
        counts["total"] += 1
        if row.sent and "mask" in actions:
            counts["rewritten"] += 1
            counts["values"] += sum(hit["action"] == "mask" for hit in row.hits)
        counts["warn"] += int("warn" in actions)
        counts["block"] += int("block" in actions)
        types.update(hit["kind"] for hit in row.hits)
    return {"items": page, "counts": dict(counts), "types": dict(types)}


async def chat_privacy_audit(tenant_id: int, chat_id: str):
    async with get_async_db_session() as session:
        result = await session.exec(
            select(PrivacyRedactionAudit)
            .where(
                PrivacyRedactionAudit.tenant_id == tenant_id,
                PrivacyRedactionAudit.chat_id == chat_id,
                PrivacyRedactionAudit.question_hits > 0,
            )
            .order_by(PrivacyRedactionAudit.create_time.desc())
            .limit(1000)
        )
        return result.all()


def purge_privacy_audit() -> None:
    cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=30)
    with bypass_tenant_filter(), get_sync_db_session() as session:
        session.exec(delete(PrivacyRedactionAudit).where(PrivacyRedactionAudit.create_time < cutoff))
        session.commit()


def latest_question(row):
    return (
        select(ChatMessage.id, ChatMessage.message)
        .where(
            ChatMessage.chat_id == row.chat_id, ChatMessage.tenant_id == row.tenant_id, ChatMessage.is_bot.is_(False)
        )
        .order_by(ChatMessage.id.desc())
        .limit(1)
    )


def question_text(message):
    try:
        payload = json.loads(message)
    except (ValueError, TypeError):
        return message
    if isinstance(payload, dict):
        return payload.get("query") or payload.get("msg") or payload.get("content") or payload.get("user_input")
    return payload
