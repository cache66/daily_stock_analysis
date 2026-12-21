# -*- coding: utf-8 -*-
"""今日聚焦池：把「注意力」「资金」「结构」三条线合到一起，只出 10~15 只。

用户口径（2026-11-27）：
「现在每天复盘质量不高，人的精力有限，观察十几个股票就行，比如最近的国产替代，
华胜天成、常山北明等」。

为什么不是再造一个方法：现有的「按方法」清单各自只回答一半问题——
`hotspot` 只看日线结构（会给出青岛啤酒这种 20 日超额但今天没人看的票），
`lhb_seat` 只看席位（天天都有票命中，噪音大），热榜只看注意力（涨跌都有可能）。
用户要的是「今天到底该盯哪十几只」，所以这里把三条线合成一个加权分数：
**任一维度命中即可入围，多维度命中排前**（不是三线同时满足的交集）。

1. **注意力**：东财人气榜 / 飙升榜命中，或热度关键词与今天的主线概念重合；
2. **资金**：龙虎榜有净买 / 涨停主动性分数高；
3. **结构**（权重最高，2026-12-21）：20 日跑赢全市场中位、站上 MA20（避免纯情绪票）。

权重（2026-12-21 回测调整）：结构 30 > 龙虎榜 20 > 人气榜 14 = 飙升榜 14 =
涨停 14 > 主线概念 8；旧版注意力占 68 分，排名几乎是热榜复制。

每只票给 `score`（0~100）+ `reasons`（为什么进池）+ `tags`（主线概念），
**不做买卖建议**，只回答「今天先看哪几只」。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "focus_pool"
SCHEMA = 1
DEFAULT_SIZE = 12

WEIGHTS = {
    "hot_rank": 14,      # 人气榜前 20
    "hot_up": 14,        # 飙升榜（当天新进注意力）
    "concept": 8,        # 属于今天的主线概念
    "lhb": 20,           # 龙虎榜净买
    "limit_up": 14,      # 涨停 / 主动性
    "structure": 30,     # 结构（跑赢 + 站上 MA20）
}
MAX_SCORE = sum(WEIGHTS.values())

# 11~13 个交易日回测（2026-11/12）：权重 14/14/8/20/14/30 时 1/3 日相对全市场中位
# 超额 +1.9/+1.5pp，优于旧权重 26/24/18/16/14/12 的 +1.1/-0.4pp；资金/涨停/结构
# 的强度（净买金额、主动性、20 日超额）继续作为理由展示，但不连续缩放分数——
# 回测显示连续缩放会稀释结构权重，3 日超额反而降到 +1.0pp 左右。

# 与每日复盘页口径一致：北交所（4/8/920）和科创板（688/689）不展示，
# 聚焦池也不该占用名额（否则页面事后剔除后只剩 11 只）。
HIDDEN_BOARD_PREFIXES = ("4", "8", "920", "688", "689")


def _cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"focus_{as_of.replace('-', '')}.json"


def _f(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _is_hidden_board(code: str) -> bool:
    """北交所 / 科创板：页面不展示，聚焦池也不选。"""
    text = str(code or "").strip()
    return text.startswith(HIDDEN_BOARD_PREFIXES)


def _degraded_dimensions(
    *, lhb_count: int, limit_up_count: int, metrics_count: int
) -> List[str]:
    """缺失的资金/结构维度：只剩注意力分的快照要标降级，不能冒充完整聚焦池。"""
    degraded: List[str] = []
    if lhb_count == 0:
        degraded.append("lhb")
    if limit_up_count == 0:
        degraded.append("limit_up")
    if metrics_count == 0:
        degraded.append("structure")
    return degraded


def _status_for(picked: List[Dict[str, Any]], degraded: List[str]) -> str:
    if not picked:
        return "pending"
    return "degraded" if degraded else "ok"


def _top_concepts(hot_board: Optional[Dict[str, Any]], *, min_count: int = 2) -> Set[str]:
    """今天的主线概念：热榜里出现 ≥min_count 次的概念。"""
    if not hot_board:
        return set()
    return {
        str(item.get("concept"))
        for item in (hot_board.get("hot_concepts") or [])
        if int(item.get("count") or 0) >= min_count and item.get("concept")
    }


def _index_hot(hot_board: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """code → {rank, up_rank, rank_jump, keywords}。

    ``up_rows`` 是飙升榜单独一组（没有 ``up_rank`` 字段，也没有与 ``rows``
    合并），按 ``board == "up"`` 或 ``rank_jump`` 识别；只有两榜同票时
    ``rank_jump`` 会写回人气榜行（2026-12-21 修复：此前读不存在的 up_rank
    导致飙升榜 24 分权重从未生效）。
    """
    index: Dict[str, Dict[str, Any]] = {}
    if not hot_board:
        return index
    for row in hot_board.get("rows") or []:
        index[str(row.get("code"))] = {
            "rank": row.get("rank"),
            "up_rank": row.get("up_rank"),
            "rank_jump": row.get("rank_jump"),
            "keywords": row.get("keywords") or [],
            "name": row.get("name"),
            "change_pct": row.get("change_pct"),
        }
    for row in hot_board.get("up_rows") or []:
        code = str(row.get("code"))
        existing = index.setdefault(code, {"rank": None, "keywords": row.get("keywords") or []})
        is_up = bool(row.get("up_rank")) or row.get("board") == "up" or bool(row.get("rank_jump"))
        if is_up:
            existing["up_rank"] = row.get("up_rank") or 1
        existing["rank_jump"] = row.get("rank_jump")
        existing.setdefault("name", row.get("name"))
        existing.setdefault("change_pct", row.get("change_pct"))
        if not existing.get("keywords"):
            existing["keywords"] = row.get("keywords") or []
    return index


def _index_lhb(lhb: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    for row in (lhb or {}).get("today") or []:
        code = str(row.get("code") or "")
        if code:
            index[code] = row
    for seat in (lhb or {}).get("seat_view") or []:
        for stock in seat.get("stocks") or []:
            code = str(stock.get("code") or "")
            if code and code not in index:
                index[code] = stock
    return index


def _index_limit_up(review: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    for row in (review or {}).get("limit_up") or []:
        code = str(row.get("code") or "")
        if code:
            index[code] = row
    return index


def build_focus_pool(
    as_of: str,
    *,
    hot_board: Optional[Dict[str, Any]] = None,
    lhb: Optional[Dict[str, Any]] = None,
    review: Optional[Dict[str, Any]] = None,
    structure: Optional[Iterable[Dict[str, Any]]] = None,
    metrics: Optional[Mapping[str, Dict[str, Any]]] = None,
    size: int = DEFAULT_SIZE,
    concept_min_count: int = 2,
) -> Dict[str, Any]:
    """三条线加权排序。所有入参都是已落盘的只读数据，本函数不联网。

    **任一来源命中即可入围**（并集），再按权重加权排序；不是三线同时满足的交集。
    ``structure`` 是「结构候选」（可来自 ``hotspot`` 等方法的 candidates），
    用来给不在热榜但结构好的票兜底；``metrics`` 是本地日线计算的
    code→结构指标（20 日超额、MA20 偏离），覆盖所有热榜/资金候选，
    避免非 hotspot 候选被误标成「结构未确认」。
    """
    hot = _index_hot(hot_board)
    lhb_index = _index_lhb(lhb)
    limit_index = _index_limit_up(review)
    structure_index: Dict[str, Dict[str, Any]] = {}
    for row in structure or []:
        code = str(row.get("code") or "")
        if code:
            structure_index[code] = row
    metrics_index: Dict[str, Dict[str, Any]] = {
        str(code): row for code, row in (metrics or {}).items() if isinstance(row, dict)
    }
    main_concepts = _top_concepts(hot_board, min_count=concept_min_count)

    universe: Set[str] = set(hot) | set(lhb_index) | set(limit_index)
    # 结构候选只作兜底：不在热榜也不在资金面的票，最多给结构分，进不了前列
    universe |= set(structure_index)

    rows: List[Dict[str, Any]] = []
    for code in universe:
        hot_row = hot.get(code) or {}
        lhb_row = lhb_index.get(code) or {}
        limit_row = limit_index.get(code) or {}
        struct_row = {
            **(structure_index.get(code) or {}),
            **(metrics_index.get(code) or {}),
        }

        score = 0.0
        reasons: List[str] = []
        tags: List[str] = []
        name = (
            hot_row.get("name")
            or lhb_row.get("name")
            or limit_row.get("name")
            or struct_row.get("name")
            or ""
        )
        # ST / 退市整理股不进聚焦池（用户口径 2026-11-28：这类不做）
        upper = name.upper().replace(" ", "")
        if "ST" in upper or "退" in name:
            continue
        # 北交所 / 科创板页面不展示，也不占用聚焦池名额（2026-12-21）
        if _is_hidden_board(code):
            continue

        rank = hot_row.get("rank")
        if rank and int(rank) <= 20:
            score += WEIGHTS["hot_rank"] * (1 - (int(rank) - 1) / 20)
            reasons.append(f"人气榜第 {int(rank)}")
        up_rank = hot_row.get("up_rank")
        if up_rank:
            jump = int(hot_row.get("rank_jump") or 0)
            score += WEIGHTS["hot_up"]
            reasons.append(f"飙升榜 +{jump} 位（当天新进注意力）")

        matched = [k["concept"] for k in hot_row.get("keywords") or [] if k["concept"] in main_concepts]
        if matched:
            score += WEIGHTS["concept"]
            tags = matched[:3]
            reasons.append(f"属于今天主线：{'、'.join(tags)}")

        net_buy = _f(lhb_row.get("net_buy"))
        if net_buy and net_buy > 0:
            score += WEIGHTS["lhb"]
            reasons.append(f"龙虎榜净买 {net_buy / 1e4:.0f} 万")

        if limit_row:
            initiative = (limit_row.get("initiative") or {}).get("score")
            score += WEIGHTS["limit_up"]
            if initiative is not None:
                reasons.append(f"涨停（主动性 {float(initiative):.0f}）")
            else:
                reasons.append("涨停")

        excess = _f(struct_row.get("excess20_pp"))
        dist = _f(struct_row.get("dist_ma20"))
        structure_confirmed = False
        structure_missing_ma20 = False
        structure_state = "missing"
        if excess is not None and excess > 0:
            if dist is not None and dist >= 0:
                # 只有「跑赢 + 站上 MA20」同时成立才给结构分
                score += WEIGHTS["structure"]
                reasons.append(f"20 日超额 +{excess:.1f}pp，站稳 MA20")
                structure_confirmed = True
                structure_state = "confirmed"
            elif dist is None:
                # MA20 缺失：超额如实展示，但不能下「站稳」结论，也不加分（2026-12-07）
                structure_missing_ma20 = True
                structure_state = "missing_ma20"
                reasons.append(f"20 日超额 +{excess:.1f}pp（MA20 数据缺失，结构未确认）")
            else:
                structure_state = "below_ma20"
        elif excess is not None:
            structure_state = "underperform"

        if not reasons:
            continue

        change = _f(hot_row.get("change_pct"))
        if change is None:
            change = _f(limit_row.get("change_pct"))
        rows.append(
            {
                "code": code,
                "name": name,
                "change_pct": change,
                "score": round(score / MAX_SCORE * 100, 1),
                "reasons": reasons,
                "tags": tags,
                "hot_rank": rank,
                "up_rank": up_rank,
                "rank_jump": hot_row.get("rank_jump"),
                "net_buy": net_buy,
                "in_hot": bool(hot_row),
                "in_lhb": bool(lhb_row),
                "in_limit_up": bool(limit_row),
                # 结构是否被确认（跑赢 + 站上 MA20）；其余状态用于界面/优先核查写清缺口
                "in_structure": structure_confirmed,
                "structure_missing_ma20": structure_missing_ma20,
                "structure_state": structure_state,
                "excess20_pp": round(excess, 2) if excess is not None else None,
                "dist_ma20": round(dist, 4) if dist is not None else None,
            }
        )

    rows.sort(key=lambda row: (-row["score"], -(row.get("net_buy") or 0)))
    picked = rows[: max(1, size)]
    degraded = _degraded_dimensions(
        lhb_count=len(lhb_index),
        limit_up_count=len(limit_index),
        metrics_count=len(metrics_index),
    )

    return {
        "schema": SCHEMA,
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": _status_for(picked, degraded),
        "degraded": degraded,
        "rows": picked,
        "truncated": max(0, len(rows) - len(picked)),
        "coverage": {
            "hot": len(hot),
            "lhb": len(lhb_index),
            "limit_up": len(limit_index),
            "structure": len(structure_index),
            "structure_metrics": len(metrics_index),
            "scored": len(rows),
        },
        "main_concepts": sorted(main_concepts),
        "limitations": [
            "只回答「今天先看哪几只」，不是买卖建议，也不给目标价",
            "热榜是注意力不是资金：人气高的票可能当天在跌（榜单里混有下跌票）",
            "资金与结构按权重计分（权重高于旧版）；缺龙虎榜/涨停/结构指标时仅剩注意力分，status 标 degraded",
            "龙虎榜是盘后披露，只能用于次日及以后",
        ],
    }


def save_focus_pool(as_of: str, payload: Dict[str, Any]) -> Path:
    path = _cache_path(as_of)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


def load_focus_pool(as_of: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(as_of)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) and payload.get("schema") == SCHEMA else None


def latest_focus_pool(as_of: str) -> Optional[Dict[str, Any]]:
    if not CACHE_DIR.is_dir():
        return None
    compact = as_of.replace("-", "")
    candidates = sorted(
        path for path in CACHE_DIR.glob("focus_*.json") if path.stem.replace("focus_", "") <= compact
    )
    for path in reversed(candidates):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("schema") == SCHEMA:
            return payload
    return None
