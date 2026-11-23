# -*- coding: utf-8 -*-
"""板块资金流：多窗口主力净额（3/5/10/20 日）+ 周涨跌 + 「为什么涨/为什么跌」。

数据源（全部为同花顺口径，一次调用即拿全 90 个行业，无需逐票请求）：
- `ak.stock_fund_flow_industry(symbol="即时"/"3日排行"/"5日排行"/"10日排行"/"20日排行")`
  → 行业主力净额（亿元）、阶段涨跌幅、公司家数；
- `ak.stock_board_industry_summary_ths()` → 当日成交额、净流入、涨跌家数、领涨股；
- `ak.stock_board_industry_index_ths()` → 板块指数日线（用于算 3 周等窗口涨跌）；
- `ak.stock_news_em(symbol=<领涨股代码>)` → 个股新闻，用于归因「为什么涨/跌」。

为什么用同花顺而不是东财：本机网络下东财 push2 系列（板块资金流排行、板块成分）连续
返回 RemoteDisconnected，而同花顺（`stock_fund_flow_industry`、`stock_board_industry_*`）
与东财个股新闻可用。口径差异在表格里注明，不与 tushare 110 细分行业混用。

缓存：`data/cache/ths_industry_flow/<YYYYMMDD>/<window>.json`、`.../summary.json`、
`.../index_<板块>.json`；`data/cache/stock_news/<code>.json`。缓存命中即不再联网。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = PROJECT_ROOT / "data" / "cache"
FLOW_DIR = CACHE_ROOT / "ths_industry_flow"
NEWS_DIR = CACHE_ROOT / "stock_news"

logger = logging.getLogger(__name__)

# 窗口定义：(展示名, akshare symbol, 可算资金?, 交易日数)
WINDOW_SPECS: Tuple[Tuple[str, str, int], ...] = (
    ("3日", "3日排行", 3),
    ("5日", "5日排行", 5),
    ("10日", "10日排行", 10),
    ("20日", "20日排行", 20),
)
NOW_WINDOW = "即时"

# 归因只对这些条数的板块做（避免几十次新闻请求）
EXPLAIN_TOP_N = 8
NEWS_DAYS = 10
NEWS_MAX = 2

# 东财个股新闻里大量「资金流向日报」类模板稿，没有归因价值，直接过滤
NEWS_NOISE = (
    "资金流向日报", "主力动向", "特大单", "龙虎榜数据", "净流入资金超",
    "资金今日", "资金撤离", "融资融券", "涨停复盘", "跌停复盘", "龙虎榜",
)

FOCUS_INDUSTRIES = (
    "白酒", "银行", "保险", "证券", "半导体", "元件", "通信设备", "计算机应用",
    "电气设备", "汽车零部件", "化学制药", "医疗器械", "煤炭开采", "电力", "石油矿业",
    "贵金属", "钢铁", "水泥建材", "房地产开发", "港口航运",
)


def _cache_dir(as_of: str) -> Path:
    return FLOW_DIR / as_of.replace("-", "")


def _read_json(path: Path) -> Optional[Any]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _to_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        text = str(value).replace("%", "").replace(",", "").strip()
        if not text:
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _as_fraction(value: Optional[float]) -> Optional[float]:
    """把「百分点」换算成小数（2.55 → 0.0255），便于和本地收益率同口径比较。"""
    return None if value is None else value / 100.0


def _fetch_window(symbol: str) -> List[Dict[str, Any]]:
    import akshare as ak

    frame = ak.stock_fund_flow_industry(symbol=symbol)
    rows: List[Dict[str, Any]] = []
    for record in frame.to_dict("records"):
        name = str(record.get("行业") or "").strip()
        if not name:
            continue
        rows.append(
            {
                "industry": name,
                "net": _to_float(record.get("净额")),
                # 同花顺这些字段是「百分点」，统一换成小数，和本地日线的收益率同口径
                "chg": _as_fraction(_to_float(record.get("阶段涨跌幅") or record.get("行业-涨跌幅"))),
                "companies": _to_float(record.get("公司家数")),
                "leader": str(record.get("领涨股") or ""),
                "leader_chg": _as_fraction(_to_float(record.get("领涨股-涨跌幅"))),
            }
        )
    return rows


def fetch_windows(as_of: str, *, allow_fetch: bool = True) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{window: {industry: row}}，含「即时」窗口。"""
    directory = _cache_dir(as_of)
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    specs = [(label, symbol) for label, symbol, _ in WINDOW_SPECS] + [(NOW_WINDOW, "即时")]
    for label, symbol in specs:
        path = directory / f"{label}.json"
        cached = _read_json(path)
        if isinstance(cached, list) and cached:
            out[label] = {row["industry"]: row for row in cached}
            continue
        if not allow_fetch:
            continue
        try:
            rows = _fetch_window(symbol)
        except Exception as exc:  # noqa: BLE001 - 单窗口失败不阻断整表
            logger.warning("[板块资金] %s 拉取失败：%s", label, str(exc)[:120])
            continue
        if rows:
            _write_json(path, rows)
            out[label] = {row["industry"]: row for row in rows}
    return out


def fetch_summary(as_of: str, *, allow_fetch: bool = True) -> Dict[str, Dict[str, Any]]:
    """当日板块概览：成交额、净流入、涨跌家数、领涨股。"""
    directory = _cache_dir(as_of)
    path = directory / "summary.json"
    cached = _read_json(path)
    if isinstance(cached, list) and cached:
        return {row["industry"]: row for row in cached}
    if not allow_fetch:
        return {}
    try:
        import akshare as ak

        frame = ak.stock_board_industry_summary_ths()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[板块资金] 板块概览拉取失败：%s", str(exc)[:120])
        return {}
    rows: List[Dict[str, Any]] = []
    for record in frame.to_dict("records"):
        name = str(record.get("板块") or "").strip()
        if not name:
            continue
        rows.append(
            {
                "industry": name,
                "chg": _as_fraction(_to_float(record.get("涨跌幅"))),
                "amount_yi": _to_float(record.get("总成交额")),
                "net_yi": _to_float(record.get("净流入")),
                "up": _to_float(record.get("上涨家数")),
                "down": _to_float(record.get("下跌家数")),
                "leader": str(record.get("领涨股") or ""),
                "leader_chg": _as_fraction(_to_float(record.get("领涨股-涨跌幅"))),
            }
        )
    if rows:
        _write_json(path, rows)
    return {row["industry"]: row for row in rows}


def fetch_index_history(industry: str, as_of: str, *, days: int = 45, allow_fetch: bool = True) -> List[Dict[str, Any]]:
    """板块指数日线（同花顺），按日期升序。"""
    directory = _cache_dir(as_of)
    path = directory / f"index_{industry}.json"
    cached = _read_json(path)
    if isinstance(cached, list) and cached:
        return cached
    if not allow_fetch:
        return []
    try:
        import akshare as ak

        end = as_of.replace("-", "")
        start_dt = _shift_days(as_of, days)
        frame = ak.stock_board_industry_index_ths(symbol=industry, start_date=start_dt.replace("-", ""), end_date=end)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[板块资金] %s 指数历史失败：%s", industry, str(exc)[:100])
        return []
    rows = [
        {"date": str(record.get("日期")), "close": _to_float(record.get("收盘价")),
         "amount": _to_float(record.get("成交额"))}
        for record in frame.to_dict("records")
    ]
    rows = sorted((row for row in rows if row["close"]), key=lambda item: item["date"])
    if rows:
        _write_json(path, rows)
    return rows


def _shift_days(as_of: str, days: int) -> str:
    from datetime import date, timedelta

    base = date.fromisoformat(as_of)
    return (base - timedelta(days=days)).isoformat()


def window_return(history: Sequence[Dict[str, Any]], as_of: str, sessions: int) -> Optional[float]:
    """用板块指数收盘价算最近 N 个交易日的涨跌幅。"""
    closes = [row for row in history if row["close"] and row["date"] <= as_of]
    if len(closes) < sessions + 1:
        return None
    end = closes[-1]["close"]
    start = closes[-1 - sessions]["close"]
    if not start:
        return None
    return end / start - 1.0


def _fetch_stock_news(code: str, as_of: str, *, allow_fetch: bool = True) -> List[Dict[str, str]]:
    directory = NEWS_DIR / as_of.replace("-", "")
    path = directory / f"{code}.json"
    cached = _read_json(path)
    if isinstance(cached, list):
        return cached
    if not allow_fetch:
        return []
    try:
        import akshare as ak

        frame = ak.stock_news_em(symbol=code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[板块资金] %s 新闻失败：%s", code, str(exc)[:100])
        return []
    rows: List[Dict[str, str]] = []
    for record in frame.to_dict("records"):
        title = str(record.get("新闻标题") or "").strip()
        if not title:
            continue
        rows.append(
            {
                "code": code,
                "title": title,
                "time": str(record.get("发布时间") or ""),
                "source": str(record.get("文章来源") or ""),
            }
        )
    if rows:
        _write_json(path, rows)
    return rows


def _name_to_code(names: Iterable[str]) -> Dict[str, str]:
    from src.services.profile_card_service import _basic_map

    wanted = {name for name in names if name}
    mapping: Dict[str, str] = {}
    for code, info in _basic_map().items():
        name = (info or {}).get("name")
        if name in wanted and name not in mapping:
            mapping[name] = code
    return mapping


def _is_noise(title: str) -> bool:
    return any(marker in title for marker in NEWS_NOISE)


def _is_relevant(title: str, industry: str, leader: str, *, require_sector: bool = False) -> bool:
    """只保留与板块（或领头股）相关的标题，避免把无关个股新闻当成归因。

    `require_sector=True` 用于下跌板块：此时「领涨股」只是最抗跌的一只，拿它的公司
    新闻去解释整个板块的下跌会误导，所以只认板块关键词。
    """
    sector_hit = bool(industry and (industry in title or industry[:2] in title))
    if require_sector:
        return sector_hit
    return sector_hit or (bool(leader) and leader in title)


def explain_news(
    leaders: Dict[str, str],
    as_of: str,
    *,
    allow_fetch: bool = True,
    require_sector: Iterable[str] = (),
) -> Dict[str, List[Dict[str, str]]]:
    """{行业: 有效新闻列表}，只取领头股近期非模板稿、且与板块相关的标题。"""
    sector_only = set(require_sector)
    code_map = _name_to_code(leaders.values())
    cutoff = _shift_days(as_of, NEWS_DAYS)
    out: Dict[str, List[Dict[str, str]]] = {}
    for industry, leader in leaders.items():
        code = code_map.get(leader or "")
        if not code:
            continue
        picked: List[Dict[str, str]] = []
        seen: set = set()
        items = sorted(
            _fetch_stock_news(code, as_of, allow_fetch=allow_fetch),
            key=lambda item: item.get("time") or "",
            reverse=True,
        )
        for item in items:
            title = item["title"]
            if _is_noise(title) or title in seen:
                continue
            if not _is_relevant(title, industry, leader or "", require_sector=industry in sector_only):
                continue
            if item["time"][:10] and item["time"][:10] < cutoff:
                continue
            seen.add(title)
            picked.append(item)
            if len(picked) >= NEWS_MAX:
                break
        if picked:
            out[industry] = picked
    return out


def classify(row: Dict[str, Any]) -> List[str]:
    """按「资金方向 × 价格方向」给结论，不再用笼统的「博弈中」。"""
    tags: List[str] = []
    net3, net5, net20 = row.get("net_3d"), row.get("net_5d"), row.get("net_20d")
    chg5 = row.get("chg_5d")
    if net5 is None or chg5 is None:
        return tags
    if net3 and net5 and net20 and net3 > 0 and net5 > 0 and net20 > 0:
        tags.append("三窗口持续净流入")
    if net3 and net5 and net20 and net3 < 0 and net5 < 0 and net20 < 0:
        tags.append("三窗口持续净流出")
    if net5 > 0 and chg5 > 0:
        tags.append("资金推动（钱涨人涨）")
    elif net5 > 0 and chg5 <= 0:
        tags.append("钱进价跌（承接/护盘）")
    elif net5 < 0 and chg5 > 0:
        tags.append("价涨价走（拉高派发风险）")
    else:
        tags.append("钱走价跌（撤离）")
    if net5 > 0 and chg5 > 0 and (net20 is None or net20 <= 0):
        tags.append("周内才转强")
    return tags


def build(as_of: str, *, allow_fetch: bool = True) -> Dict[str, Any]:
    """汇总多窗口资金 + 涨跌 + 归因新闻。"""
    windows = fetch_windows(as_of, allow_fetch=allow_fetch)
    summary = fetch_summary(as_of, allow_fetch=allow_fetch)
    industries = set()
    for rows in windows.values():
        industries.update(rows)
    industries.update(summary)
    if not industries:
        return {"as_of": as_of, "sectors": [], "coverage": {"windows": [], "sectors": 0}}

    rows: List[Dict[str, Any]] = []
    for industry in sorted(industries):
        row: Dict[str, Any] = {"industry": industry}
        for label, _, _ in WINDOW_SPECS:
            item = windows.get(label, {}).get(industry) or {}
            key = label.replace("日", "")
            row[f"net_{key}d"] = item.get("net")
            row[f"ths_chg_{key}d"] = item.get("chg")
            if item.get("companies") is not None:
                row["companies"] = item.get("companies")
            if not row.get("leader") and item.get("leader"):
                row["leader"] = item.get("leader")
                row["leader_chg"] = item.get("leader_chg")
        now = windows.get(NOW_WINDOW, {}).get(industry) or {}
        row["net_now"] = now.get("net")
        row["chg_now"] = now.get("chg")
        info = summary.get(industry) or {}
        if info:
            row.update(
                {
                    "amount_yi": info.get("amount_yi"),
                    "net_yi": info.get("net_yi"),
                    "up": info.get("up"),
                    "down": info.get("down"),
                    "leader": info.get("leader") or row.get("leader"),
                    "leader_chg": info.get("leader_chg") if info.get("leader_chg") is not None else row.get("leader_chg"),
                    "chg_now": info.get("chg") if info.get("chg") is not None else row.get("chg_now"),
                }
            )
        rows.append(row)

    # 涨跌幅统一用**板块指数**算 5/10/15/20 日，保证四个窗口同一基准（同花顺「阶段
    # 涨跌幅」与指数口径不同，例：银行指数 5 日 +1.10% vs 排行 +2.55%）。资金没有 15
    # 日窗口，3 周只能看指数涨跌。
    for row in rows:
        history = fetch_index_history(row["industry"], as_of, allow_fetch=allow_fetch)
        if not history:
            row["chg_basis"] = "ths"
            row["chg_5d"] = row.get("ths_chg_5d")
            row["chg_10d"] = row.get("ths_chg_10d")
            row["chg_20d"] = row.get("ths_chg_20d")
            row["chg_15d"] = None
            continue
        row["chg_basis"] = "index"
        for sessions in (5, 10, 15, 20):
            row[f"chg_{sessions}d"] = window_return(history, as_of, sessions)
        row["amount_trend"] = _amount_trend(history, as_of)
    for row in rows:
        row.setdefault("chg_15d", None)
        row["tags"] = classify(row)
        row["verdict"] = _verdict(row)

    ranked = sorted(rows, key=lambda item: -(item.get("net_5d") or 0))
    by_change = sorted(
        [item for item in rows if item.get("chg_5d") is not None],
        key=lambda item: -item["chg_5d"],
    )
    explain_pool = (
        ranked[:EXPLAIN_TOP_N]
        + ranked[::-1][:EXPLAIN_TOP_N]
        + by_change[:EXPLAIN_TOP_N]
        + by_change[::-1][:EXPLAIN_TOP_N]
    )
    leaders: Dict[str, str] = {}
    for item in explain_pool:
        leaders.setdefault(item["industry"], item.get("leader") or "")
    falling = {item["industry"] for item in by_change[::-1][:EXPLAIN_TOP_N] if (item.get("chg_5d") or 0) < 0}
    news = explain_news(leaders, as_of, allow_fetch=allow_fetch, require_sector=falling)
    for item in rows:
        item["news"] = news.get(item["industry"], [])

    return {
        "as_of": as_of,
        "coverage": {
            "windows": [label for label, _, _ in WINDOW_SPECS if label in windows],
            "sectors": len(rows),
            "news_sectors": len(news),
        },
        "sectors": rows,
    }


def _amount_trend(history: Sequence[Dict[str, Any]], as_of: str) -> Optional[float]:
    """近 5 日成交额 / 前 5 日成交额 − 1（放量/缩量的量化）。"""
    items = [row for row in history if row.get("amount") and row["date"] <= as_of]
    if len(items) < 10:
        return None
    recent = sum(row["amount"] for row in items[-5:])
    previous = sum(row["amount"] for row in items[-10:-5])
    if not previous:
        return None
    return recent / previous - 1.0


def _verdict(row: Dict[str, Any]) -> str:
    """一句话结论（给不会看数字的场景）：以「资金方向 × 价格方向」为准，不用笼统词汇。"""
    tags = set(row.get("tags") or classify(row))
    chg5 = row.get("chg_5d")
    if chg5 is None or row.get("net_5d") is None:
        return "数据不足"
    if "三窗口持续净流入" in tags and chg5 > 0:
        return "资金连续买、价格也涨：主线"
    if "三窗口持续净流入" in tags:
        return "钱连续进但价格没起：等价格确认"
    if "三窗口持续净流出" in tags:
        return "三个窗口都在流出：不参与"
    if "价涨价走（拉高派发风险）" in tags:
        return "价涨钱走：小心派发"
    if "钱进价跌（承接/护盘）" in tags:
        return "钱进价跌：护盘或低吸，看下周能否止跌"
    if "资金推动（钱涨人涨）" in tags:
        return "钱涨人涨：周内转强，看能否延续"
    if "钱走价跌（撤离）" in tags:
        return "钱走价跌：撤离中"
    return "方向不一致：以资金为准先观察"


def rank(payload: Dict[str, Any], *, top_n: int = 12) -> Dict[str, Any]:
    sectors = [row for row in payload.get("sectors") or [] if row.get("net_5d") is not None]
    if not sectors:
        return {}
    by_net = sorted(sectors, key=lambda row: -(row["net_5d"] or 0))
    with_chg = [row for row in sectors if row.get("chg_5d") is not None]
    by_chg = sorted(with_chg, key=lambda row: -row["chg_5d"])
    return {
        "inflow": by_net[:top_n],
        "outflow": list(reversed(by_net[-top_n:])),
        "gainers": by_chg[:top_n],
        "losers": list(reversed(by_chg[-top_n:])),
    }


def dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1)


def now_stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
