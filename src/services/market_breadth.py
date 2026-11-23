# -*- coding: utf-8 -*-
"""市场宽度 / 情绪档：全市场涨跌停家数与上涨占比。

被两处复用：每日龙虎榜复盘（头部情绪档）与复盘验证账本（按情绪切分样本）。
口径：涨跌停按代码分档阈值（创业板/科创板 20cm，其余 10cm）；ST 的 5cm 不单独处理。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

COLD_LIMIT_DOWN = 60
WEAK_LIMIT_DOWN = 30
WARM_LIMIT_DOWN = 15
WARM_ADV_RATIO = 0.55


def label_for(limit_down: int, adv_ratio: Optional[float]) -> str:
    """情绪档：跌停家数为主，上涨占比为辅。"""
    if limit_down >= COLD_LIMIT_DOWN:
        return "退潮"
    if limit_down >= WEAK_LIMIT_DOWN:
        return "偏弱"
    if limit_down <= WARM_LIMIT_DOWN:
        return "偏暖"
    if adv_ratio is not None and adv_ratio >= WARM_ADV_RATIO:
        return "偏暖"
    return "中性"


def _limit_pct(code: str) -> float:
    return 19.5 if str(code).startswith(("300", "301", "688", "689")) else 9.5


def compute(db_path: Path, day: str) -> Dict[str, Any]:
    """单日宽度：跌停/涨停家数、上涨占比、中位涨跌幅、情绪档。"""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT code, pct_chg FROM stock_daily WHERE date = ?", (day,)).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        con.close()
    if not rows:
        return {}
    limit_down = limit_up = adv = total = 0
    pcts = []
    for code, pct in rows:
        if pct is None:
            continue
        total += 1
        value = float(pct)
        pcts.append(value)
        limit = _limit_pct(str(code))
        if value <= -limit:
            limit_down += 1
        elif value >= limit:
            limit_up += 1
        if value > 0:
            adv += 1
    if not total:
        return {}
    adv_ratio = adv / total
    median = sorted(pcts)[len(pcts) // 2] if pcts else None
    return {
        "date": day,
        "total": total,
        "limit_down": limit_down,
        "limit_up": limit_up,
        "adv_ratio": adv_ratio,
        "median_pct": median,
        "label": label_for(limit_down, adv_ratio),
    }


def compute_map(db_path: Path, days: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    return {day: item for day in days if (item := compute(db_path, day))}
