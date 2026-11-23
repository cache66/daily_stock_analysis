# -*- coding: utf-8 -*-
"""B1-0：业绩与研究字段的可得性体检（只读）。

对应主方案 §2.1.2 与 §8.5.3：逐项报告「数据源 / 最新日期 / 覆盖分母 / 状态」，
输出 Markdown 与 JSON 到 `data/strategy_review/coverage/<as_of>/`。

本版本只做“看得见”的盘点：
- 事件库：分类型事件数、代码数、最新报告期与公告日；
- 行情库：代码数与最新交易日；
- 本地缓存目录：文件数、最新修改时间、最新文件名。

不做：在线复核、字段级解析、缺口归因。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_DB = "data/stock_analysis.db"
DEFAULT_EVENTS_DB = "data/earnings_events/events.db"
DEFAULT_OUT = "data/strategy_review/coverage"

CACHE_DATASETS = (
    ("估值/规模（daily_basic）", "data/cache/dividend_income/daily_basic"),
    ("股东户数（gdfx）", "data/cache/gdfx"),
    ("个股档案（profile）", "data/cache/profile"),
    ("业绩上下文（earnings_fundamental_context）", "data/cache/earnings_fundamental_context"),
    ("事件目录（earnings_event_catalog）", "data/cache/earnings_event_catalog"),
)


def _dataset_status(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"exists": False, "files": 0, "newest_mtime": None, "newest_name": None}
    files = [p for p in path.rglob("*") if p.is_file()]
    if not files:
        return {"exists": True, "files": 0, "newest_mtime": None, "newest_name": None}
    newest = max(files, key=lambda p: p.stat().st_mtime)
    return {
        "exists": True,
        "files": len(files),
        "newest_mtime": datetime.fromtimestamp(newest.stat().st_mtime).isoformat(timespec="seconds"),
        "newest_name": newest.name,
    }


def _events_summary(events_db: Path) -> Dict[str, Any]:
    if not events_db.exists():
        return {"available": False}
    conn = sqlite3.connect(f"file:{events_db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            """
            SELECT kind, count(*) AS rows, count(DISTINCT code) AS codes,
                   max(report_period) AS latest_period, max(announce_date) AS latest_announce
            FROM earnings_events GROUP BY kind
            """
        ).fetchall()
        total = conn.execute("SELECT count(*) FROM earnings_events").fetchone()[0]
    finally:
        conn.close()
    return {
        "available": True,
        "total": total,
        "by_kind": [
            {
                "kind": r[0],
                "rows": r[1],
                "codes": r[2],
                "latest_report_period": r[3],
                "latest_announce_date": r[4],
            }
            for r in rows
        ],
    }


def _stock_summary(db_path: Path) -> Dict[str, Any]:
    if not db_path.exists():
        return {"available": False}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        codes, latest, earliest = conn.execute(
            "SELECT count(DISTINCT code), max(date), min(date) FROM stock_daily"
        ).fetchone()
    finally:
        conn.close()
    return {
        "available": True,
        "codes": codes,
        "latest_date": str(latest)[:10] if latest else None,
        "earliest_date": str(earliest)[:10] if earliest else None,
    }


def run(
    *,
    db_path: Path,
    events_db: Path,
    as_of: date,
    out_root: Path,
    cache_root: Path,
) -> Dict[str, Any]:
    stock = _stock_summary(db_path)
    events = _events_summary(events_db)
    datasets: List[Dict[str, Any]] = []
    for label, relative in CACHE_DATASETS:
        status = _dataset_status(cache_root / relative)
        datasets.append({"label": label, "path": relative, **status})

    report = {
        "as_of": as_of.isoformat(),
        "stock_daily": stock,
        "events_db": events,
        "cache_datasets": datasets,
    }

    out_dir = out_root / as_of.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "coverage.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    denominator = stock.get("codes")
    lines = [
        f"# 字段可得性体检 {as_of.isoformat()}",
        "",
        f"- 行情库：代码 {denominator}，最新交易日 {stock.get('latest_date')}",
        f"- 事件库：{'可用' if events.get('available') else '不可用'}，总计 {events.get('total')}",
        "",
        "## 事件库分类型",
        "",
        "| kind | 事件数 | 代码数 | 最新报告期 | 最新公告日 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in events.get("by_kind") or []:
        lines.append(
            "| {kind} | {rows} | {codes} | {period} | {announce} |".format(
                kind=item["kind"],
                rows=item["rows"],
                codes=item["codes"],
                period=item.get("latest_report_period") or "",
                announce=item.get("latest_announce_date") or "",
            )
        )

    lines += [
        "",
        "## 本地缓存数据集",
        "",
        "| 数据集 | 路径 | 存在 | 文件数 | 最新修改 | 最新文件 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in datasets:
        lines.append(
            "| {label} | `{path}` | {exists} | {files} | {mtime} | {name} |".format(
                label=item["label"],
                path=item["path"],
                exists="是" if item["exists"] else "否",
                files=item["files"],
                mtime=item.get("newest_mtime") or "",
                name=item.get("newest_name") or "",
            )
        )
    lines += [
        "",
        "## 限制",
        "",
        "- 本报告只做本地只读盘点，不代表在线权限或字段语义已验证；",
        "- 缓存文件数不等于有效代码覆盖，逐字段覆盖率需按 §2.1.2 继续细分。",
    ]
    (out_dir / "coverage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="业绩/研究字段可得性体检（只读）")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--events-db", default=DEFAULT_EVENTS_DB)
    parser.add_argument("--as-of", default=date.today().isoformat())
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    report = run(
        db_path=Path(args.db).expanduser(),
        events_db=Path(args.events_db).expanduser(),
        as_of=date.fromisoformat(args.as_of),
        out_root=Path(args.out).expanduser(),
        cache_root=Path("."),
    )
    print(f"[coverage] as_of={report['as_of']} stock_codes={report['stock_daily'].get('codes')}")
    print(f"[coverage] events_total={report['events_db'].get('total')}")
    print(f"[coverage] report=data/strategy_review/coverage/{report['as_of']}/coverage.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
