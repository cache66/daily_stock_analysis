#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜情形分类（观察层）。

把每个「上榜日」的事件按 **位置 + 资金方向 + 席位性质** 分成若干情形，用于观察
哪一类情形后续有延续性。这里不产出买卖建议，只回答「这类情况历史上后面怎么走」。

情形口径（与人工盯盘口径对齐）：
- ``p1_capitulation_buy``   连续跌停/暴跌中仍净买入（跌里有资金接；002086 型）
- ``p1b_capitulation_sell`` 连续跌停/暴跌中净卖出（接盘被埋 / 出货；002343 型）
- ``p2_trend_repeat``       强趋势中的反复参与（高位回踩、来回做 T；冰山冷热型）
- ``p3_oversold_rebound``   超跌后当日反抽（需次日企稳才算成立；襄阳轴承型）
- ``p4_hugging_up``         抱团向上（连板 / 高位强势；北纬科技型）
- ``p5_low_no_gain``        低位没涨过就深跌（纯抄底盘，次日容易被卖；阿石创型）
- ``p6_other``              其它

席位性质只做标注，不参与排序：
- 散户主导：东方财富系（含拉萨各营业部）买入金额占比高；
- 疑似通道/量化：窗口内出现次数 ≥ ``MEGA_SAMPLE_MIN`` 的席位（推断，非结论）；
- 机构专用。

用法：
    python scripts/lhb_patterns.py --date 2026-11-20
    python scripts/lhb_patterns.py --date 2026-11-20 --window 15 --watch 002086,002343
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "data" / "cache" / "lhb"
OUT_DIR = ROOT / "data" / "strategy_review" / "lhb"
DB_PATH = ROOT / "data" / "stock_analysis.db"

DEFAULT_WINDOW = 12
LOOKBACK = 130
HISTORY_MIN = 60

# 跌幅/涨幅阈值（位置口径）
OVERSOLD_R5 = -0.15          # 近 5 日跌幅达到 15% → 超跌分支
LIMIT_DOWN_MIN_10 = 2        # 近 10 日跌停次数
CAPITULATION_TODAY = -0.04   # 当日仍在下杀
REBOUND_TODAY = 0.03         # 当日已经反抽
HUG_DD120 = -0.15            # 距 120 日高点回撤
HUG_R20 = 0.20               # 近 20 日涨幅
HUG_LIMIT_UP_MIN = 3         # 近 10 日涨停次数
TREND_R60 = 0.25             # 近 60 日涨幅 → 强趋势
LOW_R60 = -0.15              # 近 60 日跌幅 → 低位
LOW_UP120 = 0.30             # 距 120 日低点涨幅（低于它算"没涨过"）

MEGA_SAMPLE_MIN = 30         # 窗口内出现次数达到该值 → 疑似通道/量化
RETAIL_SHARE_WARN = 0.40     # 东方财富系买入占比警戒线
NET_BUY_EPS = 0.0            # 净买方向判定（元）

PATTERN_LABELS = {
    "p1_capitulation_buy": "跌停/暴跌中净买入（观察是否企稳）",
    "p1b_capitulation_sell": "跌停/暴跌中净卖出（被埋/出货）",
    "p2_trend_repeat": "强趋势中反复参与（来回做）",
    "p3_oversold_rebound": "超跌后反抽（需次日确认）",
    "p4_hugging_up": "抱团向上（高位强势）",
    "p5_low_no_gain": "低位区首次异动（抄底盘/首板）",
    "p6_other": "其它",
}

PATTERN_WATCH = {
    "p1_capitulation_buy": "次日是否收红且不破当日低点；净买能否延续",
    "p1b_capitulation_sell": "多数是接盘被埋，只在净买转正后才重新观察",
    "p2_trend_repeat": "次日资金是否继续净买；是否只是同日来回 T",
    "p3_oversold_rebound": "次日能否接力（不炸板/不翻绿），否则视为失败反抽",
    "p4_hugging_up": "是否高位放量换手；净买转负即为分歧信号",
    "p5_low_no_gain": "只登记不参与：抄底盘次日多被卖，低位首板另需看是否放量接力",
    "p6_other": "无明确形态，只登记",
}

DEFAULT_WATCH = ["002086", "002343", "000678", "000530", "300706", "002148"]


def _limit_pct(code: str) -> float:
    """涨跌停判定阈值（创业/科创 20cm，其余 10cm；ST 5cm 不单独处理）。"""
    code = str(code)
    if code.startswith(("300", "301", "688", "689")):
        return 19.5
    return 9.5


def _is_retail(agency: str) -> bool:
    """东方财富系（含拉萨各营业部）= 网上开户散户席位。"""
    return "东方财富" in agency or "西藏东方财富" in agency


def _is_institution(agency: str) -> bool:
    return "机构专用" in agency


def load_series(con: sqlite3.Connection, codes: List[str]) -> Dict[str, List[Tuple[str, float, float]]]:
    """{code: [(date, close, pct_chg), ...]} 升序。"""
    out: Dict[str, List[Tuple[str, float, float]]] = {}
    sql = (
        "SELECT date, close, pct_chg FROM stock_daily "
        "WHERE code = ? ORDER BY date DESC LIMIT ?"
    )
    for code in codes:
        rows = con.execute(sql, (code, LOOKBACK)).fetchall()
        series = [
            (str(d)[:10], float(c), float(p or 0.0))
            for d, c, p in reversed(rows)
            if c is not None
        ]
        out[code] = series
    return out


def load_day(prefix: str, day: str, key: str) -> List[Dict[str, Any]]:
    path = CACHE_DIR / f"{prefix}_{day.replace('-', '')}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    rows = payload.get(key) if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def trade_dates(con: sqlite3.Connection, as_of: str, window: int) -> List[str]:
    rows = con.execute(
        "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
        (as_of, window + 6),
    ).fetchall()
    return [str(r[0])[:10] for r in reversed(rows)]


def build_context(
    series: List[Tuple[str, float, float]], close: float, pct: float, code: str
) -> Dict[str, Any]:
    """以事件日 close/pct 补齐当日，计算位置类指标。"""
    closes = [row[1] for row in series]
    pcts = [row[2] for row in series]
    if closes and abs(closes[-1] - close) > 1e-9:
        # 事件日尚未入 stock_daily：用事件自带 close/pct 补齐
        closes = closes + [close]
        pcts = pcts + [pct]

    def _ret(n: int) -> Optional[float]:
        if len(closes) <= n or closes[-1 - n] in (0, None):
            return None
        return closes[-1] / closes[-1 - n] - 1.0

    window120 = closes[-LOOKBACK:]
    high = max(window120) if window120 else None
    low = min(window120) if window120 else None
    last10 = list(zip(closes[-10:], pcts[-10:]))
    limit_pct = _limit_pct(code)
    return {
        "ret5": _ret(5),
        "ret20": _ret(20),
        "ret60": _ret(60),
        "dd120": (close / high - 1.0) if high else None,
        "up120": (close / low - 1.0) if low else None,
        "limit_up_10": sum(1 for _c, p in last10 if p >= limit_pct),
        "limit_down_10": sum(1 for _c, p in last10 if p <= -limit_pct),
        "bars": len(closes),
    }


def classify(code: str, close: float, pct: float, ctx: Dict[str, Any], net_buy: Optional[float]) -> str:
    up_limit = ctx.get("limit_up_10", 0)
    down_limit = ctx.get("limit_down_10", 0)
    r5 = ctx.get("ret5")
    r20 = ctx.get("ret20")
    r60 = ctx.get("ret60")
    dd = ctx.get("dd120")
    up = ctx.get("up120")
    net = net_buy or 0.0

    # 超跌分支优先：近 5 日暴跌或连续跌停
    oversold = (r5 is not None and r5 <= OVERSOLD_R5) or down_limit >= LIMIT_DOWN_MIN_10
    if oversold:
        if pct >= REBOUND_TODAY:
            return "p3_oversold_rebound"
        if pct <= CAPITULATION_TODAY:
            return "p1_capitulation_buy" if net > NET_BUY_EPS else "p1b_capitulation_sell"
        return "p1_capitulation_buy" if net > NET_BUY_EPS else "p1b_capitulation_sell"

    # 高位强势区：再区分「单边抱团」和「涨停跌停都有的来回做」
    strong = (dd is not None and dd >= HUG_DD120 and r20 is not None and r20 >= HUG_R20) or (
        up_limit >= HUG_LIMIT_UP_MIN and (dd is None or dd >= -0.20)
    )
    if strong:
        if down_limit >= 1 and up_limit >= 1:
            return "p2_trend_repeat"
        return "p4_hugging_up"

    # 强趋势中的反复参与
    if r60 is not None and r60 >= TREND_R60:
        return "p2_trend_repeat"

    # 低位没涨过就跌：纯抄底盘
    if r60 is not None and r60 <= LOW_R60 and (up is None or up <= LOW_UP120):
        return "p5_low_no_gain"

    return "p6_other"


def seat_profile(
    rows: List[Dict[str, Any]], sample_counts: Dict[str, int]
) -> Dict[str, Any]:
    buys = [r for r in rows if r.get("side") == "buy"]
    total = sum(float(r.get("buy") or 0) for r in buys)
    retail = sum(float(r.get("buy") or 0) for r in buys if _is_retail(str(r.get("agency") or "")))
    institute = any(_is_institution(str(r.get("agency") or "")) for r in buys)
    mega = [r for r in buys if sample_counts.get(str(r.get("agency") or ""), 0) >= MEGA_SAMPLE_MIN]
    top = max(buys, key=lambda r: float(r.get("buy") or 0), default=None)
    return {
        "retail_share": (retail / total) if total else None,
        "institution": institute,
        "has_mega_seat": bool(mega),
        "top_agency": (top or {}).get("agency"),
        "seat_count": len(buys),
    }


def _pct(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:+.{digits}f}%"


def _wan(value: Optional[float]) -> str:
    return "—" if value is None else f"{float(value) / 1e4:+.0f}"


def build(as_of: str, *, window: int = DEFAULT_WINDOW, watch: Optional[List[str]] = None) -> Dict[str, Any]:
    watch = list(watch or DEFAULT_WATCH)
    con = sqlite3.connect(str(DB_PATH))
    try:
        dates = trade_dates(con, as_of, window)
        # 当日行情可能还没入 stock_daily（盘后先有龙虎榜），事件自身带 close/pct，补进日期轴
        if as_of not in dates and (not dates or as_of > dates[-1]):
            dates = dates + [as_of]
        dates = dates[-window:]
        events: List[Dict[str, Any]] = []
        seats: List[Dict[str, Any]] = []
        for day in dates:
            events.extend(load_day("events", day, "events"))
            seats.extend(load_day("seats", day, "seats"))

        codes = sorted({str(e.get("code")) for e in events} | set(watch))
        series = load_series(con, codes)

        sample_counts: Dict[str, int] = {}
        for row in seats:
            if row.get("side") != "buy":
                continue
            agency = str(row.get("agency") or "")
            sample_counts[agency] = sample_counts.get(agency, 0) + 1

        seats_by_event: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for row in seats:
            seats_by_event.setdefault((str(row.get("date")), str(row.get("code"))), []).append(row)

        # 可转债（11x/12x/13x）不是股票，不参与位置与情形判定
        events = [e for e in events if not str(e.get("code") or "").startswith(("11", "12", "13"))]

        # 同一只票可能因多个上榜原因重复出现，按 (date, code) 去重，保留净买额最大的一条
        deduped: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for event in events:
            key = (str(event.get("date")), str(event.get("code")))
            current = deduped.get(key)
            if current is None or abs(float(event.get("net_buy") or 0)) > abs(float(current.get("net_buy") or 0)):
                deduped[key] = event
        events = list(deduped.values())

        # 事件 → 情形 + 席位画像
        enriched: List[Dict[str, Any]] = []
        for event in events:
            code = str(event.get("code"))
            day = str(event.get("date"))
            close = event.get("close")
            pct = event.get("change_pct")
            if close is None or pct is None:
                continue
            ctx = build_context(series.get(code, []), float(close), float(pct) / 100.0, code)
            bucket = classify(code, float(close), float(pct) / 100.0, ctx, event.get("net_buy"))
            profile = seat_profile(seats_by_event.get((day, code), []), sample_counts)
            enriched.append(
                {
                    "date": day,
                    "code": code,
                    "name": event.get("name"),
                    "pattern": bucket,
                    "pattern_label": PATTERN_LABELS[bucket],
                    "watch": PATTERN_WATCH[bucket],
                    "change_pct": pct,
                    "net_buy": event.get("net_buy"),
                    "turnover": event.get("turnover"),
                    "reason": event.get("reason"),
                    "context": {
                        "ret5": ctx.get("ret5"),
                        "ret20": ctx.get("ret20"),
                        "ret60": ctx.get("ret60"),
                        "dd120": ctx.get("dd120"),
                        "up120": ctx.get("up120"),
                        "limit_up_10": ctx.get("limit_up_10"),
                        "limit_down_10": ctx.get("limit_down_10"),
                        "bars": ctx.get("bars"),
                    },
                    "seats": profile,
                    "post_1d": event.get("post_1d"),
                    "post_5d": event.get("post_5d"),
                }
            )

        today_rows = [row for row in enriched if row["date"] == as_of]
        others = [row for row in enriched if row["date"] != as_of]

        # 分桶前向统计（用东财自带的上榜后 1 日涨幅，作为粗粒度验证）
        forward: Dict[str, Dict[str, Any]] = {}
        for bucket in PATTERN_LABELS:
            vals = [
                float(r["post_1d"])
                for r in others
                if r["pattern"] == bucket and r.get("post_1d") is not None
            ]
            if not vals:
                forward[bucket] = {"n": 0}
                continue
            vals_sorted = sorted(vals)
            forward[bucket] = {
                "n": len(vals),
                "mean_post_1d": sum(vals) / len(vals),
                "median_post_1d": vals_sorted[len(vals_sorted) // 2],
                "positive_rate": sum(1 for v in vals if v > 0) / len(vals),
            }

        # 案例跟踪（用户点名观察的个股，按日给出情形与资金方向）
        watch_rows: List[Dict[str, Any]] = []
        for code in watch:
            items = [r for r in enriched if r["code"] == code]
            items.sort(key=lambda r: r["date"])
            watch_rows.append({"code": code, "name": (items[-1]["name"] if items else None), "items": items[-6:]})

        return {
            "as_of": as_of,
            "window": window,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "counts": {
                "dates": len(dates),
                "events": len(events),
                "unique_codes_today": len({r["code"] for r in enriched if r["date"] == as_of}),
                "buy_seats": sum(1 for r in seats if r.get("side") == "buy"),
            },
            "buckets": {b: {"label": PATTERN_LABELS[b], "watch": PATTERN_WATCH[b]} for b in PATTERN_LABELS},
            "forward": forward,
            "today": sorted(today_rows, key=lambda r: (r["pattern"], -(r.get("net_buy") or 0))),
            "watch": watch_rows,
            "limitations": [
                "post_1d 用东财「上榜后1日」字段（百分比），与本地计算的次日开盘溢价口径不同，只用于分桶粗筛",
                "席位性质为推断：东方财富系≈散户、窗口内高频出现≈通道/量化，不构成身份结论",
                "样本天数少（默认 12 日），分桶统计只作观察，不足以支持策略升级",
            ],
        }
    finally:
        con.close()


def render_markdown(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# 龙虎榜情形分类（{payload['as_of']}）")
    lines.append("")
    counts = payload["counts"]
    lines.append(
        f"窗口：{counts['dates']} 个交易日；事件 {counts['events']} 条、买入席位 {counts['buy_seats']} 行。"
    )
    lines.append("")
    lines.append("> 观察层：按「位置 + 资金方向 + 席位性质」分情形，**不给买卖建议**。")
    lines.append("")

    lines.append("## 分情形前向表现（窗口内，东财「上榜后1日」）")
    lines.append("")
    lines.append("| 情形 | 样本 | 平均 | 中位 | 为正比例 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for bucket, label in PATTERN_LABELS.items():
        stat = payload["forward"].get(bucket) or {}
        n = stat.get("n") or 0
        if not n:
            lines.append(f"| {label} | 0 | — | — | — |")
            continue
        lines.append(
            f"| {label} | {n} | {stat['mean_post_1d']:+.2f}% | "
            f"{stat['median_post_1d']:+.2f}% | {stat['positive_rate'] * 100:.1f}% |"
        )
    lines.append("")

    lines.append(f"## 当日上榜分情形（{payload['as_of']}）")
    lines.append("")
    for bucket, label in PATTERN_LABELS.items():
        rows = [r for r in payload["today"] if r["pattern"] == bucket]
        if not rows:
            continue
        lines.append(f"### {label}（{len(rows)}）")
        lines.append("")
        lines.append("| 代码 | 名称 | 涨跌 | 净买(万) | 换手 | r5 | r60 | 距高 | 东方财富占比 | 通道席位 |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
        for row in rows:
            ctx = row["context"]
            seats = row["seats"]
            lines.append(
                "| {code} | {name} | {pct} | {net} | {to:.1f}% | {r5} | {r60} | {dd} | {retail} | {mega} |".format(
                    code=row["code"],
                    name=row.get("name") or "",
                    pct=f"{row['change_pct']:+.2f}%",
                    net=_wan(row.get("net_buy")),
                    to=float(row.get("turnover") or 0),
                    r5=_pct(ctx.get("ret5"), 1),
                    r60=_pct(ctx.get("ret60"), 1),
                    dd=_pct(ctx.get("dd120"), 1),
                    retail=_pct(seats.get("retail_share"), 0),
                    mega="是" if seats.get("has_mega_seat") else "—",
                )
            )
        lines.append("")
        lines.append(f"观察点：{PATTERN_WATCH[bucket]}")
        lines.append("")

    lines.append("## 案例跟踪")
    lines.append("")
    for item in payload["watch"]:
        if not item["items"]:
            lines.append(f"- {item['code']} {item.get('name') or ''}：窗口内未上榜")
            continue
        lines.append(f"### {item['code']} {item.get('name') or ''}")
        lines.append("")
        lines.append("| 日期 | 情形 | 涨跌 | 净买(万) | 上榜后1日 |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
        for row in item["items"]:
            post = row.get("post_1d")
            lines.append(
                f"| {row['date']} | {row['pattern_label']} | {row['change_pct']:+.2f}% | "
                f"{_wan(row.get('net_buy'))} | {'—' if post is None else f'{post:+.2f}%'} |"
            )
        lines.append("")

    lines.append("## 限制")
    lines.append("")
    for text in payload["limitations"]:
        lines.append(f"- {text}")
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜情形分类（观察层）")
    parser.add_argument("--date", required=True, help="观察日 YYYY-MM-DD")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    parser.add_argument("--watch", default="", help="逗号分隔的案例代码，默认内置 6 个")
    args = parser.parse_args(argv)

    watch = [c.strip() for c in args.watch.split(",") if c.strip()] or None
    payload = build(args.date, window=args.window, watch=watch)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = args.date.replace("-", "")
    json_path = OUT_DIR / f"patterns_{stamp}.json"
    md_path = OUT_DIR / f"patterns_{stamp}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    print(f"[lhb-patterns] {args.date}: events={payload['counts']['events']} today={len(payload['today'])} -> {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
