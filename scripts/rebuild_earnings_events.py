# -*- coding: utf-8 -*-
"""按报告期重建业绩事件库（不修补历史数据）。

背景：现有业绩链路把 `stock_yjyg_em(symbol=...)`（参数名应为 `date`）当作按股票
拉取，实际回落到默认报告期——缓存中预告公告日集中在 2020-04、快报集中在 2022~2023，
并非最新事件。与其在脏历史上做身份修补，不如按报告期整批重拉。

本脚本：

1. 只写**独立库** `data/earnings_events/events.db`，不碰主库、不改历史表；
2. 一事件一记录：`(market, code, kind, report_period, announce_date, content_hash)`；
3. 幂等：同一自然键重复拉取只更新 `last_seen_at`；内容变化产生新 revision；
4. 默认 `--dry-run` 只打印计划，加 `--execute` 才联网下载。

用法::

    python scripts/rebuild_earnings_events.py --dry-run
    python scripts/rebuild_earnings_events.py --execute --start 2024-03-31
    python scripts/rebuild_earnings_events.py --execute --only-period 2026-09-30
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_DB = "data/earnings_events/events.db"
DEFAULT_START = "2015-03-31"

KIND_FORECAST = "forecast"
KIND_QUICK = "quick_report"
KIND_REPORT = "report"

SCHEMA = """
CREATE TABLE IF NOT EXISTS earnings_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    code TEXT NOT NULL,
    kind TEXT NOT NULL,
    report_period TEXT NOT NULL,
    announce_date TEXT,
    name TEXT,
    summary TEXT,
    metrics_json TEXT,
    extra_json TEXT,
    source TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    natural_key TEXT NOT NULL UNIQUE,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_earnings_events_code_period
    ON earnings_events(code, report_period);
CREATE INDEX IF NOT EXISTS idx_earnings_events_announce
    ON earnings_events(announce_date);
CREATE INDEX IF NOT EXISTS idx_earnings_events_kind
    ON earnings_events(kind, report_period);
"""


def quarter_ends(start: date, end: date) -> List[str]:
    """生成 [start, end] 内的季末日（YYYY-MM-DD），升序。"""
    result: List[str] = []
    for year in range(start.year, end.year + 1):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            current = date(year, month, day)
            if start <= current <= end:
                result.append(current.isoformat())
    return result


def _safe_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "nat") else text


def _safe_date(value: Any) -> Optional[str]:
    text = _safe_text(value)
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y/%m/%d").date().isoformat()
        except ValueError:
            return None


def _safe_float(value: Any) -> Optional[float]:
    text = _safe_text(value).replace(",", "").replace("%", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _content_hash(payload: Dict[str, Any]) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _natural_key(event: Dict[str, Any]) -> str:
    return "|".join(
        [
            event["market"],
            event["code"],
            event["kind"],
            event["report_period"],
            event["announce_date"] or "unknown",
            event["content_hash"],
        ]
    )


def _row_get(row: Any, *keys: str) -> Any:
    for key in keys:
        try:
            value = row.get(key)
        except AttributeError:
            continue
        if _safe_text(value):
            return value
    return None


def normalize_forecast(rows: Iterable[Any], period: str) -> List[Dict[str, Any]]:
    """业绩预告：同一 (code, 公告日) 的多条预测指标合并成一个事件。"""
    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for row in rows:
        code = _safe_text(_row_get(row, "股票代码"))
        announce = _safe_date(_row_get(row, "公告日期"))
        if not code or not announce:
            continue
        key = (code, announce)
        entry = grouped.setdefault(
            key,
            {
                "name": _safe_text(_row_get(row, "股票简称")),
                "indicators": [],
                "summaries": [],
            },
        )
        indicator = {
            "indicator": _safe_text(_row_get(row, "预测指标")),
            "change": _safe_text(_row_get(row, "业绩变动")),
            "amplitude": _safe_float(_row_get(row, "业绩变动幅度")),
            "prior": _safe_float(_row_get(row, "上年同期值")),
            "forecast_type": _safe_text(_row_get(row, "预告类型")),
        }
        entry["indicators"].append(indicator)
        reason = _safe_text(_row_get(row, "业绩变动原因"))
        if reason:
            entry["summaries"].append(reason[:180])

    events: List[Dict[str, Any]] = []
    for (code, announce), entry in grouped.items():
        metrics = {"indicators": entry["indicators"]}
        summary = "；".join(
            [_safe_text(i.get("change")) for i in entry["indicators"] if _safe_text(i.get("change"))]
            + entry["summaries"]
        )[:500]
        events.append(
            {
                "market": "cn",
                "code": code,
                "kind": KIND_FORECAST,
                "report_period": period,
                "announce_date": announce,
                "name": entry["name"],
                "summary": summary,
                "metrics": metrics,
                "extra": {},
                "source": "akshare:stock_yjyg_em",
                "content_hash": _content_hash(metrics),
            }
        )
    return events


def normalize_quick(rows: Iterable[Any], period: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for row in rows:
        code = _safe_text(_row_get(row, "股票代码"))
        announce = _safe_date(_row_get(row, "公告日期", "最新公告日期"))
        if not code or not announce:
            continue
        metrics = {
            "revenue_yoy": _safe_float(_row_get(row, "营业收入-同比增长")),
            "net_profit_yoy": _safe_float(_row_get(row, "净利润-同比增长")),
            "roe": _safe_float(_row_get(row, "净资产收益率")),
        }
        events.append(
            {
                "market": "cn",
                "code": code,
                "kind": KIND_QUICK,
                "report_period": period,
                "announce_date": announce,
                "name": _safe_text(_row_get(row, "股票简称")),
                "summary": "",
                "metrics": metrics,
                "extra": {},
                "source": "akshare:stock_yjkb_em",
                "content_hash": _content_hash(metrics),
            }
        )
    return events


def normalize_report(rows: Iterable[Any], period: str) -> List[Dict[str, Any]]:
    """业绩报表。

    注意：`stock_yjbb_em` 的「最新公告日期」是**该股票当前最新公告日**，
    不是该报告期的公告日（同一股票在不同报告期表里会显示同一个日期）。
    因此这里不把它作为事件公告日，只存额外字段供“最新一期”参考。
    """
    events: List[Dict[str, Any]] = []
    for row in rows:
        code = _safe_text(_row_get(row, "股票代码"))
        latest_announce = _safe_date(_row_get(row, "最新公告日期", "公告日期"))
        if not code:
            continue
        metrics = {
            "revenue": _safe_float(_row_get(row, "营业总收入-营业总收入")),
            "revenue_yoy": _safe_float(_row_get(row, "营业总收入-同比增长")),
            "net_profit": _safe_float(_row_get(row, "净利润-净利润")),
            "net_profit_yoy": _safe_float(_row_get(row, "净利润-同比增长")),
            "roe": _safe_float(_row_get(row, "净资产收益率")),
            "eps": _safe_float(_row_get(row, "每股收益")),
        }
        events.append(
            {
                "market": "cn",
                "code": code,
                "kind": KIND_REPORT,
                "report_period": period,
                "announce_date": None,
                "name": _safe_text(_row_get(row, "股票简称")),
                "summary": "",
                "metrics": metrics,
                "extra": {"latest_announce_date": latest_announce},
                "source": "akshare:stock_yjbb_em",
                "content_hash": _content_hash(metrics),
            }
        )
    return events


def upsert_events(conn: sqlite3.Connection, events: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    """按自然键幂等写入；同键只更新 last_seen_at。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    stats = {"inserted": 0, "updated": 0, "skipped": 0}
    for event in events:
        natural_key = _natural_key(event)
        existing = conn.execute(
            "SELECT id FROM earnings_events WHERE natural_key = ?", (natural_key,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE earnings_events SET last_seen_at = ? WHERE id = ?",
                (now, existing[0]),
            )
            stats["updated"] += 1
            continue
        conn.execute(
            """
            INSERT INTO earnings_events (
                market, code, kind, report_period, announce_date, name,
                summary, metrics_json, extra_json, source, content_hash,
                natural_key, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["market"],
                event["code"],
                event["kind"],
                event["report_period"],
                event["announce_date"],
                event["name"],
                event["summary"],
                json.dumps(event["metrics"], ensure_ascii=False, sort_keys=True),
                json.dumps(event["extra"], ensure_ascii=False, sort_keys=True),
                event["source"],
                event["content_hash"],
                natural_key,
                now,
                now,
            ),
        )
        stats["inserted"] += 1
    conn.commit()
    return stats


def fetch_period(period: str, *, retry: int = 2, sleep: float = 1.0) -> Dict[str, List[Any]]:
    """联网拉取一个报告期的三类数据；返回 {kind: rows}。单接口失败可重试。"""
    import time

    import akshare as ak

    compact = period.replace("-", "")
    result: Dict[str, List[Any]] = {}
    for kind, func_name in (
        (KIND_FORECAST, "stock_yjyg_em"),
        (KIND_QUICK, "stock_yjkb_em"),
        (KIND_REPORT, "stock_yjbb_em"),
    ):
        func = getattr(ak, func_name, None)
        if func is None:
            result[kind] = []
            continue
        rows: List[Any] = []
        for attempt in range(retry + 1):
            try:
                frame = func(date=compact)
            except Exception as exc:  # noqa: BLE001 - 单个接口失败不阻断其他类型
                print(
                    f"[rebuild] {period} {func_name} attempt={attempt + 1} "
                    f"failed: {type(exc).__name__}"
                )
                if attempt < retry:
                    time.sleep(sleep * (attempt + 1))
                continue
            rows = frame.to_dict("records") if hasattr(frame, "to_dict") else []
            break
        result[kind] = rows
        time.sleep(sleep)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="按报告期重建业绩事件库（独立库）")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=date.today().isoformat())
    parser.add_argument("--only-period", action="append", default=None)
    parser.add_argument("--execute", action="store_true", help="实际联网下载并写库")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划（默认）")
    parser.add_argument("--retry", type=int, default=2, help="单接口失败重试次数")
    parser.add_argument("--sleep", type=float, default=1.0, help="接口/报告期间隔秒数")
    parser.add_argument("--reset", action="store_true", help="重建前清空事件表")
    args = parser.parse_args(argv)

    if args.only_period:
        periods = [p for p in args.only_period]
    else:
        periods = quarter_ends(
            date.fromisoformat(args.start), date.fromisoformat(args.end)
        )

    print(f"[rebuild] periods={len(periods)} ({periods[0]} ~ {periods[-1]})" if periods else "[rebuild] no periods")
    print(f"[rebuild] target_db={args.db}")
    print(f"[rebuild] mode={'execute' if args.execute and not args.dry_run else 'dry-run'}")

    if not args.execute or args.dry_run:
        print("[rebuild] 预计调用次数 = periods × 3：", len(periods) * 3)
        return 0

    db_path = Path(args.db).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        if args.reset:
            conn.execute("DROP TABLE IF EXISTS earnings_events")
            conn.commit()
        conn.executescript(SCHEMA)
        total = {"inserted": 0, "updated": 0}
        for period in periods:
            payload = fetch_period(period, retry=args.retry, sleep=args.sleep)
            events = (
                normalize_forecast(payload.get(KIND_FORECAST, []), period)
                + normalize_quick(payload.get(KIND_QUICK, []), period)
                + normalize_report(payload.get(KIND_REPORT, []), period)
            )
            stats = upsert_events(conn, events)
            total["inserted"] += stats["inserted"]
            total["updated"] += stats["updated"]
            print(
                f"[rebuild] {period} events={len(events)} "
                f"inserted={stats['inserted']} updated={stats['updated']}"
            )
            time.sleep(args.sleep)
        print(f"[rebuild] total={total}")
        count = conn.execute("SELECT count(*) FROM earnings_events").fetchone()[0]
        print(f"[rebuild] earnings_events rows={count}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
