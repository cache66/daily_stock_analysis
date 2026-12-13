# -*- coding: utf-8 -*-
"""转折确认信号的取数封装：把「复盘 summary + 市场宽度 + 上一交易日 summary」凑齐再投票。

工作台顶栏与每日复盘共用同一口径，避免各自算一套情绪档。

口径来源：
- ``summary``：``data/cache/market_review/review_<date>.json``（涨停/炸板/跌停/封板率/最高连板）；
- ``above_ma20_ratio``：本地 ``stock_daily`` 直接算（不用全市场 metrics，太慢）；
- ``prev_summary``：上一交易日同结构 summary，用于「跌停环比」。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from src.services.market_turn_signal import evaluate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
REVIEW_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "market_review"
MA_WINDOW = 20


def _stamp(day: str) -> str:
    return str(day).replace("-", "")


def load_review_summary(as_of: str) -> Optional[Dict[str, Any]]:
    path = REVIEW_CACHE_DIR / f"review_{_stamp(as_of)}.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    summary = payload.get("summary") if isinstance(payload, dict) else None
    return summary if isinstance(summary, dict) else None


def prev_trade_date(as_of: str) -> Optional[str]:
    """``as_of`` 之前最近一个本地日线交易日（用于环比取数）。"""
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date < ? ORDER BY date DESC LIMIT 1", (as_of,)
        ).fetchall()
    finally:
        con.close()
    return str(rows[0][0])[:10] if rows else None


def load_prev_summary(as_of: str) -> Optional[Dict[str, Any]]:
    """上一交易日（按本地日线日期轴）的复盘 summary。"""
    prev = prev_trade_date(as_of)
    return load_review_summary(prev) if prev else None


def above_ma20_ratio(as_of: str) -> Optional[float]:
    """站上 MA20 的股票占比（用 stock_daily 直接算，避免全市场 metrics 的开销）。"""
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        dates = [
            str(row[0])[:10]
            for row in con.execute(
                "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
                (as_of, MA_WINDOW),
            )
        ]
        if len(dates) < MA_WINDOW:
            return None
        marks = ",".join("?" for _ in dates)
        rows = con.execute(
            f"SELECT code, date, close FROM stock_daily WHERE date IN ({marks})", dates
        ).fetchall()
    finally:
        con.close()
    series: Dict[str, Dict[str, float]] = {}
    for code, day, close in rows:
        if close is None:
            continue
        series.setdefault(str(code), {})[str(day)[:10]] = float(close)
    target = dates[0]
    above = total = 0
    for code, prices in series.items():
        if len(prices) < MA_WINDOW or target not in prices:
            continue
        ma = sum(prices.values()) / len(prices)
        total += 1
        if prices[target] >= ma:
            above += 1
    return (above / total) if total else None


def evaluate_for(as_of: str, *, summary: Optional[Dict[str, Any]] = None,
                 market: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回转折确认信号；缺数据时由底层标「无数据」，不猜。"""
    summary = summary if summary is not None else load_review_summary(as_of)
    prev = load_prev_summary(as_of) if summary else None
    if market is None:
        ratio = above_ma20_ratio(as_of)
        market = {"above_ma20_ratio": round(ratio, 4)} if ratio is not None else {}
    return evaluate(summary, market, prev)


def state_of(turn: Optional[Dict[str, Any]]) -> str:
    """取状态字符串（不同版本字段名可能是 state/verdict）。"""
    if not isinstance(turn, dict):
        return ""
    for key in ("state", "verdict", "signal"):
        value = turn.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def red_conditions(turn: Optional[Dict[str, Any]]) -> list:
    if not isinstance(turn, dict):
        return []
    return [item for item in (turn.get("conditions") or []) if str(item.get("state")) == "red"]
