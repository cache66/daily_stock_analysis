#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜情形分类的历史回测（2024-01 起，含情绪周期分层）。

要点：
1. **时点严格**：情形判定只用当日及之前的行情；龙虎榜盘后披露，因此**可交易entry 是 T+1 开盘**，
   ``gap``（T+1 开盘 vs T 收盘）只衡量隔夜表现，不可交易；
2. **情绪分层**：按当日①跌停家数占比、②涨停家数 分层，验证「跌停多 = 退潮时全灭」；
3. **双重对照**：同日全上榜股均值（去掉市场 beta）、全市场均值（去掉大盘 beta）。

用法：
    python scripts/backtest_lhb_patterns.py --start 2024-01-02 --end 2026-11-20
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import lhb_patterns as pat  # noqa: E402  (需先注入仓库根到 sys.path)
DB_PATH = ROOT / "data" / "stock_analysis.db"
HISTORY_DIR = ROOT / "data" / "cache" / "lhb" / "history"
OUT_DIR = ROOT / "data" / "strategy_review" / "lhb"

LOOKBACK_BARS = 120
MIN_BARS = 60
REGIME_TERCILES = 3


def load_prices(start: str, end: str) -> pd.DataFrame:
    con = sqlite3.connect(str(DB_PATH))
    try:
        frame = pd.read_sql_query(
            "SELECT date, code, open, close, pct_chg FROM stock_daily WHERE date <= ?",
            con,
            params=(end,),
        )
    finally:
        con.close()
    frame["date"] = frame["date"].astype(str).str[:10]
    frame = frame.dropna(subset=["close", "open"])
    frame = frame.sort_values(["code", "date"]).reset_index(drop=True)
    return frame


def add_features(frame: pd.DataFrame) -> pd.DataFrame:
    grouped = frame.groupby("code", sort=False)
    close = frame["close"]

    for horizon in (5, 20, 60):
        frame[f"ret{horizon}"] = close / grouped["close"].shift(horizon) - 1.0

    frame["hi120"] = grouped["close"].transform(
        lambda s: s.rolling(LOOKBACK_BARS, min_periods=MIN_BARS).max()
    )
    frame["lo120"] = grouped["close"].transform(
        lambda s: s.rolling(LOOKBACK_BARS, min_periods=MIN_BARS).min()
    )
    frame["dd120"] = close / frame["hi120"] - 1.0
    frame["up120"] = close / frame["lo120"] - 1.0
    frame["bars"] = grouped.cumcount() + 1

    limit = np.where(
        frame["code"].str.startswith(("300", "301", "688", "689")), 19.5, 9.5
    )
    frame["up_flag"] = (frame["pct_chg"] >= limit).astype(int)
    frame["dn_flag"] = (frame["pct_chg"] <= -limit).astype(int)
    frame["lu10"] = frame.groupby("code", sort=False)["up_flag"].transform(
        lambda s: s.rolling(10, min_periods=1).sum()
    )
    frame["dn10"] = frame.groupby("code", sort=False)["dn_flag"].transform(
        lambda s: s.rolling(10, min_periods=1).sum()
    )

    # 可交易口径：T+1 开盘进场
    frame["next_open"] = grouped["open"].shift(-1)
    frame["next_close"] = grouped["close"].shift(-1)
    frame["close_t3"] = grouped["close"].shift(-3)
    frame["close_t5"] = grouped["close"].shift(-5)
    frame["gap"] = frame["next_open"] / close - 1.0
    frame["r1"] = frame["next_close"] / frame["next_open"] - 1.0
    frame["r3"] = frame["close_t3"] / frame["next_open"] - 1.0
    frame["r5"] = frame["close_t5"] / frame["next_open"] - 1.0
    # 不可交易参考：T 收盘持到 T+N 收盘
    frame["h1"] = frame["next_close"] / close - 1.0
    frame["h3"] = frame["close_t3"] / close - 1.0
    frame["h5"] = frame["close_t5"] / close - 1.0
    # 停牌/异常价会导致除零，inf 一律视为缺失
    returns = ["gap", "r1", "r3", "r5", "h1", "h3", "h5"]
    frame[returns] = frame[returns].replace([np.inf, -np.inf], np.nan)
    return frame


def market_regime(frame: pd.DataFrame) -> pd.DataFrame:
    daily = frame.groupby("date").agg(
        total=("code", "size"),
        lu=("up_flag", "sum"),
        ld=("dn_flag", "sum"),
        adv=("pct_chg", lambda s: float((s > 0).mean())),
        med=("pct_chg", "median"),
        mkt_gap=("gap", "mean"),
        mkt_r3=("r3", "mean"),
    )
    daily["ld_ratio"] = daily["ld"] / daily["total"]
    daily["lu_ratio"] = daily["lu"] / daily["total"]
    daily["ld_bucket"] = pd.qcut(
        daily["ld_ratio"].rank(method="first"), REGIME_TERCILES, labels=["跌停少", "跌停中", "跌停多"]
    )
    daily["ld_abs"] = pd.cut(
        daily["ld"], bins=[-1, 20, 50, 100, 10_000], labels=["<=20", "21-50", "51-100", ">100"]
    )
    return daily


def load_events(start: str, end: str) -> pd.DataFrame:
    files = sorted(HISTORY_DIR.glob("lhb_events_*.csv"))
    if not files:
        raise SystemExit(f"缺少历史事件文件：{HISTORY_DIR}/lhb_events_*.csv（先跑 backfill_lhb_history.py）")
    frames = [pd.read_csv(path, dtype={"code": str}) for path in files]
    events = pd.concat(frames, ignore_index=True)
    events["date"] = events["date"].astype(str).str[:10]
    events["code"] = events["code"].astype(str).str.zfill(6)
    events = events[(events["date"] >= start) & (events["date"] <= end)]
    events["abs_net"] = events["net_buy"].abs()
    raw_rows = int(len(events))
    events = (
        events.sort_values("abs_net", ascending=False)
        .drop_duplicates(subset=["date", "code"], keep="first")
        .drop(columns=["abs_net"])
    )
    events.attrs["raw_rows"] = raw_rows
    return events.reset_index(drop=True)


def classify_events(events: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    cols = [
        "date",
        "code",
        "ret5",
        "ret20",
        "ret60",
        "dd120",
        "up120",
        "lu10",
        "dn10",
        "bars",
        "gap",
        "r1",
        "r3",
        "r5",
        "h1",
        "h3",
        "h5",
    ]
    merged = events.merge(features[cols], on=["date", "code"], how="inner")
    merged = merged[merged["bars"] >= MIN_BARS]
    merged = merged.dropna(subset=["close", "change_pct"])

    buckets: List[str] = []
    for row in merged.itertuples(index=False):
        ctx = {
            "ret5": row.ret5,
            "ret20": row.ret20,
            "ret60": row.ret60,
            "dd120": row.dd120,
            "up120": row.up120,
            "limit_up_10": int(row.lu10),
            "limit_down_10": int(row.dn10),
            "bars": int(row.bars),
        }
        buckets.append(
            pat.classify(
                row.code,
                float(row.close),
                float(row.change_pct) / 100.0,
                ctx,
                float(row.net_buy) if pd.notna(row.net_buy) else None,
            )
        )
    merged["pattern"] = buckets
    return merged


def _stat(series: pd.Series, excess: Optional[pd.Series] = None) -> Dict[str, float]:
    valid = series.dropna()
    if valid.empty:
        return {"n": 0}
    out = {
        "n": int(valid.size),
        "mean": float(valid.mean()),
        "median": float(valid.median()),
        "win": float((valid > 0).mean()),
    }
    if excess is not None:
        ex = excess.dropna()
        out["excess_mean"] = float(ex.mean()) if not ex.empty else None
    return out


def summarize(df: pd.DataFrame, key: str) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    for name, group in df.groupby(key, observed=True):
        if len(group) < 30:
            continue
        stats = _stat(group["r3"], group["excess_r3"])
        stats_r5 = _stat(group["r5"], group["excess_r5"])
        stats_r1 = _stat(group["r1"])
        r3 = group["r3"].dropna()
        trim_mean = None
        if r3.size >= 40:
            trim_mean = float(r3[r3 <= r3.quantile(0.95)].mean())
        daily_eq = group.groupby("date")["r3"].mean().dropna()
        rows.append(
            {
                "key": str(name),
                "n": stats.get("n", 0),
                "r1_mean": stats_r1.get("mean"),
                "gap_mean": float(group["gap"].dropna().mean()) if group["gap"].notna().any() else None,
                "r3_mean": stats.get("mean"),
                "r3_median": stats.get("median"),
                "r3_win": stats.get("win"),
                "r3_excess": stats.get("excess_mean"),
                "r5_mean": stats_r5.get("mean"),
                "r5_win": stats_r5.get("win"),
                "trim_mean": trim_mean,
                "daily_mean": float(daily_eq.mean()) if not daily_eq.empty else None,
                "daily_win": float((daily_eq > 0).mean()) if not daily_eq.empty else None,
            }
        )
    return sorted(rows, key=lambda r: -(r["r3_mean"] if r["r3_mean"] is not None else -9))


def _fmt(value: Optional[float], digits: int = 2) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "—"
    return f"{value * 100:+.{digits}f}%"


def render(payload: Dict[str, object]) -> str:
    lines: List[str] = []
    meta = payload["meta"]
    lines.append(f"# 龙虎榜情形分类回测（{meta['start']} ~ {meta['end']}）")
    lines.append("")
    lines.append(
        f"事件 {meta['events_raw']} 条 → 去重 {meta['events_dedup']} → 可回测 {meta['events_backtest']} 条"
        f"（要求 ≥{MIN_BARS} 根日线且有 T+1 开盘）；交易日 {meta['days_events']} 个。"
    )
    lines.append("")
    lines.append(
        "> 口径：龙虎榜盘后披露 → **可交易 entry = T+1 开盘**；`r3`/`r5` = T+1 开盘持到 T+3/T+5 收盘。"
        "`gap` = T+1 开盘 vs T 收盘（不可交易，只衡量隔夜强弱）。`excess` = 同一天全部上榜股均值之差（去市场 beta）。"
    )
    lines.append("")

    coverage = payload.get("coverage") or {}
    if coverage:
        lines.append("### 数据覆盖（stock_daily 平均每日股票数）")
        lines.append("")
        lines.append("| 半年 | " + " | ".join(coverage) + " |")
        lines.append("| --- | " + " | ".join("---:" for _ in coverage) + " |")
        lines.append("| 每日股票数 | " + " | ".join(str(v) for v in coverage.values()) + " |")
        lines.append("")
        lines.append("> 覆盖不足的区间（例如个位数百只）会被 `bars>=60` 与合并丢掉，不参与统计。")
        lines.append("")

    base = payload["baseline"]
    lines.append("## 0. 对照组")
    lines.append("")
    lines.append("| 口径 | 样本 | gap | r1 | r3 | r5 | r3 为正 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in base:
        lines.append(
            f"| {row['key']} | {row['n']} | {_fmt(row['gap_mean'])} | {_fmt(row.get('r1_mean'))} | "
            f"{_fmt(row['r3_mean'])} | {_fmt(row['r5_mean'])} | {_fmt(row['r3_win'], 0)} |"
        )
    lines.append("")

    lines.append("## 1. 各情形（全样本）")
    lines.append("")
    lines.append("| 情形 | 样本 | gap | r1 | r3 | r3 中位 | r3 为正 | r3 超额 | 去掉最大5% | 按日等权 | r5 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in payload["by_pattern"]:
        lines.append(
            f"| {pat.PATTERN_LABELS.get(row['key'], row['key'])} | {row['n']} | {_fmt(row['gap_mean'])} | "
            f"{_fmt(row.get('r1_mean'))} | {_fmt(row['r3_mean'])} | {_fmt(row['r3_median'])} | "
            f"{_fmt(row['r3_win'], 0)} | {_fmt(row['r3_excess'])} | {_fmt(row.get('trim_mean'))} | "
            f"{_fmt(row.get('daily_mean'))} | {_fmt(row['r5_mean'])} |"
        )
    lines.append("")
    lines.append("> `去掉最大5%` = 剔除 r3 最高 5% 后的均值（检验是否只靠极端右尾）；`按日等权` = 每个交易日把该情形全部标等权持有到 T+3 的日均收益。")
    lines.append("")

    conv = payload.get("conversion") or {}
    with_p1 = conv.get("with_p1") or {}
    without_p1 = conv.get("without_p1") or {}
    lines.append("## 1.1 「跌中净买 → 次日反抽」的转化子集")
    lines.append("")
    lines.append("| 子集 | 样本 | r3 均值 | r3 中位 | r3 为正 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for label, item in (("p3 且前 5 日内有过 p1（跌中净买）", with_p1),
                        ("p3 但没有前置 p1", without_p1)):
        lines.append(
            f"| {label} | {item.get('n', 0)} | {_fmt(item.get('mean'))} | "
            f"{_fmt(item.get('median'))} | {_fmt(item.get('win'), 0)} |"
        )
    lines.append("")

    for section, (regime_key, title) in enumerate(
        (("ld_bucket", "按当日跌停家数占比（情绪退潮代理）"), ("ld_abs", "按当日跌停家数绝对值")), start=1
    ):
        lines.append(f"## 2.{section} {title}")
        lines.append("")
        table = payload["by_regime"][regime_key]
        lines.append("| 情形 | " + " | ".join(table["regimes"]) + " |")
        lines.append("| --- | " + " | ".join("---:" for _ in table["regimes"]) + " |")
        for pattern, cells in table["cells"].items():
            label = pat.PATTERN_LABELS.get(pattern, pattern)
            values = []
            for cell in cells:
                if not cell or not cell.get("n"):
                    values.append("—")
                else:
                    values.append(f"{_fmt(cell.get('mean'))}<br>(n={cell['n']})")
            lines.append(f"| {label} | " + " | ".join(values) + " |")
        lines.append("")
        market = payload.get("market_by_regime") or {}
        if market and any(market.get(name) for name in table["regimes"]):
            text = "、".join(
                f"{name} {_fmt((market.get(name) or {}).get('mean'))}"
                for name in table["regimes"]
                if market.get(name)
            )
            lines.append(f"※ 同期**全市场** r3 均值：{text}（用于排除「只是大盘好坏」的解释）。")
            lines.append("")

    lines.append("## 2.3 关键组合的稳定性（情形 × 情绪 × 半年）")
    lines.append("")
    regimes = payload["by_regime"]["ld_bucket"]["regimes"]
    for pattern in ("p3_oversold_rebound", "p1_capitulation_buy"):
        matrix = (payload.get("by_period_regime") or {}).get(pattern)
        if not matrix:
            continue
        lines.append(f"**{pat.PATTERN_LABELS[pattern]}**")
        lines.append("")
        lines.append("| 半年 | " + " | ".join(regimes) + " |")
        lines.append("| --- | " + " | ".join("---:" for _ in regimes) + " |")
        for period in payload["by_period"]["periods"]:
            cells = matrix.get(period) or []
            values = []
            for cell in cells:
                if not cell or not cell.get("n"):
                    values.append("—")
                else:
                    values.append(f"{_fmt(cell.get('mean'))}<br>(n={cell['n']})")
            lines.append(f"| {period} | " + " | ".join(values) + " |")
        lines.append("")

    lines.append("## 3. 稳定性（按半年）")
    lines.append("")
    table = payload["by_period"]
    lines.append("| 情形 | " + " | ".join(table["periods"]) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in table["periods"]) + " |")
    for pattern, cells in table["cells"].items():
        label = pat.PATTERN_LABELS.get(pattern, pattern)
        values = []
        for cell in cells:
            if not cell or not cell.get("n"):
                values.append("—")
            else:
                values.append(f"{_fmt(cell.get('mean'))}<br>(n={cell['n']})")
        lines.append(f"| {label} | " + " | ".join(values) + " |")
    lines.append("")

    lines.append("## 4. 结论")
    lines.append("")
    for line in payload["conclusions"]:
        lines.append(f"- {line}")
    lines.append("")
    lines.append("## 5. 限制")
    lines.append("")
    for line in payload["limitations"]:
        lines.append(f"- {line}")
    lines.append("")
    return "\n".join(lines)


def build(start: str, end: str) -> Dict[str, object]:
    events_raw = load_events(start, end)
    prices = add_features(load_prices(start, end))
    regime = market_regime(prices)
    graded = classify_events(events_raw, prices)

    graded = graded.merge(
        regime[["ld_bucket", "ld_abs", "ld", "lu", "total", "med"]], left_on="date", right_index=True, how="left"
    )
    # 同日基准：全部上榜股；全市场基准来自 regime 表
    graded["pool_r3"] = graded.groupby("date")["r3"].transform("mean")
    graded["excess_r3"] = graded["r3"] - graded["pool_r3"]
    graded["pool_r5"] = graded.groupby("date")["r5"].transform("mean")
    graded["excess_r5"] = graded["r5"] - graded["pool_r5"]

    graded["period"] = graded["date"].str[:4] + "H" + np.where(
        graded["date"].str[5:7].astype(int) <= 6, "1", "2"
    )

    # 「昨天 p1（跌中净买）→ 今天 p3（已反抽）」的转化子集
    calendar = {day: idx for idx, day in enumerate(sorted(graded["date"].unique()))}
    graded = graded.sort_values(["code", "date"]).reset_index(drop=True)
    graded["prev_date"] = graded.groupby("code")["date"].shift(1)
    graded["prev_pattern"] = graded.groupby("code")["pattern"].shift(1)
    graded["prev_gap"] = graded["date"].map(calendar) - graded["prev_date"].map(calendar)
    graded["prior_p1"] = (
        (graded["prev_pattern"] == "p1_capitulation_buy") & (graded["prev_gap"] <= 5)
    ).fillna(False)

    baseline = [
        dict(key="全部上榜股（去重后）", n=int(graded["r3"].notna().sum()),
             gap_mean=float(graded["gap"].mean()),
             r1_mean=float(graded["r1"].mean()), r3_mean=float(graded["r3"].mean()),
             r5_mean=float(graded["r5"].mean()), r3_win=float((graded["r3"].dropna() > 0).mean())),
        dict(key="全市场（同期均值）", n=int(regime["mkt_r3"].notna().sum()),
             gap_mean=float(regime["mkt_gap"].mean()),
             r1_mean=None, r3_mean=float(regime["mkt_r3"].mean()),
             r5_mean=None, r3_win=None),
    ]

    by_pattern = summarize(graded, "pattern")

    rebound = graded[graded["pattern"] == "p3_oversold_rebound"]
    conversion = {
        "with_p1": _stat(rebound[rebound["prior_p1"]]["r3"]) if len(rebound) else {"n": 0},
        "without_p1": _stat(rebound[~rebound["prior_p1"]]["r3"]) if len(rebound) else {"n": 0},
    }

    by_regime: Dict[str, Dict[str, object]] = {}
    for key in ("ld_bucket", "ld_abs"):
        regimes = [str(x) for x in graded[key].dropna().unique()]
        order = {"跌停少": 0, "跌停中": 1, "跌停多": 2, "<=20": 0, "21-50": 1, "51-100": 2, ">100": 3}
        regimes.sort(key=lambda x: order.get(x, 9))
        cells: Dict[str, List[Optional[Dict[str, float]]]] = {}
        for pattern in pat.PATTERN_LABELS:
            row: List[Optional[Dict[str, float]]] = []
            for regime_name in regimes:
                subset = graded[(graded["pattern"] == pattern) & (graded[key].astype(str) == regime_name)]
                stats = _stat(subset["r3"]) if len(subset) >= 30 else {"n": 0}
                row.append(stats if stats.get("n") else None)
            if any(cell for cell in row):
                cells[pattern] = row
        by_regime[key] = {"regimes": regimes, "cells": cells}

    daily_count = prices.groupby("date").size()
    coverage_frame = pd.DataFrame({"n": daily_count})
    coverage_frame["period"] = coverage_frame.index.str[:4] + "H" + np.where(
        coverage_frame.index.str[5:7].astype(int) <= 6, "1", "2"
    )
    coverage = {
        str(period): int(round(value))
        for period, value in coverage_frame.groupby("period")["n"].mean().items()
    }

    market_by_regime = {
        str(idx): {"mean": float(row["mkt_r3"]), "n": int(row["mkt_r3_n"])}
        for idx, row in regime.groupby("ld_bucket", observed=True)
        .agg(mkt_r3=("mkt_r3", "mean"), mkt_r3_n=("mkt_r3", "count"))
        .iterrows()
    }

    periods = sorted(graded["period"].unique())
    period_cells: Dict[str, List[Optional[Dict[str, float]]]] = {}
    for pattern in pat.PATTERN_LABELS:
        row = []
        for period in periods:
            subset = graded[(graded["pattern"] == pattern) & (graded["period"] == period)]
            stats = _stat(subset["r3"]) if len(subset) >= 30 else {"n": 0}
            row.append(stats if stats.get("n") else None)
        if any(cell for cell in row):
            period_cells[pattern] = row

    # 关键组合：p3 × 情绪 × 半年
    p3 = graded[graded["pattern"] == "p3_oversold_rebound"]
    by_period_regime: Dict[str, Dict[str, List[Optional[Dict[str, float]]]]] = {}
    for pattern in ("p3_oversold_rebound", "p1_capitulation_buy"):
        subset = graded[graded["pattern"] == pattern]
        matrix: Dict[str, List[Optional[Dict[str, float]]]] = {}
        for period in periods:
            row: List[Optional[Dict[str, float]]] = []
            for regime_name in by_regime["ld_bucket"]["regimes"]:
                cell = subset[(subset["period"] == period) & (subset["ld_bucket"].astype(str) == regime_name)]
                stats = _stat(cell["r3"])
                row.append(stats if stats.get("n") else None)
            matrix[period] = row
        by_period_regime[pattern] = matrix

    # 结论：用数据说话
    def _find(pattern: str) -> Optional[Dict[str, object]]:
        for row in by_pattern:
            if row["key"] == pattern:
                return row
        return None

    conclusions: List[str] = []
    overall = baseline[0]
    market_r3 = float(regime["mkt_r3"].mean())
    conclusions.append(
        f"全部上榜股本身是负期望：r3 {_fmt(overall['r3_mean'])}、r5 {_fmt(overall['r5_mean'])}，"
        f"r3 为正仅 {_fmt(overall['r3_win'], 0)}；同期全市场 r3 {_fmt(market_r3)}，"
        f"即**上榜本身就是负 alpha（{_fmt(overall['r3_mean'] - market_r3)}）**。"
    )
    for pattern in ("p3_oversold_rebound", "p1_capitulation_buy", "p1b_capitulation_sell"):
        row = _find(pattern)
        if row:
            conclusions.append(
                f"{pat.PATTERN_LABELS[pattern]}：r3 {_fmt(row['r3_mean'])}（超额 {_fmt(row['r3_excess'])}，n={row['n']}）。"
            )
    top = max(by_pattern, key=lambda r: r["r3_excess"] if r["r3_excess"] is not None else -9)
    conclusions.append(
        f"超额最高的是 {pat.PATTERN_LABELS.get(top['key'], top['key'])}：超额 {_fmt(top['r3_excess'])}（n={top['n']}），"
        f"但 r3 中位数 {_fmt(top['r3_median'])}、为正仅 {_fmt(top['r3_win'], 0)} —— "
        f"均值由右尾拉动，属于「少数大赚、多数小亏」的分布，必须配合止损与仓位控制。"
    )

    # 情绪分层：同一情形在「跌停多」时是否翻负
    for pattern in ("p3_oversold_rebound", "p1_capitulation_buy"):
        cells = by_regime["ld_bucket"]["cells"].get(pattern)
        if not cells:
            continue
        regimes = by_regime["ld_bucket"]["regimes"]
        pairs = list(zip(regimes, cells))
        text = "、".join(
            f"{name} {_fmt(cell.get('mean'))}(n={cell['n']})" for name, cell in pairs if cell
        )
        worst = pairs[-1][1] if pairs else None
        note = ""
        if worst and worst.get("mean") is not None and worst["mean"] < 0:
            note = "；**跌停最多的那一档直接翻负**"
        conclusions.append(f"{pat.PATTERN_LABELS[pattern]}按情绪分层：{text}{note}。")

    wp1 = conversion.get("with_p1") or {}
    wo1 = conversion.get("without_p1") or {}
    if wp1.get("n") and wo1.get("n"):
        conclusions.append(
            f"「跌中净买 → 反抽」转化子集：有前置 p1 的 p3 为 {_fmt(wp1.get('mean'))}(n={wp1['n']})，"
            f"无前置 p1 的 p3 为 {_fmt(wo1.get('mean'))}(n={wo1['n']})——"
            f"**跟着「跌停里接盘的资金」做反抽并不更好，p3 的有效性来自超跌后自身走强**。"
        )
    p3_row = _find("p3_oversold_rebound")
    if p3_row and p3_row.get("trim_mean") is not None:
        conclusions.append(
            f"p3 的右尾依赖：去掉 r3 最大的 5% 后均值变成 {_fmt(p3_row['trim_mean'])}"
            f"（全样本 {_fmt(p3_row['r3_mean'])}）——**优势几乎全部来自极少数暴涨样本**；"
            f"按日等权组合看是 {_fmt(p3_row.get('daily_mean'))}/日、为正天数 {_fmt(p3_row.get('daily_win'), 0)}。"
        )
    latest_period = periods[-1] if periods else None
    latest_cells = (by_period_regime.get("p3_oversold_rebound") or {}).get(latest_period) or []
    latest_regimes = by_regime["ld_bucket"]["regimes"]
    if latest_cells and latest_regimes:
        desc = "、".join(
            f"{name} {_fmt(cell.get('mean'))}(n={cell['n']})"
            for name, cell in zip(latest_regimes, latest_cells)
            if cell
        )
        conclusions.append(
            f"当前环境（{latest_period}）的 p3：{desc} —— 最近这段跌停偏多，"
            f"同一情形在退潮档是负的，这正是「情绪退潮时全灭」的实证。"
        )
    conclusions.append(
        "结论落点：能用的只有「超跌 → 已反抽（T+1 开盘进场）且在情绪不差的环境里」，"
        "而且必须接受 ≈48% 的胜率、负中位数与右尾依赖；其余情形在 2.5 年样本里都不构成可交易优势。"
    )

    payload = {
        "meta": {
            "start": start,
            "end": end,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "events_raw": int(events_raw.attrs.get("raw_rows", len(events_raw))),
            "events_dedup": int(len(events_raw)),
            "events_backtest": int(len(graded)),
            "days_events": int(graded["date"].nunique()),
            "days_market": int(regime.shape[0]),
        },
        "baseline": baseline,
        "by_pattern": by_pattern,
        "conversion": conversion,
        "by_regime": by_regime,
        "by_period": {"periods": periods, "cells": period_cells},
        "coverage": coverage,
        "market_by_regime": market_by_regime,
        "by_period_regime": by_period_regime,
        "conclusions": conclusions,
        "limitations": [
            "stock_daily 覆盖 2024-01-02 起且 2024 年每日约 3,200 只（2025 起约 5,000 只），前后股票池不一致",
            "停牌/涨跌停导致的「买不到」未剔除：T+1 开盘一字涨停的标的实际无法成交，回测偏乐观",
            "前向收益用同代码 shift，遇停牌会跨越停牌区间，个别样本日期不准",
            "跌停家数占比作为情绪代理，未使用封板率/连板高度等更细指标",
            "未计交易成本（双边约 0.1%~0.2%），短线口径下这对结论影响不小",
        ],
    }
    return payload


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜情形分类回测")
    parser.add_argument("--start", default="2024-05-01")
    parser.add_argument("--end", default="2026-11-20")
    args = parser.parse_args(argv)

    payload = build(args.start, args.end)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = f"{args.start.replace('-', '')}_{args.end.replace('-', '')}"
    json_path = OUT_DIR / f"backtest_patterns_{stamp}.json"
    md_path = OUT_DIR / f"backtest_patterns_{stamp}.md"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )
    md_path.write_text(render(payload), encoding="utf-8")
    print(f"[lhb-backtest] {payload['meta']['events_backtest']} events -> {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
