#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补齐某日炸板池的「炸板窗口」（首封后跌破涨停价的时间 + 炸板瞬间成交额）。

复盘 ③ 卡片要看「什么时候第一次封、什么时候炸的、炸的时候资金多少」：首次封板
时间来自东财炸板池，炸板时间与炸板瞬间成交额由 ``break_window_service`` 用分笔
（当日）或 5 分钟线（历史）计算，结果落 ``data/cache/break_window/<code>_<date>.json``。
本脚本只读复盘缓存里的炸板池，逐只补齐缺失的窗口；已有缓存默认跳过。

用法：
    ./.venv-linux/bin/python scripts/fill_break_windows.py --date 2026-11-26
    ./.venv-linux/bin/python scripts/fill_break_windows.py --date 2026-11-26 --refresh
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

REVIEW_DIR = PROJECT_ROOT / "data" / "cache" / "market_review"


def _load_review(date: str) -> Dict[str, Any]:
    path = REVIEW_DIR / f"review_{date.replace('-', '')}.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="补齐炸板窗口缓存")
    parser.add_argument("--date", required=True, help="交易日 YYYY-MM-DD")
    parser.add_argument("--refresh", action="store_true", help="忽略已有窗口缓存，强制重算")
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少只（0=全部）")
    parser.add_argument("--workers", type=int, default=3, help="并发取数线程数")
    args = parser.parse_args(argv)

    review = _load_review(args.date)
    rows: List[Dict[str, Any]] = review.get("broken") or []
    if not rows:
        print(f"[break-windows] {args.date}: 复盘缓存里没有炸板池（先跑 build_market_review.py）")
        return 1
    if args.limit > 0:
        rows = rows[: args.limit]

    from src.services.break_window_service import analyze_break_window, load_cached_window

    todo = [row for row in rows if args.refresh or not load_cached_window(row.get("code"), args.date)]
    print(
        f"[break-windows] {args.date}: 炸板 {len(rows)} 只，已有缓存 {len(rows) - len(todo)}，"
        f"待补 {len(todo)}"
    )
    if not todo:
        return 0

    started = time.time()
    results: Dict[str, Dict[str, Any]] = {}

    def run(row: Dict[str, Any]) -> None:
        code = str(row.get("code") or "").zfill(6)
        try:
            results[code] = analyze_break_window(
                code,
                args.date,
                row.get("limit_price"),
                row.get("first_seal"),
                as_of=args.date,
                refresh=args.refresh,
            )
        except Exception as exc:  # noqa: BLE001 - 单只失败不拖垮补齐
            results[code] = {"status": "missing", "reason": f"{type(exc).__name__}: {exc}"[:200]}

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        list(pool.map(run, todo))

    ok = sum(1 for item in results.values() if item.get("status") == "ok")
    broken = sum(1 for item in results.values() if item.get("limit_up_broken"))
    missing = len(results) - ok
    elapsed = time.time() - started
    for code, item in sorted(results.items()):
        if item.get("status") != "ok":
            print(f"  {code}: 未取到（{item.get('reason') or '分笔/5分钟线为空'}）")
    print(
        f"[break-windows] 完成 {len(results)} 只：成功 {ok}（其中确认炸板 {broken}）/ 失败 {missing}，"
        f"耗时 {elapsed:.1f}s"
    )
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
