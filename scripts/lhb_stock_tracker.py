#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜「常客」历史跟踪：把同一只票的历次上榜串成时间线。

回答两个问题：
1. 最近哪些票**反复上榜**（说明一直有资金在里面折腾）；
2. 这些票**每次上榜之后走得怎么样**（净买之后 vs 净卖之后），判断资金是在做还是在出。

数据：``data/cache/lhb/history/lhb_events_*.csv``（`backfill_lhb_history.py` 回补的
长历史）+ 按日缓存兜底，前向收益用 ``stock_daily`` 计算（T+1 开盘进场口径）。

用法：
    python scripts/lhb_stock_tracker.py --date 2026-11-20
    python scripts/lhb_stock_tracker.py --date 2026-11-20 --window 60 --min-appear 3
    python scripts/lhb_stock_tracker.py --date 2026-11-20 --code 002343
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "data" / "cache" / "lhb"
HISTORY_DIR = CACHE_DIR / "history"
OUT_DIR = ROOT / "data" / "strategy_review" / "lhb"
DB_PATH = ROOT / "data" / "stock_analysis.db"

DEFAULT_WINDOW = 60
DEFAULT_MIN_APPEAR = 5
DEFAULT_MIN_NET = 10_000_000
MIN_BARS = 60
TIMELINE_ROWS = 6
TOP_STOCKS = 8
MAX_TABLE_ROWS = 40
EXCLUDE_PREFIXES = ("688", "689", "4", "8", "920", "11", "12", "13")


def load_events(day: str, window: int) -> pd.DataFrame:
    """窗口内事件（优先用长历史 CSV，缺失日用按日缓存补）。"""
    frames: List[pd.DataFrame] = []
    for path in sorted(HISTORY_DIR.glob("lhb_events_*.csv")):
        frames.append(pd.read_csv(path, dtype={"code": str}))
    for path in sorted(CACHE_DIR.glob("events_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows = payload.get("events") or []
        if rows:
            frames.append(pd.DataFrame(rows))
    if not frames:
        raise SystemExit("缺少龙虎榜事件数据：先跑 backfill_lhb_history.py 或 sync_lhb.py")

    events = pd.concat(frames, ignore_index=True)
    events["date"] = events["date"].astype(str).str[:10]
    events["code"] = events["code"].astype(str).str.zfill(6)
    events = events[~events["code"].str.startswith(EXCLUDE_PREFIXES)]
    names = events["name"].astype(str).str.upper().str.replace(" ", "", regex=False)
    events = events[~(names.str.contains("ST") | names.str.endswith("退"))]
    events = events[events["date"] <= day]
    events["abs_net"] = events["net_buy"].abs()
    events = (
        events.sort_values("abs_net", ascending=False)
        .drop_duplicates(subset=["date", "code"], keep="first")
        .drop(columns=["abs_net"])
    )

    dates = sorted(events["date"].unique())
    keep = set(dates[-window:])
    return events[events["date"].isin(keep)].reset_index(drop=True)


def appearance_counts(day: str, window: int = DEFAULT_WINDOW) -> Dict[str, int]:
    """近 window 个上榜日内每只票的上榜次数（含当日），供每日复盘做「常客」联动。"""
    events = load_events(day, window)
    if events.empty:
        return {}
    return {str(code): int(count) for code, count in events.groupby("code").size().items()}


def load_prices(codes: List[str], day: str, lookback_days: int = 400) -> pd.DataFrame:
    """只取需要的股票 + 足够长的窗口（不能对按 code 排序的结果做 tail，否则会丢掉大半股票）。"""
    if not codes:
        return pd.DataFrame(columns=["date", "code", "open", "close", "pct_chg"])
    placeholders = ",".join("?" for _ in codes)
    start = (pd.Timestamp(day) - pd.Timedelta(days=int(lookback_days * 1.8))).strftime("%Y-%m-%d")
    con = sqlite3.connect(str(DB_PATH))
    try:
        frame = pd.read_sql_query(
            f"SELECT date, code, open, close, pct_chg FROM stock_daily "
            f"WHERE date >= ? AND date <= ? AND code IN ({placeholders}) ORDER BY code, date",
            con,
            params=(start, day, *codes),
        )
    finally:
        con.close()
    if frame.empty:
        return frame
    frame["date"] = frame["date"].astype(str).str[:10]
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    return add_features(frame)


def add_features(frame: pd.DataFrame) -> pd.DataFrame:
    """与回测一致的前向/位置口径：entry=T+1 开盘。"""
    frame = frame.dropna(subset=["close", "open"]).sort_values(["code", "date"]).reset_index(drop=True)
    grouped = frame.groupby("code", sort=False)
    close = frame["close"]
    for horizon in (5, 20, 60):
        frame[f"ret{horizon}"] = close / grouped["close"].shift(horizon) - 1.0
    frame["bars"] = grouped.cumcount() + 1
    frame["hi120"] = grouped["close"].transform(lambda s: s.rolling(120, min_periods=40).max())
    frame["dd120"] = close / frame["hi120"] - 1.0
    limit = frame["code"].str.startswith(("300", "301")).map({True: 19.5, False: 9.5})
    frame["dn_flag"] = (frame["pct_chg"] <= -limit).astype(int)
    frame["dn10"] = frame.groupby("code", sort=False)["dn_flag"].transform(
        lambda s: s.rolling(10, min_periods=1).sum()
    )
    frame["next_open"] = grouped["open"].shift(-1)
    frame["next_close"] = grouped["close"].shift(-1)
    frame["close_t3"] = grouped["close"].shift(-3)
    frame["gap"] = frame["next_open"] / close - 1.0
    frame["r1"] = frame["next_close"] / frame["next_open"] - 1.0
    frame["r3"] = frame["close_t3"] / frame["next_open"] - 1.0
    frame[["gap", "r1", "r3"]] = frame[["gap", "r1", "r3"]].replace(
        [float("inf"), -float("inf")], float("nan")
    )
    return frame


def tag_event(row: Any, min_net: float) -> str:
    """事件级分档（无席位数据时的口径，和每日复盘的「有钱/在撤」一致）。"""
    net = float(row.net_buy or 0.0)
    dd = row.dd120
    r5 = row.ret5
    dn10 = int(row.dn10 or 0)
    # 位置只按「距 120 日高」判，避免刚跌下来但 20 日还涨的票被误标成高位
    high = dd is not None and not pd.isna(dd) and dd >= -0.10
    deep = dd is None or pd.isna(dd) or dd < -0.10
    if dn10 >= 2 and (r5 is None or pd.isna(r5) or r5 <= -0.10) and net >= min_net and deep:
        return "跌停后接"
    if net >= min_net:
        return "高位净买" if high else "净买"
    if net <= -min_net:
        return "净卖"
    return "小额"


def _pct(value: Optional[float], digits: int = 1) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    return f"{value * 100:+.{digits}f}%"


def _wan(value: Optional[float]) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    return f"{float(value) / 1e4:+.0f}"


def _stat(series: pd.Series) -> Optional[float]:
    valid = series.dropna()
    return float(valid.mean()) if not valid.empty else None


def build(day: str, *, window: int = DEFAULT_WINDOW, min_appear: int = DEFAULT_MIN_APPEAR,
          min_net: float = DEFAULT_MIN_NET, codes: Optional[List[str]] = None) -> Dict[str, Any]:
    events = load_events(day, window)
    if codes:
        events = events[events["code"].isin(codes)]
    if events.empty:
        return {"as_of": day, "window": window, "stocks": [], "counts": {"events": 0, "codes": 0}}

    prices = load_prices(sorted(events["code"].unique()), day)
    merged = events.merge(
        prices[
            [
                "date", "code", "ret5", "ret20", "ret60", "dd120", "dn10", "bars",
                "gap", "r1", "r3",
            ]
        ],
        on=["date", "code"],
        how="left",
    )
    merged = merged[merged["bars"].fillna(0) >= MIN_BARS] if not merged.empty else merged
    merged["tag"] = merged.apply(lambda row: tag_event(row, min_net), axis=1)

    stocks: List[Dict[str, Any]] = []
    for code, group in merged.groupby("code"):
        group = group.sort_values("date")
        buys = group[group["net_buy"] >= min_net]
        sells = group[group["net_buy"] <= -min_net]
        latest = group.iloc[-1]
        stocks.append(
            {
                "code": code,
                "name": str(latest.get("name") or ""),
                "appearances": int(len(group)),
                "buy_days": int(len(buys)),
                "sell_days": int(len(sells)),
                "last_date": str(latest.get("date")),
                "last_tag": str(latest.get("tag")),
                "net_sum": float(group["net_buy"].fillna(0).sum()),
                "dd120": None if pd.isna(latest.get("dd120")) else float(latest["dd120"]),
                "buy_next_mean": _stat(buys["r1"]),
                "sell_next_mean": _stat(sells["r1"]),
                "buy_r3_mean": _stat(buys["r3"]),
                "sell_r3_mean": _stat(sells["r3"]),
                "timeline": [
                    {
                        "date": str(row.date),
                        "change_pct": None if pd.isna(row.change_pct) else float(row.change_pct),
                        "net_buy": None if pd.isna(row.net_buy) else float(row.net_buy),
                        "dd120": None if pd.isna(row.dd120) else float(row.dd120),
                        "r5": None if pd.isna(row.ret5) else float(row.ret5),
                        "dn10": None if pd.isna(row.dn10) else int(row.dn10),
                        "tag": str(row.tag),
                        "gap": None if pd.isna(row.gap) else float(row.gap),
                        "r1": None if pd.isna(row.r1) else float(row.r1),
                        "r3": None if pd.isna(row.r3) else float(row.r3),
                    }
                    for row in group.itertuples(index=False)
                ],
            }
        )

    stocks.sort(key=lambda item: (-item["appearances"], -abs(item["net_sum"])))
    regulars = [item for item in stocks if item["appearances"] >= min_appear]
    return {
        "as_of": day,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": window,
        "min_appear": min_appear,
        "min_net": min_net,
        "counts": {"events": int(len(merged)), "codes": int(len(stocks)), "regulars": len(regulars)},
        "stocks": stocks,
        "regulars": [item["code"] for item in regulars],
    }


def render(payload: Dict[str, Any]) -> str:
    counts = payload["counts"]
    lines: List[str] = []
    lines.append(f"# 龙虎榜常客跟踪（截至 {payload['as_of']}，近 {payload['window']} 个上榜日）")
    lines.append("")
    lines.append(
        f"事件 {counts['events']} 条 / {counts['codes']} 只；"
        f"上榜 ≥{payload['min_appear']} 次的「常客」{counts['regulars']} 只。"
    )
    lines.append("")
    lines.append(
        f"> 口径：净买/净卖门槛 {payload['min_net'] / 1e4:.0f} 万；前向收益 = T+1 开盘进、"
        "`次日` 到 T+1 收盘、`T+3` 到 T+3 收盘；无席位数据，分档只用位置 + 净买方向。"
    )
    lines.append("")

    by_code = {item["code"]: item for item in payload["stocks"]}
    regulars = [by_code[code] for code in payload["regulars"]]
    regulars.sort(key=lambda item: (-item["appearances"], item["buy_next_mean"] or -9))

    lines.append(f"## 一、常客榜（上榜 ≥{payload['min_appear']} 次）")
    lines.append("")
    if not regulars:
        lines.append("窗口内没有反复上榜的票。")
        lines.append("")
    else:
        lines.append("| 代码 | 名称 | 上榜 | 净买/净卖 | 累计净买(万) | 最近 | 最近分档 | 距前高 | 净买后次日 | 净卖后次日 | 净买后T+3 |")
        lines.append("| --- | --- | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: | ---: |")
        for item in regulars[:MAX_TABLE_ROWS]:
            lines.append(
                "| {code} | {name} | {n} | {b}/{s} | {net} | {last} | {tag} | {dd} | {bn} | {sn} | {b3} |".format(
                    code=item["code"],
                    name=item["name"][:6],
                    n=item["appearances"],
                    b=item["buy_days"],
                    s=item["sell_days"],
                    net=_wan(item["net_sum"]),
                    last=item["last_date"][5:],
                    tag=item["last_tag"],
                    dd=_pct(item["dd120"], 0),
                    bn=_pct(item["buy_next_mean"]),
                    sn=_pct(item["sell_next_mean"]),
                    b3=_pct(item["buy_r3_mean"]),
                )
            )
        if len(regulars) > MAX_TABLE_ROWS:
            lines.append("")
            lines.append(f"> 只列前 {MAX_TABLE_ROWS} 只（按上榜次数排序），完整名单见同名 JSON。")
        lines.append("")
        lines.append(
            "> 读法：**净买后次日 > 净卖后次日** 说明这只票的资金方向有区分度；"
            "两者都明显为负说明上榜本身没有利用价值（只是短线博弈的噪音）。"
        )
        lines.append("")

    focus = [by_code[code] for code in payload["regulars"]][:TOP_STOCKS] or payload["stocks"][:TOP_STOCKS]
    lines.append("## 二、逐票时间线")
    lines.append("")
    for item in focus:
        lines.append(f"### {item['code']} {item['name']}（上榜 {item['appearances']} 次，累计净买 {_wan(item['net_sum'])} 万）")
        lines.append("")
        lines.append("| 日期 | 涨跌 | 净买(万) | 距前高 | 5日 | 10日跌停 | 分档 | 次日 | T+3 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |")
        for row in item["timeline"][-TIMELINE_ROWS:]:
            lines.append(
                "| {date} | {pct} | {net} | {dd} | {r5} | {dn} | {tag} | {r1} | {r3} |".format(
                    date=str(row["date"])[5:],
                    pct=_pct((row["change_pct"] or 0) / 100.0, 2),
                    net=_wan(row["net_buy"]),
                    dd=_pct(row["dd120"], 0),
                    r5=_pct(row["r5"], 0),
                    dn=row["dn10"] if row["dn10"] is not None else "—",
                    tag=row["tag"],
                    r1=_pct(row["r1"]),
                    r3=_pct(row["r3"]),
                )
            )
        lines.append("")

    lines.append("## 三、怎么用")
    lines.append("")
    lines.append("- **反复上榜 + 净买后走得好**：说明这批资金确实在做这只票，可以放进观察池；")
    lines.append("- **反复上榜 + 净买后也亏**：说明是短线资金在互相接替（做 T），别当趋势票；")
    lines.append("- **净卖日多过净买日**：资金在逐步撤，除了「跌停后接」那种，其它不用看；")
    lines.append("- 时间线里的 `分档` 只是事件级口径（没有席位），要看席位细节还是回到当天的 `daily_<date>.md`。")
    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜常客历史跟踪")
    parser.add_argument("--date", required=True)
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW, help="回看的上榜日天数")
    parser.add_argument("--min-appear", type=int, default=DEFAULT_MIN_APPEAR)
    parser.add_argument("--min-net", type=float, default=DEFAULT_MIN_NET)
    parser.add_argument("--code", default="", help="只看某只票（逗号分隔）")
    args = parser.parse_args(argv)

    codes = [c.strip() for c in args.code.split(",") if c.strip()] or None
    payload = build(
        args.date, window=args.window, min_appear=args.min_appear, min_net=args.min_net, codes=codes
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = args.date.replace("-", "")
    suffix = f"_{'_'.join(codes)}" if codes else ""
    (OUT_DIR / f"tracker_{stamp}{suffix}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / f"tracker_{stamp}{suffix}.md").write_text(render(payload), encoding="utf-8")
    print(
        f"[lhb-tracker] {args.date}: 窗口 {payload['window']} 日 / 事件 {payload['counts']['events']} 条"
        f" / 常客 {payload['counts']['regulars']} 只 -> {OUT_DIR / f'tracker_{stamp}{suffix}.md'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
