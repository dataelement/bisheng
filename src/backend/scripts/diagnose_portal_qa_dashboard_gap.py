#!/usr/bin/env python3
# ruff: noqa: RUF001, RUF002, RUF003
"""诊断「数据看板智能问答数」与「提问总数」的差异来源（只读，不改任何数据）。

背景：生产上运维按 chatmessage 统计到的"提问总数（含失败）"远大于看板
「智能问答数」。看板读 ES 事实表 mid_realtime_qa_question_fact（只含成功
且只含门户 smart_qa 场景），运维读 MySQL chatmessage（含所有工作台入口、
含失败）。本脚本把三组数并排打印，定位差距来自哪一层。

从 src/backend 执行（与其它 scripts 一致）：
    python scripts/diagnose_portal_qa_dashboard_gap.py --all-tenants \
        --start-date 2026-08-01 --end-date 2026-09-21

输出三部分：
  1) MySQL 实际提问（按 export_portal_qa_statistics 口径）：智能问答 / 单文档问答 / 合计，
     各含"提问总数、成功次数、成功比例"。
  2) ES 事实表 mid_realtime_qa_question_fact（看板数据源）：按 qa_type / scene / source_app 计数 + 时间范围。
  3) ES 源埋点 base_telemetry_events 里 event_type=portal_qa：按 scene / status 计数。

只做 SELECT / ES search，无写操作。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_SCRIPT_DIR = Path(__file__).resolve().parent
_BACKEND_ROOT = _SCRIPT_DIR.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

CHINA = ZoneInfo("Asia/Shanghai")


def _fmt(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def query_mysql_ground_truth(args, now: datetime, end: datetime, start: datetime | None) -> dict:
    """复用 export_portal_qa_statistics 的配对口径统计 MySQL 提问/成功。"""
    from export_portal_qa_statistics import QaStatisticsRepository

    from bisheng.core.context.tenant import (
        bypass_tenant_filter,
        current_tenant_id,
        set_current_tenant_id,
        strict_tenant_filter,
    )
    from bisheng.core.database import get_sync_db_session
    from bisheng.core.database.tenant_filter import register_tenant_filter_events

    register_tenant_filter_events()
    token = set_current_tenant_id(args.tenant_id)
    try:
        context = bypass_tenant_filter() if args.all_tenants else strict_tenant_filter()
        with context, get_sync_db_session() as session:
            totals, diagnostics = QaStatisticsRepository(session).collect(
                start.astimezone(CHINA).replace(tzinfo=None) if start else None,
                end.astimezone(CHINA).replace(tzinfo=None),
                now.astimezone(CHINA).replace(tzinfo=None),
                batch_size=args.batch_size,
                verbose=args.verbose,
            )
            session.rollback()
    finally:
        current_tenant_id.reset(token)
    return {"totals": totals, "diagnostics": diagnostics}


def query_fact_table(client):
    """ES 事实表（business ES）计数。"""
    if not client.indices.exists(index="mid_realtime_qa_question_fact"):
        return None
    body = {
        "size": 0,
        "aggs": {
            "by_qa_type": {"terms": {"field": "qa_type", "size": 100}},
            "by_scene": {"terms": {"field": "scene", "size": 100}},
            "by_source_app": {"terms": {"field": "source_app", "size": 100}},
            "ts_min": {"min": {"field": "timestamp"}},
            "ts_max": {"max": {"field": "timestamp"}},
        },
    }
    response = client.search(index="mid_realtime_qa_question_fact", body=body)
    aggs = response.get("aggregations", {}) or {}
    total = response.get("hits", {}).get("total", {}).get("value", 0)
    return {
        "total": total,
        "by_qa_type": {b["key"]: b["doc_count"] for b in aggs.get("by_qa_type", {}).get("buckets", [])},
        "by_scene": {b["key"]: b["doc_count"] for b in aggs.get("by_scene", {}).get("buckets", [])},
        "by_source_app": {b["key"]: b["doc_count"] for b in aggs.get("by_source_app", {}).get("buckets", [])},
        "ts_min": aggs.get("ts_min", {}).get("value_as_string"),
        "ts_max": aggs.get("ts_max", {}).get("value_as_string"),
    }


def query_source_events(client, start: datetime | None, end: datetime):
    """ES 源埋点 base_telemetry_events（statistics ES）里 portal_qa 事件计数。"""
    index = "base_telemetry_events"
    if not client.indices.exists(index=index):
        return None
    filters = [{"term": {"event_type": "portal_qa"}}]
    if start is not None:
        filters.append({"range": {"timestamp": {"gte": int(start.timestamp())}}})
    filters.append({"range": {"timestamp": {"lte": int(end.timestamp())}}})
    body = {
        "size": 0,
        "query": {"bool": {"filter": filters}},
        "aggs": {
            "by_scene": {"terms": {"field": "event_data.portal_qa_scene", "size": 100}},
            "by_status": {"terms": {"field": "event_data.portal_qa_status", "size": 100}},
        },
    }
    response = client.search(index=index, body=body)
    aggs = response.get("aggregations", {}) or {}
    total = response.get("hits", {}).get("total", {}).get("value", 0)
    return {
        "total": total,
        "by_scene": {b["key"]: b["doc_count"] for b in aggs.get("by_scene", {}).get("buckets", [])},
        "by_status": {b["key"]: b["doc_count"] for b in aggs.get("by_status", {}).get("buckets", [])},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all-tenants", action="store_true", help="所有租户")
    scope.add_argument("--tenant-id", type=int, help="严格限定租户")
    parser.add_argument("--start-date", type=date.fromisoformat, help="北京时间提问起始日期（含当天），默认全部历史")
    parser.add_argument("--end-date", type=date.fromisoformat, help="北京时间提问结束日期（含当天），默认截至运行时")
    parser.add_argument("--config", help="后端配置文件名，与 config 环境变量一致")
    parser.add_argument("--batch-size", type=int, default=100, help="每批会话数量，1 至 500")
    parser.add_argument("--verbose", action="store_true", help="显示进度")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.tenant_id is not None and args.tenant_id <= 0:
        parser.error("租户ID必须为正整数")
    if not 1 <= args.batch_size <= 500:
        parser.error("--batch-size 必须在 1 至 500 之间")

    now = datetime.now(CHINA)
    end_date = args.end_date or now.date()
    if end_date > now.date() or (args.start_date and args.start_date > end_date):
        parser.error("日期范围无效")

    start = datetime.combine(args.start_date, time.min, CHINA) if args.start_date else None
    end = min(datetime.combine(end_date + timedelta(days=1), time.min, CHINA), now)

    if args.config:
        os.environ["config"] = args.config

    # 必须在导入 bisheng 之前设置 config 环境变量；这里才延迟导入 ES/DB 依赖。
    from bisheng.core.search.elasticsearch.manager import (
        get_es_connection_sync,
        get_statistics_es_connection_sync,
    )

    print("=" * 72)
    print("看板智能问答数 vs 提问总数 差异诊断")
    print(f"范围：{'所有租户' if args.all_tenants else f'租户 {args.tenant_id}'}")
    print(f"提问区间：{start or '全部历史'} 至 {end}（不含）")
    print("=" * 72)

    print("\n[1] MySQL 实际提问（chatmessage + message_session，含失败）")
    try:
        mysql = query_mysql_ground_truth(args, now, end, start)
    except Exception as exc:
        print(f"  MySQL 查询失败：{type(exc).__name__}: {exc}")
        mysql = None
    if mysql:
        totals = mysql["totals"]
        diag = mysql["diagnostics"]
        grand_q = grand_s = 0
        for label in totals:
            t = totals[label]
            ratio = f"{t.success / t.questions:.2%}" if t.questions else "0.00%"
            print(f"  {label:<10} 提问总数={t.questions:<6} 成功={t.success:<6} 成功比例={ratio}")
            grand_q += t.questions
            grand_s += t.success
        print(
            f"  {'合计':<10} 提问总数={grand_q:<6} 成功={grand_s:<6} 成功比例={grand_s / grand_q if grand_q else 0:.2%}"
        )
        if diag:
            print(f"  诊断计数：{dict(diag)}")

    print("\n[2] ES 事实表 mid_realtime_qa_question_fact（看板数据源，business ES）")
    try:
        fact = query_fact_table(get_es_connection_sync())
    except Exception as exc:
        print(f"  事实表查询失败：{type(exc).__name__}: {exc}")
        fact = None
    if fact is None:
        print("  事实表索引不存在。")
    else:
        print(f"  文档总数={fact['total']}")
        print(f"  按 qa_type：{fact['by_qa_type']}")
        print(f"  按 scene：{fact['by_scene']}")
        print(f"  按 source_app：{fact['by_source_app']}")
        print(f"  时间范围：min={_fmt(fact['ts_min'])} max={_fmt(fact['ts_max'])}")

    print("\n[3] ES 源埋点 base_telemetry_events 里 event_type=portal_qa（statistics ES）")
    try:
        src = query_source_events(get_statistics_es_connection_sync(), start, end)
    except Exception as exc:
        print(f"  源埋点查询失败：{type(exc).__name__}: {exc}")
        src = None
    if src is None:
        print("  源埋点索引不存在。")
    else:
        print(f"  portal_qa 事件总数={src['total']}")
        print(f"  按 scene：{src['by_scene']}")
        print(f"  按 status：{src['by_status']}")

    print("\n" + "=" * 72)
    print("读法提示：")
    print("  - [1] 的提问总数 ≈ 运维 9,122 的来源（含所有工作台入口 + 失败）。")
    print("  - [2] by_qa_type 里的 smart ≈ 看板「智能问答数」（只含门户 smart_qa 成功）。")
    print("  - 若 [2].smart 明显小于 [1] 智能问答的『成功』，说明事实表缺数/同步有缺口；")
    print("  - 若 [3] 的 smart_qa 事件数明显大于 [2].smart，说明源埋点有但事实表没同步全；")
    print("  - 若 [1] 提问总数远大于 [1] 成功，说明差距主要来自『只算成功不算失败』。")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
