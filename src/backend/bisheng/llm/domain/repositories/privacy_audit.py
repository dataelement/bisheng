import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_
from sqlmodel import select

from bisheng.common.subject_search import escape_like
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, bypass_tenant_filter
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.database.models.assistant import Assistant
from bisheng.database.models.flow import Flow
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.org_snapshot import build_dept_predicate
from bisheng.database.models.session import MessageSession
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.llm.domain.models.llm_server import LLMModel
from bisheng.llm.domain.models.privacy_redaction_audit import PrivacyRedactionAudit
from bisheng.user.domain.models.user import User


def _tenant_users(tenant_id):
    return User.user_id.in_(
        select(UserTenant.user_id).where(UserTenant.tenant_id == tenant_id, UserTenant.status == "active")
    )


async def _display_rows(session, tenant_id, rows):
    if not rows:
        return []
    user_ids = {row.user_id for row in rows if row.user_id is not None}
    app_ids = {row.app_id for row in rows if row.app_id}
    model_ids = {row.model_id for row in rows}
    tenant = (await session.exec(select(Tenant.tenant_name).where(Tenant.id == tenant_id))).first()
    users = {}
    if user_ids:
        query = select(User.user_id, User.user_name).where(_tenant_users(tenant_id), User.user_id.in_(user_ids))
        users = dict((await session.exec(query)).all())
    apps = {}
    if app_ids:
        for app in (Assistant, Flow):
            query = select(app.id, app.name).where(app.tenant_id == tenant_id, app.id.in_(app_ids))
            apps.update((await session.exec(query)).all())
    query = select(LLMModel.id, LLMModel.name, LLMModel.model_name).where(
        LLMModel.id.in_(model_ids), LLMModel.tenant_id.in_({tenant_id, DEFAULT_TENANT_ID})
    )
    models = {key: (name or "").strip() or fallback for key, name, fallback in (await session.exec(query)).all()}
    return [
        {
            **row.model_dump(),
            "user_name": users.get(row.user_id),
            "tenant_name": tenant,
            "app_name": apps.get(row.app_id),
            "model_name": models.get(row.model_id),
        }
        for row in rows
    ]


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
    keyword=None,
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
    if keyword and keyword.strip():
        pattern = f"%{escape_like(keyword.strip())}%"
        matches = select(User.user_id).where(_tenant_users(tenant_id), User.user_name.like(pattern, escape="/"))
        query = query.where(
            or_(
                model.user_id.in_(matches),
                *(
                    model.app_id.in_(
                        select(app.id).where(app.tenant_id == tenant_id, app.name.like(pattern, escape="/"))
                    )
                    for app in (Assistant, Flow)
                ),
            )
        )
    if chat_id:
        query = query.where(model.chat_id == chat_id)
    query = query.order_by(model.create_time.desc(), model.request_id.desc())
    async with get_async_db_session() as session:
        # JSON arrays differ between DM8 and MySQL. Keep only one page of rows in memory.
        result = await session.stream_scalars(query.execution_options(yield_per=100))
        report = await summarize(result, action, offset, limit)
        report["items"] = await _display_rows(session, tenant_id, report["items"])
        return report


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
