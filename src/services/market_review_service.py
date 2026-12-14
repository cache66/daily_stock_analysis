# -*- coding: utf-8 -*-
"""每日市场复盘：涨停/炸板/跌停池 + 板块涨停分布 + 情绪指标。

数据来源：东方财富涨停池（akshare `stock_zt_pool_*_em`），按交易日缓存到
`data/cache/market_review/<date>.json`；抓取失败时用本地日线近似，并明确标注
「日线近似」而不是假装是实时封板数据。

口径说明（必须随数据一起展示）：
- 涨停/炸板/跌停以交易所与东方财富口径为准；本地近似只看收盘与最高价；
- 「封板率」= 涨停家数 ÷ (涨停 + 炸板)，不区分首板/连板；
- 连板梯队按 `连板数` 分桶；`连板数=1` 为首板；
- 板块涨停分布按涨停池的「所属行业」，与本地行业分类可能不一致，展示两处来源；
- 涨停榜按「主动性」排序：封板时间越早、放量越明显、成交额占流通市值越高越靠前，
  首板额外加权；这是当天盘面强度的排序工具，不是买入信号。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services.amount_baseline import average_amount

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "market_review"


def _is_bse(code: Any) -> bool:
    """北交所（4/8/920 开头）。

    用户口径（2026-12-01）：「所有股票显示里面，不统计，不需要显示北交股票」。
    所以直接在**建池时**剔除：涨停/炸板/跌停家数、封板率、连板梯队、板块分布
    全部跟着变，而不是只在前端藏行（否则卡片标题的 65 家会和表里的 39 行对不上）。
    2026-12-13 起同时剔除科创板（688/689）。
    """
    text = str(code or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    text = text.zfill(6)
    return text.startswith(("4", "8")) or text.startswith("920")


def _is_star(code: Any) -> bool:
    """科创板（688/689 开头）。每日复盘口径：全部模块不展示。"""
    text = str(code or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    return text.zfill(6).startswith(("688", "689"))


def _drop_excluded(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [row for row in rows if not _is_bse(row.get("code")) and not _is_star(row.get("code"))]

# 主动性打分：只描述「当天封得早不早、量放没放、换手够不够」，不是买卖结论
AMOUNT_RATIO_WINDOW = 5  # 量比基准：事件日之前 5 个交易日均额
AMOUNT_RATIO_FULL_SCORE = 3.0  # 5 日均额 3 倍记满分
FLOAT_TURNOVER_FULL_SCORE = 0.15  # 成交额占流通市值 15% 记满分
TRADING_MINUTES_BEFORE_NOON = 120  # 09:30-11:30
TRADING_MINUTES_AFTERNOON_START = 120  # 13:00 折算成「开盘后第 120 分钟」
TRADING_DAY_MINUTES = 240  # 09:30 封板记满分，15:00 封板记 0
INITIATIVE_WEIGHTS = {
    "amount_ratio": 0.40,
    "float_turnover": 0.30,
    "seal_time": 0.20,
    "first_board": 0.10,
}


def _stamp(day: str) -> str:
    return day.replace("-", "")


def _cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"review_{_stamp(as_of)}.json"


def _normalize_seal_rows(payload: Dict[str, Any]) -> Dict[str, Any]:
    """老缓存里 ``first_seal`` 还是 92500 这种数字，读出来时统一转成 09:25:00。"""
    for key in ("limit_up", "broken"):
        for row in payload.get(key) or []:
            if isinstance(row, dict) and "first_seal" in row:
                row["first_seal"] = seal_time(row.get("first_seal"))
    return payload


def _load_cache(as_of: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(as_of)
    if not path.is_file():
        return None
    try:
        return _normalize_seal_rows(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None


def _save_cache(as_of: str, payload: Dict[str, Any]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(as_of).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def seal_time(value: Any) -> Optional[str]:
    """东财「首次封板时间」是 HHMMSS 数字（92500 / 130303），统一显示成 09:25:00。

    以前直接透传数字，页面出现「92500」这种谁也看不懂的值。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "nan", "nat"}:
        return None
    if ":" in text:  # 已经是 09:25:00 / 9:25 这类格式
        parts = [part for part in text.split(":") if part != ""]
        if len(parts) == 2:
            parts.append("00")
        try:
            hour, minute, second = (int(parts[0]), int(parts[1]), int(parts[2][:2]))
        except (ValueError, IndexError):
            return text
    else:
        digits = text.split(".")[0]
        if not digits.isdigit():
            return text
        digits = digits.zfill(6)[-6:]
        hour, minute, second = int(digits[:2]), int(digits[2:4]), int(digits[4:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return text
    if hour == 0 and minute == 0 and second == 0:
        return None  # 0 / "0" 表示没有封板时间，不显示 00:00:00
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def _to_records(df: Any, fields: Dict[str, str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if df is None or len(df) == 0:
        return rows
    for _, row in df.iterrows():
        item: Dict[str, Any] = {}
        for target, source in fields.items():
            value = row.get(source)
            if value is None:
                item[target] = None
                continue
            if target == "code":
                try:
                    item[target] = str(int(float(value))).zfill(6)
                except (TypeError, ValueError):
                    item[target] = str(value).strip()
                continue
            if target == "first_seal":
                item[target] = seal_time(value)
                continue
            try:
                import math

                number = float(value)
                item[target] = None if not math.isfinite(number) else number
            except (TypeError, ValueError):
                item[target] = str(value).strip()
        rows.append(item)
    return rows


LIMIT_FIELDS = {
    "code": "代码",
    "name": "名称",
    "change_pct": "涨跌幅",
    "price": "最新价",
    "amount": "成交额",
    "turnover": "换手率",
    "float_mv": "流通市值",
    "seal_amount": "封板资金",
    "first_seal": "首次封板时间",
    "break_count": "炸板次数",
    "limit_stat": "涨停统计",
    "boards": "连板数",
    "industry": "所属行业",
}
BROKEN_FIELDS = {
    "code": "代码",
    "name": "名称",
    "change_pct": "涨跌幅",
    "price": "最新价",
    "limit_price": "涨停价",
    "amount": "成交额",
    "turnover": "换手率",
    "float_mv": "流通市值",
    "break_count": "炸板次数",
    "first_seal": "首次封板时间",
    "limit_stat": "涨停统计",
    "amplitude": "振幅",
    "industry": "所属行业",
}


def _fetch_pools(as_of: str) -> Dict[str, List[Dict[str, Any]]]:
    import akshare as ak

    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    stamp = _stamp(as_of)
    return {
        "limit_up": _to_records(
            akshare_call_with_timeout_retry(
                ak.stock_zt_pool_em,
                timeout=30.0,
                call_name="ak.stock_zt_pool_em",
                attempts=2,
                date=stamp,
            ),
            LIMIT_FIELDS,
        ),
        "broken": _to_records(
            akshare_call_with_timeout_retry(
                ak.stock_zt_pool_zbgc_em,
                timeout=30.0,
                call_name="ak.stock_zt_pool_zbgc_em",
                attempts=2,
                date=stamp,
            ),
            BROKEN_FIELDS,
        ),
        "limit_down": _to_records(
            akshare_call_with_timeout_retry(
                ak.stock_zt_pool_dtgc_em,
                timeout=30.0,
                call_name="ak.stock_zt_pool_dtgc_em",
                attempts=2,
                date=stamp,
            ),
            {"code": "代码", "name": "名称"},
        ),
    }


def _local_approx(as_of: str) -> Dict[str, Any]:
    """本地日线近似：只用于取数失败时的兜底，口径比交易所数据粗。"""
    from src.services.shortline import base

    bars = base.load_bars(as_of)
    if bars is None or bars.empty:
        return {"status": "missing", "reason": "无本地行情"}
    approx: List[Dict[str, Any]] = []
    broken: List[Dict[str, Any]] = []
    for code, group in bars.groupby("code"):
        if len(group) < 2:
            continue
        last, prev = group.iloc[-1], group.iloc[-2]
        try:
            change = float(last["close"]) / float(prev["close"]) - 1
            limit_pct = 0.195 if str(code).startswith(("30", "68")) else 0.095
            limit_price = round(float(prev["close"]) * (1 + limit_pct), 2)
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if change >= limit_pct:
            approx.append({"code": str(code), "change_pct": round(change * 100, 2)})
        elif float(last["high"]) >= limit_price > float(last["close"]):
            broken.append({"code": str(code), "change_pct": round(change * 100, 2)})
    return {
        "status": "limited",
        "reason": "东方财富涨停池不可用，改用本地日线近似（只看收盘/最高价，无封单与连板）",
        "limit_up": approx,
        "broken": broken,
        "limit_down": [],
    }


def _board_ladder(limit_up: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[int, List[Dict[str, Any]]] = {}
    for item in limit_up:
        try:
            boards = int(float(item.get("boards") or 1))
        except (TypeError, ValueError):
            boards = 1
        buckets.setdefault(boards, []).append(item)
    ladder = []
    for boards in sorted(buckets, reverse=True):
        members = buckets[boards]
        ladder.append(
            {
                "boards": boards,
                "label": "首板" if boards <= 1 else f"{boards}连板",
                "count": len(members),
                "names": [f"{m.get('name')}({m.get('code')})" for m in members[:12]],
            }
        )
    return ladder


def _industry_distribution(items: List[Dict[str, Any]], key: str) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for item in items:
        industry = str(item.get("industry") or "").strip() or "未分类"
        counts[industry] = counts.get(industry, 0) + 1
    total = sum(counts.values()) or 1
    return [
        {"industry": name, "count": count, "share": round(count / total, 4)}
        for name, count in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:8]
    ]


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def seal_elapsed_minutes(value: Any) -> Optional[int]:
    """首次封板时间 → 开盘后第几分钟（09:25 集合竞价与 09:30 都记 0）。

    越早封板说明主动性越强；解析不出来返回 None（该分项不计入打分，不当作 0）。
    """
    text = seal_time(value)
    if not text or ":" not in text:
        return None
    try:
        hour, minute = (int(part) for part in text.split(":")[:2])
    except (TypeError, ValueError):
        return None
    minutes = hour * 60 + minute
    open_minutes = 9 * 60 + 30
    if minutes <= open_minutes:
        return 0
    if minutes <= 11 * 60 + 30:
        return minutes - open_minutes
    if minutes < 13 * 60:
        return TRADING_MINUTES_BEFORE_NOON  # 午间休市成交归上午收盘
    elapsed = TRADING_MINUTES_AFTERNOON_START + (minutes - 13 * 60)
    return max(0, min(TRADING_DAY_MINUTES, elapsed))


def initiative_of(row: Dict[str, Any], avg_amount: Optional[float]) -> Dict[str, Any]:
    """涨停当天「主动性」打分（0-100）与可解释理由。

    分项：5 日均额量比 40% + 成交额占流通市值 30% + 封板时间 20% + 首板 10%。
    缺数据的项不计入分母并在 ``missing`` 里写明，不按 0 分处理。
    """
    boards = int(_num(row.get("boards")) or 1)
    first_board = boards <= 1
    seal_minutes = seal_elapsed_minutes(row.get("first_seal"))
    amount = _num(row.get("amount"))
    float_mv = _num(row.get("float_mv"))
    amount_ratio = amount / avg_amount if amount and avg_amount else None
    float_turnover = amount / float_mv if amount and float_mv else None

    subs: Dict[str, float] = {}
    missing: List[str] = []
    reasons: List[str] = ["首板" if first_board else f"{boards} 连板"]
    if amount_ratio is not None:
        subs["amount_ratio"] = _clamp01(
            (amount_ratio - 1.0) / (AMOUNT_RATIO_FULL_SCORE - 1.0)
        )
        reasons.append(f"5 日量比 {amount_ratio:.1f}x")
    else:
        missing.append("amount_ratio")
    if float_turnover is not None:
        subs["float_turnover"] = _clamp01(float_turnover / FLOAT_TURNOVER_FULL_SCORE)
        reasons.append(f"成交额占流通市值 {float_turnover * 100:.1f}%")
    else:
        missing.append("float_turnover")
    if seal_minutes is not None:
        subs["seal_time"] = _clamp01(1 - seal_minutes / TRADING_DAY_MINUTES)
        reasons.append(f"{seal_time(row.get('first_seal'))} 封板")
    else:
        missing.append("seal_time")
    subs["first_board"] = 1.0 if first_board else 0.0

    measured = [key for key in ("amount_ratio", "float_turnover", "seal_time") if key in subs]
    weight_total = sum(INITIATIVE_WEIGHTS[key] for key in subs)
    score = (
        round(100 * sum(INITIATIVE_WEIGHTS[key] * value for key, value in subs.items()) / weight_total, 1)
        if weight_total and measured
        else None
    )
    if not measured:
        reasons.append("缺封板时间/成交额，主动性记数据不足")
    return {
        "score": score,
        "boards": boards,
        "first_board": first_board,
        "seal_time": seal_time(row.get("first_seal")),
        "seal_minutes": seal_minutes,
        "amount_ratio": round(amount_ratio, 2) if amount_ratio is not None else None,
        "amount_to_float": round(float_turnover, 4) if float_turnover is not None else None,
        "missing": missing,
        "reasons": reasons,
    }


def _pool_index(limit_up: List[Dict[str, Any]], broken: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """涨停/炸板全量的轻量索引（按 code）。

    ``payload["limit_up"]`` 只保留按主动性排序的前 40 只，热榜/聚焦池的股票经常不在这
    40 只里（2026-11-27 涨停 417 只）。这里单独存一份轻量字段，下游按代码查连板/换手/
    成交，不受展示截断影响；不放封板资金等大字段，避免快照膨胀。
    """
    index: Dict[str, Dict[str, Any]] = {}
    for kind, items in (("limit_up", limit_up), ("broken", broken)):
        for row in items or []:
            code = str(row.get("code") or "")
            if not code:
                continue
            index[code] = {
                "kind": kind,
                "name": row.get("name"),
                "boards": row.get("boards"),
                "limit_stat": row.get("limit_stat"),
                "industry": row.get("industry"),
                "turnover": row.get("turnover"),
                "amount": row.get("amount"),
                "float_mv": row.get("float_mv"),
                "first_seal": row.get("first_seal"),
                "break_time": row.get("break_time"),
                "initiative": (row.get("initiative") or {}).get("score"),
            }
    return index


def _annotate_limit_up(
    payload: Dict[str, Any], as_of: str, *, limit: int = 40
) -> Dict[str, Any]:
    """补齐涨停榜的主动性字段并按分数排序（缓存与实时取数走同一口径）。

    老缓存没有流通市值/换手率时只降级对应分项，不丢整张表；均额取不到时量比记缺失。
    """
    rows = [dict(row) for row in payload.get("limit_up") or []]
    broken = payload.get("broken") or []
    # 缓存命中时两张展示榜都可能已截断，只更新可见行，保留榜外索引。
    index = dict(payload.get("pool_index") or {})
    payload["pool_index"] = index
    payload["broken"] = broken[:limit]
    index.update(_pool_index([], broken))
    if not rows:
        return payload
    codes = [str(row.get("code") or "") for row in rows if row.get("code")]
    try:
        baselines = average_amount(codes, as_of, window=AMOUNT_RATIO_WINDOW)
    except Exception:  # noqa: BLE001 - 均额不可用只影响量比分项
        baselines = {}
    snapshot: Dict[str, Dict[str, Any]] = {}
    snapshot_api = None
    if any(not _num(row.get("float_mv")) for row in rows):
        try:
            from src.services import market_cap as snapshot_module

            snapshot, _snapshot_date = snapshot_module.load(as_of)
            snapshot_api = snapshot_module
        except Exception:  # noqa: BLE001 - 快照不可用就只缺这一项
            snapshot, snapshot_api = {}, None
    used_snapshot = False
    for row in rows:
        if not _num(row.get("float_mv")) and snapshot_api is not None:
            nmc_yi = snapshot_api.nmc_yi(snapshot, str(row.get("code") or ""))
            if nmc_yi:
                row["float_mv"] = nmc_yi * 1e8
                used_snapshot = True
        row["initiative"] = initiative_of(row, baselines.get(str(row.get("code") or "")))
    rows.sort(
        key=lambda item: (
            -((item.get("initiative") or {}).get("score") or -1),
            -(float(item.get("amount") or 0)),
        )
    )
    index.update(_pool_index(rows, []))
    payload["limit_up"] = rows[:limit]
    payload["limit_up_sort"] = "initiative"
    payload["initiative_rule"] = (
        f"5 日均额量比 {int(INITIATIVE_WEIGHTS['amount_ratio'] * 100)}% + "
        f"成交额占流通市值 {int(INITIATIVE_WEIGHTS['float_turnover'] * 100)}% + "
        f"封板时间 {int(INITIATIVE_WEIGHTS['seal_time'] * 100)}% + "
        f"首板 {int(INITIATIVE_WEIGHTS['first_board'] * 100)}%；"
        "缺数据的项不计入分母"
    )
    if used_snapshot:
        payload["float_mv_source"] = "涨停池缺流通市值时用当日本地快照（新浪）补齐"
    return payload


def _latest_trade_date() -> Optional[str]:
    try:
        from src.storage import DatabaseManager
        from sqlalchemy import text

        db = DatabaseManager.get_instance()
        with db.session_scope() as session:
            value = session.execute(text("select max(date) from stock_daily")).scalar()
        return str(value)[:10] if value else None
    except Exception:  # noqa: BLE001 - 取不到最新交易日就当作历史日期处理
        return None


BOARD_ALIAS_PATH = PROJECT_ROOT / "config" / "board_alias_ths.json"
_BOARD_FAIL_COOLDOWN_SECONDS = 600
_board_fail_until: Dict[str, float] = {}


def _board_cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"board_quotes_{_stamp(as_of)}.json"


def _load_board_cache(as_of: str) -> Optional[Dict[str, Any]]:
    path = _board_cache_path(as_of)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not payload.get("quotes"):
        return None
    return payload


def _save_board_cache(as_of: str, payload: Dict[str, Any]) -> None:
    """只缓存成功结果；失败不落盘，下一轮复盘自动重试。"""
    if not payload.get("quotes"):
        return
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _board_cache_path(as_of).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _load_board_alias() -> Dict[str, List[str]]:
    """THS 板块名 → 东财/涨停池行业名别名表；缺文件时返回空表（只用前缀匹配）。"""
    try:
        payload = json.loads(BOARD_ALIAS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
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


def _normalize_board_name(name: str) -> str:
    text = str(name or "").strip()
    for suffix in ("行业", "板块"):
        if text.endswith(suffix) and len(text) > len(suffix) + 1:
            text = text[: -len(suffix)]
    for token in ("Ⅱ", "Ⅲ", "Ⅳ", "II", "III"):
        text = text.replace(token, "")
    return text.strip()


def _fetch_board_quotes_em() -> Dict[str, Dict[str, Any]]:
    import akshare as ak

    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    df = akshare_call_with_timeout_retry(
        ak.stock_board_industry_name_em,
        timeout=20.0,
        call_name="ak.stock_board_industry_name_em",
        attempts=2,
    )
    quotes: Dict[str, Dict[str, Any]] = {}
    for _, row in df.iterrows():
        name = str(row.get("板块名称") or "").strip()
        if not name:
            continue
        quotes[name] = {
            "change_pct": round(float(row.get("涨跌幅") or 0), 2),
            "up": int(row.get("上涨家数") or 0),
            "down": int(row.get("下跌家数") or 0),
            "leader": str(row.get("领涨股票") or "").strip(),
            "leader_change": round(float(row.get("领涨股票-涨跌幅") or 0), 2),
        }
    return quotes


def _fetch_board_quotes_ths() -> Dict[str, Dict[str, Any]]:
    """同花顺行业一览表兜底（东财板块行情不可用时）。"""
    import akshare as ak

    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    df = akshare_call_with_timeout_retry(
        ak.stock_board_industry_summary_ths,
        timeout=20.0,
        call_name="ak.stock_board_industry_summary_ths",
        attempts=2,
    )
    quotes: Dict[str, Dict[str, Any]] = {}
    for _, row in df.iterrows():
        name = str(row.get("板块") or "").strip()
        if not name:
            continue
        quotes[name] = {
            "change_pct": round(float(row.get("涨跌幅") or 0), 2),
            "up": int(row.get("上涨家数") or 0),
            "down": int(row.get("下跌家数") or 0),
            "leader": str(row.get("领涨股") or "").strip(),
            "leader_change": round(float(row.get("领涨股-涨跌幅") or 0), 2),
        }
    return quotes


def _board_quotes(as_of: str, *, refresh: bool = False) -> Dict[str, Any]:
    """板块行情（涨跌幅/涨跌家数/领涨股），东财优先 + 同花顺兜底。

    返回 ``{"source": "eastmoney"|"ths"|None, "quotes": {...}, "reason": str|None}``。
    只有成功结果才落 ``board_quotes_<date>.json``；失败只做进程内短冷却，
    下一轮复盘（或缓存补齐）会自动重试，不再把空板块冻结一整天。
    历史日期不回填（接口只返回最近交易日快照）。
    """
    if not refresh:
        cached = _load_board_cache(as_of)
        if cached:
            return {
                "source": cached.get("source"),
                "quotes": cached.get("quotes") or {},
                "reason": None,
            }

    latest = _latest_trade_date()
    if not latest or str(latest)[:10] != str(as_of)[:10]:
        return {"source": None, "quotes": {}, "reason": "历史日期不回填板块行情"}

    now = time.monotonic()
    if not refresh and now < _board_fail_until.get(as_of, 0.0):
        return {"source": None, "quotes": {}, "reason": "板块行情失败冷却中"}

    errors: List[str] = []
    for source, loader in (("eastmoney", _fetch_board_quotes_em), ("ths", _fetch_board_quotes_ths)):
        try:
            quotes = loader()
        except Exception as exc:  # noqa: BLE001 - 单源失败即切下一源
            errors.append(f"{source}: {type(exc).__name__}")
            continue
        if quotes:
            _board_fail_until.pop(as_of, None)
            payload = {
                "source": source,
                "quotes": quotes,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
            }
            _save_board_cache(as_of, payload)
            return {"source": source, "quotes": quotes, "reason": None}
        errors.append(f"{source}: 空结果")
    _board_fail_until[as_of] = now + _BOARD_FAIL_COOLDOWN_SECONDS
    return {"source": None, "quotes": {}, "reason": "；".join(errors)}


def _match_board(
    industry: str,
    quotes: Dict[str, Dict[str, Any]],
    alias: Optional[Dict[str, List[str]]] = None,
    *,
    strict: bool = False,
) -> Optional[Dict[str, Any]]:
    """涨停池行业名（东财截断版）匹配板块行情名。

    顺序：精确 → 归一化 → 显式别名 → 最长前缀/包含。匹配不到返回 None，
    宁可留空也不猜。``strict=True`` 只接受精确/归一化/显式别名，供事件卡
    使用，避免把「综合交通枢纽」匹配到「综合」。
    """
    if not quotes or not str(industry or "").strip():
        return None
    if industry in quotes:
        return quotes[industry]
    target = _normalize_board_name(industry)
    if not target:
        return None
    normalized = {_normalize_board_name(name): name for name in quotes}
    if target in normalized:
        return quotes[normalized[target]]
    for board_name, alternatives in (alias or {}).items():
        if board_name not in quotes:
            continue
        if any(_normalize_board_name(item) == target for item in alternatives):
            return quotes[board_name]
    if strict:
        return None
    best_name, best_len = None, 0
    for name in quotes:
        norm = _normalize_board_name(name)
        if len(norm) < 2:
            continue
        if (norm.startswith(target) or target.startswith(norm)) and len(norm) > best_len:
            best_name, best_len = name, len(norm)
    return quotes.get(best_name) if best_name else None


def _industry_counts(
    limit_up: List[Dict[str, Any]], broken: List[Dict[str, Any]]
) -> Dict[str, Dict[str, int]]:
    counts: Dict[str, Dict[str, int]] = {}
    for item in limit_up:
        industry = str(item.get("industry") or "").strip() or "未分类"
        counts.setdefault(industry, {"limit_up": 0, "broken": 0})["limit_up"] += 1
    for item in broken:
        industry = str(item.get("industry") or "").strip() or "未分类"
        counts.setdefault(industry, {"limit_up": 0, "broken": 0})["broken"] += 1
    return counts


def _sector_moves(
    as_of: str,
    limit_up: List[Dict[str, Any]],
    broken: List[Dict[str, Any]],
    quotes: Optional[Dict[str, Dict[str, Any]]] = None,
    alias: Optional[Dict[str, List[str]]] = None,
    counts: Optional[Dict[str, Dict[str, int]]] = None,
) -> List[Dict[str, Any]]:
    """板块层面：涨停家数 + 炸板家数 + 板块涨幅/涨跌家数/领涨股。"""
    counts = counts or _industry_counts(limit_up, broken)
    quotes = quotes or {}
    rows = []
    for industry, stat in counts.items():
        board = _match_board(industry, quotes, alias) or {}
        rows.append(
            {
                "industry": industry,
                "limit_up": stat["limit_up"],
                "broken": stat["broken"],
                "board_change": board.get("change_pct"),
                "up": board.get("up"),
                "down": board.get("down"),
                "leader": board.get("leader"),
                "leader_change": board.get("leader_change"),
            }
        )
    rows.sort(key=lambda item: (item["limit_up"], item["broken"]), reverse=True)
    return rows[:10]


def board_quote(as_of: str, industry: str) -> Optional[Dict[str, Any]]:
    """按精确行业名取同日完整板块行情；只读缓存，找不到返回 None。"""
    cached = _load_board_cache(as_of) or {}
    quotes = cached.get("quotes") or {}
    return _match_board(industry, quotes, _load_board_alias(), strict=True)


def _refresh_cached_board(cached: Dict[str, Any], as_of: str) -> Dict[str, Any]:
    """缓存命中但板块列为空时，只补板块行情，避免当天永久显示「—」。"""
    if cached.get("board_source"):
        return cached
    counts = cached.get("sector_counts")
    if not counts:
        return cached
    quotes_payload = _board_quotes(as_of)
    quotes = quotes_payload.get("quotes") or {}
    if not quotes:
        return cached
    sector_rows = _sector_moves(
        as_of, [], [], quotes, _load_board_alias(), counts=counts
    )
    patched = dict(cached)
    patched["board_source"] = quotes_payload.get("source")
    patched["sectors"] = sector_rows
    patched["limitations"] = [
        item
        for item in (cached.get("limitations") or [])
        if "板块涨幅/领涨股" not in item
    ] + ["板块涨幅/领涨股在复盘缓存补跑时补齐（东财失败会切同花顺）"]
    _save_cache(as_of, patched)
    return patched


def build_market_review(as_of: str, *, refresh: bool = False, cache_only: bool = False) -> Dict[str, Any]:
    cached = None if refresh else _load_cache(as_of)
    if cached:
        return _annotate_limit_up(cached if cache_only else _refresh_cached_board(cached, as_of), as_of)

    pools = None
    reason = "无当日复盘缓存，仅读本地日线"
    if not cache_only:
        try:
            fetched = _fetch_pools(as_of)
            if fetched["limit_up"] or fetched["broken"]:
                pools = fetched
            else:
                reason = "东财涨停池为空"
        except Exception as exc:  # noqa: BLE001 - 取数失败降级为本地近似
            reason = f"东财涨停池不可用：{type(exc).__name__}"
    if pools is None:
        approx = _local_approx(as_of)
        pools = {
            "limit_up": approx.get("limit_up") or [],
            "broken": approx.get("broken") or [],
            "limit_down": approx.get("limit_down") or [],
        }
        source = "local_daily_approx"
        status = "limited"
        limitations = [str(approx.get("reason") or reason)]
    else:
        source = "eastmoney_zt_pool"
        status = "ok"
        limitations = []

    limit_up = _drop_excluded(pools["limit_up"])
    broken = _drop_excluded(pools["broken"])
    limit_down = _drop_excluded(pools["limit_down"])
    quotes_payload = (_load_board_cache(as_of) or {}) if cache_only else _board_quotes(as_of)
    if not isinstance(quotes_payload, dict):
        quotes_payload = {"source": None, "quotes": {}, "reason": "板块行情返回为空"}
    quotes = quotes_payload.get("quotes") or {}
    board_source = quotes_payload.get("source")
    if not quotes:
        reason = quotes_payload.get("reason") or "板块行情不可用"
        limitations.append(f"板块涨幅/领涨股缺失（{reason}），板块列留空")
    seal_total = sum(float(item.get("seal_amount") or 0) for item in limit_up) / 1e8
    sector_counts = _industry_counts(limit_up, broken)
    sector_rows = _sector_moves(
        as_of, limit_up, broken, quotes, _load_board_alias(), counts=sector_counts
    )
    if quotes:
        unmatched = sum(1 for row in sector_rows if row.get("board_change") is None)
        if unmatched:
            limitations.append(
                f"{unmatched} 个板块名未匹配到板块行情（可补充 config/board_alias_ths.json）"
            )
    ladder = _board_ladder(limit_up)
    highest = ladder[0]["boards"] if ladder else 0
    seal_rate = round(len(limit_up) / (len(limit_up) + len(broken)), 4) if (limit_up or broken) else None

    payload = {
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "source": source,
        "summary": {
            "limit_up": len(limit_up),
            "broken": len(broken),
            "limit_down": len(limit_down),
            "seal_rate": seal_rate,
            "highest_boards": highest,
            "seal_amount_total_yi": round(seal_total, 2) if source == "eastmoney_zt_pool" else None,
        },
        "ladder": ladder,
        "limit_up": limit_up,
        "broken": sorted(broken, key=lambda item: -(float(item.get("break_count") or 0))),
        "industry_limit_up": _industry_distribution(limit_up, "industry"),
        "industry_broken": _industry_distribution(broken, "industry"),
        "board_source": board_source,
        "sector_counts": sector_counts,
        "sectors": sector_rows,
        "limitations": limitations
        + [
            "已剔除北交所（4/8/920 开头）：家数、封板率、连板梯队、板块分布都不含它",
            "封板率 = 涨停 ÷ (涨停 + 炸板)，不区分首板/连板",
            "板块涨停分布用涨停池「所属行业」，与本地行业分类可能不同",
            "涨停榜按主动性（封板时间/5 日量比/成交额占流通市值/是否首板）排序，只描述当天盘面强度，不是买入信号",
            "量比 = 当日成交额 ÷ 前 5 个交易日均额（不含当日）；成交额占流通市值用涨停池的流通市值",
        ],
    }
    _annotate_limit_up(payload, as_of)
    if source == "eastmoney_zt_pool":
        _save_cache(as_of, payload)
    return payload
