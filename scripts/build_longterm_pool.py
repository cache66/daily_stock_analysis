#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成长线观察池快照（月度低频；不是每天轮动的候选）。

规则阈值在 ``config/longterm_pool.json``，实现与限制见
``src/services/longterm_pool_service.py``。默认只要本月快照已存在就跳过
（``--if-due``），新月份首次运行或带 ``--force`` 才重新选股；老成员未破硬门槛
不会因排名波动被换掉，只在退出空出的位置按分数递补。

用法：
    ./.venv-linux/bin/python scripts/build_longterm_pool.py --as-of 2026-12-18 --force
    ./.venv-linux/bin/python scripts/build_longterm_pool.py --as-of 2026-12-18 --if-due
    ./.venv-linux/bin/python scripts/build_longterm_pool.py --dry-run
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.longterm_pool_service import (  # noqa: E402
    DB_PATH,
    build_and_write,
    is_rebalance_due,
    load_config,
)


def _latest_trade_date() -> str:
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        row = conn.execute("select max(date) from stock_daily").fetchone()
    if not row or not row[0]:
        raise SystemExit("[longterm_pool] stock_daily 没有日线数据")
    return str(row[0])[:10]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成长线观察池（月度复核）")
    parser.add_argument("--as-of", dest="as_of", default=None, help="选区日，默认取本地最新日线日期")
    parser.add_argument("--force", action="store_true", help="忽略同月已有快照，强制重新选股")
    parser.add_argument("--if-due", action="store_true", help="同月已有快照就跳过（给夜间链路用）")
    parser.add_argument("--dry-run", action="store_true", help="只打印结果，不写快照")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args(argv)

    as_of = args.as_of or _latest_trade_date()
    if args.if_due and not args.force and not is_rebalance_due(as_of):
        print(f"[longterm_pool] as_of={as_of} 本月已有快照，跳过（月度复核用 --force 重算）")
        return 0

    cfg = load_config()
    snapshot = build_and_write(as_of, cfg=cfg, write=not args.dry_run)
    if args.json:
        import json

        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0

    print(
        f"[longterm_pool] as_of={as_of} rule={snapshot['rule_version']} "
        f"qualified={snapshot['qualified_count']} pool={snapshot['pool_count']}/{snapshot['pool_size']} "
        f"exits={len(snapshot['exits'])}"
    )
    for row in snapshot["rows"]:
        flag = "新" if row["status"] == "new" else f"留({row['months_in_pool']}月)"
        print(
            f"  {row['rank']:>2}. {row['code']} {row['name']} [{row['industry']}] "
            f"score={row['score']} {flag} | {row['thesis']}"
        )
    if snapshot["exits"]:
        print("[longterm_pool] 退出：")
        for item in snapshot["exits"]:
            print(f"  - {item['code']} {item['name']}: {item['reason']}")
    if args.dry_run:
        print("[longterm_pool] dry-run：未写快照")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
