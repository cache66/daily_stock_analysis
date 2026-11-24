#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""走强待确认的次日复核（§8.6.2 质量门的下半段）。

口径（用户原话）：「垃圾票走强的要求是，第二天还是很强，大单多，而不是超跌游资做一票就走」。

所以前一天因「量比 + 涨幅达标但没过质量门」被记成 ``breakout_pending`` 的票，
今天必须同时满足：

1. **还很盘**：涨幅 ≥ ``min_chg_pct``，且（默认）收盘创昨日新高；
2. **量没塌**：量比 ≥ ``min_volume_ratio``；
3. **有大单**：当日龙虎榜净买入 ≥ ``min_lhb_net_wan``。

三条都满足才算 ``confirmed``；只有 1/2 满足是 ``no_big_order``；1/2 不满足是 ``faded``；
没有当日龙虎榜数据记 ``pending_data``（不猜）。

用法::

    python scripts/confirm_breakout.py --date 2026-11-23            # 只打印
    python scripts/confirm_breakout.py --date 2026-11-23 --write    # 落盘快照
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_CONFIG = ROOT / "config" / "triggers.json"
TRIGGERS_DIR = ROOT / "data" / "cache" / "triggers"
LHB_DIR = ROOT / "data" / "cache" / "lhb"

STATUS_ORDER = ("confirmed", "no_big_order", "pending_data", "faded", "no_data")


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    return json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))


def confirm_settings(config: Dict[str, Any]) -> Dict[str, Any]:
    """确认门槛（缺项回落默认值，不因为配置没写就跳过复核）。"""
    settings = ((config.get("breakout") or {}).get("confirm") or {})
    return {
        "min_chg_pct": float(settings.get("min_chg_pct") or 1.0),
        "require_new_high": bool(settings.get("require_new_high", True)),
        "min_volume_ratio": float(settings.get("min_volume_ratio") or 0.8),
        "min_lhb_net_wan": float(settings.get("min_lhb_net_wan") or 3000.0),
    }


def judge(
    prev_bar: Dict[str, Any],
    today_bar: Optional[Dict[str, Any]],
    lhb_net_wan: Optional[float],
    settings: Dict[str, Any],
) -> Dict[str, Any]:
    """单票判定：返回 status + 原因（纯函数，便于测试）。"""
    if not today_bar:
        return {"status": "no_data", "reasons": ["次日无行情（停牌/未同步）"]}

    close = today_bar.get("close") or 0.0
    prev_close = prev_bar.get("close") or 0.0
    chg = today_bar.get("pct_chg")
    if chg is None and prev_close:
        chg = (close / prev_close - 1.0) * 100.0
    chg = float(chg or 0.0)
    ratio = today_bar.get("volume_ratio")
    ratio = float(ratio) if ratio is not None else None
    prev_high = prev_bar.get("high") or prev_close

    strong_reasons: List[str] = []
    if chg < settings["min_chg_pct"]:
        strong_reasons.append(f"次日涨幅 {chg:.2f}% < {settings['min_chg_pct']:.2f}%")
    if settings["require_new_high"] and close < float(prev_high or 0):
        strong_reasons.append(f"次日收盘 {close:.2f} 未过昨日高点 {float(prev_high or 0):.2f}")
    if ratio is None:
        # 量比是三条门槛之一：缺了只能记「数据不足」，不能当成满足
        return {
            "status": "pending_data",
            "reasons": [
                f"次日缺量比（要求 ≥{settings['min_volume_ratio']:.1f}），无法判断是否续强"
            ],
            "chg_pct": round(chg, 2),
            "volume_ratio": None,
        }
    if ratio < settings["min_volume_ratio"]:
        strong_reasons.append(f"次日量比 {ratio:.2f} < {settings['min_volume_ratio']:.2f}（量塌了）")

    if strong_reasons:
        return {"status": "faded", "reasons": strong_reasons, "chg_pct": round(chg, 2), "volume_ratio": ratio}

    if lhb_net_wan is None:
        return {
            "status": "pending_data",
            "reasons": ["次日够强，但没有当日龙虎榜数据（大单未知）"],
            "chg_pct": round(chg, 2),
            "volume_ratio": ratio,
        }

    if lhb_net_wan < settings["min_lhb_net_wan"]:
        return {
            "status": "no_big_order",
            "reasons": [f"次日够强但龙虎榜净买入 {lhb_net_wan:.0f} 万 < {settings['min_lhb_net_wan']:.0f} 万"],
            "chg_pct": round(chg, 2),
            "volume_ratio": ratio,
            "lhb_net_wan": round(lhb_net_wan, 0),
        }

    return {
        "status": "confirmed",
        "reasons": ["次日续强 + 有大单"],
        "chg_pct": round(chg, 2),
        "volume_ratio": ratio,
        "lhb_net_wan": round(lhb_net_wan, 0),
    }


def _load_scan(prev_date: str, scan_dir: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(scan_dir or TRIGGERS_DIR) / f"scan_{prev_date.replace('-', '')}.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_lhb_net(date_str: str, lhb_dir: Optional[Path] = None) -> Optional[Dict[str, float]]:
    """当日龙虎榜按代码的净买入（万元）；没有文件返回 None（未知，不是 0）。

    优先用**股票事件级**口径（``events_<日期>.json`` 的 ``net_buy``）：席位明细里同一席位
    可能同时出现在买榜和卖榜，直接对 ``net`` 求和会重复计算，把票算成「有大单」。
    只有在事件文件缺失时才退回席位明细，并按 (code, 席位) 去重后求和。
    """
    directory = Path(lhb_dir or LHB_DIR)
    stamp = date_str.replace("-", "")

    events_path = directory / f"events_{stamp}.json"
    if events_path.is_file():
        try:
            payload = json.loads(events_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if payload is not None:
            totals: Dict[str, float] = {}
            for event in payload.get("events") or []:
                code = str(event.get("code") or "")
                net = event.get("net_buy")
                if code and net is not None:
                    totals[code] = float(net) / 10000.0
            if totals:
                return totals

    seats_path = directory / f"seats_{stamp}.json"
    if not seats_path.is_file():
        return None
    try:
        seats_payload = json.loads(seats_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # 兜底：同一席位在买榜/卖榜各有一行，按 (code, 席位) 去重（取绝对值大的一行）
    deduped: Dict[tuple, float] = {}
    for seat in seats_payload.get("seats") or []:
        code = str(seat.get("code") or "")
        agency = str(seat.get("agency") or seat.get("seat") or "")
        net = seat.get("net")
        if not code or net is None:
            continue
        key = (code, agency)
        value = float(net) / 10000.0
        if key not in deduped or abs(value) > abs(deduped[key]):
            deduped[key] = value
    totals = {}
    for (code, _agency), value in deduped.items():
        totals[code] = totals.get(code, 0.0) + value
    return totals


def _previous_trade_date(conn: sqlite3.Connection, date_str: str) -> Optional[str]:
    row = conn.execute("select max(date) from stock_daily where date < ?", (date_str,)).fetchone()
    return row[0] if row and row[0] else None


def _bars(conn: sqlite3.Connection, codes: Sequence[str], prev_date: str, date_str: str) -> Dict[str, Dict[str, Any]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_daily)")}
    except sqlite3.Error:
        columns = set()
    has_adj = {"close_adj", "high_adj", "low_adj"} <= columns
    exprs = {
        "close_expr": "coalesce(close_adj, close)" if has_adj else "close",
        "high_expr": "coalesce(high_adj, high)" if has_adj else "high",
        "low_expr": "coalesce(low_adj, low)" if has_adj else "low",
    }
    sql = (
        "select code, date, {close_expr} as close, {high_expr} as high, {low_expr} as low, "
        "volume_ratio, pct_chg from stock_daily "
        f"where code in ({placeholders}) and date in (?, ?)"
    ).format(**exprs)
    rows = conn.execute(sql, (*codes, prev_date, date_str)).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for code, day, close, high, low, volume_ratio, pct_chg in rows:
        out.setdefault(code, {})
        out[code][day] = {
            "date": day,
            "close": close,
            "high": high,
            "low": low,
            "volume_ratio": volume_ratio,
            "pct_chg": pct_chg,
        }
    return out


def run(
    date_str: str,
    *,
    db_path: Optional[Path] = None,
    config: Optional[Dict[str, Any]] = None,
    scan_dir: Optional[Path] = None,
    lhb_dir: Optional[Path] = None,
    prev_date: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = config or load_config()
    settings = confirm_settings(cfg)
    started = time.time()

    conn = sqlite3.connect(f"file:{Path(db_path or DEFAULT_DB)}?mode=ro", uri=True)
    try:
        previous = prev_date or _previous_trade_date(conn, date_str)
        if not previous:
            return {
                "as_of": date_str,
                "status": "no_data",
                "reason": f"{date_str} 之前没有行情数据",
                "counts": {},
                "items": [],
            }
        scan = _load_scan(previous, scan_dir)
        pending = ((scan.get("items") or {}).get("breakout_pending") or [])
        codes = [str(item.get("code")) for item in pending if item.get("code")]
        bars = _bars(conn, codes, previous, date_str)
    finally:
        conn.close()

    lhb_net = _load_lhb_net(date_str, lhb_dir)
    items: List[Dict[str, Any]] = []
    for code in codes:
        prev_bar = (bars.get(code) or {}).get(previous) or {}
        today_bar = (bars.get(code) or {}).get(date_str)
        net = (lhb_net or {}).get(code) if lhb_net is not None else None
        verdict = judge(prev_bar, today_bar, net, settings)
        items.append({"code": code, "scan_date": previous, **verdict})

    counts: Dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1

    limitations: List[str] = []
    if not scan:
        limitations.append(f"没有 {previous} 的触发扫描快照，无从复核（先跑 scan_triggers.py --write）")
    if lhb_net is None:
        limitations.append(f"没有 {date_str} 的龙虎榜缓存：只判「续强」，大单记为未知（pending_data）")
    limitations.append("confirmed 只是「次日续强 + 有大单」，不含买点与仓位判断")

    return {
        "as_of": date_str,
        "prev_scan_date": previous,
        "status": "ok" if scan else "pending",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "duration_ms": int((time.time() - started) * 1000),
        "candidates": len(codes),
        "counts": counts,
        "items": sorted(items, key=lambda item: (STATUS_ORDER.index(item["status"]), item["code"])),
        "settings": settings,
        "limitations": limitations,
    }


def write_snapshot(payload: Dict[str, Any], out_dir: Optional[Path] = None) -> Path:
    directory = Path(out_dir or TRIGGERS_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"confirm_{str(payload['as_of']).replace('-', '')}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="走强待确认的次日复核（只读）")
    parser.add_argument("--date", required=True, help="确认日（第二个交易日）")
    parser.add_argument("--db", default=None, help="行情库路径")
    parser.add_argument("--config", default=None, help="触发规则配置")
    parser.add_argument("--write", action="store_true", help="写快照到 data/cache/triggers/")
    parser.add_argument("--prev-date", default=None, help="覆盖前一日（默认取库中上一交易日）")
    args = parser.parse_args(argv)

    payload = run(
        args.date,
        db_path=Path(args.db) if args.db else None,
        config=load_config(Path(args.config)) if args.config else None,
        prev_date=args.prev_date,
    )
    print(
        f"[confirm] 确认日 {payload['as_of']}（对比扫描日 {payload.get('prev_scan_date')}）"
        f" 候选 {payload.get('candidates', 0)} 只 ({payload.get('duration_ms', 0)}ms)"
    )
    for status in STATUS_ORDER:
        count = payload.get("counts", {}).get(status, 0)
        if not count:
            continue
        print(f"  {status:14s} {count}")
        for item in [row for row in payload.get("items") or [] if row["status"] == status][:3]:
            print(f"      {item['code']} {'；'.join(item['reasons'])}")
    for line in payload.get("limitations") or []:
        print(f"[limitation] {line}")
    if args.write:
        target = write_snapshot(payload)
        print(f"[confirm] 快照已写：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
