#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成今日聚焦池（10~15 只）：热榜注意力 × 龙虎榜资金 × 结构。

用法：
    ./.venv-linux/bin/python scripts/build_focus_pool.py --as-of 2026-11-27
    ./.venv-linux/bin/python scripts/build_focus_pool.py --as-of 2026-11-27 --size 15

依赖（都只读，缺失自动降级）：
- ``data/cache/hot_board/hot_<date>.json``（scripts/build_hot_board.py）
- ``data/cache/market_review/review_<date>.json``（东财涨停池）
- 龙虎榜：复用 workbench 的 ``_lhb`` 读层
- 结构兜底：``data/strategy_review/methods/hotspot/<date>.json`` 的 candidates

夜间 postprocess 的 ``focus_pool`` 步骤会调用；首页 ⑥ 卡片只读产物。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.focus_pool_service import (  # noqa: E402
    DEFAULT_SIZE,
    build_focus_pool,
    save_focus_pool,
)


def _load(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _hot_board(as_of: str):
    from src.services.hot_board_service import latest_hot_board

    return latest_hot_board(as_of)


def _review(as_of: str):
    return _load(PROJECT_ROOT / "data" / "cache" / "market_review" / f"review_{as_of.replace('-', '')}.json")


def _lhb(as_of: str):
    try:
        from api.v1.endpoints.workbench import _lhb as load_lhb

        return load_lhb(as_of)
    except Exception:  # noqa: BLE001 - 龙虎榜缺失只影响资金分
        return None


def _structure(as_of: str):
    payload = _load(PROJECT_ROOT / "data" / "strategy_review" / "methods" / "hotspot" / f"{as_of}.json")
    return (payload or {}).get("candidates") or []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成今日聚焦池")
    parser.add_argument("--as-of", default=date.today().isoformat(), help="交易日 YYYY-MM-DD")
    parser.add_argument("--size", type=int, default=DEFAULT_SIZE, help=f"保留几只（默认 {DEFAULT_SIZE}）")
    args = parser.parse_args(argv)

    payload = build_focus_pool(
        args.as_of,
        hot_board=_hot_board(args.as_of),
        lhb=_lhb(args.as_of),
        review=_review(args.as_of),
        structure=_structure(args.as_of),
        size=max(1, args.size),
    )
    path = save_focus_pool(args.as_of, payload)
    cov = payload.get("coverage") or {}
    print(
        f"[focus-pool] {args.as_of} status={payload['status']} picked={len(payload['rows'])} "
        f"truncated={payload['truncated']} coverage={cov}"
    )
    if payload.get("main_concepts"):
        print(f"  主线概念：{'、'.join(payload['main_concepts'])}")
    for row in payload["rows"]:
        reasons = " | ".join(row["reasons"])
        print(f"  {row['score']:>5} {row['code']} {row['name'][:6]:<7} {reasons}")
    print(f"  -> {path}")
    return 0 if payload["rows"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
