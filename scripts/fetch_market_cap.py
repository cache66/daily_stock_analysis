#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抓一份 A 股流通市值快照（超跌反弹的「盘子不能大」过滤要用）。

用法::

    python scripts/fetch_market_cap.py                 # 抓今天的快照
    python scripts/fetch_market_cap.py --as-of 2026-11-23

快照落 ``data/cache/market_cap/snapshot_YYYYMMDD.json``；扫描脚本按日期取最近一份，
超过 ``max_age_days``（默认 10 天）视为不可用，此时两类超跌触发会跳过并写明原因。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import market_cap  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抓 A 股流通市值快照（只读行情接口）")
    parser.add_argument("--as-of", default=None, help="快照日期（默认今天）")
    parser.add_argument("--out-dir", default=None, help="输出目录（默认 data/cache/market_cap）")
    args = parser.parse_args(argv)

    try:
        target = market_cap.refresh(
            args.as_of, directory=Path(args.out_dir) if args.out_dir else None
        )
    except Exception as exc:  # noqa: BLE001 - 抓取失败要让调用方看到并决定是否继续
        print(f"[market_cap] 抓取失败：{type(exc).__name__}: {exc}")
        return 1

    rows = market_cap.load(args.as_of or target.stem[9:], directory=Path(args.out_dir) if args.out_dir else None)[0]
    small = sum(1 for item in rows.values() if (item.get("nmc_yi") or 0) and item["nmc_yi"] <= 120)
    print(f"[market_cap] 已写 {target}")
    print(f"[market_cap] 覆盖 {len(rows)} 只，其中流通市值 ≤120 亿 {small} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
