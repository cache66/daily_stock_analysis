#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成「强势板块持续性」快照：多日窗口（3/5/10/20 交易日）的行业与概念跟踪。

只读本地缓存（板块行情、复盘、行业资金流、热榜），不联网；不按单日重排，
按窗口内强日天数、资金、涨停、新高、相对超额与热榜活跃天数给状态。

用法::

    python scripts/build_sector_persistence.py --as-of 2026-12-24
    python scripts/build_sector_persistence.py --as-of 2026-12-24 --days 20  # 回补最近 20 个交易日
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import sector_persistence_service as sps  # noqa: E402


def _latest_as_of() -> str:
    records, _ = sps._load_board_quote_records("", sps.MARKET_REVIEW_DIR)
    if records:
        return sps._dash(records[-1][0])
    return date.today().isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(description="生成强势板块持续性快照（多日口径）")
    parser.add_argument("--as-of", default=None, help="日期 YYYY-MM-DD（默认取板块行情缓存最新日）")
    parser.add_argument("--top-industries", type=int, default=sps.TOP_INDUSTRIES, help="行业最多展示几条")
    parser.add_argument("--top-concepts", type=int, default=sps.TOP_CONCEPTS, help="概念最多展示几条")
    parser.add_argument("--cache-dir", default=None, help="快照输出目录（默认 data/cache/sector_persistence）")
    parser.add_argument("--days", type=int, default=1, help="回补最近 N 个交易日快照（默认 1，仅 --as-of 当天）")
    args = parser.parse_args()

    as_of = args.as_of or _latest_as_of()
    cache_dir = Path(args.cache_dir) if args.cache_dir else None
    target_dates = [as_of]
    if args.days and args.days > 1:
        records, _ = sps._load_board_quote_records(as_of, sps.MARKET_REVIEW_DIR)
        if records:
            target_dates = [sps._dash(stamp) for stamp, _ in records[-args.days:]]
    exit_code = 0
    for target in target_dates:
        payload = sps.build_sector_persistence(
            target,
            top_industries=args.top_industries,
            top_concepts=args.top_concepts,
        )
        path = sps.save_sector_persistence(target, payload, cache_dir=cache_dir)
        coverage = payload.get("coverage") or {}
        print(
            f"[sector_persistence] {payload.get('as_of')} status={payload.get('status')} "
            f"industries={coverage.get('industry_total')} concepts={coverage.get('concept_total')} "
            f"industry_days={coverage.get('industry_days')} concept_days={coverage.get('concept_days')}"
        )
        if target == target_dates[-1]:
            print(f"[sector_persistence] {sps.summarize(payload, 6)}")
            print(f"[sector_persistence] 写入 {path}")
        if payload.get("status") not in ("ok", "empty"):
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
