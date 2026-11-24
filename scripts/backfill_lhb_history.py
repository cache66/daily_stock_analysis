#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性回补龙虎榜事件历史，供回测使用。

与按日缓存（``data/cache/lhb/events_<date>.json``）区分：本脚本一次抓大区间，
只落一份 CSV，不参与日常链路。

数据源：``akshare.stock_lhb_detail_em(start_date, end_date)``（东财数据中心，
pageSize=5000，一年约 4 页）。

用法：
    python scripts/backfill_lhb_history.py --start 20240102 --end 20261120

    # 同时补齐按日缓存（触发扫描的资金层 flow_dip / ×资金 用）
    python scripts/backfill_lhb_history.py --start 20260801 --end 20261124 --write-daily-cache
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
LHB_DIR = ROOT / "data" / "cache" / "lhb"
OUT_DIR = LHB_DIR / "history"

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


def write_daily_cache(rows: List[dict], *, overwrite: bool = False) -> Dict[str, int]:
    """把区间结果拆成 events_YYYYMMDD.json（与 sync_lhb 的缓存结构一致）。"""
    by_day: Dict[str, List[dict]] = {}
    for row in rows:
        day = str(row.get("date") or "")
        if day:
            by_day.setdefault(day, []).append(row)
    written = skipped = 0
    for day, day_rows in sorted(by_day.items()):
        target = LHB_DIR / f"events_{day.replace('-', '')}.json"
        if target.is_file() and not overwrite:
            skipped += 1
            continue
        payload = {
            "as_of": day,
            "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "source": "eastmoney_lhb_range_backfill",
            "events": day_rows,
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        written += 1
    return {"written": written, "skipped": skipped}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="回补龙虎榜事件历史")
    parser.add_argument("--start", default="20240102")
    parser.add_argument("--end", default="20261120")
    parser.add_argument("--out", default="")
    parser.add_argument("--write-daily-cache", action="store_true", help="同时写 events_YYYYMMDD.json 按日缓存")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已存在的按日缓存")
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
    if args.write_daily_cache:
        report = write_daily_cache(rows, overwrite=args.overwrite)
        print(
            f"[lhb-history] 按日缓存：写入 {report['written']} 天，"
            f"跳过已存在 {report['skipped']} 天 -> {LHB_DIR}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
