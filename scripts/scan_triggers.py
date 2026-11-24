#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""每日全量触发扫描（主方案 §8.6.3）：把「今天有哪几只值得看」一次性刷出来。

触发分四类（阈值见 ``config/triggers.json``）：

- ``crash_stall``：**短线急涨后急跌并止跌**（先涨 ≥30%、峰后跌 ≥25% 且 ≤10 个交易日、
  最后一根小红/小跌且不破谷底）。这是「10 日级超跌」，不是「40 日一路跌」。
- ``slide_stall``：**长期跌太多后跌不动**（40 日回撤 ≤ -45%、20 日阴跌、当日小 K 线止跌）；
  只有小盘 + 高换手才列——大盘/机构股跌得再多也弹不动。
- ``stall``：横盘/跌不动（≥10 天、区间振幅 ≤5%、近 3 日没再创新低）
- ``breakout``：量比 + 涨幅达标，且过质量门（大票或有业绩事件）
- ``breakout_pending``：量比 + 涨幅达标但没过质量门 → 只有次日续强 + 大单才算数

两类超跌都要「盘子小 + 换手活跃」，靠 ``data/cache/market_cap`` 的流通市值快照过滤；
没有快照时这两类整体跳过并写进 ``limitations``（不猜、不放宽）。

用法::

    python scripts/scan_triggers.py --as-of 2026-11-20            # 只打印统计
    python scripts/scan_triggers.py --as-of 2026-11-20 --write    # 落盘快照

只读行情库，不建案、不写研究库；「要不要建案」由人决定。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import market_cap  # noqa: E402

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_CONFIG = ROOT / "config" / "triggers.json"
OUTPUT_DIR = ROOT / "data" / "cache" / "triggers"
LHB_DIR = ROOT / "data" / "cache" / "lhb"
NEWS_DIR = ROOT / "data" / "cache" / "stock_news"

# 事件型下跌（负面消息驱动）关键词：这类跌下去很难反弹，不列超跌观察
EVENT_RISK_KEYWORDS = (
    "立案", "被调查", "留置", "失联", "逮捕", "刑拘", "内幕交易", "操纵",
    "财务造假", "虚增", "资金占用", "违规担保", "退市", "终止上市", "市场禁入",
    "行政处罚", "破产", "重整", "债务违约", "商誉减值", "预亏", "业绩变脸",
    "终止合作", "取消订单", "失去大客户", "大客户流失", "停产", "召回",
)

# 指数/非个股代码：这些不是可跟踪的标的
INDEX_CODES = {
    "000300", "000905", "000016", "000688", "000852", "000985",
    "399001", "399005", "399006", "399106", "399300", "399905",
    "899050",
}

TRIGGER_ORDER = ("breakout", "breakout_pending", "flow_dip", "crash_stall", "slide_stall", "stall")


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    return json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))


_NAME_CACHE: Optional[Dict[str, str]] = None


def _stock_name(code: str) -> str:
    """代码 → 名称（读本地缓存，找不到返回空串）。"""
    global _NAME_CACHE
    if _NAME_CACHE is None:
        try:
            from src.services.stock_name_index import name_map

            _NAME_CACHE = name_map()
        except Exception:  # noqa: BLE001 - 名称缺失不影响扫描
            _NAME_CACHE = {}
    return _NAME_CACHE.get(str(code), "")


def classify_board(code: str, config: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """按代码前缀归板块；不在映射里返回 None（不参与触发判定）。"""
    cfg = config or load_config()
    mapping: Dict[str, List[str]] = cfg.get("board_by_prefix") or {}
    for board in ("chinext", "star", "bse", "main"):
        for prefix in mapping.get(board) or []:
            if code.startswith(prefix):
                return board
    return None


def peak_drawdown(closes: Sequence[float], lookback: int) -> Tuple[Optional[float], Optional[int]]:
    """从近 ``lookback`` 个收盘高点的回撤（负数，%）与距高点天数。

    用回撤而不是固定 N 日收益：第 6 天继续跌会让幅度更深，固定窗口会漏。
    """
    window = [value for value in closes[-lookback:] if value and value > 0]
    if len(window) < 5:
        return None, None
    peak = max(window)
    if peak <= 0:
        return None, None
    drawdown = (window[-1] / peak - 1.0) * 100.0
    days = len(window) - 1 - max(index for index, value in enumerate(window) if value == peak)
    return round(drawdown, 2), days


def load_lhb_flow(as_of: str, window: int = 10) -> Dict[str, Dict[str, Any]]:
    """近 ``window`` 个交易日的龙虎榜资金：榜单净买 / 机构专用净买 / 上榜天数。

    用户口径：下跌过程中「量化/机构在买」比单看跌幅更值钱（凡拓数创 11-17 就是
    机构专用净买 5,863 万、当天还跌 13.9%）。读不到龙虎榜缓存就返回空，不阻断扫描。
    """
    if not LHB_DIR.is_dir():
        return {}
    compact = str(as_of).replace("-", "")
    files = sorted(item for item in LHB_DIR.glob("events_*.json") if item.stem[7:] <= compact)
    if not files:
        return {}
    flow: Dict[str, Dict[str, Any]] = {}
    for path in files[-max(1, int(window)):]:
        day = path.stem[7:]
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        best: Dict[str, float] = {}
        for event in payload.get("events") or []:
            code = str(event.get("code") or "")
            try:
                net = float(event.get("net_buy") or 0.0)
            except (TypeError, ValueError):
                continue
            # 同一只票可能因为多个上榜理由重复出现：取绝对值最大的那条，避免重复累加
            if code and (code not in best or abs(net) > abs(best[code])):
                best[code] = net
        for code, net in best.items():
            item = flow.setdefault(
                code, {"net_wan": 0.0, "inst_wan": 0.0, "days": 0, "last_date": day}
            )
            item["net_wan"] += net / 10000.0
            item["days"] += 1
            item["last_date"] = max(item["last_date"], day)

        seats_path = LHB_DIR / f"seats_{day}.json"
        if not seats_path.is_file():
            continue
        try:
            seats = json.loads(seats_path.read_text(encoding="utf-8")).get("seats") or []
        except (OSError, json.JSONDecodeError):
            continue
        for seat in seats:
            if seat.get("side") != "buy" or "机构专用" not in str(seat.get("agency") or ""):
                continue
            code = str(seat.get("code") or "")
            try:
                net = float(seat.get("net") or 0.0)
            except (TypeError, ValueError):
                continue
            item = flow.setdefault(
                code, {"net_wan": 0.0, "inst_wan": 0.0, "days": 0, "last_date": day}
            )
            item["inst_wan"] += net / 10000.0
    return flow


def detect_event_risk(
    bars: Sequence[Dict[str, Any]], cfg: Dict[str, Any]
) -> Optional[str]:
    """事件型下跌：连续跌停 / 一字跌停（负面消息常见形态），这类不博反弹。

    「闻泰科技（ST 连续跌停）、华达科技（3 连跌停）」就是反例：
    龙虎榜有资金买也没用——公司出事了，跌停砸开还会继续砸。
    """
    if not cfg.get("event_guard", True) or len(bars) < 6:
        return None
    tail = list(enumerate(bars))[-5:]
    limit = float(cfg.get("limit_down_pct") or -9.5)
    streak = 0
    for index, bar in reversed(tail):
        try:
            pct = float(bar.get("pct_chg"))
        except (TypeError, ValueError):
            prev = bars[index - 1].get("close") if index > 0 else None
            pct = (bar["close"] / prev - 1.0) * 100.0 if bar.get("close") and prev else 0.0
        if pct <= limit:
            streak += 1
            high, low, close = bar.get("high"), bar.get("low"), bar.get("close")
            if high and low and close and high <= low * 1.002 and pct <= limit:
                return "一字跌停（事件型下跌）"
        else:
            break
    if streak >= 2:
        return f"连续跌停 {streak} 天（事件型下跌）"
    return None


def detect_news_risk(code: str, as_of: str, days: int = 10) -> Optional[str]:
    """本地个股新闻标题里的致命关键词（立案/造假/退市/丢大客户…）。

    只读本地缓存（``data/cache/stock_news/<日期>/<代码>.json``）；没有该股新闻缓存时
    返回 None（不判定），由调用方把「新闻未覆盖」写进 limitations，不假装查过。
    """
    if not NEWS_DIR.is_dir():
        return None
    folders = sorted(item for item in NEWS_DIR.iterdir() if item.is_dir())
    folders = [item for item in folders if item.name <= str(as_of).replace("-", "")][-max(1, days):]
    for folder in folders:
        path = folder / f"{code}.json"
        if not path.is_file():
            continue
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for item in items if isinstance(items, list) else []:
            title = str(item.get("title") or "")
            for keyword in EVENT_RISK_KEYWORDS:
                if keyword in title:
                    return f"负面新闻：{title[:28]}"
    return None


def _flow_tag(flow: Optional[Dict[str, Any]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """超跌命中项附加「同期龙虎榜有资金接」的交叉标记（提高成功率的用法）。"""
    if not flow:
        return {}
    net_wan = float(flow.get("net_wan") or 0.0)
    inst_wan = float(flow.get("inst_wan") or 0.0)
    threshold = float(cfg.get("lhb_cross_wan_min") or 3000.0)
    tagged: Dict[str, Any] = {
        "lhb_net_wan": round(net_wan, 0),
        "lhb_inst_wan": round(inst_wan, 0),
        "lhb_days": int(flow.get("days") or 0),
    }
    if net_wan >= threshold or inst_wan >= threshold:
        tagged["cross"] = "flow+oversold"
    return tagged


def detect_flow_dip(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    nmc_yi: Optional[float],
    flow: Optional[Dict[str, Any]],
    event_risk: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """资金逆势接：前期涨多 + 快速大跌 + **龙虎榜净买（含机构专用）**，不等止跌 K 线。

    用户口径（凡拓数创）：下跌太快、前期涨过、量化在买 → 一旦企稳就暴力反弹。
    它比 ``crash_stall`` 早一天：不需要最后一根止跌 K 线，靠资金给信号。
    """
    if event_risk or not flow:
        return None
    lookback = int(cfg.get("peak_lookback_days") or 20)
    if len(bars) < max(lookback + 2, 21):
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    if min(closes) <= 0:
        return None
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    recent_amounts = [value for value in amounts[-20:] if value]
    size = _size_ok(cfg, nmc_yi, sum(recent_amounts) / len(recent_amounts) if recent_amounts else 0.0)
    if size is None:
        return None

    net_wan = float(flow.get("net_wan") or 0.0)
    inst_wan = float(flow.get("inst_wan") or 0.0)
    net_min = float(cfg.get("lhb_net_wan_min") or 3000.0)
    inst_min = float(cfg.get("lhb_inst_wan_min") or 2000.0)
    net_floor = float(cfg.get("lhb_net_wan_floor") or -5000.0)
    if net_wan < net_min:
        # 榜单净买不达标时只允许「机构在接、但整体净流出不大」，大幅净流出=资金在跑
        if inst_wan < inst_min or net_wan < net_floor:
            return None

    segment = closes[-(lookback + 1):-1]
    peak = max(segment)
    peak_offset = len(closes) - (lookback + 1) + segment.index(peak)
    peak_age = len(closes) - 1 - peak_offset
    if not (int(cfg.get("peak_age_min_days") or 1) <= peak_age <= int(cfg.get("peak_age_max_days") or 20)):
        return None
    base = min(closes[max(0, peak_offset - 15): peak_offset + 1])
    if base <= 0:
        return None
    run_up_pct = (peak / base - 1.0) * 100.0
    if run_up_pct < float(cfg.get("run_up_pct_min") or 30.0):
        return None
    trough = min(closes[peak_offset + 1:])
    drop_days = len(closes) - 1 - peak_offset
    drop_pct = (trough / peak - 1.0) * 100.0
    if drop_pct > -float(cfg.get("drop_pct_min") or 28.0):
        return None
    if drop_days > int(cfg.get("drop_days_max") or 12):
        return None

    return {
        **size,
        "run_up_pct": round(run_up_pct, 2),
        "drop_pct": round(drop_pct, 2),
        "drop_days": drop_days,
        "peak_age_days": peak_age,
        "lhb_net_wan": round(net_wan, 0),
        "lhb_inst_wan": round(inst_wan, 0),
        "lhb_days": int(flow.get("days") or 0),
        "lhb_last_date": flow.get("last_date"),
        "cross": "flow+oversold" if drop_pct <= -25 else "flow",
    }


def _stall_bar(
    bars: Sequence[Dict[str, Any]], trough: float, closes: Sequence[float], cfg: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """最后一根是不是「止跌 K 线」：小涨/小跌、振幅小、不破谷底；可选要求收阳线。"""
    if len(bars) < 2 or len(closes) < 2:
        return None
    today, prev = bars[-1], bars[-2]
    close, prev_close = closes[-1], closes[-2]
    if not prev_close or prev_close <= 0:
        return None
    pct = (close / prev_close - 1.0) * 100.0
    if abs(pct) > float(cfg.get("stall_pct_abs_max") or 3.0):
        return None
    high = today.get("high") or close
    low = today.get("low") or close
    amplitude = (high - low) / prev_close * 100.0
    open_price = today.get("open")
    if open_price:
        # 「小红盘/小跌」看实体：长下影不算止跌失败，反而是承接
        body = abs(close - float(open_price)) / prev_close * 100.0
        if body > float(cfg.get("stall_body_pct_max") or 4.0):
            return None
    elif amplitude > float(cfg.get("stall_amp_max") or 12.0):
        return None  # 没开盘价时退回用振幅兜底
    buffer_pct = float(cfg.get("trough_buffer_pct") or 3.0)
    if close < trough * (1.0 - buffer_pct / 100.0):  # 还在往下跌破谷底
        return None
    if cfg.get("require_close_above_open") and open_price and close < float(open_price):
        return None
    return {
        "stall_pct": round(pct, 2),
        "stall_body_pct": round(body, 2) if open_price else None,
        "stall_amplitude_pct": round(amplitude, 2),
    }


def _size_ok(cfg: Dict[str, Any], nmc_yi: Optional[float], avg_amount20: float) -> Optional[Dict[str, Any]]:
    """盘子不能大、也不能没人炒：流通市值上限 + 20 日均换手率下限。"""
    if nmc_yi is None or nmc_yi <= 0:
        return None
    if nmc_yi > float(cfg.get("nmc_yi_max") or 120.0):
        return None
    turnover = avg_amount20 / (nmc_yi * 1e8) * 100.0 if nmc_yi else 0.0
    if turnover < float(cfg.get("turn20_pct_min") or 3.0):
        return None
    return {"nmc_yi": round(nmc_yi, 1), "turn20_pct": round(turnover, 2)}


def detect_crash_stall(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    nmc_yi: Optional[float],
    flow: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """短线急涨 → 急跌 → 止跌（10 日级超跌）。

    用户口径：先短期大涨（起涨 ≥30%），再快速大跌（峰后 ≤-25%，≤10 个交易日），
    最后一根小红盘/小跌表示止跌 → 次日观察反弹。盘子大或没人炒的票弹不动。
    """
    lookback = int(cfg.get("peak_lookback_days") or 20)
    if len(bars) < max(lookback + 2, 21):
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    if min(closes) <= 0:
        return None
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    recent_amounts = [value for value in amounts[-20:] if value]
    size = _size_ok(cfg, nmc_yi, sum(recent_amounts) / len(recent_amounts) if recent_amounts else 0.0)
    if size is None:
        return None

    segment = closes[-(lookback + 1):-1]  # 不含今日
    peak = max(segment)
    peak_offset = len(closes) - (lookback + 1) + segment.index(peak)
    peak_age = len(closes) - 1 - peak_offset
    if peak_age < int(cfg.get("peak_age_min_days") or 2):
        return None
    if peak_age > int(cfg.get("peak_age_max_days") or 20):
        return None
    base = min(closes[max(0, peak_offset - 15): peak_offset + 1])
    if base <= 0:
        return None
    run_up_pct = (peak / base - 1.0) * 100.0
    if run_up_pct < float(cfg.get("run_up_pct_min") or 30.0):
        return None

    post = closes[peak_offset + 1:-1]  # 峰后到昨日
    if not post:
        return None
    trough = min(post)
    drop_days = post.index(trough) + 1  # 峰 → 谷 用掉的交易日
    drop_pct = (trough / peak - 1.0) * 100.0
    if drop_pct > -float(cfg.get("drop_pct_min") or 25.0):
        return None
    if drop_days > int(cfg.get("drop_days_max") or 10):
        return None

    stall = _stall_bar(bars, trough, closes, cfg)
    if stall is None:
        return None
    return {
        **stall,
        **size,
        **_flow_tag(flow, cfg),
        "run_up_pct": round(run_up_pct, 2),
        "drop_pct": round(drop_pct, 2),
        "drop_days": drop_days,
        "peak_age_days": peak_age,
        "peak_close": round(peak, 2),
        "trough_close": round(trough, 2),
    }


def detect_slide_stall(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    nmc_yi: Optional[float],
    flow: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """长期跌太多 → 跌不动（3-5 日看反弹，不是次日涨停猎手）。

    40 日深跌 + 20 日阴跌 + 近 10 日没有像样反弹 + 当日小 K 线止跌；
    再叠「流通市值小 + 换手高」，把大票和机构股排掉——它们跌得再多也弹不动。
    """
    lookback = int(cfg.get("lookback_days") or 40)
    if len(bars) < max(lookback + 5, 45):
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    if min(closes) <= 0:
        return None
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    recent_amounts = [value for value in amounts[-20:] if value]
    size = _size_ok(cfg, nmc_yi, sum(recent_amounts) / len(recent_amounts) if recent_amounts else 0.0)
    if size is None:
        return None

    window = closes[-lookback:]
    peak = max(window)
    drawdown_pct = (closes[-1] / peak - 1.0) * 100.0
    if drawdown_pct > float(cfg.get("drawdown_pct_max") or -45.0):
        return None
    chg20_pct = (closes[-1] / closes[-21] - 1.0) * 100.0
    if chg20_pct > float(cfg.get("chg20_pct_max") or -15.0):
        return None
    up_days20 = sum(1 for index in range(-20, 0) if closes[index] > closes[index - 1])
    if up_days20 > int(cfg.get("up_days20_max") or 9):
        return None
    max_up10 = max(
        (closes[index] / closes[index - 1] - 1.0) * 100.0 for index in range(-10, 0)
    )
    if max_up10 > float(cfg.get("max_up10_pct_max") or 5.0):
        return None
    low10 = min(closes[-10:])

    stall = _stall_bar(bars, low10, closes, cfg)
    if stall is None:
        return None
    return {
        **stall,
        **size,
        **_flow_tag(flow, cfg),
        "drawdown_pct": round(drawdown_pct, 2),
        "chg20_pct": round(chg20_pct, 2),
        "up_days20": up_days20,
        "days_since_peak": len(window) - 1 - window.index(peak),
    }


def detect_stall(closes: Sequence[float], lows: Sequence[float], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """横盘/跌不动：最近 ``min_days`` 天振幅小，且近 3 日没再创新低。"""
    days = int(cfg.get("min_days") or 10)
    if len(closes) < days or len(lows) < days:
        return None
    window = [value for value in closes[-days:] if value and value > 0]
    if len(window) < days:
        return None
    low, high = min(window), max(window)
    if low <= 0:
        return None
    range_pct = (high / low - 1.0) * 100.0
    if range_pct > float(cfg.get("max_range_pct") or 5.0):
        return None
    recent_lows = list(lows[-days:])
    trough = min(recent_lows)
    if recent_lows.index(trough) > days - 4:  # 最低点在最近 3 天内 → 还在创新低
        return None
    return {"stall_days": days, "range_pct": round(range_pct, 2)}


def detect_breakout(bars: Sequence[Dict[str, Any]], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """走强：量比 + 涨幅达标（质量门在 ``evaluate`` 里判）。"""
    if len(bars) < 3:
        return None
    today = bars[-1]
    close = today.get("close")
    prev_close = bars[-2].get("close")
    if not close or not prev_close:
        return None
    chg = today.get("pct_chg")
    if chg is None:
        chg = (close / prev_close - 1.0) * 100.0
    ratio = today.get("volume_ratio")
    if ratio is None:
        history = [bar.get("volume") or 0.0 for bar in bars[-6:-1]]
        avg = sum(history) / len(history) if history else 0.0
        ratio = (today.get("volume") or 0.0) / avg if avg > 0 else None
    if ratio is None:
        return None
    if float(ratio) < float(cfg.get("volume_ratio_min") or 1.5):
        return None
    if float(chg) < float(cfg.get("chg_pct_min") or 3.0):
        return None
    return {"volume_ratio": round(float(ratio), 2), "chg_pct": round(float(chg), 2)}


def quality_tier(
    amounts: Sequence[float], config: Dict[str, Any], has_earnings_event: bool
) -> str:
    """质量门：大票（20 日均额够大）或有业绩事件 → ``strong``，否则 ``weak``。"""
    gate = (config.get("breakout") or {}).get("quality_gate") or {}
    threshold = float(gate.get("large_cap_amt20_wan") or 50000) * 10000.0
    recent = [value for value in amounts[-20:] if value]
    avg_amount = sum(recent) / len(recent) if recent else 0.0
    if avg_amount >= threshold:
        return "strong"
    if has_earnings_event and not gate.get("earnings_event_required"):
        return "strong"
    return "weak"


def evaluate(
    code: str,
    bars: List[Dict[str, Any]],
    config: Dict[str, Any],
    earnings_codes: Iterable[str] = (),
    severe_line: Optional[float] = None,
    cap: Optional[float] = None,
    cap_available: bool = True,
    flow: Optional[Dict[str, Any]] = None,
    event_risk: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """对一只票跑全部触发，返回命中项（可能 0 条或多条）。

    ``cap`` 是流通市值（亿元），``cap_available=False`` 表示没有市值快照；
    两类超跌触发都要求「盘子小 + 换手活跃」，没有市值就不判定（返回空，不猜）。
    ``severe_line`` 是当日 40 日回撤分布的相对极值线（如 5% 分位），只用来标 extreme。
    """
    if not bars:
        return []
    if code in INDEX_CODES:  # 指数不是可跟踪标的（"000300" 会命中主板前缀）
        return []
    board = classify_board(code, config)
    if board is None:
        return []
    closes = [bar.get("close") or 0.0 for bar in bars]
    lows = [bar.get("low") or bar.get("close") or 0.0 for bar in bars]
    amounts = [bar.get("amount") or 0.0 for bar in bars]

    signals: List[Dict[str, Any]] = []
    base = {
        "code": code,
        "name": _stock_name(code),
        "board": board,
        "close": round(closes[-1], 2) if closes else None,
        "as_of": bars[-1].get("date"),
    }

    exclude_st = bool((config.get("crash_stall") or {}).get("exclude_st"))
    st_risk = exclude_st and "ST" in str(base.get("name") or "").upper()
    if cap_available and not st_risk and not event_risk:
        dip = detect_flow_dip(bars, config.get("flow_dip") or {}, cap, flow, event_risk)
        if dip:
            signals.append(dict(base, trigger="flow_dip", **dip))
        crash = detect_crash_stall(bars, config.get("crash_stall") or {}, cap, flow)
        if crash:
            signals.append(dict(base, trigger="crash_stall", **crash))
        slide = detect_slide_stall(bars, config.get("slide_stall") or {}, cap, flow)
        if slide:
            severity = (
                "extreme"
                if severe_line is not None and (slide.get("drawdown_pct") or 0.0) <= severe_line
                else "normal"
            )
            signals.append(dict(base, trigger="slide_stall", severity=severity, **slide))

    stall = detect_stall(closes, lows, config.get("stall") or {})
    if stall:
        signals.append(dict(base, trigger="stall", **stall))

    breakout = detect_breakout(bars, config.get("breakout") or {})
    if breakout:
        tier = quality_tier(amounts, config, code in set(earnings_codes))
        recent = [value for value in amounts[-20:] if value]
        avg_wan = round((sum(recent) / len(recent)) / 10000.0, 0) if recent else None
        signals.append(
            dict(
                base,
                trigger="breakout" if tier == "strong" else "breakout_pending",
                quality=tier,
                amt20_wan=avg_wan,
                **breakout,
            )
        )
    return signals


def _load_market_cap(as_of: str) -> Tuple[Dict[str, Dict[str, Any]], Optional[str]]:
    """读最近一份流通市值快照；读不到就返回空（两类超跌触发会整体跳过并写明原因）。"""
    try:
        return market_cap.load(as_of)
    except Exception:  # noqa: BLE001 - 市值缺失不能拖垮整个扫描
        return {}, None


def _severe_line(bars_by_code: Dict[str, List[Dict[str, Any]]], lookback: int, cfg: Dict[str, Any]) -> Optional[float]:
    """当日全市场回撤的 ``relative_percentile`` 分位值（如 5% → 最深的那批）。"""
    percentile = float((cfg.get("slide_stall") or {}).get("relative_percentile") or 0)
    if percentile <= 0:
        return None
    drawdowns = []
    for bars in bars_by_code.values():
        value, _ = peak_drawdown([bar.get("close") or 0.0 for bar in bars], lookback)
        if value is not None:
            drawdowns.append(value)
    if not drawdowns:
        return None
    drawdowns.sort()
    index = max(0, min(len(drawdowns) - 1, int(len(drawdowns) * percentile / 100.0)))
    return drawdowns[index]


def _adj_exprs(conn: sqlite3.Connection) -> Dict[str, str]:
    """老库没有复权列时自动退回原始价（不因为缺列整条链路报错）。"""
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_daily)")}
    except sqlite3.Error:
        columns = set()
    has_adj = {"close_adj", "high_adj", "low_adj"} <= columns
    pick = (lambda name: name) if has_adj else (lambda name: "null")
    return {
        "close_expr": "coalesce(close_adj, close)" if has_adj else "close",
        "low_expr": "coalesce(low_adj, low)" if has_adj else "low",
        "high_expr": "coalesce(high_adj, high)" if has_adj else "high",
        "close_adj_col": pick("close_adj"),
        "low_adj_col": pick("low_adj"),
        "high_adj_col": pick("high_adj"),
    }


def load_bars(conn: sqlite3.Connection, as_of: str, limit: int) -> Dict[str, List[Dict[str, Any]]]:
    """一次取每只票最近 ``limit`` 根日线（窗口函数，避免全表扫）。"""
    exprs = _adj_exprs(conn)
    rows = conn.execute(
        """
        select code, date, open, {close_expr} as close, {low_expr} as low,
               {high_expr} as high, volume, amount, pct_chg, volume_ratio from (
            select code, date, open, close, {close_adj_col} as close_adj, low, {low_adj_col} as low_adj,
                   high, {high_adj_col} as high_adj,
                   volume, amount, pct_chg, volume_ratio,
                   row_number() over (partition by code order by date desc) as rn
            from stock_daily where date <= ?
        ) where rn <= ? order by code, date
        """.format(**exprs),
        (as_of, limit),
    ).fetchall()
    bars: Dict[str, List[Dict[str, Any]]] = {}
    for code, day, open_price, close, low, high, volume, amount, pct_chg, volume_ratio in rows:
        bars.setdefault(code, []).append(
            {
                "date": day,
                "open": open_price,
                "close": close,
                "low": low,
                "high": high,
                "volume": volume,
                "amount": amount,
                "pct_chg": pct_chg,
                "volume_ratio": volume_ratio,
            }
        )
    return bars


def load_earnings_codes(path: Optional[Path] = None, days: int = 30, as_of: Optional[str] = None) -> set:
    """近 ``days`` 天有业绩事件的代码（读不到就当没有，不阻断扫描）。"""
    db_path = Path(path or (ROOT / "data" / "earnings_events" / "events.db"))
    if not db_path.is_file():
        return set()
    as_of = as_of or date.today().isoformat()
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return set()
    try:
        rows = conn.execute(
            "select distinct code from earnings_events "
            "where announce_date is not null and date(announce_date) <= date(?) "
            "  and date(announce_date) >= date(?, ?)",
            (as_of, as_of, f"-{int(days)} day"),
        ).fetchall()
        return {str(row[0]) for row in rows if row[0]}
    except sqlite3.Error:
        return set()
    finally:
        conn.close()


def scan(
    as_of: str,
    *,
    db_path: Optional[Path] = None,
    config: Optional[Dict[str, Any]] = None,
    limit_per_trigger: int = 100,
    with_events: bool = True,
    origin: str = "live",
) -> Dict[str, Any]:
    cfg = config or load_config()
    slide_cfg = cfg.get("slide_stall") or {}
    crash_cfg = cfg.get("crash_stall") or {}
    slide_lookback = int(slide_cfg.get("lookback_days") or 40)
    crash_lookback = int(crash_cfg.get("peak_lookback_days") or 20)
    stall_days = int((cfg.get("stall") or {}).get("min_days") or 10)
    window = max(slide_lookback + 6, crash_lookback + 16, stall_days, 25) + 3

    cap_rows, cap_date = _load_market_cap(as_of)
    cap_available = bool(cap_rows)
    flow_map = load_lhb_flow(as_of, int((cfg.get("flow_dip") or {}).get("lhb_window_days") or 10))
    news_checked = 0

    started = time.time()
    conn = sqlite3.connect(f"file:{Path(db_path or DEFAULT_DB)}?mode=ro", uri=True)
    try:
        bars_by_code = load_bars(conn, as_of, window)
    finally:
        conn.close()

    earnings_codes = load_earnings_codes(days=30, as_of=as_of) if with_events else set()
    buckets: Dict[str, List[Dict[str, Any]]] = {name: [] for name in TRIGGER_ORDER}
    current: Dict[str, List[Dict[str, Any]]] = {}
    stale = 0
    for code, bars in bars_by_code.items():
        if code in INDEX_CODES or len(bars) < min(window, 25):
            continue
        # 停牌/退市股的最后一条不是基准日：不回撤判定（否则会把退市股算成超跌）
        if bars[-1].get("date") != as_of:
            stale += 1
            continue
        current[code] = bars

    severe_line = _severe_line(current, slide_lookback, cfg)
    event_skipped = 0
    for code, bars in current.items():
        cap = market_cap.nmc_yi(cap_rows, code) if cap_available else None
        event_risk = detect_event_risk(bars, cfg.get("flow_dip") or {})
        if not event_risk:
            news_risk = detect_news_risk(code, as_of)
            if news_risk:
                event_risk = news_risk
                news_checked += 1
        if event_risk:
            event_skipped += 1
        flow = flow_map.get(code)
        for signal in evaluate(
            code, bars, cfg, earnings_codes, severe_line, cap, cap_available, flow, event_risk
        ):
            bucket = buckets.setdefault(signal["trigger"], [])
            bucket.append(signal)

    def _sort_key(item: Dict[str, Any]) -> Tuple[float, str]:
        trigger = item["trigger"]
        if trigger == "flow_dip":
            return (0, -((item.get("lhb_inst_wan") or 0.0) * 2 + (item.get("lhb_net_wan") or 0.0)), item["code"])
        if trigger == "crash_stall":
            # 有龙虎榜资金交叉的排前面（36 日回放：带×资金次日 ≥9% 12.0% vs 4.2%），
            # 同组内跌得越深越靠前（drop_pct 是负数，升序 = 最深在前）
            cross_rank = 0 if item.get("cross") else 1
            return (cross_rank, item.get("drop_pct") or 0.0, item["code"])
        if trigger == "slide_stall":
            extreme = 0 if item.get("severity") == "extreme" else 1
            return (extreme, item.get("drawdown_pct") or 0.0, item["code"])
        if trigger == "stall":
            return (0, -(item.get("range_pct") or 0.0), item["code"])
        return (0, -(item.get("volume_ratio") or 0.0), item["code"])

    top: Dict[str, List[Dict[str, Any]]] = {}
    counts: Dict[str, int] = {}
    for name, items in buckets.items():
        items.sort(key=_sort_key)
        counts[name] = len(items)
        top[name] = items[: max(1, limit_per_trigger)]

    limitations: List[str] = []
    if stale:
        limitations.append(f"{stale} 只停牌/退市（末日不及扫描基准日）已跳过，不参与形态判定")
    if flow_map:
        limitations.append(
            f"龙虎榜资金用最近 10 个交易日（{len(flow_map)} 只有上榜记录）：净买或机构专用净买达标的票标「×资金」/单列 flow_dip"
        )
        limitations.append(
            "flow_dip 是**观察池不是买点**：36 个交易日回放 75 个信号次日均 -0.61%、T+5 -3.06%"
            "（资金还在接、股价还在跌），须等次日不破前低/收阳再做"
        )
        limitations.append(
            "「超跌 × 资金」交叉（crash_stall 带×资金）：36 日回放 25 个信号，次日 ≥9% 概率 12.0%"
            "（无交叉 4.2%、全市场 1.7%），已排到 crash_stall 组内最前"
        )
    else:
        limitations.append("缺龙虎榜缓存：现金流（flow_dip）与「×资金」交叉标记整体跳过")
    if event_skipped:
        limitations.append(
            f"{event_skipped} 只连续跌停/一字跌停或命中负面新闻关键词，按「事件型下跌」排除（这类不博反弹）"
        )
    if cap_available:
        limitations.append(
            f"流通市值用 {cap_date} 快照：急涨急跌/深跌跌不动 只列小盘（≤{crash_cfg.get('nmc_yi_max')}/"
            f"{slide_cfg.get('nmc_yi_max')} 亿）且 20 日均换手达标的票；大盘与机构股跌再多也不列"
        )
    else:
        limitations.append(
            "缺流通市值快照：急涨急跌/深跌跌不动 两类整体跳过（先跑 scripts/fetch_market_cap.py）"
        )
    if severe_line is not None:
        limitations.append(
            f"当日 40 日回撤 5% 分位线 {severe_line:.1f}%：达线标 extreme（只是排序口径，不改绝对阈值）"
        )
    if not earnings_codes:
        limitations.append("未读到业绩事件库：质量门只按 20 日均额判大票")
    limitations.append("breakout_pending 必须次日复核（续强 + 大单）才算走强；单日量比不构成结论")

    return {
        "as_of": as_of,
        "origin": origin,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "duration_ms": int((time.time() - started) * 1000),
        "universe": len(bars_by_code),
        "scanned": len(current),
        "stale": stale,
        "severe_line_pct": severe_line,
        "market_cap_as_of": cap_date,
        "counts": counts,
        "extreme_counts": {
            name: sum(1 for item in items if item.get("severity") == "extreme")
            for name, items in buckets.items()
        },
        "items": top,
        "earnings_codes": len(earnings_codes),
        "limitations": limitations,
    }


def write_snapshot(payload: Dict[str, Any], out_dir: Optional[Path] = None) -> Path:
    directory = Path(out_dir or OUTPUT_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"scan_{str(payload['as_of']).replace('-', '')}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def trading_dates(db_path: Optional[Path], end: str, count: int) -> List[str]:
    """取截至 ``end`` 的最近 ``count`` 个交易日（按行情库实际日期，不猜日历）。"""
    conn = sqlite3.connect(f"file:{Path(db_path or DEFAULT_DB)}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "select distinct date from stock_daily where date <= ? order by date desc limit ?",
            (end, max(1, count)),
        ).fetchall()
    finally:
        conn.close()
    return sorted(str(row[0]) for row in rows)


def backfill(
    end: str,
    *,
    days: int = 20,
    db_path: Optional[Path] = None,
    config: Optional[Dict[str, Any]] = None,
    limit_per_trigger: int = 50,
    out_dir: Optional[Path] = None,
    with_events: bool = False,
) -> Dict[str, Any]:
    """历史回补：逐交易日跑一遍扫描并落 ``origin=backfill`` 快照。

    回补快照不参与「当日信号」判断（读层仍按日期精确取），但能用来校阈值：
    看每类触发在历史上的命中量级，而不是拍一个数字。
    """
    cfg = config or load_config()
    dates = trading_dates(db_path, end, days)
    summary: List[Dict[str, Any]] = []
    written: List[str] = []
    for day in dates:
        payload = scan(
            day,
            db_path=db_path,
            config=cfg,
            limit_per_trigger=limit_per_trigger,
            with_events=with_events,
            origin="backfill",
        )
        target = write_snapshot(payload, out_dir)
        written.append(target.name)
        summary.append(
            {
                "as_of": day,
                "scanned": payload["scanned"],
                "stale": payload["stale"],
                "severe_line_pct": payload["severe_line_pct"],
                **{f"count_{name}": payload["counts"].get(name, 0) for name in TRIGGER_ORDER},
                "extreme_slide": payload["extreme_counts"].get("slide_stall", 0),
            }
        )
    return {
        "start": dates[0] if dates else None,
        "end": dates[-1] if dates else None,
        "days": len(dates),
        "written": written,
        "summary": summary,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="每日全量触发扫描（只读）")
    parser.add_argument("--as-of", default=None, help="扫描基准日（默认行情库最新日）")
    parser.add_argument("--db", default=None, help="行情库路径")
    parser.add_argument("--config", default=None, help="触发规则配置")
    parser.add_argument("--write", action="store_true", help="写快照到 data/cache/triggers/")
    parser.add_argument("--limit", type=int, default=100, help="每类触发最多保留条数（默认 100）")
    parser.add_argument("--no-events", action="store_true", help="跳过业绩事件库")
    parser.add_argument("--backfill", type=int, default=0, help="历史回补最近 N 个交易日（origin=backfill）")
    parser.add_argument("--out-dir", default=None, help="快照输出目录（默认 data/cache/triggers）")
    args = parser.parse_args(argv)

    as_of = args.as_of
    if not as_of:
        conn = sqlite3.connect(f"file:{Path(args.db or DEFAULT_DB)}?mode=ro", uri=True)
        try:
            as_of = conn.execute("select max(date) from stock_daily").fetchone()[0]
        finally:
            conn.close()
    if not as_of:
        print("[scan] 行情库没有数据")
        return 1

    if args.backfill > 0:
        report = backfill(
            as_of,
            days=args.backfill,
            db_path=Path(args.db) if args.db else None,
            config=load_config(Path(args.config)) if args.config else None,
            limit_per_trigger=min(args.limit, 50),
            out_dir=Path(args.out_dir) if args.out_dir else None,
        )
        print(f"[backfill] {report['start']} → {report['end']}，共 {report['days']} 个交易日")
        header = (
            f"  {'日期':10s} {'扫描':>5s} {'停牌':>4s} {'急跌止跌':>8s} {'深跌止跌':>8s} "
            f"{'极值':>4s} {'横盘':>5s} {'走强':>4s} {'待确认':>5s}"
        )
        print(header)
        for row in report["summary"]:
            print(
                f"  {row['as_of']:10s} {row['scanned']:5d} {row['stale']:4d} "
                f"{row['count_crash_stall']:8d} {row['count_slide_stall']:8d} {row['extreme_slide']:4d} "
                f"{row['count_stall']:5d} {row['count_breakout']:4d} {row['count_breakout_pending']:5d}"
            )
        print(f"[backfill] 已写 {len(report['written'])} 份快照（origin=backfill）")
        return 0

    payload = scan(
        as_of,
        db_path=Path(args.db) if args.db else None,
        config=load_config(Path(args.config)) if args.config else None,
        limit_per_trigger=args.limit,
        with_events=not args.no_events,
    )
    print(
        f"[scan] as_of={payload['as_of']} 扫描 {payload['scanned']}/{payload['universe']} 只 "
        f"({payload['duration_ms']}ms) 停牌跳过 {payload['stale']} 业绩事件码 {payload['earnings_codes']}"
    )
    for name in TRIGGER_ORDER:
        print(f"  {name:16s} {payload['counts'].get(name, 0):5d}")
        for item in payload["items"].get(name, [])[:3]:
            extra = {k: v for k, v in item.items() if k not in ("code", "board", "close", "as_of", "trigger")}
            print(f"      {item['code']} {item['board']:8s} {extra}")
    for line in payload["limitations"]:
        print(f"[limitation] {line}")
    if args.write:
        target = write_snapshot(payload)
        print(f"[scan] 快照已写：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
