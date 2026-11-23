#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性回补龙虎榜事件历史，供回测使用。

与按日缓存（``data/cache/lhb/events_<date>.json``）区分：本脚本一次抓大区间，
只落一份 CSV，不参与日常链路。

数据源：``akshare.stock_lhb_detail_em(start_date, end_date)``（东财数据中心，
pageSize=5000，一年约 4 页）。

用法：
    python scripts/backfill_lhb_history.py --start 20240102 --end 20261120
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any, List, Optional

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "cache" / "lhb" / "history"

# stock_daily 只覆盖主板/创业板/科创板，北交所在内会缺前向收益
STOCK_PREFIXES = ("00", "30", "60", "68")

FIELDS = [
    "date",
    "code",
    "name",
    "reason",
    "close",
    "change_pct",
    "net_buy",
    "buy",
    "sell",
    "amount",
    "market_amount",
    "net_ratio",
    "amount_ratio",
    "turnover",
    "float_mv",
]


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number


def fetch(start: str, end: str) -> List[dict]:
    import akshare as ak

    frame = ak.stock_lhb_detail_em(start_date=start, end_date=end)
    rows: List[dict] = []
    for _, row in frame.iterrows():
        code = str(row.get("代码") or "").zfill(6)
        if not code.startswith(STOCK_PREFIXES):
            continue
        day = row.get("上榜日")
        rows.append(
            {
                "date": day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else str(day),
                "code": code,
                "name": row.get("名称"),
                "reason": row.get("上榜原因"),
                "close": _num(row.get("收盘价")),
                "change_pct": _num(row.get("涨跌幅")),
                "net_buy": _num(row.get("龙虎榜净买额")),
                "buy": _num(row.get("龙虎榜买入额")),
                "sell": _num(row.get("龙虎榜卖出额")),
                "amount": _num(row.get("龙虎榜成交额")),
                "market_amount": _num(row.get("市场总成交额")),
                "net_ratio": _num(row.get("净买额占总成交比")),
                "amount_ratio": _num(row.get("成交额占总成交比")),
                "turnover": _num(row.get("换手率")),
                "float_mv": _num(row.get("流通市值")),
            }
        )
    return rows


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="回补龙虎榜事件历史")
    parser.add_argument("--start", default="20240102")
    parser.add_argument("--end", default="20261120")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    rows = fetch(args.start, args.end)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(args.out) if args.out else OUT_DIR / f"lhb_events_{args.start}_{args.end}.csv"
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    days = len({r["date"] for r in rows})
    print(f"[lhb-history] {args.start}~{args.end}: rows={len(rows)} days={days} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
