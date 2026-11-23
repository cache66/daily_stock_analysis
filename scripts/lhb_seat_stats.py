# -*- coding: utf-8 -*-
"""龙虎榜席位统计（观察层）：席位历史胜率/盈亏比/次日开盘溢价 + 当日席位质量排序。

口径（必须随报告一起展示）：
- 龙虎榜为盘后披露，本脚本只做「事件池内排序」，不是买入信号；
- 次日开盘溢价 = 下一交易日开盘价 / 上榜日收盘价 − 1；
- T+1/T+3/T+5 收盘收益按全局交易日历对齐，缺行视为不可用，不平移；
- 席位 = 营业部席位名，同一游资可能使用多个席位，同一席位也可能被多方使用；
- 只统计买入侧席位（卖出侧另有用途，本版不计入胜率）。

产物：``data/strategy_review/lhb/seat_stats_<date>.json|.md``

用法：
  ``./.venv-linux/bin/python scripts/lhb_seat_stats.py``
  ``./.venv-linux/bin/python scripts/lhb_seat_stats.py --as-of 2026-11-19 --window 30``
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.sync_lhb import load_events, load_seats  # noqa: E402

DB_PATH = ROOT / "data" / "stock_analysis.db"
OUTPUT_DIR = ROOT / "data" / "strategy_review" / "lhb"
DEFAULT_WINDOW = 30
MIN_SAMPLES = 3
INSTITUTION_MARKERS = ("机构专用", "机构", "基金", "社保", "保险", "QFII", "券商自营")


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def trade_dates(db_path: Path, *, as_of: str, window: int) -> List[str]:
    """as_of 及之前最近 window+5 个交易日（升序）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (as_of, window + 5),
        ).fetchall()
    finally:
        conn.close()
    return [str(row[0])[:10] for row in reversed(rows)]


def price_map(
    db_path: Path, codes: List[str], dates: List[str]
) -> Dict[Tuple[str, str], Tuple[Optional[float], Optional[float]]]:
    """{(date, code): (open, close)}。"""
    if not codes or not dates:
        return {}
    conn = sqlite3.connect(str(db_path))
    try:
        out: Dict[Tuple[str, str], Tuple[Optional[float], Optional[float]]] = {}
        chunk = 400
        for start in range(0, len(codes), chunk):
            subset = codes[start : start + chunk]
            placeholders = ",".join("?" for _ in subset)
            date_ph = ",".join("?" for _ in dates)
            rows = conn.execute(
                f"SELECT date, code, open, close FROM stock_daily "
                f"WHERE date IN ({date_ph}) AND code IN ({placeholders})",
                (*dates, *subset),
            ).fetchall()
            for day, code, open_price, close_price in rows:
                out[(str(day)[:10], str(code))] = (
                    None if open_price is None else float(open_price),
                    None if close_price is None else float(close_price),
                )
        return out
    finally:
        conn.close()


def compute_labels(
    events: List[Dict[str, Any]],
    dates: List[str],
    prices: Dict[Tuple[str, str], Tuple[Optional[float], Optional[float]]],
    *,
    as_of: str,
) -> Dict[Tuple[str, str], Dict[str, Optional[float]]]:
    """为每个 (date, code) 事件计算次日开盘溢价与 T+1/3/5 收盘收益。

    只用 as_of 之前已实现的标签；缺下一交易日或缺行情 → 对应字段为 None。
    """
    index = {day: idx for idx, day in enumerate(dates)}
    labels: Dict[Tuple[str, str], Dict[str, Optional[float]]] = {}
    for event in events:
        day = event["date"]
        code = event["code"]
        close = event.get("close")
        if close in (None, 0):
            continue
        idx = index.get(day)
        if idx is None:
            continue
        result: Dict[str, Optional[float]] = {
            "next_open_premium": None,
            "ret1": None,
            "ret3": None,
            "ret5": None,
        }
        if idx + 1 < len(dates):
            next_day = dates[idx + 1]
            if next_day <= as_of:
                next_open, next_close = prices.get((next_day, code), (None, None))
                if next_open:
                    result["next_open_premium"] = next_open / float(close) - 1.0
                if next_close:
                    result["ret1"] = next_close / float(close) - 1.0
        for horizon in (3, 5):
            if idx + horizon < len(dates):
                target_day = dates[idx + horizon]
                if target_day > as_of:
                    continue
                _, target_close = prices.get((target_day, code), (None, None))
                if target_close:
                    result[f"ret{horizon}"] = target_close / float(close) - 1.0
        labels[(day, code)] = result
    return labels


def _is_institution(agency: str) -> bool:
    return any(marker in agency for marker in INSTITUTION_MARKERS)


def seat_score(win_rate: float, mean_premium: float, samples: int) -> float:
    """席位质量分（0-100，自定义启发式，仅用于同档排序）。

    0.5×胜率 + 0.3×平均溢价（5% 记满分）+ 0.2×样本充足度（10 个样本记满分）。
    """
    premium_component = min(max(mean_premium / 0.05, 0.0), 1.0)
    sample_component = min(samples / 10.0, 1.0)
    return round(100.0 * (0.5 * win_rate + 0.3 * premium_component + 0.2 * sample_component), 2)


def aggregate_seats(
    seats: List[Dict[str, Any]],
    labels: Dict[Tuple[str, str], Dict[str, Optional[float]]],
) -> Dict[str, Dict[str, Any]]:
    """按席位聚合买入侧历史表现。"""
    buckets: Dict[str, List[float]] = {}
    buy_counts: Dict[str, float] = {}
    last_dates: Dict[str, str] = {}
    for seat in seats:
        if seat.get("side") != "buy":
            continue
        agency = str(seat.get("agency") or "").strip()
        if not agency:
            continue
        label = labels.get((seat.get("date"), seat.get("code")))
        premium = (label or {}).get("next_open_premium")
        buy_counts[agency] = buy_counts.get(agency, 0.0) + float(seat.get("buy") or 0)
        last_dates[agency] = max(last_dates.get(agency, ""), str(seat.get("date") or ""))
        if premium is None:
            continue
        buckets.setdefault(agency, []).append(float(premium))

    stats: Dict[str, Dict[str, Any]] = {}
    for agency, premiums in buckets.items():
        samples = len(premiums)
        wins = [item for item in premiums if item > 0]
        losses = [item for item in premiums if item < 0]
        win_rate = len(wins) / samples if samples else 0.0
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
        payoff = (avg_win / avg_loss) if avg_loss > 0 else (3.0 if avg_win > 0 else 0.0)
        mean_premium = sum(premiums) / samples if samples else 0.0
        stats[agency] = {
            "agency": agency,
            "samples": samples,
            "win_rate": round(win_rate, 4),
            "mean_premium": round(mean_premium, 4),
            "payoff": round(payoff, 3),
            "buy_value": round(buy_counts.get(agency, 0.0), 0),
            "last_date": last_dates.get(agency),
            "institution": _is_institution(agency),
            "score": seat_score(win_rate, mean_premium, samples),
        }
    return stats


def today_rows(
    as_of: str,
    events: List[Dict[str, Any]],
    seats: List[Dict[str, Any]],
    stats: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """当日买入席位质量排序（观察用，不是买入信号）。"""
    by_key = {(item["date"], item["code"]): item for item in events}
    rows: List[Dict[str, Any]] = []
    for seat in seats:
        if seat.get("side") != "buy" or seat.get("date") != as_of:
            continue
        event = by_key.get((seat.get("date"), seat.get("code"))) or {}
        stat = stats.get(str(seat.get("agency") or ""))
        rows.append(
            {
                "code": seat.get("code"),
                "name": event.get("name"),
                "reason": event.get("reason"),
                "net_buy": event.get("net_buy"),
                "change_pct": event.get("change_pct"),
                "seat": seat.get("agency"),
                "seat_buy": seat.get("buy"),
                "samples": (stat or {}).get("samples", 0),
                "win_rate": (stat or {}).get("win_rate"),
                "mean_premium": (stat or {}).get("mean_premium"),
                "score": (stat or {}).get("score", 0.0),
                "institution": (stat or {}).get("institution", _is_institution(str(seat.get("agency") or ""))),
            }
        )
    rows.sort(key=lambda item: (item["score"], item["seat_buy"] or 0), reverse=True)
    return rows


def _pct(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def render_markdown(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# 龙虎榜席位统计（{payload['as_of']}）")
    lines.append("")
    lines.append(
        f"窗口：近 {payload['window']} 个交易日；事件 {payload['coverage']['events']} 条、"
        f"买入席位 {payload['coverage']['buy_seats']} 行、"
        f"可计算次日溢价 {payload['coverage']['label_ready']} 条。"
    )
    lines.append("")
    lines.append("> 口径：龙虎榜盘后披露；次日开盘溢价 = 次日开盘 / 上榜日收盘 − 1；"
                 "只在当日上榜股票池内排序；**这是观察层，不是买入信号**。席位=营业部，"
                 "同一游资可能多席位，同一席位也可能多方共用。")
    lines.append("")
    lines.append("## 席位榜（近窗口，样本 ≥3，按平均次日溢价降序）")
    lines.append("")
    lines.append("| 席位 | 样本 | 胜率 | 平均次日溢价 | 盈亏比 | 最近上榜 | 席位分 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- | ---: |")
    for item in payload["leaderboard"][:25]:
        mark = "（机构）" if item["institution"] else ""
        lines.append(
            f"| {item['agency']}{mark} | {item['samples']} | {_pct(item['win_rate'], 1)} | "
            f"{_pct(item['mean_premium'])} | {item['payoff']:.2f} | {item['last_date']} | {item['score']:.1f} |"
        )
    lines.append("")
    lines.append(f"## 当日买入席位质量（{payload['as_of']}，按席位分降序）")
    lines.append("")
    if not payload["today"]:
        lines.append("当日无可用席位数据。")
    else:
        lines.append("| 代码 | 名称 | 上榜原因 | 当日涨跌 | 龙虎榜净买(万) | 席位 | 席位样本 | 席位胜率 | 席位分 |")
        lines.append("| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |")
        for item in payload["today"][:30]:
            net = "—" if item["net_buy"] is None else f"{item['net_buy'] / 1e4:.0f}"
            lines.append(
                f"| {item['code']} | {item['name']} | {item['reason'][:24]} | "
                f"{_pct(None if item['change_pct'] is None else item['change_pct'] / 100)} | {net} | "
                f"{item['seat']}{'（机构）' if item['institution'] else ''} | {item['samples']} | "
                f"{_pct(item['win_rate'], 1)} | {item['score']:.1f} |"
            )
    lines.append("")
    return "\n".join(lines)


def build(as_of: str, *, window: int = DEFAULT_WINDOW, db_path: Path = DB_PATH) -> Dict[str, Any]:
    dates = trade_dates(db_path, as_of=as_of, window=window)
    window_dates = [day for day in dates if day <= as_of][-window:]
    events: List[Dict[str, Any]] = []
    seats: List[Dict[str, Any]] = []
    for day in window_dates:
        day_events = (load_events(day) or {}).get("events") or []
        day_seats = (load_seats(day) or {}).get("seats") or []
        events.extend(day_events)
        seats.extend(day_seats)

    codes = sorted({item["code"] for item in events})
    prices = price_map(db_path, codes, window_dates)
    labels = compute_labels(events, window_dates, prices, as_of=as_of)
    stats = aggregate_seats(seats, labels)
    label_ready = sum(1 for value in labels.values() if value.get("next_open_premium") is not None)
    buy_seats = [item for item in seats if item.get("side") == "buy"]

    leaderboard = [item for item in stats.values() if item["samples"] >= MIN_SAMPLES]
    leaderboard.sort(key=lambda item: (item["mean_premium"], item["samples"]), reverse=True)

    return {
        "as_of": as_of,
        "window": len(window_dates),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "coverage": {
            "events": len(events),
            "seats": len(seats),
            "buy_seats": len(buy_seats),
            "label_ready": label_ready,
        },
        "leaderboard": leaderboard,
        "today": today_rows(as_of, events, seats, stats),
        "limitations": [
            "龙虎榜盘后披露，只能用于次日及以后；本报告不含当日盘中建议",
            "席位=营业部席位名，同一游资可能使用多个席位，同一席位也可能被多方使用",
            "机构席位为按名称关键词识别（机构专用/基金/社保/保险等），不等于主动加减仓",
            "席位分是自定义启发式排序（胜率 50% + 平均溢价 30% + 样本充足度 20%），不是收益预测",
        ],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜席位统计（观察层）")
    parser.add_argument("--as-of", default=None, help="截止交易日（默认最新行情日）")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW, help="回看交易日数，默认 30")
    parser.add_argument("--db", default=str(DB_PATH))
    args = parser.parse_args(argv)

    as_of = args.as_of
    if not as_of:
        dates = trade_dates(Path(args.db), as_of=date.today().isoformat(), window=1)
        as_of = dates[-1] if dates else date.today().isoformat()
    payload = build(as_of, window=args.window, db_path=Path(args.db))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = as_of.replace("-", "")
    json_path = OUTPUT_DIR / f"seat_stats_{stamp}.json"
    md_path = OUTPUT_DIR / f"seat_stats_{stamp}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    coverage = payload["coverage"]
    print(
        f"[lhb_stats] as_of={as_of} window={payload['window']} events={coverage['events']} "
        f"buy_seats={coverage['buy_seats']} label_ready={coverage['label_ready']} "
        f"leaderboard={len(payload['leaderboard'])} today_rows={len(payload['today'])} -> {md_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
