# -*- coding: utf-8 -*-
"""龙虎榜席位质量（观察层）：当日上榜个股的买入席位近期表现排序。

边界（写在方法定义与候选 why 里）：
- 龙虎榜盘后披露，只能用于次日及以后；
- 席位统计是「事件池内排序」，不是买入信号，也不代表席位身份=游资；
- 席位样本不足（默认 <5）或席位分不足（默认 <60）不产生候选；
- 候选仍走方法 universe（行业排除/流动性/ST 过滤），不绕开共用规则。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services.shortline import base

PROJECT_ROOT = Path(__file__).resolve().parents[4]
STATS_DIR = PROJECT_ROOT / "data" / "strategy_review" / "lhb"


def load_stats(as_of: str) -> Optional[Dict[str, Any]]:
    path = STATS_DIR / f"seat_stats_{as_of.replace('-', '')}.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value * 100:+.1f}%"


def _best_seat_per_code(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    best: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        if not code:
            continue
        current = best.get(code)
        if current is None or float(row.get("score") or 0) > float(current.get("score") or 0):
            best[code] = row
    return best


def discover(as_of: str, method: Dict[str, Any]) -> List[Dict[str, Any]]:
    payload = load_stats(as_of)
    if not payload:
        return []
    params = method.get("params") or {}
    min_samples = int(params.get("min_samples", 5))
    min_score = float(params.get("min_score", 60.0))
    include_institution = bool(params.get("include_institution", True))
    max_picks = int(params.get("max_picks", 8))

    table = base.universe(as_of, method)
    if table.empty:
        return []

    best = _best_seat_per_code(payload.get("today") or [])
    picks: List[Dict[str, Any]] = []
    for code, row in best.items():
        if code not in table.index:
            continue
        if int(row.get("samples") or 0) < min_samples:
            continue
        if float(row.get("score") or 0) < min_score:
            continue
        if row.get("institution") and not include_institution:
            continue
        net = row.get("net_buy")
        net_text = "—" if net is None else f"{float(net) / 1e4:.0f} 万"
        reason = str(row.get("reason") or "")[:30]
        why = [
            f"龙虎榜买入席位：{row.get('seat')}（样本 {int(row.get('samples') or 0)}、"
            f"胜率 {_pct(row.get('win_rate'))}、平均次日开盘溢价 {_pct(row.get('mean_premium'))}）",
            f"当日龙虎榜净买 {net_text}，上榜原因：{reason}",
            "观察层：席位统计是事件池内排序，不是买入信号；席位≠游资身份",
        ]
        candidate = base.build_candidate(
            code, table.loc[code], as_of=as_of, why=why, method_id=method["id"]
        )
        candidate["seat_score"] = round(float(row.get("score") or 0), 2)
        candidate["seat"] = row.get("seat")
        picks.append(candidate)

    picks.sort(key=lambda item: item.get("seat_score") or 0, reverse=True)
    return picks[:max_picks]
