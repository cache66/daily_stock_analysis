#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜每日复盘（按人工思路整理成可读结论，不做评分、不做排序）。

输出回答一个问题：**今天的龙虎榜里，哪些票是有资金在玩的、哪些是散户盘、哪些是大资金在撤。**

过滤（默认，可用参数调整）：
- 剔除科创板（688/689）、北交所（4xx/8xx/920）、可转债（11x/12x/13x）
- 剔除 ST / *ST
- 席位只认「买入额 ≥ ``--min-seat``（默认 1000 万）」，百万级小席位不计入

分档（按优先级，越靠前越先判）：
1. ``avoid``            高位 + 放量 + 散户买 → **不看**
2. ``flush_rebound``    连续跌停后有人接（游资割肉跑光，反而可能有人做一把）→ 重点观察
3. ``big_money``        有千万级席位买入且净买为正，散户占比不高 → **有资金在玩**
4. ``distribution``     净卖出，且千万级卖方金额压过买方 → 大资金在撤
5. ``retail``           买方以东方财富系为主、没有千万级席位 → 散户盘
6. ``small``            只有小钱参与，无参考价值

用法：
    python scripts/lhb_daily_review.py --date 2026-11-20
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.market_breadth import (  # noqa: E402  (需先注入仓库根)
    compute as breadth_compute,
    label_for as breadth_label,
)
CACHE_DIR = ROOT / "data" / "cache" / "lhb"
OUT_DIR = ROOT / "data" / "strategy_review" / "lhb"
DB_PATH = ROOT / "data" / "stock_analysis.db"

DEFAULT_MIN_SEAT = 10_000_000      # 席位金额门槛：1000 万
DEFAULT_MIN_NET_BUY = 10_000_000   # 净买门槛：1000 万
MIN_BIG_SEATS = 2                  # 至少几个非散户千万级买席
RETAIL_SHARE_DOMINANT = 0.35       # 东方财富系买入占比达到即视为散户主导
RETAIL_SHARE_STRONG = 0.45         # 达到即视为「买盘基本都是散户」
HIGH_POSITION_DD = -0.10           # 距 120 日高点回撤小于 10% 视为高位
HIGH_POSITION_R20 = 0.25
HEAVY_TURNOVER = 15.0              # 换手率（%）视为放量
FLUSH_R5 = -0.10                   # 近 5 日跌幅，配合跌停次数判定「连续跌停」
FLUSH_LIMIT_DOWN_10 = 2
RECENT_BOARD_DAYS = 10
REGULAR_WINDOW = 60            # 常客统计窗口（上榜日）
REGULAR_MIN_APPEAR = 5         # 近 60 个上榜日出现 ≥5 次算「常客」


EXCLUDE_PREFIXES = ("688", "689", "4", "8", "920", "11", "12", "13")
RETAIL_KEYWORDS = ("东方财富", "西藏东方财富")
NORTH_KEYWORDS = ("股通专用",)
FOREIGN_KEYWORDS = ("高盛", "摩根", "瑞银", "野村", "汇丰", "花旗", "德意志", "法巴", "巴黎百富勤")

BUCKET_ORDER = [
    "flush_rebound",
    "big_money_low",
    "big_money_high",
    "distribution",
    "retail",
    "avoid",
    "small",
]

BUCKET_TITLES = {
    "flush_rebound": "一、连续跌停后有人接（重点观察）",
    "big_money_low": "二、有资金玩 · 位置不高（优先看）",
    "big_money_high": "三、有资金玩 · 高位（追高风险）",
    "distribution": "四、大资金在撤（别接）",
    "retail": "五、散户盘（买盘都是散户）",
    "avoid": "六、高位放量散户买（不看）",
    "small": "七、没痕迹（小钱参与）",
}

BUCKET_HINTS = {
    "flush_rebound": "连续跌停、游资割肉跑光，今天开始有人接——这种位置容易出资金试盘，只看次日能不能止跌。",
    "big_money_low": "千万级资金真金白银进来，位置又不在高位，是相对能看的一类。",
    "big_money_high": "有资金，但股价已经在高位，属于抱团/加速段，只能顺势不能抄。",
    "distribution": "卖方是千万级席位、净卖明显，多半是反弹出货。",
    "retail": "买盘以东方财富系（拉萨等）为主：涨着的是散户抬轿，跌着的是散户接盘、主力在出。",
    "avoid": "高位 + 放量 + 散户买三重叠加，是典型派发结构。",
    "small": "净买不到千万或没有千万级非散户买席，看不出资金意图。",
}


# ------------------------------------------------------------------ 读取


def _is_st(name: str) -> bool:
    text = (name or "").upper().replace(" ", "")
    return "ST" in text


def _is_retail(agency: str) -> bool:
    return any(keyword in (agency or "") for keyword in RETAIL_KEYWORDS)


def _is_north(agency: str) -> bool:
    return any(keyword in (agency or "") for keyword in NORTH_KEYWORDS)


def _is_institution(agency: str) -> bool:
    return "机构专用" in (agency or "")


def _seat_tag(agency: str) -> str:
    if _is_institution(agency):
        return "机构"
    if _is_north(agency):
        return "北向"
    if any(keyword in (agency or "") for keyword in FOREIGN_KEYWORDS):
        return "外资"
    if _is_retail(agency):
        return "散户"
    return "游资/营业部"


def load_day(prefix: str, day: str, key: str) -> List[Dict[str, Any]]:
    path = CACHE_DIR / f"{prefix}_{day.replace('-', '')}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    rows = payload.get(key) if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def recent_board_counts(day: str, days: int = RECENT_BOARD_DAYS) -> Dict[str, int]:
    """近 N 个自然日里该股上榜次数（不含当日），用于判断「是否一直被资金做」。"""
    counts: Dict[str, int] = {}
    for path in sorted(CACHE_DIR.glob("events_*.json")):
        stamp = path.stem.split("_")[-1]
        if not stamp.isdigit() or len(stamp) != 8:
            continue
        if stamp >= day.replace("-", ""):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        codes = {str(row.get("code")) for row in payload.get("events") or []}
        for code in codes:
            counts[code] = counts.get(code, 0) + 1
    return {code: n for code, n in counts.items() if n <= days}


def regular_counts(day: str, window: int = REGULAR_WINDOW) -> Dict[str, int]:
    """近 window 个上榜日的上榜次数（走常客跟踪的长历史口径，失败则退化为本地缓存）。"""
    try:
        import sys

        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from scripts import lhb_stock_tracker as tracker

        counts = tracker.appearance_counts(day, window)
        if counts:
            return counts
    except Exception:  # noqa: BLE001 - 长历史缺失不应阻断当日复盘
        pass
    return recent_board_counts(day, days=window)


def label_breadth(limit_down: int, adv_ratio: Optional[float]) -> str:
    """情绪档（口径收敛到 src.services.market_breadth）。"""
    return breadth_label(limit_down, adv_ratio)


def market_breadth(day: str) -> Dict[str, Any]:
    """当日宽度（口径收敛到 src.services.market_breadth）。"""
    return breadth_compute(DB_PATH, day)


def load_series(con: sqlite3.Connection, codes: List[str], lookback: int = 130) -> Dict[str, List[Tuple[str, float, float]]]:
    out: Dict[str, List[Tuple[str, float, float]]] = {}
    sql = "SELECT date, close, pct_chg FROM stock_daily WHERE code = ? ORDER BY date DESC LIMIT ?"
    for code in codes:
        rows = con.execute(sql, (code, lookback)).fetchall()
        out[code] = [
            (str(d)[:10], float(c), float(p or 0.0)) for d, c, p in reversed(rows) if c is not None
        ]
    return out


def _limit_pct(code: str) -> float:
    return 19.5 if str(code).startswith(("300", "301")) else 9.5


def position(
    series: List[Tuple[str, float, float]], close: float, code: str, day: Optional[str] = None
) -> Dict[str, Any]:
    dates = [row[0] for row in series]
    closes = [row[1] for row in series]
    pcts = [row[2] for row in series]
    if closes and (day is None or dates[-1] != day or abs(closes[-1] - close) > 1e-9):
        dates = dates + [day or "today"]
        closes = closes + [close]
        pcts = pcts + [pcts[-1] if pcts else 0.0]

    def ret(n: int) -> Optional[float]:
        return closes[-1] / closes[-1 - n] - 1.0 if len(closes) > n and closes[-1 - n] else None

    def high_of(n: int) -> Tuple[Optional[float], Optional[str]]:
        window = closes[-n:]
        if not window:
            return None, None
        peak = max(window)
        peak_idx = len(closes) - len(window) + window.index(peak)
        return peak, (dates[peak_idx] if peak_idx < len(dates) else None)

    high120, high120_date = high_of(120)
    high60, high60_date = high_of(60)
    window = closes[-120:]
    low = min(window) if window else None
    limit = _limit_pct(code)
    return {
        "ret5": ret(5),
        "ret20": ret(20),
        "ret60": ret(60),
        "dd120": (close / high120 - 1.0) if high120 else None,
        "dd60": (close / high60 - 1.0) if high60 else None,
        "high120": high120,
        "high120_date": high120_date,
        "high60_date": high60_date,
        "up120": (close / low - 1.0) if low else None,
        "limit_down_10": sum(1 for p in pcts[-10:] if p <= -limit),
        "limit_up_10": sum(1 for p in pcts[-10:] if p >= limit),
    }


def _sector_hits(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """今日上榜个股的行业分布（按上榜只数降序）。"""
    counts: Dict[str, List[str]] = {}
    for row in rows:
        industry = str(row.get("industry") or "")
        if not industry:
            continue
        counts.setdefault(industry, []).append(f"{row['code']} {row.get('name') or ''}".strip())
    return [
        {"industry": industry, "count": len(names), "stocks": names[:6]}
        for industry, names in sorted(counts.items(), key=lambda item: -len(item[1]))
    ][:8]


def _pct(value: Optional[float], digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:+.{digits}f}%"


def _wan(value: Optional[float]) -> str:
    return "—" if value is None else f"{float(value) / 1e4:+.0f}"


# ------------------------------------------------------------------ 判定


def classify_stock(
    *,
    net_buy: float,
    turnover: Optional[float],
    retail_share: Optional[float],
    big_buy_nr_count: int,
    big_sell_count: int,
    pos: Dict[str, Any],
    min_net_buy: float,
    min_big_seats: int,
) -> str:
    dd = pos.get("dd120")
    r20 = pos.get("ret20")
    r5 = pos.get("ret5")
    dn10 = pos.get("limit_down_10") or 0
    # 「高位」两种口径：距 120 日高点很近（空间高位），或 20 日已经涨很多（涨幅高位）
    high_price = dd is not None and dd >= HIGH_POSITION_DD
    high_position = high_price or (r20 is not None and r20 >= HIGH_POSITION_R20)
    heavy = (turnover or 0.0) >= HEAVY_TURNOVER
    retail_dominant = (retail_share or 0.0) >= RETAIL_SHARE_DOMINANT

    # 1) 高位 + 放量 + 散户买 → 不看
    if high_position and heavy and retail_dominant:
        return "avoid"

    # 2) 连续跌停后有人接（游资割肉跑光）——只要求「已经跌下来」，不要求 20 日没涨过
    flushed = dn10 >= FLUSH_LIMIT_DOWN_10 and (r5 is None or r5 <= FLUSH_R5)
    if flushed and net_buy >= min_net_buy and not high_price:
        return "flush_rebound"

    # 3) 买盘基本都是散户（就算有千万级席位也不看）
    if (retail_share or 0.0) >= RETAIL_SHARE_STRONG:
        return "retail"

    # 4) 有资金玩（净买 + 非散户千万级席位都够）
    if net_buy >= min_net_buy and big_buy_nr_count >= min_big_seats:
        return "big_money_high" if high_position else "big_money_low"

    # 5) 大资金在撤
    if net_buy <= -min_net_buy and big_sell_count >= 1:
        return "distribution"

    # 6) 散户主导但没有千万级非散户席位
    if retail_dominant and big_buy_nr_count == 0:
        return "retail"

    # 7) 没痕迹
    return "small"


def _seat_summary(row: Dict[str, Any], limit: int = 2) -> str:
    seats = row["seats"]["big_buy"][:limit]
    if not seats:
        return "无千万级买席"
    parts = []
    for seat in seats:
        name = str(seat["agency"] or "").replace("证券股份有限公司", "").replace("有限责任公司", "")
        parts.append(f"{name[:10]}({_wan(seat['buy'])}万·{seat['tag']})")
    return "、".join(parts)


def _why_text(row: Dict[str, Any]) -> str:
    bucket = row["bucket"]
    pos = row["position"]
    seats = row["seats"]
    net = row["net_buy"]
    net_ratio = row.get("net_ratio")
    if bucket in ("big_money_low", "big_money_high"):
        ratio = "—" if net_ratio is None else f"{net_ratio:.1f}%"
        footprint = "痕迹重" if (net_ratio or 0) >= 5 else ("痕迹中等" if (net_ratio or 0) >= 2 else "痕迹偏弱")
        return (
            f"净买 {_wan(net)}万（占当日成交 {ratio}、{footprint}），"
            f"{seats['big_buy_nr_count']} 个千万级非散户买席：{_seat_summary(row)}，{_pos_text(pos)}"
        )
    if bucket == "flush_rebound":
        return (
            f"近 10 日 {pos.get('limit_down_10', 0)} 次跌停、5 日 {_pct(pos.get('ret5'))}，"
            f"今日净买 {_wan(net)}万有人接；{_seat_summary(row)}，{_pos_text(pos)}"
        )
    if bucket == "distribution":
        return (
            f"净卖 {_wan(net)}万，{seats['big_sell_count']} 个千万级卖席合计 "
            f"{_wan(seats['big_sell_sum'])}万，压过买席 {_wan(seats['big_buy_sum'])}万"
        )
    if bucket == "retail":
        return (
            f"买盘 {_pct(seats.get('retail_share'), 0)} 来自东方财富系（拉萨等），"
            f"无千万级非散户买席，净买 {_wan(net)}万"
        )
    if bucket == "avoid":
        return (
            f"20 日 {_pct(pos.get('ret20'))}、距高 {_pct(pos.get('dd120'), 0)}、"
            f"换手 {(row.get('turnover') or 0):.0f}%、东财占比 {_pct(seats.get('retail_share'), 0)}"
            f"：涨幅已大 + 放量 + 散户接"
        )
    return (
        f"净买 {_wan(net)}万、千万级非散户买席 {seats['big_buy_nr_count']} 个"
        f"（最大买席 {_wan(seats.get('max_buy_nr'))}万），看不出资金意图"
    )


def _watch_text(bucket: str) -> str:
    return {
        "flush_rebound": "次日能不能止跌收红；再破今日低点就放弃",
        "big_money_low": "次日净买是否延续、能否站稳今日收盘；净买转负就走",
        "big_money_high": "只顺势不抄底；一旦放量滞涨/净买转负就撤",
        "distribution": "只看不参与，等净买转正再回来看",
        "retail": "只有「连续跌停 + 出现千万级非散户席位」才值得看",
        "avoid": "不看不参与",
        "small": "忽略",
    }.get(bucket, "忽略")


def _pos_text(pos: Dict[str, Any]) -> str:
    dd = pos.get("dd120")
    if dd is None:
        return "未知"
    if dd >= -0.10:
        return f"高位(距高{_pct(dd, 0)})"
    if dd <= -0.35:
        return f"低位(距高{_pct(dd, 0)})"
    return f"中位(距高{_pct(dd, 0)})"


WATCH_BUCKETS = ("flush_rebound", "big_money_low")


def load_prev_rows(day: str) -> Dict[str, Dict[str, Any]]:
    """读上一个交易日的每日复盘结果，用来判断「昨天能看、今天已经晚了」。"""
    stamp_today = day.replace("-", "")
    candidates = [
        path
        for path in OUT_DIR.glob("daily_*.json")
        if path.stem.split("_")[-1].isdigit() and path.stem.split("_")[-1] < stamp_today
    ]
    if not candidates:
        return {}
    path = max(candidates, key=lambda item: item.stem.split("_")[-1])
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(row.get("code")): row for row in payload.get("rows") or []}


def previous_big_seats(day: str, code: str, *, days: int = 5, min_seat: float = DEFAULT_MIN_SEAT) -> List[str]:
    """近 N 个交易日在同一只票上出现过的大额买方席位（判断是「老席位继续」还是「新资金接替」）。"""
    stamp_today = day.replace("-", "")
    stamps = sorted(
        path.stem.split("_")[-1]
        for path in CACHE_DIR.glob("seats_*.json")
        if path.stem.split("_")[-1].isdigit() and path.stem.split("_")[-1] < stamp_today
    )[-days:]
    agencies: set = set()
    for stamp in stamps:
        path = CACHE_DIR / f"seats_{stamp}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for row in payload.get("seats") or []:
            if str(row.get("code")) != code or row.get("side") != "buy":
                continue
            if float(row.get("buy") or 0) >= min_seat:
                agencies.add(str(row.get("agency") or ""))
    return sorted(agencies)


def timeline_label(bucket: str, change_pct: Optional[float], prev_row: Optional[Dict[str, Any]]) -> str:
    """时机：首日出现 / 昨日已入选待确认 / 已启动（今天再看就晚了）。

    用户口径：东方海洋这种「昨天还能观察、今天已经涨停」的，就是没有在低位买到，安全性下降。
    """
    prev_bucket = (prev_row or {}).get("bucket")
    if not prev_row:
        return "首日出现"
    if prev_bucket in WATCH_BUCKETS:
        if (change_pct or 0.0) >= 5.0:
            return "已启动·今天难"
        return "昨日已入选·待确认"
    if prev_bucket in ("distribution", "retail") and bucket not in ("distribution", "retail", "small"):
        return "昨日在撤·今日转买"
    if bucket == "flush_rebound":
        return "反抽延续"
    return "首日出现"


def seat_structure(today_agencies: List[str], prev_agencies: List[str]) -> str:
    if not prev_agencies:
        return "无历史席位"
    today = set(today_agencies)
    prev = set(prev_agencies)
    if today and today.issubset(prev):
        return "老席位继续"
    if today & prev:
        return "老席位+新资金接替"
    return "全新资金接替"


def risk_notes(code: str, change_pct: Optional[float], pos: Dict[str, Any], bucket: str) -> List[str]:
    notes: List[str] = []
    pct = change_pct or 0.0
    dd = pos.get("dd120")
    if str(code).startswith(("300", "301", "688", "689")) and pct >= 19:
        notes.append("20cm 突涨停：先找逻辑（题材/消息），次日波动风险大")
    if bucket == "big_money_high" and pct >= 9:
        notes.append("高位涨停：只能顺势，不能当抄底")
    if dd is not None and dd <= -0.30 and pct >= 9:
        notes.append("深跌后首板：需确认不是一波流")
    return notes


def _dd_text(pos: Dict[str, Any]) -> str:
    dd = pos.get("dd120")
    if dd is None:
        return "—"
    date = pos.get("high120_date")
    tail = f"({date[5:]})" if date else ""
    return f"{_pct(dd, 0)}{tail}"


def turn_signal(day: str) -> Dict[str, Any]:
    """转折确认信号（与工作台顶栏同口径）；失败不影响复盘产物。"""
    try:
        from src.services.turn_signal_context import evaluate_for

        turn = evaluate_for(day)
        return {
            "verdict": turn.get("verdict"),
            "label": turn.get("verdict_label"),
            "advice": turn.get("advice"),
            "score": turn.get("score"),
            "red": [
                {"key": c.get("key"), "value": c.get("value"), "target": c.get("target")}
                for c in (turn.get("conditions") or [])
                if str(c.get("state")) == "red"
            ],
            "green": [
                c.get("key") for c in (turn.get("conditions") or []) if str(c.get("state")) == "green"
            ],
        }
    except Exception as exc:  # noqa: BLE001 - 缺复盘缓存时退化为本地情绪档
        return {"error": f"{type(exc).__name__}: {exc}"}


def industry_of(day: str, codes: List[str]) -> Dict[str, str]:
    """code -> 行业（来自 tushare_stock_basic 快照，不依赖行情计算）。"""
    try:
        from src.services.shortline import base

        mapping = base.industry_map(day)
    except Exception:  # noqa: BLE001 - 行业缺失只影响展示
        return {}
    return {code: (mapping.get(code) or {}).get("industry") or "" for code in codes}


def review_sectors(day: str) -> List[Dict[str, Any]]:
    """当日板块涨停分布（来自 market_review 缓存）。"""
    path = ROOT / "data" / "cache" / "market_review" / f"review_{day.replace('-', '')}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    sectors = payload.get("sectors")
    return sectors if isinstance(sectors, list) else []


def build(
    day: str,
    *,
    min_seat: float = DEFAULT_MIN_SEAT,
    min_net_buy: float = DEFAULT_MIN_NET_BUY,
    min_big_seats: int = MIN_BIG_SEATS,
) -> Dict[str, Any]:
    events = load_day("events", day, "events")
    seats = load_day("seats", day, "seats")
    recent = recent_board_counts(day)

    # 同一票多个上榜原因去重
    deduped: Dict[str, Dict[str, Any]] = {}
    for event in events:
        code = str(event.get("code") or "")
        if not code:
            continue
        current = deduped.get(code)
        if current is None or abs(float(event.get("net_buy") or 0)) > abs(float(current.get("net_buy") or 0)):
            deduped[code] = event

    excluded: Dict[str, List[str]] = {"科创/北交/转债": [], "ST": []}
    kept: List[Dict[str, Any]] = []
    for code, event in deduped.items():
        name = str(event.get("name") or "")
        if code.startswith(EXCLUDE_PREFIXES):
            excluded["科创/北交/转债"].append(f"{code} {name}")
            continue
        if _is_st(name):
            excluded["ST"].append(f"{code} {name}")
            continue
        kept.append(event)

    seats_by_code: Dict[str, List[Dict[str, Any]]] = {}
    for row in seats:
        seats_by_code.setdefault(str(row.get("code")), []).append(row)

    prev_rows = load_prev_rows(day)
    regulars = regular_counts(day)
    breadth = market_breadth(day)
    turn = turn_signal(day)
    sectors = review_sectors(day)
    industries = industry_of(day, [str(e["code"]) for e in kept])

    con = sqlite3.connect(str(DB_PATH))
    try:
        series_map = load_series(con, [str(e["code"]) for e in kept])
    finally:
        con.close()

    rows: List[Dict[str, Any]] = []
    for event in kept:
        code = str(event["code"])
        close = float(event.get("close") or 0.0)
        net_buy = float(event.get("net_buy") or 0.0)
        code_seats = seats_by_code.get(code, [])
        buy_seats = [r for r in code_seats if r.get("side") == "buy"]
        sell_seats = [r for r in code_seats if r.get("side") == "sell"]
        buy_total = sum(float(r.get("buy") or 0) for r in buy_seats)
        retail_buy = sum(
            float(r.get("buy") or 0) for r in buy_seats if _is_retail(str(r.get("agency") or ""))
        )
        retail_share = (retail_buy / buy_total) if buy_total else None

        big_buy = sorted(
            [r for r in buy_seats if float(r.get("buy") or 0) >= min_seat],
            key=lambda r: -float(r.get("buy") or 0),
        )
        big_buy_nr = [r for r in big_buy if not _is_retail(str(r.get("agency") or ""))]
        big_sell = sorted(
            [r for r in sell_seats if float(r.get("sell") or 0) >= min_seat],
            key=lambda r: -float(r.get("sell") or 0),
        )
        big_buy_sum = sum(float(r.get("buy") or 0) for r in big_buy)
        big_sell_sum = sum(float(r.get("sell") or 0) for r in big_sell)

        pos = position(series_map.get(code, []), close, code, day)
        bucket = classify_stock(
            net_buy=net_buy,
            turnover=event.get("turnover"),
            retail_share=retail_share,
            big_buy_nr_count=len(big_buy_nr),
            big_sell_count=len(big_sell),
            pos=pos,
            min_net_buy=min_net_buy,
            min_big_seats=min_big_seats,
        )
        row = {
            "code": code,
            "name": event.get("name"),
            "bucket": bucket,
            "change_pct": event.get("change_pct"),
            "net_buy": net_buy,
            "net_ratio": event.get("net_ratio"),
            "turnover": event.get("turnover"),
            "reason": event.get("reason"),
            "position": pos,
            "recent_boards": recent.get(code, 0),
            "industry": industries.get(code, ""),
            "appearances_60d": int(regulars.get(code, 0)),
            "is_regular": int(regulars.get(code, 0)) >= REGULAR_MIN_APPEAR,
            "seats": {
                "retail_share": retail_share,
                "big_buy": [
                    {"agency": r.get("agency"), "buy": r.get("buy"), "tag": _seat_tag(str(r.get("agency") or ""))}
                    for r in big_buy
                ],
                "big_sell": [
                    {"agency": r.get("agency"), "sell": r.get("sell"), "tag": _seat_tag(str(r.get("agency") or ""))}
                    for r in big_sell
                ],
                "big_buy_sum": big_buy_sum,
                "big_sell_sum": big_sell_sum,
                "big_buy_nr_count": len(big_buy_nr),
                "big_sell_count": len(big_sell),
                "max_buy_nr": max((float(r.get("buy") or 0) for r in big_buy_nr), default=0.0),
            },
        }
        prev_row = prev_rows.get(code)
        prev_agencies = previous_big_seats(day, code, min_seat=min_seat)
        today_agencies = [str(r.get("agency") or "") for r in big_buy]
        row["prev_bucket"] = (prev_row or {}).get("bucket")
        row["timing"] = timeline_label(bucket, event.get("change_pct"), prev_row)
        row["seat_structure"] = seat_structure(today_agencies, prev_agencies)
        row["prev_seat_repeat"] = len(set(today_agencies) & set(prev_agencies))
        row["risks"] = risk_notes(code, event.get("change_pct"), pos, bucket)
        if row["timing"].startswith("已启动"):
            row["risks"].append("昨日已在名单、今日才涨：没有低位买到，安全边际低（资金可能做一天就走）")
        row["why"] = _why_text(row)
        row["watch"] = _watch_text(bucket)
        rows.append(row)

    rows.sort(key=lambda r: (BUCKET_ORDER.index(r["bucket"]), -(r.get("net_buy") or 0)))
    counts = {bucket: sum(1 for r in rows if r["bucket"] == bucket) for bucket in BUCKET_ORDER}
    return {
        "as_of": day,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "thresholds": {
            "min_seat": min_seat,
            "min_net_buy": min_net_buy,
            "min_big_seats": min_big_seats,
            "retail_share_dominant": RETAIL_SHARE_DOMINANT,
            "high_position_dd": HIGH_POSITION_DD,
            "heavy_turnover": HEAVY_TURNOVER,
        },
        "counts": {
            "events": len(events),
            "unique": len(deduped),
            "kept": len(kept),
            "excluded": {key: len(value) for key, value in excluded.items()},
            "by_bucket": counts,
        },
        "excluded": excluded,
        "breadth": breadth,
        "turn_signal": turn,
        "sectors": sectors[:8],
        "sector_hits": _sector_hits(rows),
        "regular_min_appear": REGULAR_MIN_APPEAR,
        "rows": rows,
    }


# ------------------------------------------------------------------ 渲染


def render(payload: Dict[str, Any]) -> str:
    counts = payload["counts"]
    by_bucket = counts["by_bucket"]
    thr = payload["thresholds"]
    min_wan = thr["min_seat"] / 1e4
    net_wan = thr["min_net_buy"] / 1e4
    lines: List[str] = []
    lines.append(f"# 龙虎榜复盘 {payload['as_of']}")
    lines.append("")
    lines.append(
        f"上榜 {counts['events']} 条 / {counts['unique']} 只 → 剔除科创·北交·转债 "
        f"{counts['excluded'].get('科创/北交/转债', 0)} 只、ST {counts['excluded'].get('ST', 0)} 只 → "
        f"**剩 {counts['kept']} 只**"
    )
    lines.append("")
    lines.append(
        f"口径：席位只认 ≥{min_wan:.0f} 万；「有资金玩」要求净买 ≥{net_wan:.0f} 万且至少 "
        f"{thr['min_big_seats']} 个千万级非散户买席；散户占比 ≥{thr['retail_share_dominant'] * 100:.0f}% 视为散户主导。"
    )
    lines.append("")
    breadth = payload.get("breadth") or {}
    turn = payload.get("turn_signal") or {}
    if turn.get("verdict"):
        verdict_line = f"转折信号：**{turn.get('label') or turn.get('verdict')}**"
        if turn.get("score") is not None:
            verdict_line += f"（得分 {turn['score']:.2f}）"
        lines.append(verdict_line)
        if turn.get("red"):
            reds = "、".join(
                f"{item['key']} {item['value']}（目标 {item['target']}）" for item in turn["red"]
            )
            lines.append("")
            lines.append(f"红灯：{reds}")
        if turn.get("advice"):
            lines.append("")
            lines.append(f"> {turn['advice']}")
    elif breadth:
        lines.append(f"情绪（本地口径）：**{breadth.get('label')}**")
    if breadth:
        lines.append("")
        lines.append(
            "本地日线口径：跌停 {ld} 家 / 涨停 {lu} 家 / 上涨占比 {adv:.0%} / 中位 {med:+.2f}%".format(
                ld=breadth.get("limit_down"),
                lu=breadth.get("limit_up"),
                adv=breadth.get("adv_ratio") or 0.0,
                med=breadth.get("median_pct") or 0.0,
            )
        )
    if str(turn.get("verdict") or "") == "flushing" or (not turn.get("verdict") and (breadth.get("label") == "退潮")):
        lines.append("")
        lines.append(
            "> ⚠️ 现在是左侧/退潮阶段：历史统计里同一批情形在「跌停多」环境期望为负，"
            "名单只作观察，别按平时的力度看。"
        )
    lines.append("")

    lines.append("| 分档 | 只数 |")
    lines.append("| --- | ---: |")
    for bucket in BUCKET_ORDER:
        title = BUCKET_TITLES[bucket].split("、", 1)[-1]
        lines.append(f"| {title} | {by_bucket[bucket]} |")
    lines.append("")

    watch_buckets = ("flush_rebound", "big_money_low")
    hot = [row for row in payload["rows"] if row["bucket"] in watch_buckets and row.get("is_regular")]
    lines.append(
        f"## 零、今日观察档 × 常客（近 {REGULAR_WINDOW} 个上榜日出现 ≥{payload.get('regular_min_appear', REGULAR_MIN_APPEAR)} 次）"
    )
    lines.append("")
    if not hot:
        lines.append("没有「今天在观察档、且是常客」的票。")
        lines.append("")
    else:
        lines.append("| 代码 | 名称 | 涨跌 | 净买(万) | 距前高 | 近60日上榜 | 时机 | 席位结构 |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | --- | --- |")
        for row in hot:
            lines.append(
                "| {code} | {name} | {pct} | {net} | {dd} | {n} | {timing} | {seats} |".format(
                    code=row["code"],
                    name=row.get("name") or "",
                    pct=f"{row['change_pct']:+.2f}%",
                    net=_wan(row.get("net_buy")),
                    dd=_dd_text(row["position"]),
                    n=row.get("appearances_60d", 0),
                    timing=row.get("timing") or "—",
                    seats=row.get("seat_structure") or "—",
                )
            )
        lines.append("")
        lines.append("> 常客说明资金一直在里面，但**不代表这次会走**；要结合「时机」看是不是又一次做 T。")
        lines.append("")

    for bucket in BUCKET_ORDER:
        rows = [row for row in payload["rows"] if row["bucket"] == bucket]
        if not rows:
            continue
        lines.append(f"## {BUCKET_TITLES[bucket]}（{len(rows)}）")
        lines.append("")
        lines.append(f"> {BUCKET_HINTS[bucket]}")
        lines.append("")
        lines.append(
            "| 代码 | 名称 | 涨跌 | 净买(万) | 占成交 | 换手 | 东财 | 距前高 | 上榜(10/60) | 时机 | 席位结构 | 结论 |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |")
        for row in rows:
            ratio = row.get("net_ratio")
            retail = row["seats"].get("retail_share")
            why = row["why"]
            if row.get("risks"):
                why = why + "；**" + "；".join(row["risks"]) + "**"
            lines.append(
                "| {code} | {name} | {pct} | {net} | {ratio} | {to:.1f}% | {retail} | {dd} | {boards} | {timing} | {seats} | {why} |".format(
                    code=row["code"],
                    name=row.get("name") or "",
                    pct=f"{row['change_pct']:+.2f}%",
                    net=_wan(row.get("net_buy")),
                    ratio="—" if ratio is None else f"{ratio:.1f}%",
                    to=float(row.get("turnover") or 0),
                    retail="—" if retail is None else f"{retail * 100:.0f}%",
                    dd=_dd_text(row["position"]),
                    boards=f"{row['recent_boards']}/{row.get('appearances_60d', 0)}",
                    timing=row.get("timing") or "—",
                    seats=row.get("seat_structure") or "—",
                    why=why,
                )
            )
        lines.append("")
        lines.append("**怎么看**：" + "；".join(sorted({row["watch"] for row in rows})))
        late = [row["code"] for row in rows if (row.get("timing") or "").startswith("已启动")]
        fresh = [row["code"] for row in rows if row.get("timing") == "首日出现"]
        if late:
            lines.append("")
            lines.append(f"**今天已经晚了**（昨日已在名单、今日已大涨）：{'、'.join(late)}")
        if fresh:
            lines.append("")
            lines.append(f"**首次出现**：{'、'.join(fresh)}")
        lines.append("")

    sectors = payload.get("sectors") or []
    hits = payload.get("sector_hits") or []
    if sectors or hits:
        lines.append("## 板块")
        lines.append("")
        if sectors:
            lines.append("### 1. 今日涨停最集中的板块（东财行业）")
            lines.append("")
            lines.append("| 板块 | 涨停 | 炸板 | 板块涨跌 | 领涨 |")
            lines.append("| --- | ---: | ---: | ---: | --- |")
            for item in sectors:
                change = item.get("board_change")
                lines.append(
                    "| {ind} | {lu} | {br} | {chg} | {leader} |".format(
                        ind=str(item.get("industry") or ""),
                        lu=item.get("limit_up") or 0,
                        br=item.get("broken") or 0,
                        chg="—" if change is None else f"{float(change):+.2f}%",
                        leader=str(item.get("leader") or "—"),
                    )
                )
            lines.append("")
        if hits:
            lines.append("### 2. 上榜个股的行业分布（tushare 行业，与上表分类体系不同，不做合并）")
            lines.append("")
            lines.append("| 行业 | 上榜只数 | 个股 |")
            lines.append("| --- | ---: | --- |")
            for item in hits:
                lines.append(
                    f"| {item['industry']} | {item['count']} | {'、'.join(item.get('stocks') or [])} |"
                )
            lines.append("")
            lines.append(
                "> 用法：先看第 1 张表今天涨停集中在哪些板块，再看第 2 张表你名单里的票是否在那些方向上；"
                "两套行业分类不同，**不做强行对齐**。"
            )
            lines.append("")

    watch_rows = [row for row in payload["rows"] if row["bucket"] in ("flush_rebound", "big_money_low", "big_money_high")]
    if watch_rows:
        lines.append("## 明日验证清单")
        lines.append("")
        lines.append("| 代码 | 名称 | 今日分档 | 明日要确认的事 | 失效条件 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in watch_rows[:12]:
            lines.append(
                "| {code} | {name} | {bucket} | {watch} | 净买转负 / 跌破今日低点 |".format(
                    code=row["code"],
                    name=row.get("name") or "",
                    bucket=BUCKET_TITLES[row["bucket"]].split("、", 1)[-1],
                    watch=row.get("watch") or "—",
                )
            )
        lines.append("")
        lines.append("> 这份清单会进账本：明日收盘后自动核对 T+1 结果，不靠人记。")
        lines.append("")

    excluded = payload["excluded"]
    if any(excluded.values()):
        lines.append("## 附：被剔除的票")
        lines.append("")
        for key, items in excluded.items():
            if items:
                lines.append(f"- {key}（{len(items)}）：" + "、".join(items))
        lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="龙虎榜每日复盘")
    parser.add_argument("--date", required=True)
    parser.add_argument("--min-seat", type=float, default=DEFAULT_MIN_SEAT, help="席位金额门槛（元）")
    parser.add_argument("--min-net-buy", type=float, default=DEFAULT_MIN_NET_BUY, help="净买门槛（元）")
    parser.add_argument("--min-big-seats", type=int, default=MIN_BIG_SEATS, help="最少千万级非散户买席数")
    parser.add_argument("--no-track", action="store_true", help="不写入研究跟踪（默认写入，供账本统计）")
    args = parser.parse_args(argv)

    payload = build(
        args.date,
        min_seat=args.min_seat,
        min_net_buy=args.min_net_buy,
        min_big_seats=args.min_big_seats,
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = args.date.replace("-", "")
    (OUT_DIR / f"daily_{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / f"daily_{stamp}.md").write_text(render(payload), encoding="utf-8")

    tracked: dict = {}
    if not args.no_track:
        try:
            import sys

            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from src.services.lhb_review_tracking import record_review

            tracked = record_review(payload["rows"], as_of=args.date)
        except Exception as exc:  # noqa: BLE001 - 跟踪失败不应影响复盘产物
            print(f"[lhb-daily] 写入跟踪失败（不影响报告）：{exc}")

    buckets = payload["counts"]["by_bucket"]
    print(
        f"[lhb-daily] {args.date}: 保留 {payload['counts']['kept']} 只 | "
        f"割肉后接={buckets['flush_rebound']} 有钱·低位={buckets['big_money_low']} "
        f"有钱·高位={buckets['big_money_high']} 在撤={buckets['distribution']} "
        f"散户={buckets['retail']} 不看={buckets['avoid']} 没痕迹={buckets['small']}"
        + (f" | 新建跟踪 {sum(tracked.values())} 条" if tracked else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
