#!/usr/bin/env python3
"""Roll back the backfill written by backfill_qa_success_fact.py.

Two modes, run in order to fully undo a backfill:

  1. delete: delete every fact record carrying `backfill_batch=<marker>`.
     This removes the backfilled smart/document records only; the original
     expert records (and any other non-marker records) are untouched.

  2. restore: re-index the snapshot NDJSON produced by the backfill's
     --apply step, restoring the exact pre-backfill documents.

Run from src/backend:
    python scripts/rollback_qa_success_backfill.py delete --marker smartqa-success-20261127-123456
    python scripts/rollback_qa_success_backfill.py restore --snapshot /tmp/qa-fact-snapshot/qa-fact-20261127-123456.ndjson
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

FACT_INDEX = "mid_realtime_qa_question_fact"


def _client():
    from bisheng.telemetry.domain.mid_table.realtime_qa_question import RealtimeQaQuestionFact

    fact = RealtimeQaQuestionFact()
    return fact._es_client_sync


def cmd_delete(args) -> int:
    client = _client()
    response = client.delete_by_query(
        index=FACT_INDEX,
        body={"query": {"term": {"backfill_batch": args.marker}}},
        refresh=True,
        conflicts="proceed",
    )
    deleted = int(response.get("deleted", 0))
    print(f"已删除 backfill_batch={args.marker} 的记录: {deleted}")
    return 0


def cmd_restore(args) -> int:
    from elasticsearch import helpers

    snapshot = Path(args.snapshot)
    if not snapshot.exists():
        print(f"快照文件不存在: {snapshot}", file=sys.stderr)
        return 1

    client = _client()
    actions = []
    with snapshot.open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            doc = json.loads(line)
            actions.append({"_op_type": "index", "_index": FACT_INDEX, "_id": doc["_id"], **doc["_source"]})
    helpers.bulk(client, actions, refresh="wait_for")
    print(f"已从快照恢复 {len(actions)} 条记录: {snapshot}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    delete_parser = sub.add_parser("delete", help="delete backfilled records by marker")
    delete_parser.add_argument("--marker", required=True)
    delete_parser.add_argument("--config")
    delete_parser.set_defaults(func=cmd_delete)

    restore_parser = sub.add_parser("restore", help="restore snapshot NDJSON")
    restore_parser.add_argument("--snapshot", required=True)
    restore_parser.add_argument("--config")
    restore_parser.set_defaults(func=cmd_restore)

    args = parser.parse_args()
    if args.config:
        import os

        os.environ["config"] = args.config

    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
