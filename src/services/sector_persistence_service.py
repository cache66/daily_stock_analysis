# -*- coding: utf-8 -*-
"""强势板块持续性跟踪（多日口径）。

用户口径（2026-12-24）：
- 不要「每天排一次的强度榜」，要看**一段时间**里反复被市场选择的板块；
- 中间可以调整，但板块里一直有个股走强（涨停 / 新高）；
- 强度证据：板块涨停家数、资金净流入、行业指数新高、相对全行业中位数超额；
- 熊市里 20 日持续强很少，窗口按 3 / 5 / 10 / 20 个交易日同时看。

数据只读本地缓存，不联网：

* ``data/cache/market_review/board_quotes_<YYYYMMDD>.json`` 每日行业板块行情
* ``data/cache/market_review/review_<YYYYMMDD>.json`` 当日复盘（行业涨停/炸板、涨停股）
* ``data/cache/ths_industry_flow/<YYYYMMDD>/summary.json`` 行业资金净流入
* ``data/cache/ths_industry_flow/<YYYYMMDD>/index_<行业>.json`` 行业指数日线（新高）
* ``data/cache/hot_board/hot_<YYYYMMDD>.json`` 热榜概念集中度与热门股概念标签

产物：``data/cache/sector_persistence/sector_<YYYYMMDD>.json``（同日重跑覆盖，幂等）。
"""

from __future__ import annotations

import csv
import json
import logging
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .adjusted_ohlc import adjusted_ohlc_exprs, stock_daily_columns

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MARKET_REVIEW_DIR = PROJECT_ROOT / "data" / "cache" / "market_review"
INDUSTRY_FLOW_DIR = PROJECT_ROOT / "data" / "cache" / "ths_industry_flow"
HOT_BOARD_DIR = PROJECT_ROOT / "data" / "cache" / "hot_board"
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "sector_persistence"
WATCHLIST_PATH = PROJECT_ROOT / "config" / "sector_watchlist.json"
CATALYST_WATCHLIST_PATH = PROJECT_ROOT / "config" / "catalyst_watchlist.json"
BOARD_ALIAS_PATH = PROJECT_ROOT / "config" / "board_alias_ths.json"
DEFAULT_STOCK_DB = PROJECT_ROOT / "data" / "stock_analysis.db"
PROFILE_DIR = PROJECT_ROOT / "data" / "cache" / "profile"

SCHEMA = 2
WINDOWS: Tuple[int, ...] = (3, 5, 10, 20)
MAX_HISTORY_DAYS = 20
TOP_INDUSTRIES = 30
TOP_CONCEPTS = 20
MAX_INDUSTRY_ROWS = 30
TRAJECTORY_DAYS = 10
SNAPSHOT_STOCK_LIMIT = 6
DETAIL_STOCK_LIMIT = 20
KLINE_DAYS = 30

# 行业「强日」：必须有硬证据（涨停或指数新高），并且有资金流入或跑赢全行业中位数。
# 概念「活跃日」：热榜/热门股标签命中数 >= 3；「强日」>= 5。
CONCEPT_ACTIVE_HEAT = 3
CONCEPT_STRONG_HEAT = 5
# 板块代表股过滤：ST/退 排除；近 5 日或 10 日至少一个为正；近 3 日跌幅超过 3% 视为转弱；最新交易日跌幅不超过 5%。
CONCEPT_STOCK_WEAK_DAY_PCT = -5.0
CONCEPT_STOCK_WEAK_3D_PCT = -3.0

INDUSTRY_STATUSES = ("持续强", "调整中", "升温", "间歇", "退潮", "观察")
CONCEPT_STATUSES = ("持续活跃", "升温", "间歇活跃", "降温", "观察")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _stamp(value: str) -> str:
    return str(value or "").replace("-", "")


def _dash(value: str) -> str:
    text = str(value or "")
    if len(text) == 8 and "-" not in text:
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), digits)


def _ratio(value: float, total: int) -> float:
    return round(float(value) / float(total), 3) if total else 0.0


def _is_elastic(code: Any) -> bool:
    """创业板（300/301）20cm 弹性标记；只做展示标签，不改变入选。"""
    text = str(code or "").strip()
    return text.startswith(("300", "301"))


def _is_hidden_market_code(code: Any) -> bool:
    """北交所（4/8/920）与科创板（688/689）：与工作台展示层一致，不进代表股。"""
    text = str(code or "").strip()
    return text.startswith(("4", "8", "688", "689", "920"))


def _normalize_board_name(name: str) -> str:
    """与 market_review_service 保持同一套板块名归一化（去掉后缀/罗马数字）。"""
    text = str(name or "").strip()
    for suffix in ("行业", "板块"):
        if text.endswith(suffix) and len(text) > len(suffix) + 1:
            text = text[: -len(suffix)]
    for token in ("Ⅱ", "Ⅲ", "Ⅳ", "II", "III"):
        text = text.replace(token, "")
    return text.strip()


def _load_board_alias(path: Optional[Path] = None) -> Dict[str, List[str]]:
    payload = _load_json(Path(path or BOARD_ALIAS_PATH))
    if not isinstance(payload, dict):
        return {}
    alias: Dict[str, List[str]] = {}
    for key, value in payload.items():
        if str(key).startswith("_"):
            continue
        if isinstance(value, str):
            alias[str(key)] = [value]
        elif isinstance(value, list):
            alias[str(key)] = [str(item) for item in value if str(item).strip()]
    return alias


def _resolve_board_name(
    industry: str,
    quotes: Dict[str, Dict[str, Any]],
    alias: Dict[str, List[str]],
) -> Optional[str]:
    """把复盘里的行业名（东财截断名/申万名）匹配到同日板块行情名。"""
    if not quotes or not str(industry or "").strip():
        return None
    if industry in quotes:
        return industry
    target = _normalize_board_name(industry)
    if not target:
        return None
    normalized = {_normalize_board_name(name): name for name in quotes}
    if target in normalized:
        return normalized[target]
    for board_name, alternatives in alias.items():
        if board_name not in quotes:
            continue
        if any(_normalize_board_name(item) == target for item in alternatives):
            return board_name
    best_name, best_len = None, 0
    for name in quotes:
        norm = _normalize_board_name(name)
        if len(norm) < 2:
            continue
        if (norm.startswith(target) or target.startswith(norm)) and len(norm) > best_len:
            best_name, best_len = name, len(norm)
    return best_name


# ---------------------------------------------------------------------------
# 缓存读取
# ---------------------------------------------------------------------------

def _load_board_quote_records(
    as_of: str,
    market_review_dir: Path,
) -> Tuple[List[Tuple[str, Dict[str, Any]]], int]:
    """按日期升序返回同源、同口径的每日板块行情；同时返回被剔除的异源天数。"""
    as_of_stamp = _stamp(as_of)
    records: List[Tuple[str, Dict[str, Any]]] = []
    for path in sorted(Path(market_review_dir).glob("board_quotes_*.json")):
        stamp = path.stem.replace("board_quotes_", "")
        if not stamp.isdigit() or len(stamp) != 8:
            continue
        if as_of_stamp and stamp > as_of_stamp:
            continue
        payload = _load_json(path)
        if not isinstance(payload, dict):
            continue
        quotes = payload.get("quotes")
        if not isinstance(quotes, dict) or not quotes:
            continue
        records.append((stamp, payload))
    if not records:
        return [], 0

    sources = Counter(str(payload.get("source") or "") for _, payload in records)
    primary_source = sources.most_common(1)[0][0]
    same_source = [
        (stamp, payload)
        for stamp, payload in records
        if str(payload.get("source") or "") == primary_source
    ]
    max_quotes = max(len(payload["quotes"]) for _, payload in same_source)
    selected = [
        (stamp, payload)
        for stamp, payload in same_source
        if len(payload["quotes"]) >= max(2, int(max_quotes * 0.6))
    ]
    excluded = len(records) - len(selected)
    return selected[-MAX_HISTORY_DAYS:], excluded


def _load_review_dates(as_of: str, market_review_dir: Path) -> List[str]:
    as_of_stamp = _stamp(as_of)
    dates: List[str] = []
    for path in sorted(Path(market_review_dir).glob("review_*.json")):
        stamp = path.stem.replace("review_", "")
        if not stamp.isdigit() or len(stamp) != 8:
            continue
        if as_of_stamp and stamp > as_of_stamp:
            continue
        dates.append(stamp)
    return dates[-MAX_HISTORY_DAYS:]


def _load_industry_flows(
    stamp: str,
    industry_flow_dir: Path,
) -> Dict[str, Dict[str, Optional[float]]]:
    """行业资金净流入（亿元）。优先 summary.json，缺失时退回 即时.json。"""
    day_dir = Path(industry_flow_dir) / stamp
    summary = _load_json(day_dir / "summary.json")
    flows: Dict[str, Dict[str, Optional[float]]] = {}
    if isinstance(summary, list):
        for row in summary:
            if not isinstance(row, dict):
                continue
            industry = str(row.get("industry") or "").strip()
            if not industry:
                continue
            flows[industry] = {
                "net_yi": _num(row.get("net_yi")),
                "amount_yi": _num(row.get("amount_yi")),
            }
    if flows:
        return flows
    now_rows = _load_json(day_dir / "即时.json")
    if isinstance(now_rows, list):
        for row in now_rows:
            if not isinstance(row, dict):
                continue
            industry = str(row.get("industry") or "").strip()
            if not industry:
                continue
            flows[industry] = {
                "net_yi": _num(row.get("net")),
                "amount_yi": _num(row.get("amount_yi")),
            }
    return flows


def _load_index_histories(
    stamps: Sequence[str],
    industry_flow_dir: Path,
) -> Dict[str, List[Dict[str, Any]]]:
    """每个行业取最近一份可用的行业指数日线（date 升序）。"""
    histories: Dict[str, List[Dict[str, Any]]] = {}
    for stamp in reversed(list(stamps)):
        day_dir = Path(industry_flow_dir) / stamp
        if not day_dir.is_dir():
            continue
        for path in day_dir.glob("index_*.json"):
            name = path.stem[len("index_"):]
            if name in histories:
                continue
            rows = _load_json(path)
            if isinstance(rows, list):
                histories[name] = rows
    return histories


def _is_new_high(history: Optional[Sequence[Dict[str, Any]]], day: str) -> Optional[bool]:
    """行业指数在 ``day`` 是否创近 20 个交易日新高；历史不足/无该日数据返回 None。"""
    if not history:
        return None
    closes: List[Tuple[str, float]] = []
    for row in history:
        if not isinstance(row, dict):
            continue
        close = _num(row.get("close"))
        date_text = str(row.get("date") or "")
        if close is None or not date_text:
            continue
        closes.append((date_text, close))
    closes.sort(key=lambda item: item[0])
    index = next((i for i, (date_text, _) in enumerate(closes) if date_text == day), None)
    if index is None or index < 20:
        return None
    previous = [close for _, close in closes[index - 20:index]]
    return closes[index][1] >= max(previous)


def _load_review_industry_data(
    review_path: Path,
    quotes: Dict[str, Dict[str, Any]],
    alias: Dict[str, List[str]],
) -> Tuple[Dict[str, Dict[str, int]], Dict[str, List[Dict[str, Any]]], bool]:
    payload = _load_json(review_path)
    counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"limit_up": 0, "broken": 0})
    stocks: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if not isinstance(payload, dict):
        return counts, stocks, False
    for industry, stat in (payload.get("sector_counts") or {}).items():
        if not isinstance(stat, dict):
            continue
        board = _resolve_board_name(industry, quotes, alias)
        if not board:
            continue
        counts[board]["limit_up"] += int(stat.get("limit_up") or 0)
        counts[board]["broken"] += int(stat.get("broken") or 0)
    seen: Dict[str, set] = defaultdict(set)
    for item in payload.get("limit_up") or []:
        if not isinstance(item, dict):
            continue
        board = _resolve_board_name(str(item.get("industry") or ""), quotes, alias)
        if not board:
            continue
        code = str(item.get("code") or "").strip()
        key = code or str(item.get("name") or "")
        if key and key in seen[board]:
            continue
        if key:
            seen[board].add(key)
        stocks[board].append(
            {
                "code": code or None,
                "name": str(item.get("name") or "").strip() or None,
                "boards": _num(item.get("boards")),
                "limit_stat": item.get("limit_stat"),
                "elastic": _is_elastic(code),
            }
        )
    return counts, stocks, True


def _load_watchlist(path: Optional[Path]) -> List[Dict[str, Any]]:
    payload = _load_json(Path(path or WATCHLIST_PATH))
    if not isinstance(payload, dict):
        return []
    items = payload.get("watch_sectors") or payload.get("sectors") or []
    out: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("key") or "").strip()
        if not label:
            continue
        out.append(
            {
                "key": str(item.get("key") or label),
                "label": label,
                "keywords": [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()],
                "industries": [str(i).strip() for i in (item.get("industries") or []) if str(i).strip()],
            }
        )
    return out


def _load_catalysts(path: Optional[Path]) -> List[Dict[str, Any]]:
    payload = _load_json(Path(path or CATALYST_WATCHLIST_PATH))
    if not isinstance(payload, dict):
        return []
    items = payload.get("items") or []
    out: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        keywords = [str(k).strip() for k in (item.get("keywords") or []) if str(k).strip()]
        if label and keywords:
            out.append({"label": label, "keywords": keywords})
    return out


def _match_catalysts(text: str, catalysts: Sequence[Dict[str, Any]]) -> List[str]:
    lowered = str(text or "").casefold()
    if not lowered:
        return []
    labels: List[str] = []
    for item in catalysts:
        if any(keyword.casefold() in lowered for keyword in item["keywords"]):
            label = item["label"]
            if label not in labels:
                labels.append(label)
    return labels


# ---------------------------------------------------------------------------
# 行业持续性
# ---------------------------------------------------------------------------

def _industry_window(
    day_map: Dict[str, Dict[str, Any]],
    date_list: Sequence[str],
) -> Dict[str, Any]:
    present = [day_map[d] for d in date_list if d in day_map]
    count = len(present)
    if not count:
        return {
            "days": 0,
            "expected_days": len(date_list),
            "strong_days": 0,
            "strong_ratio": 0.0,
            "high_days": 0,
            "limit_up_days": 0,
            "limit_up_total": 0,
            "inflow_days": 0,
            "inflow_total_yi": 0.0,
            "new_high_days": 0,
            "outperform_days": 0,
            "down_days": 0,
            "anti_drop_days": 0,
            "return_pct": 0.0,
        }
    strong_days = sum(1 for d in present if d.get("is_strong"))
    high_days = sum(1 for d in present if d.get("points", 0) >= 3)
    limit_up_days = sum(1 for d in present if (d.get("limit_up") or 0) > 0)
    limit_up_total = sum(int(d.get("limit_up") or 0) for d in present)
    inflow_days = sum(1 for d in present if d.get("net_yi") is not None and d["net_yi"] > 0)
    inflow_total = sum(d["net_yi"] for d in present if d.get("net_yi") is not None)
    new_high_days = sum(1 for d in present if d.get("new_high") is True)
    outperform_days = sum(1 for d in present if d.get("outperform"))
    down_days = sum(1 for d in present if d.get("market_down"))
    anti_drop_days = sum(1 for d in present if d.get("market_down") and d.get("outperform"))
    compounded = 1.0
    for d in present:
        compounded *= 1.0 + float(d.get("change_pct") or 0.0) / 100.0
    return {
        "days": count,
        "expected_days": len(date_list),
        "strong_days": strong_days,
        "strong_ratio": _ratio(strong_days, count),
        "high_days": high_days,
        "limit_up_days": limit_up_days,
        "limit_up_total": limit_up_total,
        "inflow_days": inflow_days,
        "inflow_total_yi": _round(inflow_total, 2),
        "new_high_days": new_high_days,
        "outperform_days": outperform_days,
        "down_days": down_days,
        "anti_drop_days": anti_drop_days,
        "return_pct": _round((compounded - 1.0) * 100.0, 2),
    }


def _industry_status(windows: Dict[str, Dict[str, Any]]) -> str:
    r3 = float(windows["3"]["strong_ratio"])
    r5 = float(windows["5"]["strong_ratio"])
    r10 = float(windows["10"]["strong_ratio"])
    r20 = float(windows["20"]["strong_ratio"])
    if r10 >= 0.5:
        return "持续强" if r5 >= 0.4 else "调整中"
    if r3 >= 0.66 and r5 >= 0.6:
        return "升温"
    if r20 >= 0.45:
        return "调整中"
    if r20 >= 0.35:
        return "间歇"
    if r10 <= 0.15 and r5 <= 0.2:
        return "退潮"
    return "观察"


def _industry_score(windows: Dict[str, Dict[str, Any]]) -> float:
    r3 = float(windows["3"]["strong_ratio"])
    r5 = float(windows["5"]["strong_ratio"])
    r10 = float(windows["10"]["strong_ratio"])
    r20 = float(windows["20"]["strong_ratio"])
    bonus = min(int(windows["10"]["limit_up_days"]), 10) * 0.5 + min(
        int(windows["5"]["inflow_days"]), 5
    ) * 0.5
    return round(100.0 * (0.45 * r10 + 0.25 * r20 + 0.20 * r5 + 0.10 * r3) + bonus, 1)


def _build_industry_rows(
    *,
    as_of: str,
    market_review_dir: Path,
    industry_flow_dir: Path,
    alias: Dict[str, List[str]],
    watch_items: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Any]]:
    records, excluded_days = _load_board_quote_records(as_of, market_review_dir)
    if not records:
        return [], [], {"excluded_days": excluded_days, "trade_dates": []}

    trade_dates = [stamp for stamp, _ in records]
    trade_dash = {stamp: _dash(stamp) for stamp in trade_dates}
    histories = _load_index_histories(trade_dates, industry_flow_dir)

    board_universe: List[str] = []
    seen_boards = set()
    for _, payload in records:
        for name in payload["quotes"]:
            if name not in seen_boards:
                seen_boards.add(name)
                board_universe.append(name)

    daily: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    latest_stocks: Dict[str, List[Dict[str, Any]]] = {}
    industry_stock_days: Dict[str, Dict[str, set]] = defaultdict(dict)
    review_missing = 0

    for stamp in trade_dates:
        payload = dict(records)[stamp]
        quotes = payload.get("quotes") or {}
        flows = _load_industry_flows(stamp, industry_flow_dir)
        counts, stocks, has_review = _load_review_industry_data(
            Path(market_review_dir) / f"review_{stamp}.json", quotes, alias
        )
        if not has_review:
            review_missing += 1
        changes = [
            _num(quote.get("change_pct"))
            for quote in quotes.values()
            if isinstance(quote, dict)
        ]
        known_changes = sorted(v for v in changes if v is not None)
        median = known_changes[len(known_changes) // 2] if known_changes else 0.0
        market_down = median < 0
        day = trade_dash[stamp]

        for board in board_universe:
            quote = quotes.get(board)
            if not isinstance(quote, dict):
                continue
            change_pct = _num(quote.get("change_pct")) or 0.0
            net_yi = (flows.get(board) or {}).get("net_yi")
            amount_yi = (flows.get(board) or {}).get("amount_yi")
            limit_up = int((counts.get(board) or {}).get("limit_up") or 0)
            broken = int((counts.get(board) or {}).get("broken") or 0)
            new_high = _is_new_high(histories.get(board), day)
            outperform = change_pct > median
            signals = {
                "limit_up": limit_up > 0,
                "inflow": net_yi is not None and net_yi > 0,
                "new_high": new_high is True,
                "outperform": outperform,
            }
            points = sum(1 for value in signals.values() if value)
            is_strong = bool(
                (signals["limit_up"] or signals["new_high"])
                and (signals["inflow"] or signals["outperform"])
            )
            daily[board][stamp] = {
                "date": day,
                "change_pct": round(change_pct, 3),
                "up": _num(quote.get("up")),
                "down": _num(quote.get("down")),
                "leader": str(quote.get("leader") or "").strip() or None,
                "leader_change": _num(quote.get("leader_change")),
                "limit_up": limit_up,
                "broken": broken,
                "net_yi": _round(net_yi, 2) if net_yi is not None else None,
                "amount_yi": _round(amount_yi, 2) if amount_yi is not None else None,
                "new_high": new_high,
                "outperform": outperform,
                "market_down": market_down,
                "signals": signals,
                "points": points,
                "is_strong": is_strong,
            }

        latest_stocks[stamp] = stocks or {}
        for board, items in (stocks or {}).items():
            for stock in items:
                key = str(stock.get("code") or stock.get("name") or "").strip()
                if not key:
                    continue
                industry_stock_days[board].setdefault(key, set()).add(stamp)

    watch_industries: Dict[str, List[str]] = {}
    for item in watch_items:
        for name in item.get("industries") or []:
            watch_industries.setdefault(name, []).append(item["label"])

    latest_stamp = trade_dates[-1]
    rows: List[Dict[str, Any]] = []
    for board, day_map in daily.items():
        windows = {
            str(n): _industry_window(day_map, trade_dates[-n:]) for n in WINDOWS
        }
        status = _industry_status(windows)
        latest_day = day_map.get(latest_stamp) or day_map.get(
            max((s for s in day_map if s in trade_dash), default="")
        )
        latest_stocks_payload = []
        for stock in (latest_stocks.get(latest_stamp) or {}).get(board, [])[:6]:
            latest_stocks_payload.append(stock)
        trajectory = []
        for stamp in trade_dates[-TRAJECTORY_DAYS:]:
            entry = day_map.get(stamp)
            if not entry:
                trajectory.append({"date": trade_dash[stamp], "points": 0, "is_strong": False})
                continue
            trajectory.append(
                {
                    "date": entry["date"],
                    "change_pct": entry["change_pct"],
                    "points": entry["points"],
                    "is_strong": entry["is_strong"],
                    "limit_up": entry["limit_up"],
                    "net_yi": entry["net_yi"],
                    "new_high": entry["new_high"],
                }
            )
        rows.append(
            {
                "name": board,
                "status": status,
                "persistence_score": _industry_score(windows),
                "watch_labels": sorted(set(watch_industries.get(board, []))),
                "latest": latest_day or {},
                "latest_date": trade_dash.get(latest_stamp),
                "windows": windows,
                "trajectory": trajectory,
                "limit_up_stocks": latest_stocks_payload,
                "stock_count": len(industry_stock_days.get(board) or {}),
                "catalysts": [],
            }
        )

    rows.sort(
        key=lambda row: (
            -float(row["persistence_score"]),
            -int((row["latest"] or {}).get("points", 0)),
            row["name"],
        )
    )
    meta = {
        "excluded_days": excluded_days,
        "trade_dates": [trade_dash[stamp] for stamp in trade_dates],
        "review_missing_days": review_missing,
        "index_histories": len(histories),
    }
    return rows, [trade_dash[stamp] for stamp in trade_dates], meta


# ---------------------------------------------------------------------------
# 概念持续性（热榜）
# ---------------------------------------------------------------------------

def _concept_window(
    day_map: Dict[str, Dict[str, Any]],
    known_dates: set,
    date_list: Sequence[str],
) -> Dict[str, Any]:
    snapshot_dates = [d for d in date_list if d in known_dates]
    present = [day_map[d] for d in date_list if d in day_map]
    heat_total = sum(int(day.get("effective") or 0) for day in present)
    last_heat = 0
    if date_list:
        last_day = day_map.get(date_list[-1])
        if last_day:
            last_heat = int(last_day.get("effective") or 0)
    strong_days = sum(1 for d in present if d.get("strong"))
    active_days = sum(1 for d in present if d.get("active"))
    return {
        "days": len(date_list),
        "snapshot_days": len(snapshot_dates),
        "appear_days": len(present),
        "active_days": active_days,
        "strong_days": strong_days,
        "strong_ratio": _ratio(strong_days, max(1, len(snapshot_dates))),
        "heat_total": heat_total,
        "last_heat": last_heat,
    }


def _concept_status(windows: Dict[str, Dict[str, Any]]) -> str:
    s3 = int(windows["3"]["strong_days"])
    s5 = int(windows["5"]["strong_days"])
    s10 = int(windows["10"]["strong_days"])
    a10 = int(windows["10"]["active_days"])
    a20 = int(windows["20"]["active_days"])
    if s10 >= 5 or (s5 >= 3 and a10 >= 6):
        return "持续活跃"
    if s3 >= 2 and s10 < 5:
        return "升温"
    if a10 >= 5 or a20 >= 9:
        return "间歇活跃"
    if a10 <= 1 and a20 >= 4:
        return "降温"
    return "观察"


def _concept_score(windows: Dict[str, Dict[str, Any]]) -> float:
    r3 = float(windows["3"]["strong_ratio"])
    r5 = float(windows["5"]["strong_ratio"])
    r10 = float(windows["10"]["strong_ratio"])
    r20 = float(windows["20"]["strong_ratio"])
    bonus = min(int(windows["10"]["heat_total"]), 100) * 0.25
    return round(100.0 * (0.45 * r10 + 0.25 * r20 + 0.20 * r5 + 0.10 * r3) + bonus, 1)


def _build_concept_rows(
    *,
    as_of: str,
    market_review_dir: Path,
    hot_board_dir: Path,
    watch_items: Sequence[Dict[str, Any]],
    catalysts: Sequence[Dict[str, Any]],
    db_path: Optional[Path] = None,
    profile_dir: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Any]]:
    concept_dates = _load_review_dates(as_of, market_review_dir)
    if not concept_dates:
        return [], [], {"trade_dates": [], "snapshot_dates": 0}

    known_dates: set = set()
    daily: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    stock_meta: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]] = defaultdict(dict)
    for stamp in concept_dates:
        payload = _load_json(Path(hot_board_dir) / f"hot_{stamp}.json")
        if not isinstance(payload, dict):
            continue
        known_dates.add(stamp)
        day_concepts: Dict[str, Dict[str, Any]] = {}

        for entry in payload.get("hot_concepts") or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("concept") or "").strip()
            if not name:
                continue
            bucket = day_concepts.setdefault(name, {"heat": 0, "stocks": {}})
            bucket["heat"] = max(bucket["heat"], int(_num(entry.get("count")) or 0))

        for row in list(payload.get("rows") or []) + list(payload.get("up_rows") or []):
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip()
            stock_name = str(row.get("name") or code).strip()
            stock_info = {
                "code": code or None,
                "name": stock_name or None,
                "change_pct": _num(row.get("change_pct")),
                "rank": _num(row.get("rank")),
            }
            row_heat: Dict[str, Optional[float]] = {}
            for keyword in row.get("keywords") or []:
                if not isinstance(keyword, dict):
                    continue
                keyword_concept = str(keyword.get("concept") or "").strip()
                if keyword_concept:
                    row_heat[keyword_concept] = _num(keyword.get("heat"))
            for concept in row.get("concept_boards") or []:
                name = str(concept).strip()
                if not name:
                    continue
                bucket = day_concepts.setdefault(name, {"heat": 0, "stocks": {}})
                key = code or stock_name
                if key:
                    info = {**stock_info, "heat": row_heat.get(name)}
                    existing = bucket["stocks"].get(key)
                    if existing:
                        previous_heat = _num(existing.get("heat"))
                        next_heat = _num(info.get("heat"))
                        existing["heat"] = max(previous_heat or 0.0, next_heat or 0.0) or None
                        ranks = [
                            value
                            for value in (existing.get("rank"), info.get("rank"))
                            if value is not None
                        ]
                        existing["rank"] = min(ranks) if ranks else None
                    else:
                        bucket["stocks"][key] = info

        for name, bucket in day_concepts.items():
            heat = int(bucket["heat"] or 0)
            hits = len(bucket["stocks"])
            effective = max(heat, hits)
            daily[name][stamp] = {
                "date": _dash(stamp),
                "heat": heat,
                "hits": hits,
                "effective": effective,
                "present": effective > 0,
                "active": effective >= CONCEPT_ACTIVE_HEAT,
                "strong": effective >= CONCEPT_STRONG_HEAT,
            }
            for code, info in bucket["stocks"].items():
                day_bucket = stock_meta[name].setdefault(code, {})
                previous = day_bucket.get(stamp)
                if previous is None:
                    day_bucket[stamp] = dict(info)
                else:
                    if not previous.get("name") and info.get("name"):
                        previous["name"] = info["name"]
                    ranks = [
                        value
                        for value in (previous.get("rank"), info.get("rank"))
                        if value is not None
                    ]
                    previous["rank"] = min(ranks) if ranks else None
                    previous["heat"] = max(
                        _num(previous.get("heat")) or 0.0,
                        _num(info.get("heat")) or 0.0,
                    ) or None

    watch_keywords: Dict[str, List[str]] = {}
    for item in watch_items:
        for keyword in item.get("keywords") or []:
            watch_keywords.setdefault(keyword.casefold(), []).append(item["label"])

    rows: List[Dict[str, Any]] = []
    for name, day_map in daily.items():
        windows = {
            str(n): _concept_window(day_map, known_dates, concept_dates[-n:]) for n in WINDOWS
        }
        status = _concept_status(windows)
        lowered = name.casefold()
        labels = sorted(
            {
                label
                for keyword, group in watch_keywords.items()
                if keyword and keyword in lowered
                for label in group
            }
        )
        trajectory = []
        for stamp in concept_dates[-TRAJECTORY_DAYS:]:
            entry = day_map.get(stamp)
            heat = int(entry["effective"]) if entry else 0
            trajectory.append(
                {
                    "date": _dash(stamp),
                    "heat": heat,
                    "active": entry is not None and entry["active"],
                    "strong": entry is not None and entry["strong"],
                }
            )
        stocks: List[Dict[str, Any]] = []
        for code, by_date in stock_meta.get(name, {}).items():
            ordered = sorted(by_date.items())
            latest = ordered[-1][1] if ordered else {}
            ranks = [
                value
                for _, entry in ordered
                for value in (_num(entry.get("rank")),)
                if value is not None
            ]
            heats = [
                value
                for _, entry in ordered
                for value in (_num(entry.get("heat")),)
                if value is not None
            ]
            stocks.append(
                {
                    "code": latest.get("code") or code,
                    "name": latest.get("name"),
                    "days": len(by_date),
                    "hot_days": len(by_date),
                    "change_pct": _round(latest.get("change_pct"), 2),
                    "rank": latest.get("rank"),
                    "best_rank": min(ranks) if ranks else None,
                    "heat": int(max(heats)) if heats else None,
                    "elastic": _is_elastic(latest.get("code") or code),
                }
            )
        latest_entry = day_map.get(concept_dates[-1])
        latest = {
            "date": _dash(concept_dates[-1]),
            "heat": int(latest_entry["effective"]) if latest_entry else 0,
            "active": bool(latest_entry and latest_entry["active"]),
            "strong": bool(latest_entry and latest_entry["strong"]),
        }
        rows.append(
            {
                "name": name,
                "status": status,
                "persistence_score": _concept_score(windows),
                "watch_labels": labels,
                "latest": latest,
                "windows": windows,
                "trajectory": trajectory,
                "stocks": stocks,
                "catalysts": _match_catalysts(name, catalysts),
            }
        )

    all_codes = [
        str(stock.get("code"))
        for row in rows
        for stock in (row.get("stocks") or [])
        if stock.get("code")
    ]
    performance = _load_stock_performance(all_codes, as_of, db_path)
    earnings = _load_earnings_indicators(all_codes, as_of, profile_dir)
    for row in rows:
        raw_stocks = row.get("stocks") or []
        filtered = _enrich_and_filter_concept_stocks(raw_stocks, performance, earnings)
        row["candidate_count"] = len(raw_stocks)
        row["stock_count"] = len(filtered)
        row["stocks"] = filtered[:SNAPSHOT_STOCK_LIMIT]

    rows.sort(
        key=lambda row: (
            -float(row["persistence_score"]),
            -int((row["latest"] or {}).get("heat", 0)),
            row["name"],
        )
    )
    meta = {
        "trade_dates": [_dash(stamp) for stamp in concept_dates],
        "snapshot_dates": len(known_dates),
        "performance_rows": len(performance),
        "earnings_rows": len(earnings),
    }
    return rows, [_dash(stamp) for stamp in concept_dates], meta


# ---------------------------------------------------------------------------
# 概念代表股强度过滤（读本地行情库）
# ---------------------------------------------------------------------------

def _is_st_name(name: Any) -> bool:
    text = str(name or "").upper()
    return "ST" in text or "退" in text


def _load_stock_performance(
    codes: Iterable[str],
    as_of: str,
    db_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """读本地 stock_daily，算代表股截至 as_of 的近 3/5/10/20 日涨幅（复权优先）。"""
    unique_codes = sorted({str(code).strip() for code in codes if str(code or "").strip()})
    path = Path(db_path or DEFAULT_STOCK_DB)
    if not unique_codes or not path.is_file():
        return {}
    try:
        import sqlite3
    except ImportError:  # pragma: no cover
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        for code in unique_codes:
            rows = conn.execute(
                "SELECT date, COALESCE(close_adj, close), pct_chg FROM stock_daily "
                "WHERE code = ? AND date <= ? ORDER BY date DESC LIMIT 21",
                (code, as_of),
            ).fetchall()
            if not rows:
                continue
            latest = _num(rows[0][1])
            if latest is None or latest <= 0:
                continue
            entry: Dict[str, Any] = {
                "latest_date": str(rows[0][0] or ""),
                "change_pct": _num(rows[0][2]),
            }
            for window in (3, 5, 10, 20):
                if len(rows) > window:
                    base = _num(rows[window][1])
                    if base and base > 0:
                        entry[f"ret{window}"] = round((latest / base - 1.0) * 100.0, 2)
            result[code] = entry
    except sqlite3.Error as exc:  # pragma: no cover - 行情库异常时降级为不过滤
        logger.warning("[sector_persistence] stock_daily read failed: %s", exc)
        return {}
    finally:
        if conn is not None:
            conn.close()
    return result


def _iso_date(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


def _load_earnings_indicators(
    codes: Iterable[str],
    as_of: str,
    profile_dir: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """只读本地 profile/fina_indicator_<code>.csv，按公告日截断到 as_of。"""
    unique_codes = sorted({str(code).strip() for code in codes if str(code or "").strip()})
    directory = Path(profile_dir or PROFILE_DIR)
    if not unique_codes or not directory.is_dir():
        return {}
    cutoff = _dash(as_of)
    result: Dict[str, Dict[str, Any]] = {}
    for code in unique_codes:
        path = directory / f"fina_indicator_{code}.csv"
        if not path.is_file():
            continue
        latest_row: Optional[Dict[str, Any]] = None
        latest_end = ""
        try:
            with path.open(encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    end = _iso_date(row.get("end_date"))
                    if not end:
                        continue
                    if cutoff and end > cutoff:
                        continue
                    ann = _iso_date(row.get("ann_date"))
                    if ann:
                        if cutoff and ann > cutoff:
                            continue
                    elif cutoff:
                        try:
                            available = (
                                datetime.strptime(end, "%Y-%m-%d") + timedelta(days=90)
                            ).strftime("%Y-%m-%d")
                        except ValueError:
                            continue
                        if available > cutoff:
                            continue
                    if end >= latest_end:
                        latest_end = end
                        latest_row = row
        except OSError:
            continue
        if latest_row is None:
            continue
        revenue_yoy = _num(latest_row.get("or_yoy"))
        profit_yoy = _num(latest_row.get("netprofit_yoy"))
        roe = _num(latest_row.get("roe"))
        gross_margin = _num(latest_row.get("grossprofit_margin"))
        tag = ""
        if roe is not None and roe > 0 and profit_yoy is not None and profit_yoy > 0:
            if profit_yoy >= 30 or (
                revenue_yoy is not None and revenue_yoy >= 20 and profit_yoy >= 15
            ):
                tag = "业绩强"
            else:
                tag = "有业绩"
        result[code] = {
            "report_date": latest_end,
            "revenue_yoy": _round(revenue_yoy, 2),
            "profit_yoy": _round(profit_yoy, 2),
            "roe": _round(roe, 2),
            "gross_margin": _round(gross_margin, 2),
            "tag": tag,
        }
    return result


def _sector_stock_hot_days(item: Dict[str, Any]) -> int:
    if "hot_days" in item:
        return int(item.get("hot_days") or 0)
    return int(item.get("days") or 0)


def _sector_stock_tags(item: Dict[str, Any]) -> List[str]:
    tags: List[str] = []
    ret5, ret10 = _num(item.get("ret5")), _num(item.get("ret10"))
    if (ret5 is not None and ret5 > 0) or (ret10 is not None and ret10 > 0):
        tags.append("走强")
    earnings = item.get("earnings")
    if isinstance(earnings, dict) and earnings.get("tag"):
        tags.append(str(earnings["tag"]))
    best_rank = _num(item.get("best_rank"))
    if best_rank is None:
        best_rank = _num(item.get("rank"))
    heat = _num(item.get("heat")) or 0.0
    if (
        _sector_stock_hot_days(item) >= 2
        or heat >= 500
        or (best_rank is not None and best_rank <= 20)
    ):
        tags.append("热榜")
    return tags


def _sector_stock_score(item: Dict[str, Any]) -> float:
    ret3 = _num(item.get("ret3")) or 0.0
    ret5 = _num(item.get("ret5")) or 0.0
    ret10 = _num(item.get("ret10")) or 0.0
    ret20 = _num(item.get("ret20")) or 0.0
    trend = 0.35 * ret5 + 0.25 * ret3 + 0.20 * ret10 + 0.10 * ret20
    hot = min(_sector_stock_hot_days(item), 10) * 1.2 + min((_num(item.get("heat")) or 0.0) / 500.0, 6.0)
    best_rank = _num(item.get("best_rank"))
    if best_rank is None:
        best_rank = _num(item.get("rank"))
    rank_bonus = 0.0
    if best_rank is not None:
        if best_rank <= 10:
            rank_bonus = 5.0
        elif best_rank <= 30:
            rank_bonus = 3.0
        elif best_rank <= 60:
            rank_bonus = 1.0
    earnings = item.get("earnings")
    tag = earnings.get("tag") if isinstance(earnings, dict) else ""
    earn_bonus = 8.0 if tag == "业绩强" else 4.0 if tag == "有业绩" else 0.0
    return round(trend + hot + rank_bonus + earn_bonus, 2)


def _sector_stock_passes(item: Dict[str, Any]) -> bool:
    code = str(item.get("code") or "").strip()
    if _is_st_name(item.get("name")) or _is_hidden_market_code(code):
        return False
    ret5, ret10 = _num(item.get("ret5")), _num(item.get("ret10"))
    if ret5 is not None:
        if ret5 <= 0:
            return False
    elif ret10 is not None and ret10 <= 0:
        return False
    ret3 = _num(item.get("ret3"))
    if ret3 is not None and ret3 <= CONCEPT_STOCK_WEAK_3D_PCT:
        return False
    latest_change = _num(item.get("change_pct"))
    if latest_change is not None and latest_change <= CONCEPT_STOCK_WEAK_DAY_PCT:
        return False
    return True


def _enrich_and_filter_concept_stocks(
    stocks: List[Dict[str, Any]],
    performance: Dict[str, Dict[str, Any]],
    earnings: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """给概念代表股补真实涨幅/业绩/热度；排除 ST 与近期走弱的票，按综合强度排序。"""
    earnings_map = earnings or {}
    enriched: List[Dict[str, Any]] = []
    for stock in stocks:
        code = str(stock.get("code") or "").strip()
        perf = performance.get(code) or {}
        item = dict(stock)
        item["ret3"] = perf.get("ret3")
        item["ret5"] = perf.get("ret5")
        item["ret10"] = perf.get("ret10")
        item["ret20"] = perf.get("ret20")
        item["latest_date"] = perf.get("latest_date")
        item["earnings"] = earnings_map.get(code)
        if perf.get("change_pct") is not None:
            item["change_pct"] = _round(perf.get("change_pct"), 2)
        if not _sector_stock_passes(item):
            continue
        item["tags"] = _sector_stock_tags(item)
        item["strength_score"] = _sector_stock_score(item)
        enriched.append(item)

    enriched.sort(
        key=lambda item: (
            -float(item.get("strength_score") or 0.0),
            -(item["ret5"] if item.get("ret5") is not None else -9999.0),
            -(item["ret3"] if item.get("ret3") is not None else -9999.0),
            -_sector_stock_hot_days(item),
            str(item.get("code") or ""),
        )
    )
    return enriched

# ---------------------------------------------------------------------------
# 组装 / 落盘
# ---------------------------------------------------------------------------

def _trim_industries(
    rows: List[Dict[str, Any]],
    watch_items: Sequence[Dict[str, Any]],
    top_n: int,
) -> List[Dict[str, Any]]:
    picked = list(rows[:top_n])
    picked_names = {row["name"] for row in picked}
    watch_names = {
        name
        for item in watch_items
        for name in (item.get("industries") or [])
    }
    for row in rows:
        if row["name"] in watch_names and row["name"] not in picked_names:
            picked.append(row)
            picked_names.add(row["name"])
    picked.sort(
        key=lambda row: (
            -float(row["persistence_score"]),
            -int((row["latest"] or {}).get("points", 0)),
            row["name"],
        )
    )
    return picked


def _trim_concepts(
    rows: List[Dict[str, Any]],
    watch_items: Sequence[Dict[str, Any]],
    top_n: int,
) -> List[Dict[str, Any]]:
    picked = list(rows[:top_n])
    picked_names = {row["name"] for row in picked}
    watch_matched = [row for row in rows if row.get("watch_labels")]
    for row in watch_matched:
        if row["name"] not in picked_names and len(watch_matched) <= 12:
            picked.append(row)
            picked_names.add(row["name"])
    picked.sort(
        key=lambda row: (
            -float(row["persistence_score"]),
            -int((row["latest"] or {}).get("heat", 0)),
            row["name"],
        )
    )
    return picked


def _build_watch_summary(
    watch_items: Sequence[Dict[str, Any]],
    all_industries: Sequence[Dict[str, Any]],
    all_concepts: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in watch_items:
        industries = [
            row
            for row in all_industries
            if row["name"] in set(item.get("industries") or [])
        ]
        concepts = [
            row for row in all_concepts if item["label"] in (row.get("watch_labels") or [])
        ]
        industries.sort(key=lambda row: -float(row.get("persistence_score") or 0))
        concepts.sort(key=lambda row: -float(row.get("persistence_score") or 0))
        if not industries and not concepts:
            continue
        out.append(
            {
                "key": item["key"],
                "label": item["label"],
                "industries": [
                    {
                        "name": row["name"],
                        "status": row["status"],
                        "persistence_score": row["persistence_score"],
                    }
                    for row in industries[:3]
                ],
                "concepts": [
                    {
                        "name": row["name"],
                        "status": row["status"],
                        "persistence_score": row["persistence_score"],
                    }
                    for row in concepts[:3]
                ],
            }
        )
    return out


def build_sector_persistence(
    as_of: Optional[str] = None,
    *,
    market_review_dir: Optional[Path] = None,
    industry_flow_dir: Optional[Path] = None,
    hot_board_dir: Optional[Path] = None,
    watchlist_path: Optional[Path] = None,
    catalyst_path: Optional[Path] = None,
    board_alias_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    profile_dir: Optional[Path] = None,
    top_industries: int = TOP_INDUSTRIES,
    top_concepts: int = TOP_CONCEPTS,
) -> Dict[str, Any]:
    review_dir = Path(market_review_dir or MARKET_REVIEW_DIR)
    flow_dir = Path(industry_flow_dir or INDUSTRY_FLOW_DIR)
    hot_dir = Path(hot_board_dir or HOT_BOARD_DIR)
    if not as_of:
        records, _ = _load_board_quote_records("", review_dir)
        as_of = _dash(records[-1][0]) if records else datetime.now().date().isoformat()
    as_of = _dash(str(as_of))

    alias = _load_board_alias(board_alias_path)
    watch_items = _load_watchlist(watchlist_path)
    catalysts = _load_catalysts(catalyst_path)

    all_industries, industry_dates, industry_meta = _build_industry_rows(
        as_of=as_of,
        market_review_dir=review_dir,
        industry_flow_dir=flow_dir,
        alias=alias,
        watch_items=watch_items,
    )
    all_concepts, concept_dates, concept_meta = _build_concept_rows(
        as_of=as_of,
        market_review_dir=review_dir,
        hot_board_dir=hot_dir,
        watch_items=watch_items,
        catalysts=catalysts,
        db_path=db_path,
        profile_dir=profile_dir,
    )

    industries = _trim_industries(all_industries, watch_items, top_industries)
    concepts = _trim_concepts(all_concepts, watch_items, top_concepts)
    watch_sectors = _build_watch_summary(watch_items, all_industries, all_concepts)

    limitations: List[str] = []
    if industry_meta.get("excluded_days"):
        limitations.append(
            f"板块行情剔除了 {industry_meta['excluded_days']} 个异源交易日（如东财口径 496 板块与同花顺 90 行业不可比）"
        )
    if industry_meta.get("review_missing_days"):
        limitations.append(
            f"有 {industry_meta['review_missing_days']} 个交易日缺少复盘快照，涨停家数按 0 计"
        )
    if not industry_dates:
        limitations.append("缺少行业板块行情缓存（data/cache/market_review/board_quotes_*.json）")
    if not concept_dates:
        limitations.append("缺少复盘/热榜缓存，概念持续性为空")
    if concept_meta.get("snapshot_dates", 0) < len(concept_dates):
        limitations.append(
            f"热榜快照覆盖 {concept_meta.get('snapshot_dates', 0)}/{len(concept_dates)} 个交易日"
        )
    if concept_meta.get("performance_rows", 0) == 0:
        limitations.append("未读取到个股行情库，概念代表股未做强弱过滤（仅按热榜出现天数）")
    limitations.append("新高为行业指数（缓存约 33 个交易日）创近 20 日新高；不是个股新高")
    limitations.append(
        "板块代表股已排除 ST/退、北交所/科创板、近 5 日涨幅≤0、近 3 日跌幅超 3% 与最新日跌幅超 5% 的票；"
        "综合走势/热榜活跃/业绩排序（300/301 仅标 20cm 属性）；"
        "点击板块可看更多个股与 30 日前复权日 K；概念/行业候选来自热榜或复盘涨停样本，完整成分股映射尚未接入"
    )

    status = "ok" if (industries or concepts) else "empty"
    payload: Dict[str, Any] = {
        "schema": SCHEMA,
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "window_days": list(WINDOWS),
        "industry_trade_dates": industry_dates,
        "concept_trade_dates": concept_dates,
        "watch_sectors": watch_sectors,
        "industries": industries,
        "concepts": concepts,
        "coverage": {
            "industry_days": len(industry_dates),
            "concept_days": len(concept_dates),
            "concept_snapshot_days": int(concept_meta.get("snapshot_dates", 0)),
            "industry_total": len(all_industries),
            "concept_total": len(all_concepts),
            "industry_dates": industry_dates,
            "concept_dates": concept_dates,
        },
        "methodology": (
            "行业强日 =（涨停>=1 或 行业指数创20日新高）且（资金净流入>0 或 跑赢全行业中位数）；"
            "概念强日 = 热榜/热门股概念命中数>=5。按 3/5/10/20 个交易日统计强日天数与轨迹，"
            "状态慢变：持续强/调整中/升温/间歇/退潮/观察；概念：持续活跃/升温/间歇活跃/降温/观察。"
        ),
        "limitations": limitations,
    }
    return payload


# ---------------------------------------------------------------------------
# 板块详情：点击板块进入，返回更多候选股 + 30 日前复权日 K
# ---------------------------------------------------------------------------

def _load_stock_bars_and_metrics(
    codes: Iterable[str],
    as_of: str,
    db_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """读 stock_daily 最新 30 根前复权 OHLC 与 3/5/10/20 日涨幅。"""
    unique_codes = sorted({str(code).strip() for code in codes if str(code or "").strip()})
    path = Path(db_path or DEFAULT_STOCK_DB)
    if not unique_codes or not path.is_file():
        return {}
    try:
        import sqlite3
    except ImportError:  # pragma: no cover
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        columns = stock_daily_columns(conn)
        if {"open", "high", "low", "close"} <= columns:
            exprs = adjusted_ohlc_exprs(columns)
            sql = (
                "SELECT date, {open_expr}, {high_expr}, {low_expr}, {close_expr}, "
                "{pct} FROM stock_daily WHERE code = ? AND date <= ? AND close > 0 "
                "ORDER BY date DESC LIMIT ?"
            ).format(pct="pct_chg" if "pct_chg" in columns else "NULL", **exprs)
        else:
            close_expr = (
                "COALESCE(close_adj, close)" if "close_adj" in columns else "close"
            )
            sql = (
                "SELECT date, {c}, {c}, {c}, {c}, {pct} FROM stock_daily "
                "WHERE code = ? AND date <= ? AND close > 0 ORDER BY date DESC LIMIT ?"
            ).format(c=close_expr, pct="pct_chg" if "pct_chg" in columns else "NULL")
        for code in unique_codes:
            rows = conn.execute(sql, (code, as_of, KLINE_DAYS + 1)).fetchall()
            if not rows:
                continue
            bars_desc: List[Tuple[str, List[float]]] = []
            pct_values: List[Optional[float]] = []
            for row in rows:
                values = [_num(row[1]), _num(row[2]), _num(row[3]), _num(row[4])]
                if any(value is None for value in values):
                    continue
                bars_desc.append((str(row[0] or ""), [float(value) for value in values]))
                pct_values.append(_num(row[5]))
            if not bars_desc:
                continue
            latest_close = bars_desc[0][1][3]
            if latest_close <= 0:
                continue
            change_pct = pct_values[0] if pct_values else None
            if change_pct is None and len(bars_desc) > 1:
                prev_close = bars_desc[1][1][3]
                if prev_close > 0:
                    change_pct = round((latest_close / prev_close - 1.0) * 100.0, 2)
            entry: Dict[str, Any] = {
                "latest_date": bars_desc[0][0],
                "close": _round(latest_close, 2),
                "change_pct": _round(change_pct, 2),
            }
            for window in (3, 5, 10, 20):
                if len(bars_desc) > window:
                    base = bars_desc[window][1][3]
                    if base > 0:
                        entry[f"ret{window}"] = round((latest_close / base - 1.0) * 100.0, 2)
            entry["kline"] = [
                [
                    _round(open_, 3),
                    _round(high, 3),
                    _round(low, 3),
                    _round(close, 3),
                ]
                for _, (open_, high, low, close) in bars_desc[:KLINE_DAYS][::-1]
            ]
            result[code] = entry
    except sqlite3.Error as exc:  # pragma: no cover - 行情库异常时详情降级为无 K 线
        logger.warning("[sector_persistence] detail stock_daily read failed: %s", exc)
        return {}
    finally:
        if conn is not None:
            conn.close()
    return result


def _load_hot_stock_activity(
    as_of: str,
    market_review_dir: Path,
    hot_board_dir: Path,
) -> Dict[str, Dict[str, Any]]:
    """近 20 个交易日热榜个股活跃度（用于行业涨停候选的「热榜」标注）。"""
    dates = _load_review_dates(as_of, market_review_dir)
    activity: Dict[str, Dict[str, Any]] = {}
    for stamp in dates:
        payload = _load_json(Path(hot_board_dir) / f"hot_{stamp}.json")
        if not isinstance(payload, dict):
            continue
        seen_today = set()
        for row in list(payload.get("rows") or []) + list(payload.get("up_rows") or []):
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip()
            if not code or code in seen_today:
                continue
            seen_today.add(code)
            entry = activity.setdefault(
                code, {"hot_days": 0, "heat": None, "best_rank": None}
            )
            entry["hot_days"] += 1
            rank = _num(row.get("rank"))
            if rank is not None and (
                entry["best_rank"] is None or rank < entry["best_rank"]
            ):
                entry["best_rank"] = rank
            heats = [
                value
                for keyword in row.get("keywords") or []
                if isinstance(keyword, dict)
                for value in (_num(keyword.get("heat")),)
                if value is not None
            ]
            if heats:
                entry["heat"] = max(_num(entry.get("heat")) or 0.0, max(heats))
    return activity


def _collect_concept_detail_candidates(
    as_of: str,
    concept_name: str,
    market_review_dir: Path,
    hot_board_dir: Path,
) -> List[Dict[str, Any]]:
    dates = _load_review_dates(as_of, market_review_dir)
    by_code: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    for stamp in dates:
        payload = _load_json(Path(hot_board_dir) / f"hot_{stamp}.json")
        if not isinstance(payload, dict):
            continue
        for row in list(payload.get("rows") or []) + list(payload.get("up_rows") or []):
            if not isinstance(row, dict):
                continue
            boards = [str(item).strip() for item in (row.get("concept_boards") or [])]
            if concept_name not in boards:
                continue
            code = str(row.get("code") or "").strip()
            stock_name = str(row.get("name") or code).strip()
            key = code or stock_name
            if not key:
                continue
            heat = None
            for keyword in row.get("keywords") or []:
                if (
                    isinstance(keyword, dict)
                    and str(keyword.get("concept") or "").strip() == concept_name
                ):
                    heat = _num(keyword.get("heat"))
                    break
            info = {
                "code": code or None,
                "name": stock_name or None,
                "change_pct": _num(row.get("change_pct")),
                "rank": _num(row.get("rank")),
                "heat": heat,
            }
            previous = by_code[key].get(stamp)
            if previous is None:
                by_code[key][stamp] = info
            else:
                if not previous.get("name") and info.get("name"):
                    previous["name"] = info["name"]
                ranks = [
                    value
                    for value in (previous.get("rank"), info.get("rank"))
                    if value is not None
                ]
                previous["rank"] = min(ranks) if ranks else None
                previous["heat"] = max(
                    _num(previous.get("heat")) or 0.0,
                    _num(info.get("heat")) or 0.0,
                ) or None
    out: List[Dict[str, Any]] = []
    for key, by_date in by_code.items():
        ordered = sorted(by_date.items())
        latest = ordered[-1][1] if ordered else {}
        ranks = [
            value
            for _, info in ordered
            for value in (_num(info.get("rank")),)
            if value is not None
        ]
        heats = [
            value
            for _, info in ordered
            for value in (_num(info.get("heat")),)
            if value is not None
        ]
        code = str(latest.get("code") or key)
        out.append(
            {
                "code": code or None,
                "name": latest.get("name"),
                "days": len(by_date),
                "hot_days": len(by_date),
                "change_pct": _round(latest.get("change_pct"), 2),
                "rank": latest.get("rank"),
                "best_rank": min(ranks) if ranks else None,
                "heat": int(max(heats)) if heats else None,
                "elastic": _is_elastic(code),
            }
        )
    return out


def _collect_industry_detail_candidates(
    as_of: str,
    board_name: str,
    market_review_dir: Path,
    hot_board_dir: Path,
    alias: Dict[str, List[str]],
) -> List[Dict[str, Any]]:
    dates = _load_review_dates(as_of, market_review_dir)
    records, _ = _load_board_quote_records(as_of, market_review_dir)
    quotes_by_stamp = {
        stamp: (payload.get("quotes") or {})
        for stamp, payload in records
        if isinstance(payload.get("quotes"), dict)
    }
    activity = _load_hot_stock_activity(as_of, market_review_dir, hot_board_dir)
    by_code: Dict[str, Dict[str, Any]] = {}
    for stamp in dates:
        payload = _load_json(Path(market_review_dir) / f"review_{stamp}.json")
        if not isinstance(payload, dict):
            continue
        quotes = quotes_by_stamp.get(stamp) or {}
        seen_today = set()
        for item in payload.get("limit_up") or []:
            if not isinstance(item, dict):
                continue
            resolved = _resolve_board_name(
                str(item.get("industry") or ""), quotes, alias
            )
            if resolved != board_name:
                continue
            code = str(item.get("code") or "").strip()
            stock_name = str(item.get("name") or code).strip()
            key = code or stock_name
            if not key or key in seen_today:
                continue
            seen_today.add(key)
            entry = by_code.setdefault(
                key,
                {
                    "code": code or None,
                    "name": stock_name or None,
                    "days": 0,
                    "boards": None,
                    "limit_stat": None,
                    "latest_limit_date": None,
                },
            )
            entry["days"] += 1
            boards = _num(item.get("boards"))
            if boards is not None and (
                entry["boards"] is None or boards > entry["boards"]
            ):
                entry["boards"] = boards
            day = _dash(stamp)
            if entry["latest_limit_date"] is None or day >= entry["latest_limit_date"]:
                entry["latest_limit_date"] = day
                entry["limit_stat"] = item.get("limit_stat")
                if item.get("name"):
                    entry["name"] = str(item.get("name"))
    out: List[Dict[str, Any]] = []
    for code, entry in by_code.items():
        hot = activity.get(code) or {}
        item = dict(entry)
        item["limit_up_days"] = entry["days"]
        item["hot_days"] = hot.get("hot_days")
        item["heat"] = hot.get("heat")
        item["best_rank"] = hot.get("best_rank")
        item["elastic"] = _is_elastic(code)
        out.append(item)
    return out


def _enrich_detail_stocks(
    candidates: Sequence[Dict[str, Any]],
    metrics: Dict[str, Dict[str, Any]],
    earnings: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for candidate in candidates:
        code = str(candidate.get("code") or "").strip()
        item = dict(candidate)
        entry = metrics.get(code) or {}
        for key in (
            "latest_date",
            "close",
            "change_pct",
            "ret3",
            "ret5",
            "ret10",
            "ret20",
            "kline",
        ):
            if key in entry:
                item[key] = entry[key]
        item["earnings"] = earnings.get(code)
        if not _sector_stock_passes(item):
            continue
        item["tags"] = _sector_stock_tags(item)
        item["strength_score"] = _sector_stock_score(item)
        out.append(item)
    out.sort(
        key=lambda item: (
            -float(item.get("strength_score") or 0.0),
            -(item["ret5"] if item.get("ret5") is not None else -9999.0),
            -(item["ret3"] if item.get("ret3") is not None else -9999.0),
            -_sector_stock_hot_days(item),
            str(item.get("code") or ""),
        )
    )
    return out


def build_sector_detail(
    kind: str,
    name: str,
    as_of: Optional[str] = None,
    *,
    market_review_dir: Optional[Path] = None,
    hot_board_dir: Optional[Path] = None,
    profile_dir: Optional[Path] = None,
    board_alias_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """板块详情：在快照板块基础上，按本地缓存重新计算更多代表股与 30 日 K 线。"""
    kind = str(kind or "").strip().lower()
    if kind not in ("industry", "concept"):
        raise ValueError("kind 必须是 industry 或 concept")
    board_name = str(name or "").strip()
    if not board_name:
        raise ValueError("缺少板块名称")
    lookup_as_of = _dash(as_of) if as_of else "9999-12-31"
    snapshot = latest_sector_persistence(lookup_as_of, cache_dir=cache_dir)
    if not snapshot:
        return {
            "status": "missing",
            "kind": kind,
            "name": board_name,
            "stocks": [],
            "limitations": ["还没有持续强板块快照，先运行 scripts/build_sector_persistence.py"],
        }
    effective_as_of = _dash(str(snapshot.get("as_of") or as_of or ""))
    rows = snapshot.get("industries" if kind == "industry" else "concepts") or []
    row = next((item for item in rows if item.get("name") == board_name), None)
    if row is None:
        return {
            "status": "not_found",
            "kind": kind,
            "name": board_name,
            "as_of": effective_as_of,
            "stocks": [],
            "limitations": ["当前快照没有该板块（可能未进榜单或名称已变化），可重算快照后再试"],
        }
    review_dir = Path(market_review_dir or MARKET_REVIEW_DIR)
    hot_dir = Path(hot_board_dir or HOT_BOARD_DIR)
    if kind == "concept":
        candidates = _collect_concept_detail_candidates(
            effective_as_of, board_name, review_dir, hot_dir
        )
        limitations = [
            "概念候选来自近 20 个交易日热榜热门股的概念标签，不是全量概念成分股",
            "已剔除 ST/退、北交所/科创板、近 5 日涨幅≤0、近 3 日跌幅超 3% 或最新日跌幅超 5% 的票；按走势/热榜/业绩综合排序",
            "30 日 K 线为前复权日 K；业绩来自本地 fina_indicator 缓存（公告日 ≤ as_of），缺失不推断",
        ]
    else:
        alias = _load_board_alias(board_alias_path)
        candidates = _collect_industry_detail_candidates(
            effective_as_of, board_name, review_dir, hot_dir, alias
        )
        limitations = [
            "行业候选来自近 20 个交易日复盘涨停记录，完整成分股映射尚未接入",
            "已剔除 ST/退、北交所/科创板、近 5 日涨幅≤0、近 3 日跌幅超 3% 或最新日跌幅超 5% 的票；按走势/热榜/业绩综合排序",
            "30 日 K 线为前复权日 K；业绩来自本地 fina_indicator 缓存（公告日 ≤ as_of），缺失不推断",
        ]
    codes = [str(item.get("code") or "").strip() for item in candidates if item.get("code")]
    metrics = _load_stock_bars_and_metrics(codes, effective_as_of, db_path)
    earnings = _load_earnings_indicators(codes, effective_as_of, profile_dir)
    stocks = _enrich_detail_stocks(candidates, metrics, earnings)
    board_payload = {
        key: row.get(key)
        for key in (
            "name",
            "status",
            "persistence_score",
            "watch_labels",
            "latest",
            "latest_date",
            "windows",
            "trajectory",
            "catalysts",
            "stock_count",
            "candidate_count",
        )
        if key in row
    }
    return {
        "status": "ok",
        "schema": SCHEMA,
        "kind": kind,
        "name": board_name,
        "as_of": effective_as_of,
        "board": board_payload,
        "candidate_count": len(candidates),
        "stock_count": len(stocks),
        "stocks": stocks[:DETAIL_STOCK_LIMIT],
        "limitations": limitations,
    }


def _cache_path(as_of: str, cache_dir: Optional[Path] = None) -> Path:
    return Path(cache_dir or CACHE_DIR) / f"sector_{_stamp(as_of)}.json"


def save_sector_persistence(
    as_of: str,
    payload: Dict[str, Any],
    *,
    cache_dir: Optional[Path] = None,
) -> Path:
    directory = Path(cache_dir or CACHE_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    path = _cache_path(as_of, directory)
    data = {**payload, "generated_at": payload.get("generated_at") or datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_sector_persistence(
    as_of: str,
    *,
    cache_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    path = _cache_path(as_of, cache_dir)
    if not path.is_file():
        return None
    payload = _load_json(path)
    return payload if isinstance(payload, dict) else None


def latest_sector_persistence(
    as_of: str,
    *,
    max_age_days: int = 7,
    cache_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    payload = load_sector_persistence(as_of, cache_dir=cache_dir)
    if payload:
        return payload
    directory = Path(cache_dir or CACHE_DIR)
    if not directory.is_dir():
        return None
    as_of_stamp = _stamp(as_of)
    candidates = [
        path
        for path in sorted(directory.glob("sector_*.json"), reverse=True)
        if path.stem.replace("sector_", "") <= as_of_stamp
    ]
    for path in candidates[: max(1, max_age_days)]:
        payload = _load_json(path)
        if isinstance(payload, dict):
            payload["stale"] = True
            return payload
    return None


def summarize(payload: Dict[str, Any], limit: int = 8) -> str:
    """Give a compact one-line summary for logs and CLI output."""
    industries = payload.get("industries") or []
    concepts = payload.get("concepts") or []
    top_industries = ", ".join(
        f"{row.get('name')}({row.get('status')})" for row in industries[:limit]
    )
    top_concepts = ", ".join(
        f"{row.get('name')}({row.get('status')})" for row in concepts[:limit]
    )
    return f"industries[{top_industries}] concepts[{top_concepts}]"
