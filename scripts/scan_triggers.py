#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""每日全量触发扫描（主方案 §8.6.3）：把「今天有哪几只值得看」一次性刷出来。

触发分类（阈值见 ``config/triggers.json``）：

- ``crash_stall``：**短线急涨后急跌并止跌**（先涨 ≥30%，且起涨段至少 2 连板或 5 日
  涨幅 ≥25%；峰后跌 ≥25% 且 ≤10 个交易日，最后一根小红/小跌且不破谷底）。这是
  「10 日级超跌」，不是「40 日一路跌」，慢涨 30% 不算。
- ``slide_stall``：**长期跌太多后跌不动**（40 日回撤 ≤ -45%、20 日阴跌、当日小 K 线止跌）；
  只有小盘 + 高换手才列——大盘/机构股跌得再多也弹不动。
- ``sharp_drop``：**短期急跌榜（纯展示）**——从近 N 日最高收盘到今跌了多少、用了几个交易日，
  5 个交易日内跌破 20% 即入榜，按平均日跌幅（跌速）优先、再看未修复短期跌幅与时间排序；不等止跌、不判反弹，
  也不做市值/换手/事件过滤，是不是机会由人判断。
- ``stall``：横盘/跌不动（≥10 天、区间振幅 ≤5%、近 3 日没再创新低），且要求「能动」：
  剔除券商/银行/保险等金融名，以及建筑/煤炭/钢铁/水泥/地产等行业；流通 <100 亿
  （百亿以上的横盘没人看）；换手只展示不硬卡。
- ``breakout``：量比 + 涨幅达标，且过质量门（大票或有业绩事件）
- ``breakout_pending``：量比 + 涨幅达标但没过质量门 → 只有次日续强 + 大单才算数
- ``flow_dip``：资金逆势接（大跌中龙虎榜净买/机构专用净买）——观察池，不是买点
- ``slow_climb``：**小涨连绵**（用户口径：九阳/冰山那种「一直小涨」的运作模式）——20 日上涨占比 ≥55%、
  单日波动 ≤2.5%、累计涨幅 ≥3%（**不设上限**，涨多了照样列，用 ``stage`` 标起步/中段/高位让用户自己判断）、
  MA10≥MA20、每次 ≥5% 回撤 5 日内收回、流通市值 40~300 亿；龙虎榜只展示，标注大盘环境。
- ``wave_up``：**涨停波段**（旧口径，已从工作台下线，保留代码待清理）——20 日内多次涨停、
  最近 5 日仍在涨停、放量、贴着 20 日新高，且每次涨停后的回调都不深；
  ``shape_sim`` 是近 20 日单日收益曲线与模板的平均相关系数，只用于排序。

两类超跌都要「盘子小 + 换手活跃」，靠 ``data/cache/market_cap`` 的流通市值快照过滤；
没有快照时这两类整体跳过并写进 ``limitations``（不猜、不放宽）。

用法::

    python scripts/scan_triggers.py --as-of 2026-11-20            # 只打印统计
    python scripts/scan_triggers.py --as-of 2026-11-20 --write    # 落盘快照

只读行情库，不建案、不写研究库；「要不要建案」由人决定。
"""

from __future__ import annotations

import argparse
import csv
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
from src.services.adjusted_ohlc import adjusted_ohlc_exprs, stock_daily_columns  # noqa: E402

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_CONFIG = ROOT / "config" / "triggers.json"
OUTPUT_DIR = ROOT / "data" / "cache" / "triggers"
LHB_DIR = ROOT / "data" / "cache" / "lhb"
NEWS_DIR = ROOT / "data" / "cache" / "stock_news"
INDUSTRY_CSV = ROOT / "data" / "cache" / "reference" / "tushare_stock_basic_list.csv"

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

TRIGGER_ORDER = (
    "slow_climb", "breakout", "breakout_pending", "flow_dip", "sharp_drop",
    "quick_pullback", "crash_stall", "slide_stall", "wave_pullback", "wave_up", "stall",
)

# 龙虎榜席位分类：港资通道、机构专用、东财（拉萨系以量化/散户为主）各算一类，
# 剩下的营业部才算「游资席位」，用来判断是不是同一批资金在来回接力。
NORTH_SEAT_KEYWORDS = ("沪股通专用", "深股通专用")
INST_SEAT_KEYWORD = "机构专用"

# 默认不进清单的触发（可用 config/triggers.json 的 output.skip 覆盖）：
# breakout_pending 是「单日量比达标但没过质量门」，次日要续强+大单才算数——
# 实测一天 700+ 只，列出来只会淹掉真正要看的东西；走强本身也只保留前 20 只。
DEFAULT_SKIP_OUTPUT = ("breakout_pending",)
RETAIL_SEAT_KEYWORDS = ("东方财富证券",)

# 涨停判定用交易所涨跌幅规则（不是「涨幅很大」）：主板 10%、创业/科创 20%、北交所 30%。
# 留 0.5 个点容差是因为 pct_chg 有四舍五入（9.95 也可能是涨停）。
LIMIT_UP_PCT_BY_BOARD = {"main": 9.5, "chinext": 19.5, "star": 19.5, "bse": 29.5}
# 涨停波段相似度的默认模板（用户口径：九阳股份 / 冰山冷热 的图形）
DEFAULT_WAVE_TEMPLATES = ("002242", "000530")
MIN_WAVE_BARS = 61  # 量能要 20 日均额 / 60 日均额，至少 61 根
SPARK_POINTS = 30  # 小涨连绵的收盘折线点数
SPARK_BARS_POINTS = 30  # 列表里的每日 OHLC 蜡烛数（2026-12-21 用户口径：20 太少，显示近 30 个交易日）


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    return json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))


_NAME_CACHE: Optional[Dict[str, str]] = None
_INDUSTRY_CACHE: Optional[Dict[str, str]] = None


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


def _stock_industry(code: str) -> str:
    """代码 → 行业（读本地 Tushare 股票基础表；读不到返回空串）。"""
    global _INDUSTRY_CACHE
    if _INDUSTRY_CACHE is None:
        industries: Dict[str, str] = {}
        try:
            with INDUSTRY_CSV.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    key = str(row.get("code") or "").strip().zfill(6)
                    value = str(row.get("industry") or "").strip()
                    if key and value:
                        industries[key] = value
        except OSError:
            industries = {}
        _INDUSTRY_CACHE = industries
    return _INDUSTRY_CACHE.get(str(code or "").strip().zfill(6), "")


def _bar_pct(bars: Sequence[Dict[str, Any]], index: int) -> float:
    """第 index 根日线的涨跌幅；缺失时用前收现算。"""
    bar = bars[index]
    try:
        return float(bar.get("pct_chg"))
    except (TypeError, ValueError):
        prev = bars[index - 1].get("close") if index > 0 else None
        close = bar.get("close")
        return (float(close) / float(prev) - 1.0) * 100.0 if close and prev else 0.0


def _is_st_name(name: Any) -> bool:
    """ST / *ST / 退市整理股：用户口径「⑩ 整个扫描都剔除 st」。

    名称索引里 ST 一定带 ``ST`` 前缀（如 ``*ST 长生``），退市整理期带 ``退``；
    名称取不到时返回 False（不误杀，但会在 limitations 里写明名称缺失）。
    """
    text = str(name or "").upper().replace(" ", "")
    return "ST" in text or "退" in text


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


SEAT_NOISE_TOKENS = ("股份有限公司", "有限责任公司", "有限公司", "证券营业部", "营业部")


def _short_seat(agency: object) -> Optional[str]:
    """席位简称：去掉公司后缀与「证券营业部」，方便在列表里一眼看清是哪路资金。"""
    name = str(agency or "").strip()
    if not name:
        return None
    for token in SEAT_NOISE_TOKENS:
        name = name.replace(token, "")
    return name or None


def _seat_kind(agency: object) -> str:
    """把龙虎榜席位分成 inst / north / retail / hot 四类，只有 hot 算游资接力。"""
    name = str(agency or "")
    if not name:
        return ""
    if INST_SEAT_KEYWORD in name:
        return "inst"
    if any(keyword in name for keyword in NORTH_SEAT_KEYWORDS):
        return "north"
    if any(keyword in name for keyword in RETAIL_SEAT_KEYWORDS):
        return "retail"
    return "hot"


def _empty_flow_item(day: str) -> Dict[str, Any]:
    return {
        "net_wan": 0.0,
        "inst_wan": 0.0,
        "north_wan": 0.0,
        "days": 0,
        "last_date": day,
        "hot_seats": {},
        "retail_days": set(),
        "seat": None,
        "seat_days": 0,
        "seat_net_wan": 0.0,
    }


def _finalize_flow(flow: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """把逐日席位明细收敛成「接力席位」：出现天数最多、且净买为正的那个游资营业部。"""
    for item in flow.values():
        best: Optional[Tuple[Tuple[int, float], str, int, float]] = None
        for agency, day_nets in (item.get("hot_seats") or {}).items():
            days = len(day_nets)
            net_wan = round(sum(day_nets.values()), 0)
            if net_wan <= 0:
                continue
            rank = (days, net_wan)
            if best is None or rank > best[0]:
                best = (rank, agency, days, net_wan)
        item["seat"] = best[1] if best else None
        item["seat_days"] = best[2] if best else 0
        item["seat_net_wan"] = best[3] if best else 0.0
        item["retail_days"] = len(item.pop("retail_days", set()) or ())
        item["hot_seats"] = {
            agency: len(day_nets) for agency, day_nets in (item.get("hot_seats") or {}).items()
        }
        for key in ("net_wan", "inst_wan", "north_wan", "seat_net_wan"):
            item[key] = round(float(item.get(key) or 0.0), 0)
    return flow


def load_lhb_flow(as_of: str, window: int = 10) -> Dict[str, Dict[str, Any]]:
    """近 ``window`` 个交易日的龙虎榜资金：榜单净买 / 机构净买 / 港资净买 / 接力席位。

    用户口径：下跌过程中「量化/机构在买」比单看跌幅更值钱（凡拓数创 11-17 就是
    机构专用净买 5,863 万、当天还跌 13.9%）；小涨连绵还要看「一直有资金来回接力」，
    所以额外统计同一游资营业部在多个交易日反复出现在买方的次数（``seat_days``）。
    读不到龙虎榜缓存就返回空，不阻断扫描。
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
            item = flow.setdefault(code, _empty_flow_item(day))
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
            if seat.get("side") != "buy":
                continue
            code = str(seat.get("code") or "")
            kind = _seat_kind(seat.get("agency"))
            if not code or not kind:
                continue
            try:
                net = float(seat.get("net") or 0.0)
            except (TypeError, ValueError):
                continue
            item = flow.setdefault(code, _empty_flow_item(day))
            if kind == "inst":
                item["inst_wan"] += net / 10000.0
            elif kind == "north":
                item["north_wan"] += net / 10000.0
            elif kind == "retail":
                item["retail_days"].add(day)
            elif net > 0:  # 游资营业部：只记净买，净卖的可能是同一批资金在派发
                slot = item["hot_seats"].setdefault(str(seat.get("agency")), {})
                slot[day] = slot.get(day, 0.0) + net / 10000.0
    return _finalize_flow(flow)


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


def _price_move(bars: Sequence[Dict[str, Any]], start: int, end: int, pct: float) -> Dict[str, Any]:
    """一段实际行情的两端（非负下标）及收盘间隔，不把自然日或窗口样本数当作分母。"""
    if not 0 <= start < end < len(bars):
        raise ValueError("行情区间至少需要两个有先后顺序的收盘点")
    days = end - start
    return {
        "start_date": bars[start].get("date"), "end_date": bars[end].get("date"),
        "trading_days": days, "change_pct": round(pct, 2),
        "pct_per_day": round(pct / days, 2),
    }


def _spark_bars(bars: Sequence[Dict[str, Any]]) -> List[List[float]]:
    """给列表用的每日 OHLC，仅最后 ``SPARK_BARS_POINTS`` 根；不带日期，避免页面显示时间轴。"""
    result: List[List[float]] = []
    for bar in bars[-SPARK_BARS_POINTS:]:
        close = float(bar.get("close") or 0.0)
        if close <= 0:
            continue
        open_ = float(bar.get("open") or close)
        high = float(bar.get("high") or max(open_, close))
        low = float(bar.get("low") or min(open_, close))
        high = max(high, open_, close)
        low = min(low, open_, close)
        if low <= 0:
            continue
        result.append([round(open_, 2), round(high, 2), round(low, 2), round(close, 2)])
    return result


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
    post_peak = closes[peak_offset + 1:]
    trough = min(post_peak)
    drop_days = post_peak.index(trough) + 1
    drop_pct = (trough / peak - 1.0) * 100.0
    if drop_pct > -float(cfg.get("drop_pct_min") or 28.0):
        return None
    if peak_age > int(cfg.get("drop_days_max") or 12):  # 保留原入围窗口；跌速只算到谷底
        return None

    return {
        **size,
        "run_up_pct": round(run_up_pct, 2),
        "drop_pct": round(drop_pct, 2),
        "move": _price_move(bars, peak_offset, peak_offset + drop_days, drop_pct),
        "drop_days": drop_days,
        "peak_age_days": peak_age,
        "lhb_net_wan": round(net_wan, 0),
        "lhb_inst_wan": round(inst_wan, 0),
        "lhb_days": int(flow.get("days") or 0),
        "lhb_last_date": flow.get("last_date"),
        "cross": "flow+oversold" if drop_pct <= -25 else "flow",
    }


def sharp_drop_sort_key(item: Dict[str, Any]) -> Tuple[Any, ...]:
    """短期急跌榜排序（2026-12-16 用户口径修订）。

    按当前自高点以来的平均日跌幅排序（当前未修复跌幅 ÷ 高点以来交易日数，
    越陡越前）；当日已上涨/反弹的排到当日仍收跌的后面；同日均再看当前
    未修复跌幅（越深越前）、高点以来时间（越短越前），最后看跌破 20%
    时的深度、起涨幅度和代码。不使用下跌途中某几天的历史跌速。
    """
    drop = float(item.get("drop_pct") or 0.0)
    age = max(1, int(item.get("peak_age_days") or 1))
    avg_daily = drop / age
    today_pct = item.get("today_pct")
    rebound_today = 0 if today_pct is None or float(today_pct) <= 0 else 1
    fast = 0 if item.get("fast_rise") else 1
    return (
        rebound_today,
        avg_daily,
        drop,
        int(item.get("peak_age_days") or 0),
        item.get("breach_drop_pct") or 0.0,
        fast,
        -(item.get("run_up_pct") or 0.0),
        item["code"],
    )


def decline_sort_key(item: Dict[str, Any]) -> Tuple[Any, ...]:
    """组内排序在截取名单之前完成；失效单列，不让已破位的快跌挤掉有效项。"""
    trigger = item["trigger"]
    if trigger == "sharp_drop":
        return sharp_drop_sort_key(item)
    move = item["move"]
    if trigger == "crash_stall":
        tie = (BOUNCE_STATE_ORDER.get(item.get("bounce_state"), 9), not item.get("cross"))
        drop = item.get("drop_pct")
        if drop is None:
            drop = move.get("change_pct") or 0.0
        # 先按峰至谷短期跌幅（越深越前），同跌幅再看跌速。
        return (
            item.get("bounce_state") == "失效",
            float(drop),
            move["pct_per_day"],
            *tie,
            move["change_pct"],
            item["code"],
        )
    if trigger == "flow_dip":
        tie = (-((item.get("lhb_inst_wan") or 0) * 2 + (item.get("lhb_net_wan") or 0)),)
    else:
        tie = (item.get("severity") != "extreme",)
    return (item.get("bounce_state") == "失效", move["pct_per_day"], *tie, move["change_pct"], item["code"])


def _sharp_drop_repair(
    bars: Sequence[Dict[str, Any]], peak_index: int, cfg: Dict[str, Any]
) -> Dict[str, Any]:
    """标记下跌过程中的失败反弹和连续小阳线。

    - 失败反弹：从阶段低点反弹 ≥ ``rebound_pct_min``（默认 6%），次一交易日
      收跌；说明反弹没有延续，仍在下跌；
    - 小阳修复：连续 ≥ ``small_yang_days_min``（默认 3）根收红、单日涨幅不超过
      ``small_yang_max_gain_pct``（默认 3%）；只描述可能的修复过程，不判断反转。
    """
    rebound_min = float(cfg.get("rebound_pct_min") or 6.0)
    rebound_window = max(1, int(cfg.get("rebound_window_days") or 5))
    small_min = max(1, int(cfg.get("small_yang_days_min") or 3))
    small_max = float(cfg.get("small_yang_max_gain_pct") or 3.0)
    closes = [float(bar.get("close") or 0.0) for bar in bars]
    opens = [float(bar.get("open") or bar.get("close") or 0.0) for bar in bars]

    failed = None
    last_high = peak_index
    for low_index in range(peak_index + 1, len(bars) - 1):
        if low_index <= last_high:
            continue
        low = closes[low_index]
        if low <= 0:
            continue
        end = min(len(bars), low_index + rebound_window + 1)
        high_index = max(range(low_index + 1, end), key=lambda index: closes[index], default=None)
        if high_index is None or high_index + 1 >= len(bars):
            continue
        high = closes[high_index]
        gain = (high / low - 1.0) * 100.0
        if gain < rebound_min or high <= 0:
            continue
        next_pct = (closes[high_index + 1] / high - 1.0) * 100.0
        if next_pct >= 0:
            continue
        failed = {
            "low_date": bars[low_index].get("date"),
            "high_date": bars[high_index].get("date"),
            "gain_pct": round(gain, 2),
            "next_day_pct": round(next_pct, 2),
        }
        last_high = high_index

    best_days = 0
    best_pct = 0.0
    best_start = None
    streak = 0
    streak_start = None
    for index in range(peak_index + 1, len(bars)):
        close = closes[index]
        gain = (close / closes[index - 1] - 1.0) * 100.0 if closes[index - 1] > 0 else 0.0
        if close > opens[index] and 0 < gain <= small_max:
            if streak == 0:
                streak_start = index
            streak += 1
            if streak > best_days:
                best_days = streak
                best_start = streak_start
                best_pct = (close / closes[streak_start - 1] - 1.0) * 100.0 if closes[streak_start - 1] > 0 else 0.0
        else:
            streak = 0
            streak_start = None

    flags = []
    notes = []
    if failed:
        flags.append("failed_rebound")
        notes.append(
            f"反弹失败：{str(failed['low_date'] or '')[5:]} 低点 → "
            f"{str(failed['high_date'] or '')[5:]} 反弹 +{failed['gain_pct']}% 后，"
            f"次一交易日 {failed['next_day_pct']}%"
        )
    if best_days >= small_min:
        flags.append("small_yang_repair")
        notes.append(
            f"小阳修复：连续 {best_days} 日收红，累计 +{best_pct:.2f}%"
            f"（{str(bars[best_start].get('date') if best_start is not None else '')[5:]} 起）"
        )

    return {
        "rebound_flags": flags,
        "rebound_note": "；".join(notes) if notes else None,
        "failed_rebound_pct": failed["gain_pct"] if failed else None,
        "failed_rebound_date": failed["high_date"] if failed else None,
        "failed_rebound_next_day_pct": failed["next_day_pct"] if failed else None,
        "small_yang_days": best_days,
        "small_yang_pct": round(best_pct, 2) if best_days else None,
        "small_yang_start_date": bars[best_start].get("date") if best_start is not None else None,
    }


def detect_sharp_drop(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    nmc_yi: Optional[float] = None,
    board: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """短期急跌榜（纯展示，2026-12-10 简化口径）。

    只回答「从当前下跌段最近一个局部高点，几天跌了多少」：
    - 剔除 ST（由扫描主循环统一过滤）；
    - 当前至少比高点低 10%；
    - 5 个交易日内跌破 20% 即进榜（不再设 3/4/5 天 25%/30%/35% 阶梯）；
    - 按 ``exclude_boards`` 剔除指定板块（当前剔除科创板 ``star``）；
    - 排序先看当前自高点以来的平均日跌幅（当前未修复跌幅 ÷ 高点以来交易日数，
      越陡越前），今日已上涨/反弹的排在今日仍收跌的后面；同日均再看当前
      未修复跌幅（越深越前）、高点以来时间（越短越前）；
    - 展示当前自高点跌幅、今日涨跌、高点以来平均日跌幅、第几天跌破 20%、
      峰值后 1~5 日累计跌幅、起涨幅度；
    - 慢慢阴跌（例如几个月跌 30%）不会进榜，交给长期下跌榜。
    """
    excluded_boards = {str(item) for item in (cfg.get("exclude_boards") or [])}
    if board and board in excluded_boards:
        return None
    lookback = int(cfg.get("lookback_days") or 10)
    closes = [bar.get("close") or 0.0 for bar in bars]
    if len(closes) < 2 or min(closes) <= 0:
        return None
    effective_lookback = min(lookback, len(closes))
    current_min = float(cfg.get("current_drop_pct_min") or 10.0)
    window_days = max(1, int(cfg.get("crash_window_days") or 5))
    min_drop = float(cfg.get("min_drop_pct") or 20.0)

    # 从最近一天往前找当前下跌段的局部高点（高于前一天、高于后一天）
    peak = None
    peak_index = None
    for age in range(1, effective_lookback):
        index = len(closes) - 1 - age
        candidate = closes[index]
        if candidate <= 0:
            continue
        previous = closes[index - 1] if index > 0 else None
        following = closes[index + 1]
        if following >= candidate:
            continue
        if previous is not None and previous > candidate:
            continue
        drop_now = (closes[-1] / candidate - 1.0) * 100.0
        if drop_now > -current_min + 1e-6:
            continue
        peak, peak_index = candidate, index
        break
    if peak is None or peak_index is None:
        return None

    peak_age_days = len(closes) - 1 - peak_index
    # 从峰值后的第 1 天、第 2 天……到今天的逐日累计跌幅
    drop_path = [
        (closes[peak_index + offset] / peak - 1.0) * 100.0
        for offset in range(1, peak_age_days + 1)
    ]

    # 只认峰值后 window_days 个交易日内的跌破；更慢的下跌不算「急跌」
    days_to_20 = None
    breach_drop = None
    for offset, drop in enumerate(drop_path[:window_days], start=1):
        if drop <= -min_drop + 1e-6:
            days_to_20 = offset
            breach_drop = drop
            break
    if days_to_20 is None or breach_drop is None:
        return None

    # 跌速 = 跌破 20% 当天的实际跌幅 / 天数；2 天 -20% 比 5 天 -30% 更快
    move = _price_move(bars, peak_index, peak_index + days_to_20, breach_drop)

    run_up_lookback = int(cfg.get("run_up_lookback_days") or 15)
    base = min(closes[max(0, peak_index - run_up_lookback): peak_index + 1])
    run_up_pct = (peak / base - 1.0) * 100.0 if base > 0 else None
    fast_rise = run_up_pct is not None and run_up_pct >= float(
        cfg.get("fast_rise_pct_min") or 30.0
    )

    def _drop(offset: int) -> Optional[float]:
        return round(drop_path[offset - 1], 2) if len(drop_path) >= offset else None

    down_streak_days = 0
    for index in range(len(closes) - 1, 0, -1):
        if closes[index] < closes[index - 1]:
            down_streak_days += 1
        else:
            break
    down_streak_pct = None
    if down_streak_days >= 2:
        down_streak_pct = (closes[-1] / closes[-1 - down_streak_days] - 1.0) * 100.0

    repair = _sharp_drop_repair(bars, peak_index, cfg)
    return {
        "lookback_days": effective_lookback,
        "peak_close": round(peak, 2),
        "peak_date": bars[peak_index].get("date"),
        "peak_age_days": peak_age_days,
        "drop_pct": round(drop_path[-1], 2),
        "today_pct": (
            round((closes[-1] / closes[-2] - 1.0) * 100.0, 2)
            if len(closes) >= 2 and closes[-2] > 0
            else None
        ),
        "drop_1d_pct": _drop(1),
        "drop_2d_pct": _drop(2),
        "drop_3d_pct": _drop(3),
        "drop_4d_pct": _drop(4),
        "drop_5d_pct": _drop(5),
        "days_to_20": days_to_20,
        "breach_threshold_pct": min_drop,
        "breach_drop_pct": round(breach_drop, 2),
        "crash_speed_pct_per_day": -move["pct_per_day"],
        "move": move,
        "run_up_pct": round(run_up_pct, 2) if run_up_pct is not None else None,
        "fast_rise": fast_rise,
        "down_streak_days": down_streak_days,
        "down_streak_pct": round(down_streak_pct, 2) if down_streak_pct is not None else None,
        "nmc_yi": round(nmc_yi, 1) if nmc_yi else None,
        "spark_bars": _spark_bars(bars),
        **repair,
    }


def detect_quick_pullback(
    bars: Sequence[Dict[str, Any]], cfg: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """急涨后短回踩再涨（纯观察，2026-12-13 用户口径）。

    只回答「突然涨了一段 → 只回调 2~3 天、幅度不大 → 今天又涨」：
    - 波段高点在 2~8 个交易日前；
    - 底部到波段高点涨幅 15%~80%、用时 ≤10 个交易日（突然涨，不是慢涨）；
    - 回调 2~3 个交易日、幅度 -15%~-2%，低点不破底部 5%；
    - 回调低点后 1~3 个交易日内今天重新上涨（涨幅 ≥2%）并站上 MA10；
    - 回调期成交额不超过上涨期（缩量回踩）。
    只描述图形，不判断后续。
    """
    swing_window = int(cfg.get("swing_window_days") or 12)
    if len(bars) < max(25, swing_window + 5):
        return None
    closes = [float(bar.get("close") or 0.0) for bar in bars]
    highs = [float(bar.get("high") or bar.get("close") or 0.0) for bar in bars]
    lows = [float(bar.get("low") or bar.get("close") or 0.0) for bar in bars]
    if min(highs) <= 0 or min(lows) <= 0:
        return None

    swing_slice = bars[-swing_window:-1]
    if len(swing_slice) < 5:
        return None
    swing_rel = max(
        range(len(swing_slice)),
        key=lambda index: float(swing_slice[index].get("high") or 0.0),
    )
    swing_idx = len(bars) - swing_window + swing_rel
    swing_age = len(bars) - 1 - swing_idx
    if not (
        int(cfg.get("swing_age_min_days") or 2)
        <= swing_age
        <= int(cfg.get("swing_age_max_days") or 8)
    ):
        return None

    base_start = max(0, swing_idx - int(cfg.get("base_lookback_days") or 10))
    base_slice = bars[base_start:swing_idx + 1]
    if len(base_slice) < 5:
        return None
    base_rel = min(
        range(len(base_slice)),
        key=lambda index: float(base_slice[index].get("low") or 0.0),
    )
    base_idx = base_start + base_rel
    base_low = lows[base_idx]
    swing_high = highs[swing_idx]
    rally_days = swing_idx - base_idx
    if rally_days <= 0 or rally_days > int(cfg.get("rally_days_max") or 10):
        return None
    rally_gain_pct = (swing_high / base_low - 1.0) * 100.0
    if not (
        float(cfg.get("rally_gain_pct_min") or 15.0)
        <= rally_gain_pct
        <= float(cfg.get("rally_gain_pct_max") or 80.0)
    ):
        return None

    pull_slice = bars[swing_idx + 1:-1]
    if len(pull_slice) < int(cfg.get("pullback_days_min") or 2):
        return None
    pull_rel = min(
        range(len(pull_slice)),
        key=lambda index: float(pull_slice[index].get("low") or 0.0),
    )
    pull_idx = swing_idx + 1 + pull_rel
    pullback_days = pull_idx - swing_idx
    if not (
        int(cfg.get("pullback_days_min") or 2)
        <= pullback_days
        <= int(cfg.get("pullback_days_max") or 3)
    ):
        return None
    pullback_low = lows[pull_idx]
    pullback_pct = (pullback_low / swing_high - 1.0) * 100.0
    if not (
        float(cfg.get("pullback_pct_min") or -15.0)
        <= pullback_pct
        <= float(cfg.get("pullback_pct_max") or -2.0)
    ):
        return None
    if pullback_low < base_low * 1.05:
        return None

    resume_delay = len(bars) - 1 - pull_idx
    if not (1 <= resume_delay <= int(cfg.get("resume_delay_max_days") or 3)):
        return None
    close = closes[-1]
    prev_close = closes[-2]
    resume_pct = (close / prev_close - 1.0) * 100.0 if prev_close else 0.0
    if resume_pct < float(cfg.get("resume_pct_min") or 2.0) or close <= prev_close:
        return None
    ma10 = sum(closes[-10:]) / 10.0
    if bool(cfg.get("hold_ma10", True)) and close < ma10:
        return None

    amounts = [float(bar.get("amount") or 0.0) for bar in bars]
    volume_shrink = None
    if all(value > 0 for value in amounts[base_idx:pull_idx + 1]):
        # 和「波段最后 5 天」比，而不是和底部横盘比：底部量本来就小，
        # 拿整段底部+拉升做分母会把所有回踩都判成放量。
        rally_amounts = amounts[max(base_idx, swing_idx - 4):swing_idx + 1]
        pull_amounts = amounts[swing_idx + 1:pull_idx + 1]
        if rally_amounts and pull_amounts:
            volume_shrink = (sum(pull_amounts) / len(pull_amounts)) / (
                sum(rally_amounts) / len(rally_amounts)
            )
            if volume_shrink > float(cfg.get("volume_shrink_max") or 1.0):
                return None

    return {
        "base_low": round(base_low, 2),
        "base_date": bars[base_idx].get("date"),
        "swing_high": round(swing_high, 2),
        "swing_date": bars[swing_idx].get("date"),
        "swing_age_days": swing_age,
        "rally_days": rally_days,
        "rally_gain_pct": round(rally_gain_pct, 2),
        "pullback_low": round(pullback_low, 2),
        "pullback_date": bars[pull_idx].get("date"),
        "pullback_days": pullback_days,
        "pullback_pct": round(pullback_pct, 2),
        "resume_delay_days": resume_delay,
        "resume_pct": round(resume_pct, 2),
        "volume_shrink": round(volume_shrink, 2) if volume_shrink is not None else None,
        "ma10": round(ma10, 2),
        "spark": [round(value, 2) for value in closes[-SPARK_POINTS:] if value],
    }


def _stall_bar(
    bars: Sequence[Dict[str, Any]], trough: float, closes: Sequence[float], cfg: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """最后一根是不是「止跌 K 线」：小涨/小跌、振幅小、不破谷底；可选要求收阳线。"""
    if len(bars) < 2 or len(closes) < 2:
        return None
    today = bars[-1]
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
    *,
    board: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """短线急涨 → 急跌 → 止跌（10 日级超跌）。

    用户口径：先短期**快速**大涨（起涨 ≥30%），再快速大跌（峰后 ≤-25%，≤10 个交易日），
    最后一根小红盘/小跌表示止跌 → 次日观察反弹。快速上涨的判定：起涨段内至少 2 连板，
    或 5 日涨幅 ≥25%；慢涨 30% 不算（2026-12-02 天下秀反例）。盘子大或没人炒的票弹不动。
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
    base_start = max(0, peak_offset - 15)
    base_window = closes[base_start: peak_offset + 1]
    base = min(base_window)
    if base <= 0:
        return None
    base_offset = base_start + base_window.index(base)
    run_up_pct = (peak / base - 1.0) * 100.0
    if run_up_pct < float(cfg.get("run_up_pct_min") or 30.0):
        return None

    # 快速上涨：起涨段里至少 2 连板，或 5 日涨幅 ≥ fast_5d_gain_pct_min。
    limit_threshold = LIMIT_UP_PCT_BY_BOARD.get(str(board or "main"), 9.5)
    streak = max_limit_up_streak = limit_up_days = 0
    for index in range(base_offset, peak_offset + 1):
        if _bar_pct(bars, index) >= limit_threshold:
            streak += 1
            limit_up_days += 1
            max_limit_up_streak = max(max_limit_up_streak, streak)
        else:
            streak = 0
    max_5d_gain_pct = 0.0
    for start in range(base_offset, peak_offset + 1):
        end = min(peak_offset, start + 5)
        start_close = bars[start].get("close")
        end_close = bars[end].get("close")
        if end > start and start_close and end_close:
            max_5d_gain_pct = max(max_5d_gain_pct, (end_close / start_close - 1.0) * 100.0)
    if (
        max_limit_up_streak < int(cfg.get("min_limit_up_streak") or 2)
        and max_5d_gain_pct < float(cfg.get("fast_5d_gain_pct_min") or 25.0)
    ):
        return None

    post = closes[peak_offset + 1:-1]  # 峰后到昨日
    if not post:
        return None
    trough = min(post)
    trough_index = peak_offset + 1 + post.index(trough)
    drop_days = trough_index - peak_offset  # 峰 → 谷 用掉的交易日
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
        "limit_up_days": limit_up_days,
        "max_limit_up_streak": max_limit_up_streak,
        "max_5d_gain_pct": round(max_5d_gain_pct, 2),
        "peak_close": round(peak, 2),
        "trough_close": round(trough, 2),
        "peak_date": bars[peak_offset].get("date"),
        "trough_date": bars[trough_index].get("date"),
        "move": _price_move(bars, peak_offset, trough_index, drop_pct),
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
    peak_index = len(closes) - lookback + window.index(peak)
    peak_age_days = len(closes) - 1 - peak_index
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
        "move": _price_move(bars, peak_index, len(bars) - 1, drawdown_pct),
        "chg20_pct": round(chg20_pct, 2),
        "peak_close": round(peak, 2),
        "peak_age_days": peak_age_days,
        "peak_date": bars[peak_index].get("date"),
        "up_days20": up_days20,
        "days_since_peak": len(window) - 1 - window.index(peak),
    }


def stall_liquidity_gate(
    cfg: Dict[str, Any],
    name: object,
    cap: Optional[float],
    amounts: Sequence[float],
    *,
    code: object = None,
    cap_available: bool = True,
) -> Optional[Dict[str, Any]]:
    """横盘跌不动的「能不能动」闸门：剔没弹性的票，换手只展示不硬卡。

    用户口径（2026-12-02）：「横盘跌不动 剔除建筑、煤炭这种；百亿以上的横盘也没人看」——
    大金融、大盘央企、建筑/煤炭/钢铁/水泥/地产横着不动是没弹性，不是蓄势。判定顺序：
    名字/行业命中关键词直接剔除 → 有市值快照时要求流通 **<100 亿** → ``turn20_pct_min`` > 0
    时才做换手下限（默认 0 = 不设限）。换手低不等于坏：只展示 20 日均换手，低于
    ``chips_stable_turn20_pct`` 标「筹码稳」。没有市值快照时仍按名称/行业剔除，保持历史回填可用。
    """
    label = str(name or "")
    keywords = tuple(cfg.get("exclude_name_keywords") or ())
    if label and any(keyword in label for keyword in keywords):
        return None
    industry = _stock_industry(str(code or ""))
    industry_keywords = tuple(cfg.get("exclude_industry_keywords") or ())
    if industry and industry_keywords and any(keyword in industry for keyword in industry_keywords):
        return None
    recent = [value for value in amounts[-20:] if value]
    if not recent:
        return None
    amt20 = sum(recent) / len(recent)
    extras: Dict[str, Any] = {"amt20_wan": round(amt20 / 10000.0)}
    if industry:
        extras["industry"] = industry
    if not cap_available or not cap:
        return extras
    if cap >= float(cfg.get("nmc_yi_max") or 100.0):
        return None
    turn20 = amt20 / (cap * 1e8) * 100.0
    turn20_min = float(cfg.get("turn20_pct_min") or 0.0)
    if turn20_min > 0 and turn20 < turn20_min:
        return None
    extras["nmc_yi"] = round(cap, 1)
    extras["turn20_pct"] = round(turn20, 2)
    extras["chips_stable"] = turn20 < float(cfg.get("chips_stable_turn20_pct") or 1.0)
    return extras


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
    return {
        "volume_ratio": round(float(ratio), 2), "chg_pct": round(float(chg), 2),
        "move": _price_move(bars, len(bars) - 2, len(bars) - 1, float(chg)),
    }


def daily_returns(closes: Sequence[float], window: int) -> Optional[List[float]]:
    """最近 ``window`` 个交易日的单日收益（需要 window+1 根收盘）。"""
    if len(closes) < window + 1:
        return None
    values: List[float] = []
    for index in range(len(closes) - window, len(closes)):
        previous = closes[index - 1]
        values.append(closes[index] / previous - 1.0 if previous else 0.0)
    return values


def shape_correlation(left: Sequence[float], right: Sequence[float]) -> Optional[float]:
    """两条单日收益曲线的皮尔逊相关（-1~1）；任一侧无波动时返回 None（不猜）。"""
    if not left or not right or len(left) != len(right):
        return None
    size = float(len(left))
    mean_left = sum(left) / size
    mean_right = sum(right) / size
    var_left = sum((value - mean_left) ** 2 for value in left)
    var_right = sum((value - mean_right) ** 2 for value in right)
    if var_left <= 0 or var_right <= 0:
        return None
    cov = sum((left[index] - mean_left) * (right[index] - mean_right) for index in range(len(left)))
    return cov / (var_left**0.5 * var_right**0.5)


def template_returns(
    bars_by_code: Dict[str, List[Dict[str, Any]]], codes: Sequence[str], window: int
) -> Optional[List[float]]:
    """模板票近 ``window`` 日单日收益的平均曲线（多模板取均值，缺模板就少用几个）。"""
    curves: List[List[float]] = []
    for code in codes:
        bars = bars_by_code.get(str(code)) or []
        closes = [bar.get("close") or 0.0 for bar in bars]
        curve = daily_returns(closes, window)
        if curve:
            curves.append(curve)
    if not curves:
        return None
    return [sum(curve[index] for curve in curves) / len(curves) for index in range(window)]


def _limit_up_indexes(
    bars: Sequence[Dict[str, Any]], board: str, lookback: int
) -> List[int]:
    """近 ``lookback`` 个交易日里收盘涨停的位置（0 = 窗口第一天）。"""
    threshold = LIMIT_UP_PCT_BY_BOARD.get(board, 9.5)
    # 多取一根做前收，窗口第一天的 pct_chg 缺失时也能自己算
    window = list(bars[-(lookback + 1):])
    indexes: List[int] = []
    for index in range(1, len(window)):
        bar = window[index]
        change = bar.get("pct_chg")
        if change is None:
            prev_close = window[index - 1].get("close")
            close = bar.get("close")
            change = (close / prev_close - 1.0) * 100.0 if prev_close and close else None
        if change is not None and float(change) >= threshold:
            indexes.append(index - 1)
    return indexes


def detect_wave_up(
    code: str,
    board: str,
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    template: Optional[Sequence[float]] = None,
) -> Optional[Dict[str, Any]]:
    """涨停波段（类九阳股份 / 冰山冷热）：多次涨停 + 放量 + 贴近新高 + 涨停后回调不深。

    用户口径（2026-11-26）：「图形上像九阳、冰山那种」——不是单日大涨，而是
    一波里反复涨停、每次回调都很快收回、价格一直在 20 日新高附近；
    几次涨停后就一路走弱/破位的不算。
    """
    if code in {str(item) for item in (cfg.get("template_codes") or DEFAULT_WAVE_TEMPLATES)}:
        return None  # 模板票自己是参照物，不进候选
    lookback = int(cfg.get("lookback_days") or 20)
    if len(bars) < max(MIN_WAVE_BARS, lookback + 1):
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    if not closes[-1] or not closes[-lookback - 1]:
        return None

    limit_indexes = _limit_up_indexes(bars, board, lookback)
    if len(limit_indexes) < int(cfg.get("limit_up_min") or 3):
        return None
    recent_days = int(cfg.get("recent_days") or 5)
    recent_hits = sum(1 for index in limit_indexes if index >= lookback - recent_days)
    if recent_hits < int(cfg.get("recent_limit_up_min") or 1):
        return None

    chg20_pct = (closes[-1] / closes[-lookback - 1] - 1.0) * 100.0
    if chg20_pct < float(cfg.get("chg20_pct_min") or 35.0):
        return None

    recent_amounts = [value for value in amounts[-lookback:] if value]
    base_amounts = [value for value in amounts[-60:] if value]
    if not recent_amounts or not base_amounts:
        return None
    avg20 = sum(recent_amounts) / len(recent_amounts)
    avg60 = sum(base_amounts) / len(base_amounts)
    volume_expand = avg20 / avg60 if avg60 else 0.0
    if volume_expand < float(cfg.get("volume_expand_min") or 1.3):
        return None

    peak = max(closes[-lookback:])
    close_to_high_pct = closes[-1] / peak * 100.0 if peak else 0.0
    if close_to_high_pct < float(cfg.get("near_high_pct_min") or 93.0):
        return None

    pullback_window = int(cfg.get("pullback_window_days") or 5)
    pullback_floor = float(cfg.get("pullback_after_limit_pct_max") or -15.0) / 100.0
    worst_pullback: Optional[float] = None
    total = len(closes)
    for index in limit_indexes:
        position = total - lookback + index
        base = closes[position]
        later = [value for value in closes[position + 1 : position + 1 + pullback_window] if value]
        if not base or not later:
            continue
        drawdown = min(later) / base - 1.0
        worst_pullback = drawdown if worst_pullback is None else min(worst_pullback, drawdown)
        if drawdown < pullback_floor:
            return None  # 有一次涨停后直接破位 -> 不是「回调浅、再创新高」的图形

    similarity = None
    window = int(cfg.get("similarity_window_days") or 20)
    if template is not None:
        curve = daily_returns(closes, window)
        if curve:
            raw = shape_correlation(curve, template)
            similarity = round(raw, 3) if raw is not None else None

    # 阶段只描述「已经走了多远」，帮助判断是刚起步还是已经很高（不是买卖建议）
    if (
        chg20_pct >= float(cfg.get("stage_extended_chg20_pct") or 80.0)
        or len(limit_indexes) >= int(cfg.get("stage_extended_limit_up_min") or 6)
    ):
        stage = "extended"
    elif (
        chg20_pct <= float(cfg.get("stage_early_chg20_pct") or 45.0)
        and len(limit_indexes) <= int(cfg.get("stage_early_limit_up_max") or 3)
    ):
        stage = "early"
    else:
        stage = "mid"

    return {
        "limit_up_days": len(limit_indexes),
        "recent_limit_up": recent_hits,
        "chg20_pct": round(chg20_pct, 2),
        "volume_expand": round(volume_expand, 2),
        "close_to_high_pct": round(close_to_high_pct, 1),
        "worst_pullback_pct": round(worst_pullback * 100.0, 1) if worst_pullback is not None else None,
        "shape_sim": similarity,
        "stage": stage,
        "spark": [round(value, 2) for value in closes[-SPARK_POINTS:] if value],
    }


def _wave_peak(
    bars: Sequence[Dict[str, Any]], board: str, cfg: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """最近 ``lookback_days`` 日内最高的收盘价作为波段峰，并校验峰前这波是「多次涨停 + 涨幅够」。

    回踩观察必须锚定在「峰」上：峰之后才开始算回踩，不能拿当前窗口重新数涨停。
    """
    lookback = int(cfg.get("lookback_days") or 20)
    if len(bars) < lookback + 5:
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    window = closes[-lookback:]
    peak = max(window)
    if peak <= 0:
        return None
    peak_index = len(closes) - lookback + window.index(peak)
    start = max(0, peak_index - lookback + 1)
    # 多带一根前一交易日：窗口第一天往往就是第一个涨停，不带上它会少算一个板
    segment = list(bars[max(0, start - 1) : peak_index + 1])
    if len(segment) < 5:
        return None
    limit_indexes = _limit_up_indexes(segment, board, len(segment))
    if len(limit_indexes) < int(cfg.get("limit_up_min") or 3):
        return None
    # 波段起点用窗口前一天收盘：窗口第一天往往就是第一个涨停，用它当基准会少算一个板
    base_close = bars[start - 1].get("close") if start > 0 else segment[0].get("close")
    if not base_close:
        return None
    gain = (peak / base_close - 1.0) * 100.0
    if gain < float(cfg.get("chg_pct_min") or 35.0):
        return None
    return {
        "peak": peak,
        "peak_index": peak_index,
        "peak_date": bars[peak_index].get("date"),
        "limit_up_days": len(limit_indexes),
        "wave_gain_pct": round(gain, 1),
    }


def detect_wave_pullback(
    bars: Sequence[Dict[str, Any]], board: str, cfg: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """涨停波段后的**浅回踩**观察（用户口径：回踩不能太深，深了就完了）。

    - 前提：最近 ``peak_age_max_days`` 日内出现过「多次涨停 + ≥35%」的波段峰；
    - 当前回踩 2%~12%，跌破 MA10 或回踩超 12% 直接作废（不列）；
    - 缩量：近 3 日均额 ÷ 峰值 5 日均额 ≤0.9（浅回踩）/ ≤0.8（8%~12% 的回踩）；
    - ``grade=preferred`` 是证据相对更好的那一档，仍然只是观察，不是买点。
    """
    if len(bars) < MIN_WAVE_BARS:
        return None
    wave = _wave_peak(bars, board, cfg)
    if not wave:
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    peak_index = int(wave["peak_index"])
    age = len(bars) - 1 - peak_index
    if age > int(cfg.get("peak_age_max_days") or 10):
        return None
    pullback_pct = (closes[-1] / wave["peak"] - 1.0) * 100.0
    upper = float(cfg.get("pullback_pct_max") or -2.0)
    lower = float(cfg.get("pullback_pct_min") or -12.0)
    if not (upper >= pullback_pct >= lower):
        return None  # 还在高位（不是回踩）或回踩太深（作废）

    ma10 = sum(closes[-10:]) / 10.0
    if bool(cfg.get("hold_ma10", True)) and closes[-1] < ma10:
        return None

    window = int(cfg.get("volume_window_days") or 3)
    recent_amounts = [value for value in amounts[-window:] if value]
    peak_amounts = [
        value
        for value in amounts[max(0, peak_index - 4) : peak_index + 1]
        if value
    ]
    if not recent_amounts or not peak_amounts:
        return None
    volume_shrink = (sum(recent_amounts) / len(recent_amounts)) / (
        sum(peak_amounts) / len(peak_amounts)
    )

    if volume_shrink > float(cfg.get("volume_shrink_max") or 0.8):
        return None  # 回踩不缩量 = 出货，不是健康回踩

    return {
        "peak_date": wave["peak_date"],
        "peak_price": round(wave["peak"], 2),
        "peak_age_days": age,
        "pullback_pct": round(pullback_pct, 2),
        "volume_shrink": round(volume_shrink, 2),
        "ma10": round(ma10, 2),
        "limit_up_days": wave["limit_up_days"],
        "wave_gain_pct": wave["wave_gain_pct"],
        "invalid_price": round(wave["peak"] * (1 + lower / 100.0), 2),
        "spark": [round(value, 2) for value in closes[-SPARK_POINTS:] if value],
    }


def _pullback_cycles(
    closes: Sequence[float], *, depth_min: float = 0.05
) -> List[Dict[str, Any]]:
    """把一段走势拆成「回撤—收回」周期，用来判断是不是「回调很快收回来」。

    ``days`` = 从谷底到重新站上前高的交易日数；没收回的周期 ``recovered=False``。
    """
    cycles: List[Dict[str, Any]] = []
    peak = closes[0]
    trough: Optional[float] = None
    trough_index = 0
    for index in range(1, len(closes)):
        value = closes[index]
        if value >= peak:
            if trough is not None:
                cycles.append(
                    {
                        "peak": peak,
                        "trough": trough,
                        "depth_pct": (trough / peak - 1.0) * 100.0,
                        "days": index - trough_index,
                        "recovered": True,
                    }
                )
                trough = None
            peak = value
        else:
            if trough is None and value <= peak * (1.0 - depth_min):
                trough = value
                trough_index = index
            elif trough is not None and value < trough:
                trough = value
                trough_index = index
    if trough is not None:
        cycles.append(
            {
                "peak": peak,
                "trough": trough,
                "depth_pct": (trough / peak - 1.0) * 100.0,
                "days": len(closes) - 1 - trough_index,
                "recovered": False,
            }
        )
    return cycles


def slow_climb_sort_key(item: Dict[str, Any], relay_days_min: int = 3) -> Tuple[Any, ...]:
    """小涨连绵排序：A 档 → 资金接力（同一游资席位多日出现）→ 净买为正 → 上榜天数 → 20 日涨幅。

    「资金来回接力」是用户口径里最关键的一条，所以排在涨幅前面：接力中的票即使涨得少，
    也比单纯图形像但没人接的票更值得看。
    """
    return (
        0 if item.get("grade") == "A" else 1,
        0 if (item.get("lhb_seat_days") or 0) >= int(relay_days_min) else 1,
        -(item.get("lhb_seat_days") or 0),
        0 if (item.get("lhb_net_wan") or 0.0) > 0 else 1,
        -(item.get("lhb_days") or 0),
        -(item.get("chg20_pct") or 0.0),
        item.get("code") or "",
    )


def detect_slow_climb(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
    *,
    cap: Optional[float],
    lhb: Optional[Dict[str, Any]] = None,
    market_ret20_pct: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """小涨连绵（用户口径：九阳/冰山这种「一直小涨」的运作模式）。

    - 近 ``lookback_days`` 日：上涨天数占比 ≥55%、单日波动中位数 ≤2.5%、累计涨幅 ≥3%
      （**不设上限**：涨得多了照样列，用 ``stage`` 标阶段，让用户自己判断）；
    - 收盘 ≥ MA10 ≥ MA20（沿均线往上走）；
    - 窗口内每次 ≥5% 的回撤都必须在 ``recovery_days_max`` 个交易日内收回；
      最大回撤 ≤15% 记 A 档，15%~22% 但快速收回记 B 档（冰山就是「回调大一点」的那类）；
    - 流通市值 40~300 亿（太小大资金玩不起来，太大拉不动）；
    - 龙虎榜上榜次数/净买只做展示（用户口径：看资金有没有来回接力），不硬卡。
    """
    lookback = int(cfg.get("lookback_days") or 20)
    if len(bars) < max(MIN_WAVE_BARS, lookback + 1):
        return None
    closes = [bar.get("close") or 0.0 for bar in bars]
    amounts = [bar.get("amount") or 0.0 for bar in bars]
    window = closes[-lookback - 1 :]
    if not window[0] or any(value <= 0 for value in window):
        return None

    returns = [window[index] / window[index - 1] - 1.0 for index in range(1, len(window))]
    up_ratio = sum(1 for value in returns if value > 0) / len(returns)
    median_abs = float(sorted(abs(value) for value in returns)[len(returns) // 2]) * 100.0
    chg_pct = (window[-1] / window[0] - 1.0) * 100.0
    if up_ratio < float(cfg.get("up_day_ratio_min") or 0.55):
        return None
    if median_abs > float(cfg.get("median_abs_ret_max") or 2.5):
        return None
    chg_min = float(cfg.get("chg_pct_min") or 3.0)
    chg_max = cfg.get("chg_pct_max")  # None / 0 = 不设上限
    if chg_pct < chg_min or (chg_max and chg_pct > float(chg_max)):
        return None

    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / 20.0
    if closes[-1] < ma10 or ma10 < ma20:
        return None

    depth_min = float(cfg.get("recovery_depth_min") or 5.0) / 100.0
    cycles = _pullback_cycles(window, depth_min=depth_min)
    recovery_max = int(cfg.get("recovery_days_max") or 5)
    slow_cycles = [cycle for cycle in cycles if cycle["days"] > recovery_max]
    if slow_cycles or any(not cycle["recovered"] for cycle in cycles):
        return None
    worst_depth = min((cycle["depth_pct"] for cycle in cycles), default=0.0)
    hard_floor = float(cfg.get("pullback_pct_max") or -15.0)
    relaxed_floor = float(cfg.get("pullback_pct_relaxed_max") or -22.0)
    if worst_depth < relaxed_floor:
        return None
    grade = "A" if worst_depth >= hard_floor else "B"

    if cap is None:
        return None
    if not (float(cfg.get("nmc_yi_min") or 40.0) <= cap <= float(cfg.get("nmc_yi_max") or 300.0)):
        return None

    high = max(window)
    from_high = (closes[-1] / high - 1.0) * 100.0
    near_high = float(cfg.get("near_high_pct_min") or 98.0)
    phase = "climbing" if closes[-1] >= high * near_high / 100.0 else "pullback"

    # 涨到哪了：只标阶段不做取舍（用户口径「可以涨，展示出来我自己判断」）
    stage_mid = float(cfg.get("stage_mid_pct") or 15.0)
    stage_high = float(cfg.get("stage_high_pct") or 40.0)
    if chg_pct < stage_mid:
        stage = "early"
    elif chg_pct < stage_high:
        stage = "mid"
    else:
        stage = "extended"

    recent_amounts = [value for value in amounts[-lookback:] if value]
    base_amounts = [value for value in amounts[-60:] if value]
    vol_ratio = (
        (sum(recent_amounts) / len(recent_amounts)) / (sum(base_amounts) / len(base_amounts))
        if recent_amounts and base_amounts
        else None
    )
    lhb = lhb or {}
    return {
        "move": _price_move(bars, len(bars) - 1 - lookback, len(bars) - 1, chg_pct),
        "up_day_ratio": round(up_ratio, 3),
        "median_abs_ret": round(median_abs, 2),
        "chg20_pct": round(chg_pct, 1),
        "max_pullback_pct": round(worst_depth, 1),
        "recovery_days": max((cycle["days"] for cycle in cycles), default=0),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "from_high_pct": round(from_high, 1),
        "phase": phase,
        "stage": stage,
        "grade": grade,
        "nmc_yi": round(cap, 1),
        "vol_ratio20_60": round(vol_ratio, 2) if vol_ratio else None,
        "lhb_days": int(lhb.get("days") or 0),
        "lhb_net_wan": round(float(lhb.get("net_wan") or 0.0), 0),
        "lhb_inst_wan": round(float(lhb.get("inst_wan") or 0.0), 0),
        "lhb_north_wan": round(float(lhb.get("north_wan") or 0.0), 0),
        "lhb_seat": lhb.get("seat"),
        "lhb_seat_short": _short_seat(lhb.get("seat")),
        "lhb_seat_days": int(lhb.get("seat_days") or 0),
        "lhb_seat_net_wan": round(float(lhb.get("seat_net_wan") or 0.0), 0),
        "lhb_retail_days": int(lhb.get("retail_days") or 0),
        "market_ret20_pct": round(market_ret20_pct, 1) if market_ret20_pct is not None else None,
        "market_weak": (market_ret20_pct is not None and market_ret20_pct < 0),
        "spark": [round(value, 2) for value in closes[-SPARK_POINTS:] if value],
    }


def build_reason(item: Dict[str, Any]) -> str:
    """给每条触发写一句「为什么被列出来」，参数都用可核对的数字。

    用户口径（2026-11-28）：「走强（大票/有业绩）等没有什么价值，也没有说什么原因，
    就一句走强啥的」——所以每条都要说清触发条件本身，而不是只给标签。
    """
    trigger = str(item.get("trigger") or "")
    cap = item.get("nmc_yi")
    cap_text = f"流通 {cap} 亿" if cap else ""

    if trigger in ("breakout", "breakout_pending"):
        parts = [
            f"量比 {item.get('volume_ratio')}",
            f"涨 {item.get('chg_pct')}%",
        ]
        if item.get("amt20_wan"):
            parts.append(f"20 日均额 {item['amt20_wan']} 万")
        if item.get("earnings_event"):
            parts.append("近 30 天有业绩事件")
        if item.get("chg20_pct") is not None:
            parts.append(f"20 日 {item['chg20_pct']:+.1f}%")
        if item.get("gap_high20_pct") is not None:
            parts.append(f"距 20 日高点 {item['gap_high20_pct']:+.1f}%")
        if trigger == "breakout_pending":
            parts.append("未过大票/业绩门，需次日续强+大单才升级")
        return "；".join(parts)

    if trigger == "stall":
        parts = [f"振幅 {item.get('range_pct')}%"]
        if cap_text:
            parts.append(cap_text)
        if item.get("turn20_pct") is not None:
            parts.append(f"20 日均换手 {item['turn20_pct']}%" + ("（筹码稳）" if item.get("chips_stable") else ""))
        if item.get("today_pct") is not None:
            tag = "涨停" if item.get("today_limit_up") else ("异动" if item.get("today_strong") else "")
            parts.append(f"今日 {item['today_pct']:+.2f}%" + (f"（{tag}）" if tag else ""))
        if item.get("amount_ratio") is not None:
            parts.append(f"成交额 {item['amount_ratio']:.2f}× 20 日均")
        if (item.get("streak_days") or 0) > 1:
            parts.append(f"连续在榜 {item['streak_days']} 天")
        return "；".join(parts)

    if trigger == "slow_climb":
        days = (item.get("move") or {}).get("trading_days", 20)
        parts = [f"{days} 日 {item.get('chg20_pct')}%"]
        ratio = item.get("up_day_ratio")
        if ratio is not None:
            # up_day_ratio 是 0~1 的占比（20 日窗口），换成「涨了几天」更好读
            parts.append(f"上涨 {round(float(ratio) * days)}/{days} 天")
        if item.get("max_pullback_pct") is not None:
            parts.append(f"最大回撤 {item['max_pullback_pct']}%（{item.get('recovery_days') or 0} 日收回）")
        if cap_text:
            parts.append(cap_text)
        return "；".join(parts)

    if trigger == "quick_pullback":
        base_low = item.get("base_low")
        swing_high = item.get("swing_high")
        pullback_low = item.get("pullback_low")
        swing_date = str(item.get("swing_date") or "")[5:]
        base_date = str(item.get("base_date") or "")[5:]
        pull_date = str(item.get("pullback_date") or "")[5:]
        move = (
            f"近 {item.get('rally_days')} 日 {base_low}"
            + (f"（{base_date}）" if base_date else "")
            + f" → {swing_high}（+{item.get('rally_gain_pct')}%"
            + (f"，{swing_date}" if swing_date else "")
            + "）"
            if base_low is not None and swing_high is not None
            else f"前面 {item.get('rally_days')} 日涨 {item.get('rally_gain_pct')}%"
        )
        parts = [
            move,
            f"回调 {item.get('pullback_days')} 日 {item.get('pullback_pct')}%"
            + (f"（{pullback_low}" + (f"，{pull_date}" if pull_date else "") + "）" if pullback_low is not None else ""),
            f"今 +{item.get('resume_pct')}% 再涨",
        ]
        if item.get("volume_shrink") is not None:
            parts.append(f"回踩缩量 {item.get('volume_shrink')}x")
        parts.append(f"MA10 {item.get('ma10')}")
        if cap_text:
            parts.append(cap_text)
        return "；".join(parts)

    if trigger == "sharp_drop":
        # 纯展示：从高点、几天跌破哪个档位、1~5 日逐日跌幅；不写「可能反弹」。
        lookback = item.get("lookback_days") or 10
        peak = item.get("peak_close")
        close = item.get("close")
        drop = item.get("drop_pct")
        age_days = item.get("peak_age_days")
        if peak is not None and close is not None:
            parts = [f"近 {lookback} 日内的局部高点 {peak} → 扫描日收盘 {close}（{drop}%）"]
        else:
            parts = [f"今较峰值 {drop}%"]
        if drop is not None and age_days:
            avg_daily = abs(float(drop)) / max(1, int(age_days))
            current = f"高点以来 {age_days} 个交易日，平均日跌幅 {avg_daily:.2f}%/日"
            if item.get("today_pct") is not None:
                current += f"；今日 {item.get('today_pct')}%"
            parts.append(current)
        days = item.get("days_to_20")
        if days is not None:
            breach = item.get("breach_drop_pct")
            speed = item.get("crash_speed_pct_per_day")
            detail = f"第 {days} 天跌破 {item.get('breach_threshold_pct', 20):g}%"
            if breach is not None:
                extra = f"自高点累计 {breach}%"
                if speed is not None:
                    extra += f"，跌破段跌速 {speed}%/天"
                detail += f"（{extra}）"
            parts.append(detail)
        day_drops = []
        for days, key in (
            (1, "drop_1d_pct"),
            (2, "drop_2d_pct"),
            (3, "drop_3d_pct"),
            (4, "drop_4d_pct"),
            (5, "drop_5d_pct"),
        ):
            value = item.get(key)
            if value is not None:
                day_drops.append(f"{days}日 {value}%")
        if day_drops:
            parts.append(" / ".join(day_drops))
        if item.get("rebound_note"):
            parts.append(str(item["rebound_note"]))
        run_up = item.get("run_up_pct")
        if run_up is not None:
            suffix = "（快速拉升）" if item.get("fast_rise") else ""
            parts.append(f"起涨 +{run_up}%{suffix}")
        if cap_text:
            parts.append(cap_text)
        return "；".join(parts)

    if trigger == "crash_stall":
        # 用户口径（2026-12-09）：先说清「从最高点、几个交易日、跌了多少」，再说起涨与止跌。
        peak = item.get("peak_close")
        trough = item.get("trough_close")
        move = (
            f"从高点 {peak} 到谷底 {trough}，{item.get('drop_days')} 个交易日 {item.get('drop_pct')}%"
            if peak is not None and trough is not None
            else f"从高点 {item.get('drop_days')} 个交易日 {item.get('drop_pct')}%"
        )
        parts = [
            move,
            f"起涨 +{item.get('run_up_pct')}%（{item.get('max_limit_up_streak') or 0} 连板 / 5日+{item.get('max_5d_gain_pct') or 0}%）",
        ]
        if item.get("peak_age_days") is not None:
            parts.append(f"高点在 {item.get('peak_age_days')} 个交易日前")
        parts.append(f"止跌日 {_fmt_money(item.get('stall_pct'))}%")
        if item.get("age_days"):
            state = item.get("bounce_state") or "未反弹"
            detail = f"进榜第 {item['age_days']} 天 · {state}"
            if item.get("max_bounce_pct") is not None:
                detail += f" · 最大反弹 {item['max_bounce_pct']:+.1f}%"
            if item.get("ret_since_signal_pct") is not None:
                detail += f" · 相对信号日 {item['ret_since_signal_pct']:+.1f}%"
            parts.append(detail)
        if cap_text:
            parts.append(cap_text)
        return "；".join(part for part in parts if part)

    if trigger == "slide_stall":
        peak = item.get("peak_close")
        age = item.get("peak_age_days")
        close = item.get("close")
        head = "40 日高点"
        if peak is not None:
            head += f" {peak}"
        if age is not None:
            head += f"（{age} 个交易日前）"
        now = f"今 {close}（{item.get('drawdown_pct')}%）" if close is not None else f"今 {item.get('drawdown_pct')}%"
        return (
            f"{head} → {now}；20 日 {item.get('chg20_pct')}%"
            f"；上涨 {item.get('up_days20')}/20 天；{cap_text}"
        ).strip("；")

    if trigger == "flow_dip":
        return (
            f"起涨 +{item.get('run_up_pct')}% → 跌 {item.get('drop_pct')}%（{item.get('drop_days')} 日）"
            f"；榜净 {_fmt_wan(item.get('lhb_net_wan'))}；机构 {_fmt_wan(item.get('lhb_inst_wan'))}"
            f"；{item.get('lhb_days')} 次上榜"
        )

    return ""


def _fmt_wan(value: Any) -> str:
    """把「万元」量级转成好读的字符串（≥1 亿就用亿）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number / 10000:.2f} 亿" if abs(number) >= 10000 else f"{number:.0f} 万"


def _fmt_money(value: Any) -> str:
    """百分比带正负号（止跌日涨跌幅）。"""
    try:
        return f"{float(value):+.2f}"
    except (TypeError, ValueError):
        return "—"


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
    wave_template: Optional[Sequence[float]] = None,
    market_ret20_pct: Optional[float] = None,
    slow_flow: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """对一只票跑全部触发，返回命中项（可能 0 条或多条）。

    ``cap`` 是流通市值（亿元），``cap_available=False`` 表示没有市值快照；
    两类超跌触发都要求「盘子小 + 换手活跃」，没有市值就不判定（返回空，不猜）。
    ``severe_line`` 是当日 40 日回撤分布的相对极值线（如 5% 分位），只用来标 extreme。
    ``wave_template`` 是模板票（九阳/冰山）近 N 日单日收益均线，用于涨停波段的图形相似度。
    ``flow`` 是 10 日龙虎榜资金（超跌类用），``slow_flow`` 是更长窗口的同口径资金（小涨连绵用）。
    """
    if not bars:
        return []
    if code in INDEX_CODES:  # 指数不是可跟踪标的（"000300" 会命中主板前缀）
        return []
    board = classify_board(code, config)
    if board is None:
        return []
    if board in {str(item) for item in (config.get("exclude_boards") or [])}:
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
        "spark_bars": _spark_bars(bars),
    }

    exclude_st = bool((config.get("crash_stall") or {}).get("exclude_st"))
    st_risk = exclude_st and "ST" in str(base.get("name") or "").upper()
    if cap_available and not st_risk and not event_risk:
        dip = detect_flow_dip(bars, config.get("flow_dip") or {}, cap, flow, event_risk)
        if dip:
            signals.append(dict(base, trigger="flow_dip", **dip))
        crash = detect_crash_stall(
            bars,
            config.get("crash_stall") or {},
            cap,
            flow,
            board=base.get("board"),
        )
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

    # 短期急跌榜（纯展示）：不要求市值/换手/止跌/无事件，ST/新股也照列，由人判断
    sharp = detect_sharp_drop(bars, config.get("sharp_drop") or {}, cap, board=board)
    if sharp:
        signals.append(dict(base, trigger="sharp_drop", **sharp))

    quick = detect_quick_pullback(bars, config.get("quick_pullback") or {})
    if quick:
        signals.append(dict(base, trigger="quick_pullback", **quick))

    stall = detect_stall(closes, lows, config.get("stall") or {})
    if stall:
        gate = stall_liquidity_gate(
            config.get("stall") or {},
            base.get("name"),
            cap,
            amounts,
            code=base.get("code"),
            cap_available=cap_available,
        )
        if gate:
            # 用户口径（2026-11-30）：「如果其中一天复盘，阳线涨停，需要在横盘跌不动靠前
            # 特别表示，表示可能有资金要玩」。所以除了「横了几天」，还要说清「今天动没动」。
            last = bars[-1] if bars else {}
            prev_close = closes[-2] if len(closes) >= 2 else None
            today_pct = last.get("pct_chg")
            if today_pct is None and prev_close and last.get("close"):
                today_pct = (last["close"] / prev_close - 1.0) * 100.0
            today_pct = None if today_pct is None else float(today_pct)
            limit_line = LIMIT_UP_PCT_BY_BOARD.get(str(board or ""), 9.5)
            today_yang = bool(
                last.get("open") and last.get("close") and last["close"] > last["open"]
            )
            # 光「收阳」不够：横盘组里 86% 当天都是阳线，全标等于没标。要有量或要有幅度：
            # 涨幅 ≥3%，或「阳线 + 涨幅 ≥1% + 成交额放大 ≥1.2 倍」才算「今天动了」。
            amount_now = amounts[-1] if amounts else None
            amt20_wan = gate.get("amt20_wan")
            amount_ratio = (
                round(amount_now / (float(amt20_wan) * 1e4), 2)
                if amount_now and amt20_wan
                else None
            )
            today_strong = bool(
                today_pct is not None
                and (
                    today_pct >= STALL_MOVE_PCT
                    or (
                        today_yang
                        and today_pct >= STALL_MOVE_PCT * 0.33
                        and (amount_ratio or 0) >= STALL_MOVE_AMOUNT_RATIO
                    )
                )
            )
            signals.append(
                dict(
                    base,
                    trigger="stall",
                    **stall,
                    **gate,
                    move=_price_move(
                        bars, len(bars) - stall["stall_days"], len(bars) - 1,
                        (closes[-1] / closes[-stall["stall_days"]] - 1.0) * 100.0,
                    ),
                    today_yang=today_yang,
                    today_strong=today_strong,
                    today_limit_up=bool(today_pct is not None and today_pct >= limit_line),
                    today_pct=None if today_pct is None else round(today_pct, 2),
                    amount_ratio=amount_ratio,
                )
            )

    slow_cfg = config.get("slow_climb") or {}
    slow_exclude_st = bool(slow_cfg.get("exclude_st", True))
    if not (slow_exclude_st and st_risk) and not event_risk:
        slow = detect_slow_climb(
            bars, slow_cfg, cap=cap, lhb=slow_flow or flow, market_ret20_pct=market_ret20_pct
        )
        if slow:
            signals.append(dict(base, trigger="slow_climb", **slow))

    wave_cfg = config.get("wave_up") or {}
    wave_exclude_st = bool(wave_cfg.get("exclude_st", True))
    if not (wave_exclude_st and st_risk) and not event_risk:
        wave = detect_wave_up(code, board, bars, wave_cfg, wave_template)
        if wave:
            signals.append(dict(base, trigger="wave_up", **wave))
        pullback_cfg = config.get("wave_pullback") or {}
        if bool(pullback_cfg.get("exclude_st", True)) and st_risk:
            pass
        else:
            pullback = detect_wave_pullback(bars, board, pullback_cfg)
            if pullback:
                signals.append(dict(base, trigger="wave_pullback", **pullback))

    breakout = detect_breakout(bars, config.get("breakout") or {})
    if breakout:
        tier = quality_tier(amounts, config, code in set(earnings_codes))
        recent = [value for value in amounts[-20:] if value]
        avg_wan = round((sum(recent) / len(recent)) / 10000.0, 0) if recent else None
        # 「走强」要能自己解释清楚：加近 20 日涨幅、离 20 日高点的距离、有没有业绩事件
        chg20 = (
            round((closes[-1] / closes[-21] - 1.0) * 100.0, 1)
            if len(closes) >= 21 and closes[-21]
            else None
        )
        high20 = max([value for value in closes[-20:] if value], default=None)
        gap_high20 = (
            round((closes[-1] / high20 - 1.0) * 100.0, 1)
            if high20 and closes[-1]
            else None
        )
        signals.append(
            dict(
                base,
                trigger="breakout" if tier == "strong" else "breakout_pending",
                quality=tier,
                amt20_wan=avg_wan,
                chg20_pct=chg20,
                gap_high20_pct=gap_high20,
                earnings_event=bool(code in set(earnings_codes)),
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


HISTORY_DAYS = 10

# 横盘跌不动「今天动了」的门槛（2026-11-30）：横盘组里 86% 当天都是阳线，
# 只标「收阳」等于没标；所以要求「幅度」或「阳线 + 放量」。
STALL_MOVE_PCT = 3.0
STALL_MOVE_AMOUNT_RATIO = 1.2

# 反弹状态：用户口径（2026-11-30）「有些超跌反弹了，也许有二波，需要标记，
# 不然每次显示也不知道情况」。按信号日之后的最高收盘与当前价判定。
BOUNCE_STATE_ORDER = {"二波启动": 0, "未反弹": 1, "反弹中": 2, "已反弹": 3, "失效": 4}
BOUNCE_MIN_PCT = 5.0       # 信号后最高收盘较信号日 ≥5% 才算「反弹过」
BOUNCE_PULLBACK_PCT = 3.0  # 从反弹高点回落 ≥3% 视为回踩
EXPIRED_LOW_RATIO = 0.99   # 跌破信号日最低价 1% 以上算失效


def load_trigger_history(
    as_of: str,
    *,
    days: int = HISTORY_DAYS,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """读最近 ``days`` 个交易日的扫描快照（不含当天）：trigger → code → 出现过的日期。

    daily 快照每个约 110KB，取 10 天也不到 1MB，比重新算一遍便宜。
    没有快照的交易日自然缺失，所以「连续在榜天数」是「在已缓存快照里连续」，
    不是严格的交易日连续——调用方要把这条写进 limitations 里。
    """
    directory = Path(out_dir or OUTPUT_DIR)
    compact = str(as_of).replace("-", "")
    paths = sorted(
        (path for path in directory.glob("scan_*.json") if path.stem.replace("scan_", "") < compact),
        key=lambda path: path.stem,
    )[-max(1, int(days)):]
    day_list: List[str] = []
    triggers: Dict[str, Dict[str, set]] = {}
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        day = str(payload.get("as_of") or path.stem.replace("scan_", ""))
        day_list.append(day)
        for trigger, items in (payload.get("items") or {}).items():
            bucket = triggers.setdefault(str(trigger), {})
            for item in items or []:
                code = str((item or {}).get("code") or "")
                if code:
                    bucket.setdefault(code, set()).add(day)
    day_list.sort()
    return {"days": day_list, "triggers": triggers}


def _streak_days(history_days: Sequence[str], code_days: set) -> int:
    """连续在榜天数（含当天）：从最近一份快照往回走，断一天就停。"""
    streak = 1
    for day in reversed(list(history_days)):
        if day in code_days:
            streak += 1
        else:
            break
    return streak


def _bounce_metrics(
    bars: Sequence[Dict[str, Any]],
    first_seen: Optional[str],
) -> Dict[str, Any]:
    """信号日之后的反弹进度：当前相对信号日、最大反弹幅度、二波/失效状态。"""
    if not bars or not first_seen:
        return {}
    index = next((i for i, bar in enumerate(bars) if bar.get("date") == first_seen), None)
    if index is None or index >= len(bars) - 1:
        return {}
    signal_close = bars[index].get("close")
    signal_low = bars[index].get("low") or signal_close
    if not signal_close:
        return {}
    after = bars[index + 1:]
    closes = [bar.get("close") for bar in after if bar.get("close")]
    lows = [bar.get("low") or bar.get("close") for bar in after if bar.get("low") or bar.get("close")]
    if not closes:
        return {}
    close_now = closes[-1]
    max_close = max(closes)
    max_bounce_pct = (max_close / signal_close - 1.0) * 100.0
    ret_since_signal_pct = (close_now / signal_close - 1.0) * 100.0
    broke_low = bool(signal_low) and min(lows) < signal_low * EXPIRED_LOW_RATIO

    if broke_low:
        state = "失效"
    elif max_bounce_pct >= BOUNCE_MIN_PCT:
        # 反弹过之后有没有回踩、回踩之后有没有再起来
        peak_at = closes.index(max_close)
        pullback_close = min(closes[peak_at:]) if peak_at < len(closes) else max_close
        pulled_back = pullback_close < max_close * (1 - BOUNCE_PULLBACK_PCT / 100.0)
        resumed = close_now >= max_close * (1 - BOUNCE_PULLBACK_PCT / 100.0)
        state = "二波启动" if pulled_back and resumed else "已反弹"
    elif max_bounce_pct > 0:
        state = "反弹中"
    else:
        state = "未反弹"

    return {
        "signal_close": round(signal_close, 2),
        "ret_since_signal_pct": round(ret_since_signal_pct, 1),
        "max_bounce_pct": round(max_bounce_pct, 1),
        "bounce_state": state,
    }


def _apply_trigger_history(
    buckets: Dict[str, List[Dict[str, Any]]],
    *,
    as_of: str,
    history: Dict[str, Any],
    bars_by_code: Dict[str, List[Dict[str, Any]]],
) -> None:
    """把「在榜历史」补到 stall / crash_stall 上，供页面区分「刚出现 / 已经反弹过」。"""
    history_days: List[str] = list(history.get("days") or [])
    triggers: Dict[str, Dict[str, set]] = history.get("triggers") or {}

    for item in buckets.get("stall") or []:
        code_days = (triggers.get("stall") or {}).get(str(item.get("code"))) or set()
        item["on_list_days"] = len(code_days)
        item["streak_days"] = _streak_days(history_days, code_days)
        item["history_days"] = len(history_days)

    for item in buckets.get("crash_stall") or []:
        code_days = (triggers.get("crash_stall") or {}).get(str(item.get("code"))) or set()
        item["appear_times"] = len(code_days)
        item["history_days"] = len(history_days)
        if not code_days:
            item.setdefault("bounce_state", "未反弹")
            item["age_days"] = 1
            continue
        first_seen = min(code_days)
        item["first_seen"] = first_seen
        # 进榜第 N 天：已缓存快照里出现过几次（今天是其中一次）
        item["age_days"] = len(code_days) + (0 if as_of in code_days else 1)
        metrics = _bounce_metrics(bars_by_code.get(str(item.get("code"))) or [], first_seen)
        if metrics:
            item.update(metrics)


def _adj_exprs(conn: sqlite3.Connection) -> Dict[str, str]:
    """老库没有复权列时自动退回原始价（不因为缺列整条链路报错）。"""
    return adjusted_ohlc_exprs(stock_daily_columns(conn))


def load_bars(conn: sqlite3.Connection, as_of: str, limit: int) -> Dict[str, List[Dict[str, Any]]]:
    """一次取每只票最近 ``limit`` 根日线（窗口函数，避免全表扫）。"""
    exprs = _adj_exprs(conn)
    rows = conn.execute(
        """
        select code, date, {open_expr} as open, {close_expr} as close, {low_expr} as low,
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
    stall_cfg = cfg.get("stall") or {}
    stall_days = int(stall_cfg.get("min_days") or 10)
    stall_range_max = stall_cfg.get("max_range_pct") or 5.0
    stall_cap_max = stall_cfg.get("nmc_yi_max") or 300.0
    stall_stable_turn = stall_cfg.get("chips_stable_turn20_pct") or 1.0
    wave_cfg = cfg.get("wave_up") or {}
    wave_pullback_cfg = cfg.get("wave_pullback") or {}
    wave_lookback = int(
        max(
            int(wave_cfg.get("lookback_days") or 20),
            int(wave_pullback_cfg.get("lookback_days") or 20),
        )
    )
    window = max(slide_lookback + 6, crash_lookback + 16, stall_days, wave_lookback + 8, MIN_WAVE_BARS) + 3

    cap_rows, cap_date = _load_market_cap(as_of)
    cap_available = bool(cap_rows)
    flow_map = load_lhb_flow(as_of, int((cfg.get("flow_dip") or {}).get("lhb_window_days") or 10))
    # 小涨连绵看的是「有没有资金一直在接力」，用更长窗口；窗口内没有龙虎榜缓存的交易日会自动跳过
    slow_cfg = cfg.get("slow_climb") or {}
    slow_flow_map = load_lhb_flow(as_of, int(slow_cfg.get("lhb_window_days") or 20))
    slow_relay_days_min = int(slow_cfg.get("lhb_relay_days_min") or 3)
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
    short_history: Dict[str, List[Dict[str, Any]]] = {}
    stale = 0
    for code, bars in bars_by_code.items():
        if not bars or code in INDEX_CODES:
            continue
        if len(bars) < min(window, 25):
            # 上市不足 25 根 K 线的新股不参与形态判定，但保留给纯展示的短期急跌榜
            if len(bars) >= 5 and bars[-1].get("date") == as_of:
                short_history[code] = bars
            continue
        # 停牌/退市股的最后一条不是基准日：不回撤判定（否则会把退市股算成超跌）
        if bars[-1].get("date") != as_of:
            stale += 1
            continue
        current[code] = bars

    severe_line = _severe_line(current, slide_lookback, cfg)
    wave_templates = [
        str(item) for item in (wave_cfg.get("template_codes") or DEFAULT_WAVE_TEMPLATES)
    ]
    wave_template = template_returns(
        bars_by_code,
        wave_templates,
        int(wave_cfg.get("similarity_window_days") or 20),
    )
    market_ret20_pct = None
    index_bars = bars_by_code.get("000300") or []
    if len(index_bars) >= 21 and index_bars[-21].get("close"):
        market_ret20_pct = (index_bars[-1].get("close") / index_bars[-21]["close"] - 1.0) * 100.0
    event_skipped = 0
    st_skipped = 0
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
            code, bars, cfg, earnings_codes, severe_line, cap, cap_available, flow, event_risk,
            wave_template=wave_template, market_ret20_pct=market_ret20_pct,
            slow_flow=slow_flow_map.get(code),
        ):
            bucket = buckets.setdefault(signal["trigger"], [])
            # 用户口径（2026-11-28）：⑩ 整个扫描都剔除 ST / 退市整理股，
            # 不只是超跌两类（原先只有 crash_stall 的 exclude_st 生效）
            if _is_st_name(signal.get("name")):
                st_skipped += 1
                continue
            bucket.append(signal)

    # 新股/短历史：只跑纯展示的 sharp_drop，不参与其它形态判定；ST 仍剔除
    for code, bars in short_history.items():
        if _is_st_name(_stock_name(code)):
            continue
        board = classify_board(code, cfg)
        if board is None:
            continue
        if board in {str(item) for item in (cfg.get("exclude_boards") or [])}:
            continue
        cap = market_cap.nmc_yi(cap_rows, code) if cap_available else None
        sharp = detect_sharp_drop(bars, cfg.get("sharp_drop") or {}, cap, board=board)
        if not sharp:
            continue
        base = {
            "code": code,
            "name": _stock_name(code),
            "board": board,
            "close": round(bars[-1].get("close") or 0.0, 2),
            "as_of": bars[-1].get("date"),
            "spark_bars": _spark_bars(bars),
        }
        buckets.setdefault("sharp_drop", []).append(dict(base, trigger="sharp_drop", **sharp))

    def _sort_key(item: Dict[str, Any]) -> Tuple[Any, ...]:
        trigger = item["trigger"]
        if trigger in ("flow_dip", "crash_stall", "slide_stall", "sharp_drop"):
            return decline_sort_key(item)
        if trigger == "quick_pullback":
            # 先看前面「突然涨」的力度，再看今天反弹；同等涨幅下回调越浅越靠前
            return (
                0,
                -(item.get("rally_gain_pct") or 0.0),
                -(item.get("resume_pct") or 0.0),
                abs(item.get("pullback_pct") or 99.0),
                item["code"],
            )
        if trigger == "stall":
            # 用户口径（2026-11-30）：今天动了（涨停 / 涨幅≥3% / 阳线放量）的先列；
            # 然后再比连续在榜天数（盯得越久越值得看），最后才比振幅。
            moved = 0 if item.get("today_limit_up") else (1 if item.get("today_strong") else 2)
            return (moved, -int(item.get("streak_days") or 0), item.get("range_pct") or 0.0, item["code"])
        if trigger == "slow_climb":
            return slow_climb_sort_key(item, slow_relay_days_min)
        if trigger == "wave_pullback":
            # 回踩越浅越靠前（缩量已在判定里卡过）
            return (0, round(item.get("pullback_pct") or 0.0, 2), item["code"])
        if trigger == "wave_up":
            # 先按图形相似度，再按 20 日涨幅（相似度缺失时退化为涨幅）
            return (
                0,
                -round(item.get("shape_sim") or 0.0, 3),
                -(item.get("chg20_pct") or 0.0),
                item["code"],
            )
        return (0, -(item.get("volume_ratio") or 0.0), item["code"])

    top: Dict[str, List[Dict[str, Any]]] = {}
    counts: Dict[str, int] = {}
    # 输出控制（用户口径 2026-11-28：「走强没什么价值」「只看热榜这不到 100 只就够」）：
    # - skip：命中了也不进清单（典型是 breakout_pending：单日量比不构成结论，721 只没法看）；
    # - limit：单组最多展示多少只（走强 148 只，压到 20 只）。
    output_cfg = cfg.get("output") or {}
    skip_groups = {str(name) for name in (output_cfg.get("skip") or DEFAULT_SKIP_OUTPUT)}
    group_limits = dict(output_cfg.get("limit") or {})
    # 在榜历史（2026-11-30）：横盘/超跌两组要能区分「今天刚出现」和「已经挂了好几天、
    # 反弹过又回来了」。只读本地 scan_*.json，不重复算行情。
    trigger_history = load_trigger_history(as_of)
    _apply_trigger_history(
        buckets, as_of=as_of, history=trigger_history, bars_by_code=bars_by_code
    )
    for name, items in buckets.items():
        items.sort(key=_sort_key)
        counts[name] = len(items)
        for item in items:
            # 每条都说清「为什么被列出来」，页面直接展示，不再只给个「走强」标签
            item["why"] = build_reason(item)
        if name in skip_groups:
            top[name] = []
            continue
        limit = int(group_limits.get(name) or limit_per_trigger)
        top[name] = items[: max(1, limit)]

    limitations: List[str] = []
    history_day_count = len(trigger_history.get("days") or [])
    if history_day_count:
        limitations.append(
            f"横盘 / 超跌两组的「在榜天数、反弹进度」基于最近 {history_day_count} 份日快照"
            "（缺快照的交易日会中断连续计数），不是全历史"
        )
    if st_skipped:
        limitations.append(
            f"{st_skipped} 条命中来自 ST/退市整理股，已整组剔除（含短期急跌榜）"
        )
    if short_history:
        limitations.append(
            f"{len(short_history)} 只上市不足 25 根 K 线的新股只参与短期急跌榜，不参与其它形态判定"
        )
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
            "（无交叉 4.2%、全市场 1.7%）；只作历史对照，止跌组先比跌速，同速再看反弹进度与资金交叉"
        )
    else:
        limitations.append("缺龙虎榜缓存：现金流（flow_dip）与「×资金」交叉标记整体跳过")
    if slow_flow_map:
        seat_days = len(list(LHB_DIR.glob("seats_*.json")))
        limitations.append(
            f"小涨连绵的「资金接力」用最近 {int((cfg.get('slow_climb') or {}).get('lhb_window_days') or 20)} "
            f"个交易日龙虎榜席位（席位缓存仅 {seat_days} 天）：同一游资营业部 ≥"
            f"{slow_relay_days_min} 天出现在买方算接力，只影响排序与展示，不硬过滤"
        )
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
    limitations.append(
        f"stall（横盘跌不动）= ≥{stall_days} 天振幅 ≤{stall_range_max}%、近 3 日不再创新低；"
        f"再要求能动：剔除 证券/银行/保险等金融名 + 建筑/煤炭/钢铁/水泥/地产，"
        f"流通 <{stall_cap_max} 亿（用户口径：大金融/百亿大盘/建筑煤炭横着不动没人看）；"
        f"20 日均换手只展示不卡，"
        f"低于 {stall_stable_turn}% 标「筹码稳」（换手低=筹码稳，一拉就起来）"
    )
    limitations.append("breakout_pending 必须次日复核（续强 + 大单）才算走强；单日量比不构成结论")
    skipped = [name for name in (cfg.get("output") or {}).get("skip", DEFAULT_SKIP_OUTPUT)]
    if skipped:
        detail = "、".join(f"{name} {counts.get(name, 0)} 只" for name in skipped)
        limitations.append(
            f"按用户口径不进清单：{detail}（次日续强+大单由脚本自动复核，不需要人工点确认）"
        )
    if cap_available:
        limitations.append(
            "slow_climb（小涨连绵，用户口径「九阳/冰山那种一直小涨」）= 20 日内上涨天数 ≥55%、"
            "单日波动中位数 ≤2.5%、累计涨幅 ≥3%（不设上限，涨多了标「高位」，取舍由用户判断）、"
            "沿 MA10≥MA20 上行、每次 ≥5% 回撤都在 5 日内收回、"
            "最大回撤 ≤15%（A 档）或 ≤22% 且快速收回（B 档，冰山这类）、流通市值 40~300 亿；"
            "龙虎榜次数/净买只做展示（看资金有没有来回接力），不硬卡"
        )
        limitations.append(
            "slow_climb 只看「图形 + 盘子」：160 个交易日回放（2,231 个信号 / 565 只）T+5 -1.05%、"
            "T+10 -1.79%、T+20 -2.19%（全市场 -0.08%/-0.32%/-2.35%）；大盘 20 日下跌时 T+20 -2.03%"
            "（全市场 -3.09%）相对好一些，但 T+5/T+10 仍落后——只能当观察清单，不是买点"
        )
    else:
        limitations.append(
            "缺流通市值快照：slow_climb（40~300 亿）整体跳过（先跑 scripts/fetch_market_cap.py）"
        )
    quick_cfg = cfg.get("quick_pullback") or {}
    limitations.append(
        f"quick_pullback（急涨短回踩再涨，纯观察）= 底部→波段高 "
        f"{quick_cfg.get('rally_gain_pct_min') or 15}%~{quick_cfg.get('rally_gain_pct_max') or 80}%、"
        f"用时 ≤{quick_cfg.get('rally_days_max') or 10} 日；回调 "
        f"{quick_cfg.get('pullback_days_min') or 2}~{quick_cfg.get('pullback_days_max') or 3} 日、"
        f"{abs(quick_cfg.get('pullback_pct_max') or -2):.0f}%~{abs(quick_cfg.get('pullback_pct_min') or -15):.0f}%，"
        f"低点不破底部 5%；回调低点后 1~{quick_cfg.get('resume_delay_max_days') or 3} 日内"
        f"今涨 ≥{quick_cfg.get('resume_pct_min') or 2}% 且站上 MA10；只描述图形，不判断后续"
    )
    limitations.append(
        f"wave_up（涨停波段，类九阳/冰山）= {wave_lookback} 日内 ≥{wave_cfg.get('limit_up_min') or 3} 次收盘涨停 + "
        f"最近 {wave_cfg.get('recent_days') or 5} 日仍在涨停 + {wave_lookback} 日涨幅 ≥{wave_cfg.get('chg20_pct_min') or 35}% + "
        f"20/60 日均额 ≥{wave_cfg.get('volume_expand_min') or 1.3}x + 收盘 ≥{wave_lookback} 日最高收盘的 "
        f"{wave_cfg.get('near_high_pct_min') or 93}% + 每次涨停后 {wave_cfg.get('pullback_window_days') or 5} 日回撤不深于 "
        f"{wave_cfg.get('pullback_after_limit_pct_max') or -15}%（回调浅、再创新高）；模板票本身不列入候选"
    )
    if wave_template is None:
        limitations.append(
            f"缺模板票（{','.join(wave_templates)}）行情：wave_up 只按规则列出，不做图形相似度排序"
        )
    else:
        limitations.append(
            f"wave_up 的图形相似度 = 近 {wave_cfg.get('similarity_window_days') or 20} 个交易日单日收益曲线与模板均线的相关系数，"
            "只回答「图形像不像」，不含题材/基本面，也不是买入信号"
        )
    limitations.append(
        f"wave_pullback（回踩观察）= 最近 {wave_pullback_cfg.get('peak_age_max_days') or 10} 日内出现过"
        f"「{wave_pullback_cfg.get('lookback_days') or 20} 日 ≥{wave_pullback_cfg.get('limit_up_min') or 3} 次涨停 + "
        f"一波 ≥{wave_pullback_cfg.get('chg_pct_min') or 35}%」的波段峰，当前回踩 "
        f"{abs(wave_pullback_cfg.get('pullback_pct_max') or -2):.0f}%~"
        f"{abs(wave_pullback_cfg.get('pullback_pct_min') or -12):.0f}%、缩量 ≤{wave_pullback_cfg.get('volume_shrink_max') or 0.8}、守住 MA10；"
        f"回踩超过 {abs(wave_pullback_cfg.get('pullback_pct_min') or -12):.0f}% 或跌破 MA10 直接作废"
    )
    limitations.append(
        "wave_pullback 回放（31 个交易日）：该口径 7 个信号（6 只），T+3 +6.55%、T+5 +2.57%"
        "（中位 +7.58%，基准 -1.71%/-2.98%），但离散度大、按票去重后接近持平；"
        "对照测试过 8%~12% 那一档 T+5 -15.70%，所以硬性收紧到 -8%；样本很小，只作观察，不是买点"
    )
    limitations.append(
        "wave_up 相似度回放（70 个观测日 / 35.8 万个样本）：全市场层面 sim 越高后续略好"
        "（sim 0.6+ 的 T+20 +2.63%，sim<0 的 T+20 -2.95%），但同型票内部不单调"
        "（sim 0.4+ 的 T+20 -3.59%），更像市场 beta 代理，不能当胜率因子，只用于排序展示"
    )
    limitations.append(
        "wave_up 阶段（起步/中段/高位）只看 20 日涨幅与涨停次数，不代表上涨空间；"
        "31 个交易日回放（2026-10-15~11-26）这类图形 T+1 +0.10%、T+3 -3.33%、T+5 -8.94%"
        "（全市场基准 -0.57%/-1.71%/-2.98%），追高不如等回踩确认"
    )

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
        "history_days": history_day_count,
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
        target = write_snapshot(payload, Path(args.out_dir) if args.out_dir else None)
        print(f"[scan] 快照已写：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
