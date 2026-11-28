# -*- coding: utf-8 -*-
"""事件日之前的平均成交额（统一口径，避免前视）。

涨停「主动性」与炸板「量比」都要回答同一个问题：当天成交额相对前几个交易日放大了多少。
两条链路必须用同一算法（只取事件日之前 N 个交易日、不含事件日），否则同一只票在两个页面
给出不同的量比。
"""

from __future__ import annotations

from typing import Any, Dict, List

DEFAULT_WINDOW = 20


def average_amount(codes: List[str], before_date: str, window: int = DEFAULT_WINDOW) -> Dict[str, float]:
    """事件日之前 ``window`` 个交易日的平均成交额（不含事件日，避免前视）。"""
    from sqlalchemy import text

    from src.storage import DatabaseManager

    if not codes:
        return {}
    db = DatabaseManager.get_instance()
    placeholders = ",".join(f":c{i}" for i in range(len(codes)))
    params: Dict[str, Any] = {f"c{i}": code for i, code in enumerate(codes)}
    params["d"] = before_date
    with db.session_scope() as session:
        rows = session.execute(
            text(
                f"select code, date, amount from stock_daily "
                f"where code in ({placeholders}) and date < :d order by code, date desc"
            ),
            params,
        ).fetchall()
    buckets: Dict[str, List[float]] = {}
    for code, _day, amount in rows:
        values = buckets.setdefault(str(code), [])
        if len(values) < window and amount:
            values.append(float(amount))
    return {str(code): sum(values) / len(values) for code, values in buckets.items() if values}
