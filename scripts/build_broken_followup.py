#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""预生成「炸板后跟踪」缓存（`data/cache/broken_followup/followup_<date>_<days>d_<per_day>.json`）。

炸板跟踪已从首页拆成独立页面：每次现算要逐只拉资金流、炸板时段与分笔，首次打开很慢。
夜间链路跑一次这份缓存，页面冷启动直接命中磁盘缓存；`?refresh=true` 才重算。

用法：
    ./.venv-linux/bin/python scripts/build_broken_followup.py
    ./.venv-linux/bin/python scripts/build_broken_followup.py --date 2026-11-24 --days 10 --print
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="预生成炸板后跟踪缓存")
    parser.add_argument("--date", help="交易日 YYYY-MM-DD，默认取 stock_daily 最新交易日")
    parser.add_argument("--days", type=int, default=None, help="回看的交易日数（默认取服务默认值）")
    parser.add_argument("--per-day", type=int, default=None, help="每日按模型分数保留的只数")
    parser.add_argument("--refresh", action="store_true", help="忽略已有缓存重新计算")
    parser.add_argument("--print", dest="do_print", action="store_true", help="打印完整摘要")
    args = parser.parse_args()

    from src.services.broken_followup_service import (
        DEFAULT_LOOKBACK_DAYS,
        DEFAULT_PER_DAY,
        build_broken_followup,
    )

    trade_date = args.date
    if not trade_date:
        from sqlalchemy import text

        from src.storage import DatabaseManager

        with DatabaseManager.get_instance().session_scope() as session:
            value = session.execute(text("select max(date) from stock_daily")).scalar()
        trade_date = str(value)[:10] if value else None
    if not trade_date:
        print("[broken-followup] 没有可用交易日（stock_daily 为空）")
        return 1

    days = args.days or DEFAULT_LOOKBACK_DAYS
    per_day = args.per_day or DEFAULT_PER_DAY
    payload = build_broken_followup(trade_date, days=days, per_day=per_day, refresh=args.refresh)
    summary = {
        "as_of": payload.get("as_of"),
        "status": payload.get("status"),
        "days": payload.get("days"),
        "per_day": payload.get("per_day"),
        "summary": payload.get("summary") or {},
        "groups": len(payload.get("groups") or []),
        "reason": payload.get("reason"),
    }
    print(f"[broken-followup] as_of={summary['as_of']} status={summary['status']} days={summary['days']}")
    if summary["reason"]:
        print(f"  reason: {summary['reason']}")
    counts = summary["summary"]
    print(
        "  事件={events} 观察中={watching} 已触发={triggered} 已到期={expired} 待观察={pending} "
        "大单承接={supported} 大单出货={dumped}".format(
            events=counts.get("events", 0),
            watching=counts.get("watching", 0),
            triggered=counts.get("triggered", 0),
            expired=counts.get("expired", 0),
            pending=counts.get("pending", 0),
            supported=counts.get("supported", 0),
            dumped=counts.get("dumped", 0),
        )
    )
    if args.do_print:
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:2000])
    return 0 if payload.get("status") == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
