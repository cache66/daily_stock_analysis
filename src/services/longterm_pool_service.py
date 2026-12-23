# -*- coding: utf-8 -*-
"""长线观察池：月度低频选股，不是每天轮动的观察名单。

用户口径（2026-12-18）：长线必须是真的长线——有明确的业绩、筹码、图形规则，
选出来的股票持续留在池里观察；老成员没有跌破硬门槛就不因为单日排名变化被换掉。
池子按以下四层筛选（阈值见 ``config/longterm_pool.json``）：

1. 范围：剔除 ST / 退市 / 科创板 / 北交所 / B 股；至少 250 根日线；20 日均额 ≥ 1 亿；
2. 业绩：最新报告期净利 > 1 亿、营收同比 > 0、净利同比 5%~200%、ROE ≥ 8%、
   最近 3 个报告期累计净利同比均为正（不是靠单季低基数）；
3. 筹码：最新一期股东户数较上期下降（筹码集中）；
4. 图形：收盘站上 MA120、近 12 个月月线正收益占比 ≥ 50%、12 个月涨幅 0%~80%、
   250 日最大回撤 ≤ 30%；近 20 日符合小涨连绵形态的加 5 分并打标签。

排序按业绩 40 + 筹码 25 + 趋势 35（小涨连绵含在趋势里）；池子固定 20 只（2026-12-21 从 12 只放宽）、
同一行业最多 2 只。只读本地数据：``stock_daily``、``earnings_events/events.db``、
``data/cache/gdfx/gdhs_*.csv``（股东户数）和 ``free_analyse_*.csv``（十大流通股东）。
"""

from __future__ import annotations

import csv
import json
import math
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

from .adjusted_ohlc import adjusted_ohlc_exprs, stock_daily_columns

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config" / "longterm_pool.json"
DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
EVENTS_DB_PATH = PROJECT_ROOT / "data" / "earnings_events" / "events.db"
GDFX_DIR = PROJECT_ROOT / "data" / "cache" / "gdfx"
BASIC_CSV = PROJECT_ROOT / "data" / "cache" / "reference" / "tushare_stock_basic_list.csv"
SNAPSHOT_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "longterm_pool"
MARKET_CAP_DIR = PROJECT_ROOT / "data" / "cache" / "market_cap"

# 只在 top10 流通股东里统计长期资金/机构，不含控股股东等「投资公司」。
INSTITUTION_TYPES = {
    "证券投资基金",
    "基金资产管理计划",
    "全国社保基金",
    "基本养老基金",
    "QFII",
    "保险产品",
    "保险公司",
    "证券公司",
    "私募基金",
    "集合理财计划",
    "企业年金",
    "基金管理公司",
}

_QUARTER_ENDS = ("0331", "0630", "0930", "1231")
_REPORT_LAG_DAYS = {"0331": 35, "0630": 65, "0930": 35, "1231": 120}

DEFAULTS: Dict[str, Any] = {
    "version": "longterm-pool-v1",
    "rebalance": "monthly",
    "pool_size": 20,
    "industry_cap": 2,
    "exclude_prefixes": ["688", "689", "8", "4", "920", "900", "200"],
    "min_bars": 250,
    "min_avg_amount_20d": 100_000_000.0,
    "min_net_profit": 100_000_000.0,
    "min_revenue_yoy": 0.0,
    "min_profit_yoy": 5.0,
    "max_profit_yoy": 200.0,
    "min_roe": 8.0,
    "profit_streak_periods": 3,
    "min_streak_profit_yoy": 0.0,
    "max_holder_change_pct": 0.0,
    "min_close_vs_ma120": 1.0,
    "min_positive_month_ratio": 0.5,
    "min_return_12m_pct": 0.0,
    "max_return_12m_pct": 80.0,
    "preferred_return_12m_low": 10.0,
    "preferred_return_12m_high": 50.0,
    "max_drawdown_250d_pct": -30.0,
    "slow_climb": {
        "lookback_days": 20,
        "up_ratio_min": 0.55,
        "median_abs_ret_max": 2.5,
        "return_min_pct": 3.0,
    },
}


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取长线池配置；缺省字段回退 DEFAULTS，慢涨参数逐项合并。"""
    cfg = dict(DEFAULTS)
    try:
        raw = json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    for key, value in raw.items():
        if key.startswith("_") or value is None:
            continue
        if key == "slow_climb" and isinstance(value, dict):
            cfg["slow_climb"] = {**DEFAULTS["slow_climb"], **value}
        else:
            cfg[key] = value
    return cfg


def _clip(value: Optional[float], low: float, high: float) -> float:
    if value is None or not math.isfinite(float(value)):
        return 0.0
    return max(low, min(high, float(value)))


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def recent_report_periods(as_of: str, count: int = 3) -> List[str]:
    """按披露滞后推断最近 ``count`` 个可用的累计报告期（防前视）。"""
    moment = pd.Timestamp(as_of)
    out: List[str] = []
    year = moment.year
    while len(out) < count and year >= 2019:
        for mm in sorted(_QUARTER_ENDS, reverse=True):
            end = pd.Timestamp(f"{year}-{mm[:2]}-{mm[2:]}")
            if end + pd.Timedelta(days=_REPORT_LAG_DAYS[mm]) <= moment:
                out.append(end.strftime("%Y-%m-%d"))
        year -= 1
    return out[:count]


def _read_basic(path: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    try:
        with Path(path or BASIC_CSV).open(encoding="utf-8", errors="replace") as handle:
            for row in csv.DictReader(handle):
                code = str(row.get("code") or "").strip()
                if not code:
                    continue
                out[code] = {
                    "name": str(row.get("name") or "").strip(),
                    "industry": str(row.get("industry") or "").strip(),
                }
    except OSError:
        pass
    return out


def _stamped_files(pattern: str, as_of: str) -> List[Tuple[str, Path]]:
    compact = as_of.replace("-", "")
    files: List[Tuple[str, Path]] = []
    for path in sorted(GDFX_DIR.glob(pattern)):
        stamp = path.stem.split("_")[-1]
        if len(stamp) == 8 and stamp.isdigit() and stamp <= compact:
            files.append((stamp, path))
    return files


def _load_holder_changes(as_of: str) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    files = _stamped_files("gdhs_*.csv", as_of)
    if not files:
        return "", {}
    stamp, path = files[-1]
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for row in csv.DictReader(handle):
                code = str(row.get("代码") or "").strip()
                if not code:
                    continue
                out[code] = {
                    "change_pct": _num(row.get("股东户数-增减比例")),
                    "holders": _num(row.get("股东户数-本次")),
                    "prev_holders": _num(row.get("股东户数-上次")),
                }
    except OSError:
        return "", {}
    return stamp, out


def _institution_holdings(path: Path) -> Tuple[Dict[str, float], Dict[str, int]]:
    held: Dict[str, float] = {}
    counts: Dict[str, int] = {}
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for row in csv.DictReader(handle):
                if str(row.get("股东类型") or "").strip() not in INSTITUTION_TYPES:
                    continue
                code = str(row.get("股票代码") or "").strip()
                qty = _num(row.get("期末持股-数量")) or 0.0
                if not code:
                    continue
                held[code] = held.get(code, 0.0) + qty
                counts[code] = counts.get(code, 0) + 1
    except OSError:
        pass
    return held, counts


def _load_institution_changes(as_of: str) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    files = _stamped_files("free_analyse_*.csv", as_of)
    if len(files) < 2:
        return (files[-1][0] if files else ""), {}
    (_, prev_path), (stamp, cur_path) = files[-2], files[-1]
    prev_held, _ = _institution_holdings(prev_path)
    cur_held, cur_count = _institution_holdings(cur_path)
    out: Dict[str, Dict[str, Any]] = {}
    for code, cur in cur_held.items():
        prev = prev_held.get(code)
        change = None
        if prev is not None and prev > 0:
            change = (cur / prev - 1.0) * 100.0
        out[code] = {
            "change_pct": change,
            "holder_count": cur_count.get(code, 0),
            "shares": cur,
        }
    return stamp, out


def _load_earnings(as_of: str) -> Tuple[List[str], Dict[str, Dict[str, Dict[str, Any]]]]:
    periods = recent_report_periods(as_of, count=3)
    data: Dict[str, Dict[str, Dict[str, Any]]] = {period: {} for period in periods}
    if not periods or not EVENTS_DB_PATH.is_file():
        return periods, data
    placeholders = ",".join("?" * len(periods))
    try:
        with sqlite3.connect(f"file:{EVENTS_DB_PATH}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                f"select code, report_period, metrics_json from earnings_events "
                f"where kind='report' and report_period in ({placeholders}) order by id",
                periods,
            ).fetchall()
    except sqlite3.Error:
        return periods, data
    for code, period, raw in rows:
        try:
            metrics = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(metrics, dict):
            data.setdefault(str(code), {})[str(period)] = metrics
    # 保持 periods -> code -> metrics 的结构，避免调用方误用。
    by_period: Dict[str, Dict[str, Dict[str, Any]]] = {p: {} for p in periods}
    for code, per_map in data.items():
        for period, metrics in per_map.items():
            by_period.setdefault(period, {})[code] = metrics
    return periods, by_period


def _bar_metrics(as_of: str, cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """一次性读本地日线并计算趋势/慢涨指标（向量化）。"""
    start = (pd.Timestamp(as_of) - pd.Timedelta(days=620)).strftime("%Y-%m-%d")
    try:
        with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
            df = pd.read_sql_query(
                "select code, date, close, close_adj, amount from stock_daily "
                "where date <= ? and date >= ?",
                conn,
                params=[as_of, start],
            )
    except (sqlite3.Error, pd.errors.DatabaseError):
        return {}
    if df.empty:
        return {}
    df["px"] = df["close_adj"].where(df["close_adj"].notna() & (df["close_adj"] > 0), df["close"])
    price = df.pivot_table(index="date", columns="code", values="px").sort_index()
    amount = df.pivot_table(index="date", columns="code", values="amount").sort_index()
    price.index = pd.to_datetime(price.index)
    amount.index = pd.to_datetime(amount.index)

    close = price.iloc[-1]
    ma10 = price.tail(10).mean()
    ma20 = price.tail(20).mean()
    ma60 = price.tail(60).mean()
    ma120 = price.tail(120).mean()
    avg_amount_20d = amount.tail(20).mean()
    bar_count = price.notna().sum()

    month_close = price.resample("ME").last()
    month_ret = month_close.pct_change(fill_method=None) * 100.0
    last12 = month_ret.tail(12)
    pos_ratio = (last12 > 0).sum() / last12.notna().sum()
    mp13 = month_close.tail(13)
    return_12m = (mp13.iloc[-1] / mp13.iloc[0] - 1.0) * 100.0 if len(mp13) >= 13 else pd.Series(dtype=float)
    win250 = price.tail(250)
    max_drawdown = ((win250 / win250.cummax()) - 1.0).min() * 100.0

    slow = cfg["slow_climb"]
    lookback = int(slow.get("lookback_days", 20))
    w = price.tail(lookback)
    daily_ret = w.pct_change(fill_method=None) * 100.0
    up_ratio = (daily_ret > 0).sum() / daily_ret.notna().sum()
    med_abs = daily_ret.abs().median()
    ret_window = (w.iloc[-1] / w.iloc[0] - 1.0) * 100.0
    slow_climb = (
        (up_ratio >= float(slow.get("up_ratio_min", 0.55)))
        & (med_abs <= float(slow.get("median_abs_ret_max", 2.5)))
        & (ret_window >= float(slow.get("return_min_pct", 3.0)))
        & (close >= ma10)
        & (ma10 >= ma20)
    )

    out: Dict[str, Dict[str, Any]] = {}
    for code in price.columns:
        out[str(code)] = {
            "close": _num(close.get(code)),
            "ma10": _num(ma10.get(code)),
            "ma20": _num(ma20.get(code)),
            "ma60": _num(ma60.get(code)),
            "ma120": _num(ma120.get(code)),
            "avg_amount_20d": _num(avg_amount_20d.get(code)),
            "bar_count": int(bar_count.get(code) or 0),
            "positive_month_ratio": _num(pos_ratio.get(code)),
            "return_12m_pct": _num(return_12m.get(code)) if len(return_12m) else None,
            "max_drawdown_250d_pct": _num(max_drawdown.get(code)),
            "slow_climb": bool(slow_climb.get(code, False)),
            "slow_climb_ret20_pct": _num(ret_window.get(code)),
            "slow_climb_up_ratio": _num(up_ratio.get(code)),
        }
    return out


def load_universe_metrics(
    as_of: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """组装全部可比较股票的规则指标；供脚本与测试复用。"""
    conf = cfg or load_config()
    basic = _read_basic()
    bars = _bar_metrics(as_of, conf)
    periods, earnings = _load_earnings(as_of)
    holder_period, holders = _load_holder_changes(as_of)
    inst_period, institutions = _load_institution_changes(as_of)
    latest_period = periods[0] if periods else ""
    prev_periods = periods[1:]

    exclude = tuple(str(x) for x in conf.get("exclude_prefixes") or ())
    metrics: Dict[str, Dict[str, Any]] = {}
    for code, bar in bars.items():
        info = basic.get(code)
        if not info:
            continue
        name = info.get("name") or ""
        if any(marker in name.upper() for marker in ("ST", "退")):
            continue
        if exclude and code.startswith(exclude):
            continue
        latest = earnings.get(latest_period, {}).get(code) if latest_period else None
        if not latest:
            continue
        prev_vals = [
            _num((earnings.get(period, {}).get(code) or {}).get("net_profit_yoy"))
            for period in prev_periods
        ]
        holder = holders.get(code) or {}
        inst = institutions.get(code) or {}
        metrics[code] = {
            "code": code,
            "name": name,
            "industry": info.get("industry") or "未分类",
            **bar,
            "report_period": latest_period,
            "net_profit": _num(latest.get("net_profit")),
            "net_profit_yoy": _num(latest.get("net_profit_yoy")),
            "revenue_yoy": _num(latest.get("revenue_yoy")),
            "roe": _num(latest.get("roe")),
            "net_profit_yoy_prev1": prev_vals[0] if len(prev_vals) > 0 else None,
            "net_profit_yoy_prev2": prev_vals[1] if len(prev_vals) > 1 else None,
            "holder_period": holder_period,
            "holder_change_pct": holder.get("change_pct"),
            "holders": holder.get("holders"),
            "prev_holders": holder.get("prev_holders"),
            "institution_period": inst_period,
            "institution_change_pct": inst.get("change_pct"),
            "institution_holder_count": inst.get("holder_count"),
        }
    return metrics


def evaluate_candidate(metrics: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    """硬门槛检查；返回不满足项（空列表 = 合格）。文案直接给页面显示。"""
    failures: List[str] = []
    if int(metrics.get("bar_count") or 0) < int(cfg["min_bars"]):
        failures.append(f"日线不足 {int(cfg['min_bars'])} 根")
    avg_amt = metrics.get("avg_amount_20d")
    if avg_amt is None or avg_amt < float(cfg["min_avg_amount_20d"]):
        failures.append(f"20日均额 < {float(cfg['min_avg_amount_20d']) / 1e8:.1f} 亿")

    net_profit = metrics.get("net_profit")
    if net_profit is None or net_profit < float(cfg["min_net_profit"]):
        failures.append(f"净利 < {float(cfg['min_net_profit']) / 1e8:.0f} 亿")
    revenue_yoy = metrics.get("revenue_yoy")
    if revenue_yoy is None or revenue_yoy <= float(cfg["min_revenue_yoy"]):
        failures.append("营收同比未正增长")
    profit_yoy = metrics.get("net_profit_yoy")
    if profit_yoy is None:
        failures.append("净利同比缺失")
    elif profit_yoy < float(cfg["min_profit_yoy"]) or profit_yoy > float(cfg["max_profit_yoy"]):
        failures.append(
            f"净利同比不在 {float(cfg['min_profit_yoy']):.0f}%~{float(cfg['max_profit_yoy']):.0f}%"
        )
    roe = metrics.get("roe")
    if roe is None or roe < float(cfg["min_roe"]):
        failures.append(f"ROE < {float(cfg['min_roe']):.0f}%")

    streak_periods = int(cfg["profit_streak_periods"])
    history = [
        metrics.get("net_profit_yoy"),
        metrics.get("net_profit_yoy_prev1"),
        metrics.get("net_profit_yoy_prev2"),
    ]
    min_streak = float(cfg["min_streak_profit_yoy"])
    recent = history[:streak_periods]
    if len(recent) < streak_periods or any(v is None for v in recent):
        failures.append(f"近 {streak_periods} 期净利同比数据缺失")
    elif any(v <= min_streak for v in recent):
        failures.append(f"近 {streak_periods} 期净利同比未连续为正")

    holder_change = metrics.get("holder_change_pct")
    if holder_change is None:
        failures.append("缺少股东户数")
    elif holder_change >= float(cfg["max_holder_change_pct"]):
        failures.append("股东户数未下降")

    close = metrics.get("close")
    ma120 = metrics.get("ma120")
    if close is None or ma120 is None or close <= ma120 * float(cfg["min_close_vs_ma120"]):
        failures.append("收盘未站上 MA120")
    pos_ratio = metrics.get("positive_month_ratio")
    if pos_ratio is None or pos_ratio < float(cfg["min_positive_month_ratio"]):
        failures.append(f"近12月月线正收益占比 < {float(cfg['min_positive_month_ratio']) * 100:.0f}%")
    ret12 = metrics.get("return_12m_pct")
    if ret12 is None or ret12 < float(cfg["min_return_12m_pct"]):
        failures.append("近12月累计涨幅为负")
    elif ret12 > float(cfg["max_return_12m_pct"]):
        failures.append(f"近12月累计涨幅 > {float(cfg['max_return_12m_pct']):.0f}%")
    drawdown = metrics.get("max_drawdown_250d_pct")
    if drawdown is None or drawdown < float(cfg["max_drawdown_250d_pct"]):
        failures.append(f"250日最大回撤超 {abs(float(cfg['max_drawdown_250d_pct'])):.0f}%")
    return failures


def score_candidate(metrics: Dict[str, Any], cfg: Dict[str, Any]) -> Tuple[float, Dict[str, float]]:
    """综合分（满分 100）：业绩 40 + 筹码 25 + 趋势 35。"""
    min_roe = float(cfg["min_roe"])
    growth = (
        15.0 * _clip((metrics.get("net_profit_yoy") or 0.0) / 80.0, 0.0, 1.0)
        + 10.0 * _clip((metrics.get("revenue_yoy") or 0.0) / 40.0, 0.0, 1.0)
        + 15.0 * _clip(((metrics.get("roe") or min_roe) - min_roe) / max(25.0 - min_roe, 1.0), 0.0, 1.0)
    )
    holder_change = metrics.get("holder_change_pct")
    holder = 15.0 * _clip(-(holder_change or 0.0) / 30.0, 0.0, 1.0) if holder_change is not None else 0.0
    inst_change = metrics.get("institution_change_pct")
    inst = 10.0 * _clip((inst_change or 0.0) / 30.0, 0.0, 1.0) if inst_change and inst_change > 0 else 0.0
    chip = holder + inst

    min_pos = float(cfg["min_positive_month_ratio"])
    monthly = 10.0 * _clip(
        ((metrics.get("positive_month_ratio") or min_pos) - min_pos) / max(1.0 - min_pos, 0.001),
        0.0,
        1.0,
    )
    ret12 = metrics.get("return_12m_pct")
    preferred_low = float(cfg.get("preferred_return_12m_low", 10.0))
    preferred_high = float(cfg.get("preferred_return_12m_high", 50.0))
    if ret12 is None:
        ret_score = 0.0
    elif preferred_low <= ret12 <= preferred_high:
        ret_score = 10.0
    elif float(cfg["min_return_12m_pct"]) <= ret12 <= float(cfg["max_return_12m_pct"]):
        ret_score = 5.0
    else:
        ret_score = 0.0
    worst_dd = float(cfg["max_drawdown_250d_pct"])
    dd = 10.0 * _clip(
        ((metrics.get("max_drawdown_250d_pct") or worst_dd) - worst_dd) / max(abs(worst_dd), 0.001),
        0.0,
        1.0,
    )
    slow = 5.0 if metrics.get("slow_climb") else 0.0
    trend = monthly + ret_score + dd + slow
    total = round(growth + chip + trend, 1)
    parts = {
        "growth": round(growth, 1),
        "chip": round(chip, 1),
        "trend": round(trend, 1),
        "monthly": round(monthly, 1),
        "return": round(ret_score, 1),
        "drawdown": round(dd, 1),
        "slow_climb": round(slow, 1),
    }
    return total, parts


def _thesis(metrics: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    parts: List[str] = []
    if metrics.get("net_profit") is not None:
        parts.append(
            f"{metrics.get('report_period')} 净利 {metrics['net_profit'] / 1e8:.1f} 亿、"
            f"同比 {metrics.get('net_profit_yoy', 0):+.1f}%、营收 {metrics.get('revenue_yoy', 0):+.1f}%、"
            f"ROE {metrics.get('roe', 0):.1f}%"
        )
    history = [
        metrics.get("net_profit_yoy"),
        metrics.get("net_profit_yoy_prev1"),
        metrics.get("net_profit_yoy_prev2"),
    ]
    if all(v is not None for v in history[:3]):
        parts.append("近3期净利同比 " + " / ".join(f"{v:+.1f}%" for v in history[:3]))
    if metrics.get("holder_change_pct") is not None:
        parts.append(f"股东户数 {metrics['holder_change_pct']:+.1f}%")
    if metrics.get("institution_change_pct") is not None:
        parts.append(
            f"前十流通机构持股 {metrics['institution_change_pct']:+.1f}%"
            f"（{metrics.get('institution_holder_count') or 0} 家）"
        )
    if metrics.get("return_12m_pct") is not None:
        parts.append(
            f"近12月月线正收益 {metrics.get('positive_month_ratio', 0) * 100:.0f}%、"
            f"累计 {metrics['return_12m_pct']:+.1f}%、最大回撤 {metrics.get('max_drawdown_250d_pct', 0):.1f}%"
        )
    if metrics.get("slow_climb"):
        parts.append("近20日小涨连绵")
    return "；".join(parts)


def _tags(metrics: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    tags: List[str] = []
    if metrics.get("slow_climb"):
        tags.append("小涨连绵")
    holder = metrics.get("holder_change_pct")
    if holder is not None and holder <= -5.0:
        tags.append(f"户数{holder:.0f}%")
    inst = metrics.get("institution_change_pct")
    if inst is not None and inst >= 10.0:
        tags.append(f"机构+{inst:.0f}%")
    if (metrics.get("roe") or 0) >= 15.0:
        tags.append("高ROE")
    return tags


def _row(candidate: Dict[str, Any], cfg: Dict[str, Any], previous: Optional[Dict[str, Any]], as_of: str) -> Dict[str, Any]:
    first_selected = (previous or {}).get("first_selected") or as_of
    months = int((previous or {}).get("months_in_pool") or 1)
    if previous and str(previous.get("last_selected") or "")[:7] != as_of[:7]:
        months += 1
    try:
        days = (date.fromisoformat(as_of) - date.fromisoformat(first_selected)).days + 1
    except ValueError:
        days = 1
    return {
        "code": candidate["code"],
        "name": candidate.get("name") or "",
        "industry": candidate.get("industry") or "未分类",
        "score": candidate["score"],
        "score_parts": candidate["score_parts"],
        "status": "held" if previous else "new",
        "first_selected": first_selected,
        "last_selected": as_of,
        "months_in_pool": months,
        "days_in_pool": max(days, 1),
        "tags": _tags(candidate, cfg),
        "thesis": _thesis(candidate, cfg),
        "metrics": {
            key: candidate.get(key)
            for key in (
                "close", "ma120", "avg_amount_20d", "positive_month_ratio",
                "return_12m_pct", "max_drawdown_250d_pct", "slow_climb",
                "report_period", "net_profit", "net_profit_yoy", "revenue_yoy", "roe",
                "net_profit_yoy_prev1", "net_profit_yoy_prev2",
                "holder_period", "holder_change_pct", "holders", "prev_holders",
                "institution_period", "institution_change_pct", "institution_holder_count",
            )
        },
    }


def select_pool(
    metrics: Dict[str, Dict[str, Any]],
    cfg: Dict[str, Any],
    previous: Optional[Dict[str, Any]],
    as_of: str,
) -> Dict[str, Any]:
    """纯选择逻辑：老成员硬门槛不破就保留，只补空位；月度复核语义在这里。"""
    qualified: Dict[str, Dict[str, Any]] = {}
    evaluated: Dict[str, List[str]] = {}
    for code, item in metrics.items():
        failures = evaluate_candidate(item, cfg)
        evaluated[code] = failures
        if failures:
            continue
        score, parts = score_candidate(item, cfg)
        qualified[code] = {**item, "score": score, "score_parts": parts}

    previous_rows = {str(row.get("code")): row for row in (previous or {}).get("rows") or []}
    pool_size = int(cfg["pool_size"])
    industry_cap = int(cfg["industry_cap"])
    selected: List[Dict[str, Any]] = []
    exits: List[Dict[str, Any]] = []
    industry_counts: Dict[str, int] = {}

    for code, prev in previous_rows.items():
        cand = qualified.get(code)
        if cand is not None:
            row = _row(cand, cfg, prev, as_of)
            selected.append(row)
            industry_counts[row["industry"]] = industry_counts.get(row["industry"], 0) + 1
            continue
        item = metrics.get(code) or {}
        reason = "；".join(evaluated.get(code) or ["行情/财务数据缺失"])
        exits.append(
            {
                "code": code,
                "name": item.get("name") or prev.get("name") or "",
                "industry": item.get("industry") or prev.get("industry") or "",
                "first_selected": prev.get("first_selected"),
                "last_selected": prev.get("last_selected"),
                "exit_date": as_of,
                "reason": reason,
            }
        )

    selected.sort(key=lambda row: (-row["score"], row["code"]))
    selected = selected[:pool_size]

    selected_codes = {row["code"] for row in selected}
    ranked = sorted(qualified.values(), key=lambda item: (-item["score"], item["code"]))
    for cand in ranked:
        if len(selected) >= pool_size:
            break
        if cand["code"] in selected_codes:
            continue
        industry = cand.get("industry") or "未分类"
        if industry_counts.get(industry, 0) >= industry_cap:
            continue
        row = _row(cand, cfg, None, as_of)
        selected.append(row)
        selected_codes.add(row["code"])
        industry_counts[industry] = industry_counts.get(industry, 0) + 1

    selected.sort(key=lambda row: (-row["score"], row["code"]))
    for rank, row in enumerate(selected, start=1):
        row["rank"] = rank

    alternatives = [
        {
            "code": item["code"],
            "name": item.get("name") or "",
            "industry": item.get("industry") or "",
            "score": item["score"],
            "tags": _tags(item, cfg),
        }
        for item in ranked
        if item["code"] not in selected_codes
    ][:10]
    return {
        "rows": selected,
        "exits": exits,
        "alternatives": alternatives,
        "qualified_count": len(qualified),
    }


def rule_texts(cfg: Dict[str, Any]) -> List[str]:
    periods = int(cfg["profit_streak_periods"])
    return [
        f"范围：非 ST/退、非科创板/北交所/B股；日线≥{int(cfg['min_bars'])}根；"
        f"20日均额≥{float(cfg['min_avg_amount_20d']) / 1e8:.1f}亿",
        f"业绩：最新净利≥{float(cfg['min_net_profit']) / 1e8:.0f}亿、营收同比>0、"
        f"净利同比 {float(cfg['min_profit_yoy']):.0f}%~{float(cfg['max_profit_yoy']):.0f}%、"
        f"ROE≥{float(cfg['min_roe']):.0f}%、近{periods}期净利同比连续为正",
        "筹码：最新一期股东户数较上期下降（筹码集中）",
        f"图形：收盘>MA120、近12月月线正收益占比≥{float(cfg['min_positive_month_ratio']) * 100:.0f}%、"
        f"12月涨幅 {float(cfg['min_return_12m_pct']):.0f}%~{float(cfg['max_return_12m_pct']):.0f}%、"
        f"250日最大回撤≤{abs(float(cfg['max_drawdown_250d_pct'])):.0f}%",
        f"排序：业绩40 + 筹码25 + 趋势35（小涨连绵+5）；池子{int(cfg['pool_size'])}只、"
        f"同行业最多{int(cfg['industry_cap'])}只；月初复核，老成员未破硬门槛不换股",
    ]


def _next_review_month(as_of: str) -> str:
    try:
        day = date.fromisoformat(as_of)
    except ValueError:
        return ""
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return f"{year:04d}-{month:02d}"


def build_snapshot(
    as_of: str,
    *,
    cfg: Optional[Dict[str, Any]] = None,
    metrics: Optional[Dict[str, Dict[str, Any]]] = None,
    previous: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """生成一份长线池快照（不直接写盘，便于测试）。"""
    conf = cfg or load_config()
    data = metrics if metrics is not None else load_universe_metrics(as_of, conf)
    selected = select_pool(data, conf, previous, as_of)
    return {
        "status": "ok",
        "schema": 1,
        "rule_version": conf["version"],
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rebalance": conf.get("rebalance", "monthly"),
        "next_review_month": _next_review_month(as_of),
        "pool_size": int(conf["pool_size"]),
        "industry_cap": int(conf["industry_cap"]),
        "qualified_count": selected["qualified_count"],
        "pool_count": len(selected["rows"]),
        "rules": {
            key: conf[key]
            for key in (
                "min_bars", "min_avg_amount_20d", "min_net_profit", "min_revenue_yoy",
                "min_profit_yoy", "max_profit_yoy", "min_roe", "profit_streak_periods",
                "max_holder_change_pct", "min_close_vs_ma120", "min_positive_month_ratio",
                "min_return_12m_pct", "max_return_12m_pct", "max_drawdown_250d_pct",
                "slow_climb",
            )
            if key in conf
        },
        "rule_texts": rule_texts(conf),
        "rows": selected["rows"],
        "exits": selected["exits"],
        "alternatives": selected["alternatives"],
        "limitations": [
            "业绩使用最新已披露报告期累计口径，未做历史 PIT 回填或收益回测",
            "股东户数只用本地最新一期披露（当前 gdhs 快照），不是逐票长历史",
            "机构持股只统计十大流通股东里的基金/社保/QFII/保险等，不等于全部机构持仓",
            "月线按自然月收盘聚合，当月为截至选区日的最新值",
            "池子按月复核，成员未破硬门槛不因单日涨跌换股；不构成买卖建议",
        ],
    }


SPARK_BARS_POINTS = 30  # 长线池列表迷你日 K 根数（2026-12-21 用户口径：近 30 个交易日）


def load_spark_bars(
    codes: Sequence[str],
    as_of: str,
    db_path: Optional[Path] = None,
) -> Dict[str, List[List[float]]]:
    """给长线池行补近 30 根复权 OHLC（列表迷你日 K）；读不到就空着。"""
    wanted = sorted({str(code).zfill(6) for code in codes if code})
    if not wanted:
        return {}
    path = Path(db_path or DB_PATH)
    if not path.is_file():
        return {}
    placeholders = ",".join("?" for _ in wanted)
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            exprs = adjusted_ohlc_exprs(stock_daily_columns(conn))
            rows = conn.execute(
                f"""
                select code, {exprs['open_expr']} as open, {exprs['high_expr']} as high,
                       {exprs['low_expr']} as low, {exprs['close_expr']} as close
                from (
                    select code, date, open, close, high, low, close_adj, high_adj, low_adj,
                           row_number() over (partition by code order by date desc) as rn
                    from stock_daily
                    where code in ({placeholders}) and date <= ? and close > 0
                )
                where rn <= ?
                order by code, date
                """,
                (*wanted, as_of, SPARK_BARS_POINTS),
            ).fetchall()
    except sqlite3.Error as exc:  # noqa: BLE001 - 迷你日 K 缺失不影响列表
        import logging

        logging.getLogger(__name__).warning("longterm pool spark load failed: %s", exc)
        return {}
    bars: Dict[str, List[List[float]]] = {}
    for code, open_, high, low, close in rows:
        values = [_num(open_), _num(high), _num(low), _num(close)]
        if any(value is None or value <= 0 for value in values):
            continue
        open_value, high_value, low_value, close_value = values
        bars.setdefault(str(code), []).append([
            round(open_value, 2),
            round(max(high_value, open_value, close_value), 2),
            round(min(low_value, open_value, close_value), 2),
            round(close_value, 2),
        ])
    return bars


def snapshot_path(as_of: str, directory: Optional[Path] = None) -> Path:
    return Path(directory or SNAPSHOT_DIR) / f"longterm_pool_{as_of.replace('-', '')}.json"


def latest_snapshot(
    as_of: Optional[str] = None,
    directory: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """取不晚于 as_of 的最近一份长线池快照（历史页不读未来）。"""
    base = Path(directory or SNAPSHOT_DIR)
    if not base.is_dir():
        return None
    compact = (as_of or "").replace("-", "")
    candidates: List[Tuple[str, Path]] = []
    for path in base.glob("longterm_pool_*.json"):
        stamp = path.stem.replace("longterm_pool_", "")
        if len(stamp) == 8 and stamp.isdigit() and (not compact or stamp <= compact):
            candidates.append((stamp, path))
    if not candidates:
        return None
    try:
        return json.loads(sorted(candidates)[-1][1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build_and_write(
    as_of: str,
    *,
    cfg: Optional[Dict[str, Any]] = None,
    directory: Optional[Path] = None,
    write: bool = True,
    metrics: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    conf = cfg or load_config()
    compact = as_of.replace("-", "")
    base = Path(directory or SNAPSHOT_DIR)
    previous: Optional[Dict[str, Any]] = None
    if base.is_dir():
        earlier = [
            (path.stem.replace("longterm_pool_", ""), path)
            for path in base.glob("longterm_pool_*.json")
            if path.stem.replace("longterm_pool_", "").isdigit()
            and path.stem.replace("longterm_pool_", "") < compact
        ]
        if earlier:
            try:
                previous = json.loads(sorted(earlier)[-1][1].read_text(encoding="utf-8"))
            except (OSError, ValueError):
                previous = None
    snapshot = build_snapshot(as_of, cfg=conf, metrics=metrics, previous=previous)
    if write:
        path = snapshot_path(as_of, base)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return snapshot


def is_rebalance_due(as_of: str, directory: Optional[Path] = None) -> bool:
    """月度复核：同月已有快照就不重选，新月份或首次运行才重建。"""
    latest = latest_snapshot(as_of, directory)
    if not latest:
        return True
    return str(latest.get("as_of") or "")[:7] < as_of[:7]
