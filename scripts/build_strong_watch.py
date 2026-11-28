#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成「⑧ 强势票」快照：近 5 日涨得最好的票 + 热榜/涨停标注。

只读本地行情库 ``data/stock_analysis.db``（约 1 秒），不联网；热榜与复盘快照存在
就一并用来打标（没有也能跑）。

用法::

    python scripts/build_strong_watch.py --as-of 2026-11-27
    python scripts/build_strong_watch.py --as-of 2026-11-27 --top 15 --min-amount 1e8
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import strong_watch_service as sws  # noqa: E402
from src.services.hot_board_service import latest_hot_board  # noqa: E402


def _load_review(as_of: str):
    """当日复盘快照缓存（没有就返回 None，只用行情库也能出榜）。"""
    try:
        from src.services.market_review_service import _load_cache

        return _load_cache(as_of) or None
    except Exception:  # noqa: BLE001 - 复盘只是打标，失败不影响榜单
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="生成强势票快照（近 5 日涨幅）")
    parser.add_argument("--as-of", default=None, help="交易日 YYYY-MM-DD（默认取行情库最新）")
    parser.add_argument("--top", type=int, default=sws.DEFAULT_TOP, help="每组最多几只")
    parser.add_argument(
        "--min-amount",
        type=float,
        default=sws.DEFAULT_MIN_AMOUNT,
        help="当日成交额下限（元）",
    )
    parser.add_argument("--db", default=None, help="行情库路径（默认 data/stock_analysis.db）")
    args = parser.parse_args()

    as_of = args.as_of
    if not as_of:
        import sqlite3

        path = Path(args.db or sws.DEFAULT_DB)
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            as_of = conn.execute("select max(date) from stock_daily").fetchone()[0]
        finally:
            conn.close()

    hot_board = latest_hot_board(as_of)
    review = _load_review(as_of)
    payload = sws.build_strong_watch(
        as_of,
        db_path=Path(args.db) if args.db else None,
        hot_board=hot_board,
        review=review,
        top=args.top,
        min_amount=args.min_amount,
    )
    path = sws.save_strong_watch(as_of, payload)

    coverage = payload.get("coverage") or {}
    print(
        f"[strong_watch] {as_of} status={payload.get('status')} "
        f"picked={coverage.get('picked')} leaders={coverage.get('leader_picked')} "
        f"scanned={coverage.get('scanned')} hot={coverage.get('with_hot_tag')} "
        f"limit_up={coverage.get('with_limit_up')}"
    )
    print(f"[strong_watch] 观察：{sws.summarize_codes(payload, 12)}")
    print(f"[strong_watch] 写入 {path}")
    return 0 if payload.get("status") in ("ok", "empty") else 1


if __name__ == "__main__":
    raise SystemExit(main())
