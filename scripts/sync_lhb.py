# -*- coding: utf-8 -*-
"""龙虎榜（LHB）数据采集：事件 + 买卖席位，按日缓存。

数据源（akshare 封装，东财数据中心）：
- ``stock_lhb_detail_em(start_date, end_date)``：个股×日期×上榜原因 事件（含净买额/换手/上榜后 N 日字段）
- ``stock_lhb_stock_detail_em(symbol, date, flag="买入"/"卖出")``：买卖前五营业部席位

时点约定：龙虎榜为**盘后披露**，只能用于次日及以后；``上榜后 N 日`` 字段是未来标签，
本脚本只原样保存，不参与任何当日排序（由统计脚本另行处理）。

产物：
- ``data/cache/lhb/events_<YYYYMMDD>.json``
- ``data/cache/lhb/seats_<YYYYMMDD>.json``

用法：
  ``./.venv-linux/bin/python scripts/sync_lhb.py``                     # 最近交易日
  ``./.venv-linux/bin/python scripts/sync_lhb.py --date 2026-11-19``
  ``./.venv-linux/bin/python scripts/sync_lhb.py --days 20``           # 回补近 20 个交易日
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE_DIR = ROOT / "data" / "cache" / "lhb"
DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
SEAT_THROTTLE_SECONDS = 0.15
SEAT_WORKERS = 4
SOCKET_TIMEOUT_SECONDS = float(os.getenv("LHB_SOCKET_TIMEOUT", "15"))

_throttle_lock = threading.Lock()
_last_seat_call = [0.0]


def _seat_throttle() -> None:
    with _throttle_lock:
        now = time.monotonic()
        wait = SEAT_THROTTLE_SECONDS - (now - _last_seat_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_seat_call[0] = time.monotonic()


def _seat_call(code: str, day: str, flag: str) -> Any:
    """直接调用 akshare（datacenter-web 稳定），用 socket 默认超时兜底。

    进程级超时封装（spawn）单次约 2.3s，无法支撑 70+ 票/日的回补；这里改为
    线程并发 + socket 超时，单次约 0.3s（2026-11-19 实测）。
    """
    import akshare as ak

    socket.setdefaulttimeout(SOCKET_TIMEOUT_SECONDS)
    _seat_throttle()
    return ak.stock_lhb_stock_detail_em(
        symbol=code, date=day.replace("-", ""), flag=flag
    )


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number  # NaN → None


def _text(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text.lower() in {"nan", "none"} else text


def _call(func, *args: Any, **kwargs: Any) -> Any:
    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    return akshare_call_with_timeout_retry(
        func,
        *args,
        timeout=25.0,
        call_name=f"ak.{getattr(func, '__name__', 'lhb')}",
        attempts=1,
        **kwargs,
    )


def _trade_dates(db_path: Path, *, end: Optional[str] = None, count: int = 1) -> List[str]:
    """返回最近 count 个交易日（升序），数据来自 stock_daily。"""
    conn = sqlite3.connect(str(db_path))
    try:
        if end:
            rows = conn.execute(
                "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
                (end[:10], count),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT date FROM stock_daily ORDER BY date DESC LIMIT ?",
                (count,),
            ).fetchall()
    finally:
        conn.close()
    return [str(row[0])[:10] for row in reversed(rows)]


def events_path(day: str) -> Path:
    return CACHE_DIR / f"events_{day.replace('-', '')}.json"


def seats_path(day: str) -> Path:
    return CACHE_DIR / f"seats_{day.replace('-', '')}.json"


def load_events(day: str) -> Optional[Dict[str, Any]]:
    path = events_path(day)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def load_seats(day: str) -> Optional[Dict[str, Any]]:
    path = seats_path(day)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _save(path: Path, payload: Dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def events_from_frame(frame: Any, day: Optional[str] = None) -> List[Dict[str, Any]]:
    """把 akshare ``stock_lhb_detail_em`` 的结果转成事件行（逐日/区间共用）。"""
    events: List[Dict[str, Any]] = []
    for _, row in frame.iterrows():
        code = _text(row.get("代码")).zfill(6) if _text(row.get("代码")) else ""
        if not code:
            continue
        events.append(
            {
                "date": _text(row.get("上榜日")) or day or "",
                "code": code,
                "name": _text(row.get("名称")),
                "reason": _text(row.get("上榜原因")),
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
                # 未来标签：只保存，不参与当日排序
                "post_1d": _num(row.get("上榜后1日")),
                "post_2d": _num(row.get("上榜后2日")),
                "post_5d": _num(row.get("上榜后5日")),
                "post_10d": _num(row.get("上榜后10日")),
            }
        )
    return events


def fetch_events(day: str) -> List[Dict[str, Any]]:
    import akshare as ak

    stamp = day.replace("-", "")
    frame = _call(ak.stock_lhb_detail_em, start_date=stamp, end_date=stamp)
    return events_from_frame(frame, day)


def fetch_seats(
    day: str,
    events: List[Dict[str, Any]],
    *,
    sides: Tuple[str, ...] = ("buy",),
    workers: int = SEAT_WORKERS,
) -> Tuple[List[Dict[str, Any]], int]:
    """抓买卖席位；返回 (去重后的席位行, 失败任务数)。"""
    codes: List[str] = []
    seen: set[str] = set()
    for item in events:
        code = item["code"]
        if code not in seen:
            seen.add(code)
            codes.append(code)
    side_flags = {"buy": "买入", "sell": "卖出"}
    tasks: List[Tuple[str, str, str]] = [
        (code, side, side_flags[side]) for code in codes for side in sides
    ]

    rows: List[Dict[str, Any]] = []
    failures = 0
    completed = 0
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {
            pool.submit(_seat_call, code, day, flag): (code, side)
            for code, side, flag in tasks
        }
        for future in as_completed(futures):
            code, side = futures[future]
            completed += 1
            if completed % 20 == 0:
                print(f"[lhb] {day}: seats {completed}/{len(tasks)} tasks", flush=True)
            try:
                frame = future.result()
            except Exception:  # noqa: BLE001 - 单票失败不阻断整日
                failures += 1
                continue
            if frame is None:
                continue
            for _, row in frame.iterrows():
                agency = _text(row.get("交易营业部名称"))
                if not agency:
                    continue
                rows.append(
                    {
                        "date": day,
                        "code": code,
                        "side": side,
                        "rank": int(_num(row.get("序号")) or 0),
                        "agency": agency,
                        "buy": _num(row.get("买入金额")),
                        "sell": _num(row.get("卖出金额")),
                        "net": _num(row.get("净额")),
                        "reason": _text(row.get("类型")),
                    }
                )

    # 同一席位可能同时出现在买/卖列表：按 (code, date, side, agency) 去重
    deduped: Dict[tuple, Dict[str, Any]] = {}
    for row in rows:
        key = (row["code"], row["date"], row["side"], row["agency"])
        deduped.setdefault(key, row)
    return list(deduped.values()), failures


def sync_day(
    day: str,
    *,
    refresh: bool = False,
    with_seats: bool = True,
    max_codes: int = 0,
    sides: Tuple[str, ...] = ("buy",),
    seat_workers: int = SEAT_WORKERS,
) -> Dict[str, Any]:
    summary = {"date": day, "events": 0, "seats": 0, "skipped": False}
    cached_events = None if refresh else load_events(day)
    if cached_events and cached_events.get("events"):
        events = cached_events["events"]
        summary["skipped"] = True
    else:
        events = fetch_events(day)
        _save(
            events_path(day),
            {
                "as_of": day,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "source": "eastmoney_lhb",
                "events": events,
            },
        )
    summary["events"] = len(events)

    if not with_seats or not events:
        return summary
    cached_seats = None if refresh else load_seats(day)
    if cached_seats and cached_seats.get("seats") and cached_seats.get("complete", True):
        # 缓存要覆盖本次请求的买卖方向，否则（例如之前只抓了买入侧）必须补抓
        cached_sides = set(cached_seats.get("sides") or ["buy"])
        if set(sides).issubset(cached_sides):
            summary["seats"] = len(cached_seats["seats"])
            return summary

    target_events = events
    if max_codes and max_codes > 0:
        allowed = {item["code"] for item in events[:max_codes]}
        target_events = [item for item in events if item["code"] in allowed]
    seats, failures = fetch_seats(day, target_events, sides=sides, workers=seat_workers)
    _save(
        seats_path(day),
        {
            "as_of": day,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "source": "eastmoney_lhb_seats",
            "sides": list(sides),
            "complete": failures == 0 and (not max_codes),
            "failures": failures,
            "seats": seats,
        },
    )
    summary["seats"] = len(seats)
    summary["seat_failures"] = failures
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜事件与席位采集（东财，按日缓存）")
    parser.add_argument("--date", default=None, help="单个交易日 YYYY-MM-DD（默认最新行情日）")
    parser.add_argument("--days", type=int, default=1, help="从最近交易日往前采集 N 天")
    parser.add_argument("--refresh", action="store_true", help="忽略已有缓存重新抓取")
    parser.add_argument("--no-seats", action="store_true", help="只抓事件，不抓席位明细")
    parser.add_argument("--max-codes", type=int, default=0, help="每交易日最多抓多少只票的席位（冒烟用）")
    parser.add_argument("--seat-workers", type=int, default=SEAT_WORKERS, help="席位抓取并发线程数（默认 4）")
    parser.add_argument(
        "--sides",
        default="buy",
        help="席位方向：buy（默认，统计只用买入侧）/ sell / buy,sell（成交量翻倍）",
    )
    args = parser.parse_args(argv)

    if args.date:
        days = [args.date]
    else:
        days = _trade_dates(Path(DEFAULT_DB), count=max(1, args.days))
    if not days:
        print("[lhb] 无可用交易日（stock_daily 为空？）")
        return 1

    sides = tuple(
        item.strip() for item in str(args.sides).split(",") if item.strip() in {"buy", "sell"}
    ) or ("buy",)
    results = []
    for day in days:
        summary = sync_day(
            day,
            refresh=args.refresh,
            with_seats=not args.no_seats,
            max_codes=args.max_codes,
            sides=sides,
            seat_workers=args.seat_workers,
        )
        results.append(summary)
        print(
            f"[lhb] {day}: events={summary['events']} seats={summary['seats']} "
            f"failures={summary.get('seat_failures', 0)} cached={summary['skipped']}"
        )
    total_events = sum(item["events"] for item in results)
    total_seats = sum(item["seats"] for item in results)
    print(f"[lhb] done days={len(days)} events={total_events} seats={total_seats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
