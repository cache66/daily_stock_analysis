# -*- coding: utf-8 -*-
"""统一 ``stock_daily`` 的前复权 OHLC 读法。

库内只有 ``close_adj`` / ``high_adj`` / ``low_adj``，没有 ``open_adj``；
直接用原始 ``open`` 配复权 close/high/low 会让除权前后的 K 线混口径。
这里用 ``close_adj / close`` 同步缩放 open，并保留缺列时的原始价回退。
"""
from __future__ import annotations

import sqlite3
from typing import Dict, Iterable, Set

ADJ_COLUMNS = frozenset({"close_adj", "high_adj", "low_adj"})


def stock_daily_columns(conn: sqlite3.Connection) -> Set[str]:
    try:
        return {str(row[1]) for row in conn.execute("PRAGMA table_info(stock_daily)")}
    except sqlite3.Error:
        return set()


def adjusted_ohlc_exprs(columns: Iterable[str]) -> Dict[str, str]:
    """返回可直接拼进 SQL 的复权 OHLC 表达式；缺复权列时退回原始价。"""
    available = {str(name) for name in columns}
    if not ADJ_COLUMNS <= available:
        return {
            "open_expr": "coalesce(open, close)",
            "high_expr": "high",
            "low_expr": "low",
            "close_expr": "close",
            "close_adj_col": "null",
            "high_adj_col": "null",
            "low_adj_col": "null",
        }
    scale = "close_adj is not null and close_adj > 0 and close > 0"
    return {
        "open_expr": (
            f"case when {scale} then coalesce(open, close) * close_adj / close "
            "else coalesce(open, close) end"
        ),
        "high_expr": (
            f"case when {scale} then coalesce(high_adj, high * close_adj / close) else high end"
        ),
        "low_expr": (
            f"case when {scale} then coalesce(low_adj, low * close_adj / close) else low end"
        ),
        "close_expr": "coalesce(close_adj, close)",
        "close_adj_col": "close_adj",
        "high_adj_col": "high_adj",
        "low_adj_col": "low_adj",
    }
