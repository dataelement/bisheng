#!/usr/bin/env python3
# ruff: noqa: RUF001
"""Backfill successful Q&A questions into the mid_realtime_qa_question_fact fact table.

Reads the durable MySQL source (chatmessage + message_session) for:
  * WORKSTATION sessions  -> smart QA (scene smart_qa / search_summary), qa_type=smart
  * KNOWLEDGE_SPACE sessions with flow_id space_<id>_file_<id> -> document QA, qa_type=document

Pairs each question with its final AI answer using the same logic as
scripts/export_portal_qa_statistics.py; only successful questions are written.

Safety:
  * Defaults to --dry-run: prints counts and writes nothing.
  * --apply first snapshots the current fact table to --snapshot-dir (NDJSON),
    then deletes the existing smart/document records and writes the backfilled ones.
  * Every written record carries `backfill_batch=<marker>` so the companion
    rollback script can delete exactly this batch.

Run from src/backend:
    python scripts/backfill_qa_success_fact.py --all-tenants --dry-run
    python scripts/backfill_qa_success_fact.py --all-tenants --apply \
        --snapshot-dir /tmp/qa-fact-snapshot-20261127
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import namedtuple
from datetime import datetime
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

ANSWER_TYPES = ("end", "over", "end_cover", "bot", "answer", "assistant")
ANSWER_CATEGORIES = ("answer", "agent_answer")
SEARCH_MARKERS = [
    "搜索助手",
    "AI 搜索",
    "检索到的文档摘要",
    "【用户搜索】",
    "搜索意图",
    "未检索到相关文档",
]
FACT_INDEX = "mid_realtime_qa_question_fact"
FILE_FLOW_ID_RE = r"space_(\d+)_file_(\d+)"

Msg = namedtuple(
    "Msg",
    [
        "id",
        "chat_id",
        "user_id",
        "tenant_id",
        "flow_id",
        "is_bot",
        "category",
        "type",
        "message",
        "extra",
        "create_time",
    ],
)


def extract_query(message: str | None) -> str:
    if not message:
        return ""
    try:
        obj = json.loads(message)
        if isinstance(obj, dict):
            return obj.get("query") or ""
    except (ValueError, TypeError):
        pass
    return message


def is_search(query: str) -> bool:
    return any(marker in query for marker in SEARCH_MARKERS)


def pair_success(messages: list[Msg]) -> list[tuple[Msg, bool]]:
    """Pair questions with answers; return [(question, is_search)] for successes."""
    questions = {m.id: m for m in messages if not m.is_bot and m.category == "question"}
    answered: set[int] = set()
    previous: dict[tuple, Msg] = {}
    for m in sorted(messages, key=lambda x: (x.create_time, x.id)):
        identity = (m.chat_id, m.user_id, m.tenant_id, m.flow_id)
        if m.id in questions:
            previous[identity] = m
            continue
        if not m.is_bot or m.category not in ANSWER_CATEGORIES or m.type not in ANSWER_TYPES:
            continue
        parent_id = None
        try:
            extra = json.loads(m.extra) if m.extra else {}
        except (ValueError, TypeError):
            extra = {}
        if isinstance(extra, dict) and "parentMessageId" in extra:
            raw = extra["parentMessageId"]
            if not isinstance(raw, bool) and str(raw).isdigit():
                parent_id = int(raw)
        question = questions.get(parent_id) if parent_id is not None else previous.get(identity)
        if question is None or question.id in answered:
            continue
        if (question.chat_id, question.user_id, question.tenant_id, question.flow_id) != identity:
            continue
        if (question.create_time, question.id) >= (m.create_time, m.id):
            continue
        answered.add(question.id)
    return [(questions[qid], is_search(extract_query(questions[qid].message))) for qid in questions if qid in answered]


def load_messages(session, flow_type: int) -> list[Msg]:
    from sqlmodel import select

    from bisheng.database.models.message import ChatMessage
    from bisheng.database.models.session import MessageSession

    stmt = (
        select(
            ChatMessage.id,
            ChatMessage.chat_id,
            ChatMessage.user_id,
            ChatMessage.tenant_id,
            ChatMessage.flow_id,
            ChatMessage.is_bot,
            ChatMessage.category,
            ChatMessage.type,
            ChatMessage.message,
            ChatMessage.extra,
            ChatMessage.create_time,
        )
        .join(MessageSession, MessageSession.chat_id == ChatMessage.chat_id)
        .where(MessageSession.flow_type == flow_type)
    )
    rows = session.exec(stmt).all()
    return [Msg(*row) for row in rows]


def build_records(success_pairs, *, marker: str, now_ts: int) -> list[dict]:
    """Build fact records for the given (question, is_search) success pairs."""
    from bisheng.common.utils.beijing_time import beijing_epoch_seconds
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.database.models.department import DepartmentDao, UserDepartmentDao
    from bisheng.telemetry.domain.mid_table.realtime_qa_question import (
        QA_TYPE_LABELS,
        asker_organization_fields,
        collect_path_department_ids,
    )

    # Group questions into (qa_type, scene, source_app) with optional space/file ids.
    smart: list[Msg] = []
    search: list[Msg] = []
    documents: list[tuple[Msg, int | None, int | None]] = []
    for question, search_flag in success_pairs:
        flow_id = question.flow_id or ""
        match = re.search(FILE_FLOW_ID_RE, flow_id)
        if match:
            documents.append((question, int(match.group(1)), int(match.group(2))))
        elif search_flag:
            search.append(question)
        else:
            smart.append(question)

    all_questions = [q for q, _ in success_pairs]
    user_ids = sorted({int(q.user_id) for q in all_questions if q.user_id is not None})

    with bypass_tenant_filter():
        departments = UserDepartmentDao.get_primary_department_map_by_user_ids(user_ids)
        department_ids = collect_path_department_ids(departments.values())
        department_rows = DepartmentDao.get_by_ids(department_ids) if department_ids else []
        departments_by_id = {int(row.id): row for row in department_rows if getattr(row, "id", None) is not None}
        for department in departments.values():
            if getattr(department, "id", None) is not None:
                departments_by_id.setdefault(int(department.id), department)
        users_by_id = {int(u.user_id): u for u in _load_users(user_ids)}

    records: list[dict] = []

    def emit(question: Msg, qa_type: str, scene: str, source_app: str, space_id=None, file_id=None):
        department = departments.get(int(question.user_id)) if question.user_id is not None else None
        org_fields = asker_organization_fields(department, departments_by_id)
        user = users_by_id.get(int(question.user_id)) if question.user_id is not None else None
        tenant_id = int(question.tenant_id or 1)
        question_id = str(question.id)
        doc = {
            "tenant_id": tenant_id,
            "timestamp": beijing_epoch_seconds(question.create_time) if question.create_time else now_ts,
            "user_id": int(question.user_id) if question.user_id is not None else None,
            "user_name": (getattr(user, "user_name", None) or str(question.user_id or "")),
            "question_id": question_id,
            "qa_type": qa_type,
            "qa_type_name": QA_TYPE_LABELS[qa_type],
            "scene": scene,
            "source_app": source_app,
            "primary_department_id": (int(department.id) if department else None),
            "primary_department_name": (department.name if department else None),
            "asker_company_name": org_fields.get("asker_company_name"),
            "asker_department_name": org_fields.get("asker_department_name"),
            "asker_office_name": org_fields.get("asker_office_name"),
            "belonging_company_name": org_fields.get("asker_company_name"),
            "belonging_department_name": org_fields.get("asker_department_name"),
            "belonging_office_name": org_fields.get("asker_office_name"),
            "department_source": "current_primary_backfill",
            "space_id": int(space_id) if space_id else None,
            "file_id": int(file_id) if file_id else None,
            "conversation_id": question.chat_id,
            "business_domain_code": None,
            "projection_updated_at": now_ts,
            "backfill_batch": marker,
        }
        doc["_id"] = f"qa_{tenant_id}_{qa_type}_{question_id}"
        records.append(doc)

    for question in smart:
        emit(question, "smart", "smart_qa", "shougang_portal")
    for question in search:
        emit(question, "smart", "search_summary", "shougang_portal")
    for question, space_id, file_id in documents:
        emit(question, "document", "my_knowledge_document_qa", "bisheng_my_knowledge", space_id, file_id)

    return records


def _load_users(user_ids: list[int]):
    from bisheng.core.database import get_sync_db_session
    from bisheng.user.domain.models.user import User

    if not user_ids:
        return []
    with get_sync_db_session() as session:
        from sqlmodel import select

        return session.exec(select(User).where(User.user_id.in_(user_ids))).all()


def snapshot_index(client, snapshot_dir: Path) -> Path:
    """Dump current fact table documents to an NDJSON snapshot file."""
    from elasticsearch import helpers

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    path = snapshot_dir / f"qa-fact-{datetime.now():%Y%m%d-%H%M%S}.ndjson"
    with path.open("w", encoding="utf-8") as stream:
        for hit in helpers.scan(client, index=FACT_INDEX, query={"query": {"match_all": {}}}):
            stream.write(json.dumps({"_id": hit["_id"], "_source": hit.get("_source", {})}, ensure_ascii=False) + "\n")
    return path


def delete_smart_document_records(client) -> int:
    response = client.delete_by_query(
        index=FACT_INDEX,
        body={"query": {"terms": {"qa_type": ["smart", "document"]}}},
        refresh=True,
        conflicts="proceed",
    )
    return int(response.get("deleted", 0))


def write_records(client, records: list[dict]) -> int:
    from elasticsearch import helpers

    if not records:
        return 0
    actions = [{"_op_type": "index", "_index": FACT_INDEX, "_id": doc.pop("_id"), **doc} for doc in records]
    helpers.bulk(client, actions, refresh="wait_for")
    return len(actions)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all-tenants", action="store_true")
    scope.add_argument("--tenant-id", type=int)
    parser.add_argument("--apply", action="store_true", help="Write to ES; default is dry-run")
    parser.add_argument("--snapshot-dir", type=Path, default=Path("/tmp/qa-fact-snapshot"))
    parser.add_argument("--marker", default=f"smartqa-success-{datetime.now():%Y%m%d-%H%M%S}")
    parser.add_argument("--config", help="backend config file name (same as config env var)")
    args = parser.parse_args()

    if args.config:
        import os

        os.environ["config"] = args.config

    from bisheng.core.context.tenant import bypass_tenant_filter, set_current_tenant_id
    from bisheng.core.database import get_sync_db_session
    from bisheng.core.database.tenant_filter import register_tenant_filter_events
    from bisheng.database.models.flow import FlowType

    register_tenant_filter_events()
    token = set_current_tenant_id(args.tenant_id)
    try:
        with bypass_tenant_filter(), get_sync_db_session() as session:
            workstation = load_messages(session, FlowType.WORKSTATION.value)
            doc_sessions = load_messages(session, FlowType.KNOLEDGE_SPACE.value)
    except Exception as exc:
        print(f"DB read failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        from bisheng.core.context.tenant import current_tenant_id

        current_tenant_id.reset(token)

    doc_sessions = [m for m in doc_sessions if re.fullmatch(FILE_FLOW_ID_RE, m.flow_id or "")]

    smart_pairs = pair_success(workstation)
    doc_pairs = pair_success(doc_sessions)
    all_pairs = smart_pairs + doc_pairs

    smart_search_count = sum(1 for _, s in smart_pairs if s)
    smart_qa_count = len(smart_pairs) - smart_search_count

    print("=== 回填预检（dry-run）===")
    print(f"  智能问答(钢小智) 成功: {smart_qa_count}")
    print(f"  搜索助手 成功: {smart_search_count}")
    print(f"  文档内AI问答 成功: {len(doc_pairs)}")
    print(f"  合计写入: {len(all_pairs)}")
    print(f"  标记 backfill_batch: {args.marker}")

    if not args.apply:
        print("\n未加 --apply，仅预检，未写任何数据。")
        return 0

    from bisheng.telemetry.domain.mid_table.realtime_qa_question import RealtimeQaQuestionFact

    fact = RealtimeQaQuestionFact()
    client = fact._es_client_sync
    now_ts = int(datetime.now().timestamp())

    snapshot_path = snapshot_index(client, args.snapshot_dir)
    print(f"\n已快照现有事实表 -> {snapshot_path}")

    records = build_records(all_pairs, marker=args.marker, now_ts=now_ts)
    deleted = delete_smart_document_records(client)
    print(f"已删除现有 smart/document 记录: {deleted}")

    written = write_records(client, records)
    print(f"已写入回填记录: {written}")
    print("回填完成。回退脚本: scripts/rollback_qa_success_backfill.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
