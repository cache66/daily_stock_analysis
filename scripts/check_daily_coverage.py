# -*- coding: utf-8 -*-
"""stock_daily 每日覆盖率守卫：检查最近 N 个交易日是否补全。

背景（2026-11-19 排查）：全市场日线同步失败或 rebuild 超时会让某天只剩 200+ 行，
`stock_daily` 是评估/复盘唯一价格真源，残缺日会污染 T+1/T+3/T+5 回填、昨日强股
队列与横截面统计。本脚本只做体检与落盘，不改数据。

产物：``data/cache/data_coverage/coverage_<YYYYMMDD>.json``

用法：
  ``./.venv-linux/bin/python scripts/check_daily_coverage.py``
  ``./.venv-linux/bin/python scripts/check_daily_coverage.py --date 2026-11-19 --days 10``
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE_DIR = ROOT / "data" / "cache" / "data_coverage"
DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_MIN_ROWS = 4500
DEFAULT_DAYS = 10


def collect_counts(db_path: Path, days: int = DEFAULT_DAYS) -> List[Dict[str, Any]]:
    """最近 N 个有数据的交易日行数（升序）。"""
    limit = max(1, int(days))
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT date, COUNT(*) FROM stock_daily GROUP BY date ORDER BY date DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return [{"date": str(item[0])[:10], "rows": int(item[1])} for item in reversed(rows)]


def evaluate(
    counts: List[Dict[str, Any]],
    *,
    as_of: Optional[str] = None,
    min_rows: int = DEFAULT_MIN_ROWS,
) -> Dict[str, Any]:
    """判定覆盖率：当日行数与近 N 日缺口。"""
    target = as_of or (counts[-1]["date"] if counts else None)
    gaps = [item for item in counts if int(item["rows"]) < int(min_rows)]
    today_rows = next((item["rows"] for item in counts if item["date"] == target), 0)
    status = "ok" if today_rows >= int(min_rows) and not gaps else "degraded"
    return {
        "as_of": target,
        "min_rows": int(min_rows),
        "status": status,
        "today_rows": today_rows,
        "days": len(counts),
        "gaps": gaps,
        "recent": counts,
    }


def cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"coverage_{str(as_of).replace('-', '')}.json"


def save_coverage(payload: Dict[str, Any]) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = cache_path(payload["as_of"])
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_coverage(as_of: str) -> Optional[Dict[str, Any]]:
    path = cache_path(as_of)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def recent_gaps(db_path: Path = DEFAULT_DB, *, days: int = DEFAULT_DAYS, min_rows: int = DEFAULT_MIN_ROWS) -> Dict[str, Any]:
    """供 API 复用的轻量查询：最近 N 日行数与缺口。"""
    counts = collect_counts(db_path, days)
    return evaluate(counts, min_rows=min_rows)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="stock_daily 覆盖率守卫")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 库路径")
    parser.add_argument("--date", default=None, help="目标交易日（默认最新有数据的日期）")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="检查最近 N 个交易日")
    parser.add_argument("--min-rows", type=int, default=DEFAULT_MIN_ROWS, help="单日最低行数阈值")
    args = parser.parse_args(argv)

    counts = collect_counts(Path(args.db), args.days)
    payload = evaluate(counts, as_of=args.date, min_rows=args.min_rows)
    path = save_coverage(payload)
    gaps = ",".join(f"{item['date']}:{item['rows']}" for item in payload["gaps"]) or "-"
    print(
        f"[data_coverage] as_of={payload['as_of']} status={payload['status']} "
        f"today_rows={payload['today_rows']} min={payload['min_rows']} gaps={gaps} -> {path}"
    )
    return 0 if payload["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
