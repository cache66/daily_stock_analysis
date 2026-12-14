# -*- coding: utf-8 -*-
"""强势票观察：把「最近涨得好的票」单独列出来，替代原来的「今天待处理什么」。

用户口径（2026-11-27）：
「⑧ 今天待处理什么，这个好像也没有什么用，设计上感觉是美好的，实际上人不可能
都去复盘每个股票……这种观察，我感觉还是观察人气票，最近涨得好的票」。

所以这个模块只回答一个问题：**最近几天谁在涨，涨到什么位置了**。
数据全部来自本地行情库 ``data/stock_analysis.db`` 的 ``stock_daily``（一次窗口函数
查询，约 1 秒），不联网。

口径：

- 排序用**近 5 日涨幅**（不是当日涨幅）：当日涨幅榜前排天天是涨停/新股，噪音大；
  近 5 日能把「小涨连绵」和「刚启动」区分开。
- 剔除：北交所（8/4 开头）、名称带 ST/退、当日成交额 < ``min_amount``、日线不足
  21 根（次新股）。
- 打标：当日是否涨停/炸板（读 ``day_review`` 快照）、是否在今日热榜（人气榜/飙升榜）、
  离 20 日高点的距离、20 日涨幅（判断是「刚起步」还是「已经走了一大段」）。

与其它卡片的分工：

- 🔥 今日热榜 = 今天被搜/被看的（注意力）；
- ⑥ 聚焦池 = 注意力 + 资金 + 结构的交集（今天先盯谁）；
- ⑧ 强势票 = 已经在涨的（价格事实），用来找「还没被讨论但已经走强」的票。

产物：``data/cache/strong_watch/strong_<YYYYMMDD>.json``（同日重跑覆盖，幂等）。
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "strong_watch"
DEFAULT_DB = PROJECT_ROOT / "data" / "stock_analysis.db"
SCHEMA = 1
DEFAULT_TOP = 12
DEFAULT_MIN_AMOUNT = 1.5e8
MIN_BARS = 21
# 主榜门槛：近 5 日至少涨 8% 才算「涨得好」（低于这个数是横着走）
MIN_WATCH_RET5 = 0.08

# 交易所前缀：北交所（4/8 开头）没有连续性，波动又极端，一律不列
BSE_PREFIXES = ("4", "8")
STAR_PREFIXES = ("688", "689")
SPARK_BARS_POINTS = 20


def _cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"strong_{as_of.replace('-', '')}.json"


def _num(value: Any) -> Optional[float]:
    try:
        import math

        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _ratio(new: Optional[float], old: Optional[float]) -> Optional[float]:
    if not new or not old:
        return None
    return new / old - 1.0


def _limit_pct(code: str) -> float:
    """涨停幅度：创业板/科创板 20%，其余 10%（ST 已在前面剔除）。"""
    return 0.198 if code.startswith(("300", "301", "688")) else 0.098


# ---------------------------------------------------------------- 行情


def _query_bars(as_of: str, db_path: Optional[Path], window_days: int = 60) -> List[Sequence[Any]]:
    """一次取全市场最近 ``MIN_BARS`` 根日线需要的字段（窗口函数，不全表扫）。"""
    path = Path(db_path or DEFAULT_DB)
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_daily)")}
        except sqlite3.Error:
            columns = set()
        close_expr = "coalesce(close_adj, close)" if "close_adj" in columns else "close"
        high_expr = "coalesce(high_adj, high)" if "high_adj" in columns else "high"
        return conn.execute(
            """
            with w as (
              select code, date, {close_expr} as close, {high_expr} as high,
                     pct_chg, amount, volume_ratio,
                     row_number() over (partition by code order by date desc) as rn
              from stock_daily where date <= ? and date >= date(?, ?)
            )
            select code,
              max(case when rn=1 then close end) as c1,
              max(case when rn=4 then close end) as c4,
              max(case when rn=6 then close end) as c6,
              max(case when rn=11 then close end) as c11,
              max(case when rn=21 then close end) as c21,
              max(case when rn=1 then amount end) as amount1,
              max(case when rn=1 then pct_chg end) as pct1,
              max(case when rn=1 then volume_ratio end) as vr1,
              max(case when rn=1 then date end) as last_date,
              max(case when rn<=20 then high end) as high20,
              sum(case when rn<=5 and pct_chg > 0 then 1 else 0 end) as up5,
              count(*) as bars
            from w group by code having count(*) >= ?
            """.format(close_expr=close_expr, high_expr=high_expr),
            (as_of, as_of, f"-{int(window_days)} day", MIN_BARS),
        ).fetchall()
    finally:
        conn.close()


def _load_spark_bars(
    codes: Iterable[str], as_of: str, db_path: Optional[Path]
) -> Dict[str, List[List[float]]]:
    """给强势观察的前排补近 20 根 OHLC，画列表迷你日 K；读不到就空着。"""
    wanted = sorted({str(code) for code in codes if code})
    if not wanted:
        return {}
    path = Path(db_path or DEFAULT_DB)
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_daily)")}
        close_expr = "coalesce(close_adj, close)" if "close_adj" in columns else "close"
        high_expr = "coalesce(high_adj, high)" if "high_adj" in columns else "high"
        low_expr = "coalesce(low_adj, low)" if "low_adj" in columns else "low"
        placeholders = ", ".join("?" for _ in wanted)
        rows = conn.execute(
            f"""
            select code, {close_expr} as close, {high_expr} as high,
                   {low_expr} as low, coalesce(open, close) as open
            from stock_daily
            where code in ({placeholders}) and date <= ?
            order by code, date desc
            """,
            (*wanted, as_of),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()

    grouped: Dict[str, List[List[float]]] = {}
    for code, close, high, low, open_ in rows:
        code = str(code or "")
        values = [_num(open_), _num(high), _num(low), _num(close)]
        if not code or any(value is None or value <= 0 for value in values):
            continue
        bucket = grouped.setdefault(code, [])
        if len(bucket) >= SPARK_BARS_POINTS:
            continue
        open_value, high_value, low_value, close_value = values
        bucket.append([
            round(open_value, 2),
            round(max(high_value, open_value, close_value), 2),
            round(min(low_value, open_value, close_value), 2),
            round(close_value, 2),
        ])
    return {code: list(reversed(items)) for code, items in grouped.items()}


def _load_names() -> Dict[str, str]:
    """代码 → 名称（复用现有名称索引，取不到就返回空，不影响列表）。"""
    try:
        from src.services.stock_name_index import name_map

        return dict(name_map() or {})
    except Exception:  # noqa: BLE001 - 名称只是展示层
        return {}


def _is_noise(name: str) -> bool:
    upper = str(name or "").upper()
    return "ST" in upper or "退" in str(name or "")


# ---------------------------------------------------------------- 标注


def _hot_index(hot_board: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """热榜（人气榜 + 飙升榜）→ 代码索引，用来标「这只也被讨论了」。"""
    if not hot_board:
        return {}
    index: Dict[str, Dict[str, Any]] = {}
    for row in hot_board.get("rows") or []:
        code = str(row.get("code") or "")
        if code:
            index[code] = {
                "board": "人气榜",
                "rank": row.get("rank"),
                "value": row.get("hot_value"),
                "keywords": row.get("keywords") or [],
            }
    for row in hot_board.get("up_rows") or []:
        code = str(row.get("code") or "")
        if code and code not in index:
            index[code] = {
                "board": "飙升榜",
                "rank": row.get("rank"),
                "value": row.get("hot_value"),
                "keywords": row.get("keywords") or [],
            }
    return index


def _review_index(review: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """复盘快照 → 代码索引：涨停 / 炸板。"""
    index: Dict[str, str] = {}
    for row in (review or {}).get("broken") or []:
        code = str(row.get("code") or "")
        if code:
            index[code] = "炸板"
    for row in (review or {}).get("limit_up") or []:
        code = str(row.get("code") or "")
        if code:
            index[code] = "涨停"
    return index


def _stage(ret20: Optional[float], gap_high: Optional[float]) -> str:
    """粗分阶段：已经把空间走完了就别追。"""
    if ret20 is None:
        return "—"
    if ret20 >= 0.6:
        return "高位"
    if ret20 >= 0.25:
        return "中段"
    if (gap_high or 0) > -0.03:
        return "刚突破"
    return "起步"


# ---------------------------------------------------------------- 构建


def build_strong_watch(
    as_of: str,
    *,
    db_path: Optional[Path] = None,
    hot_board: Optional[Dict[str, Any]] = None,
    review: Optional[Dict[str, Any]] = None,
    top: int = DEFAULT_TOP,
    min_amount: float = DEFAULT_MIN_AMOUNT,
) -> Dict[str, Any]:
    """按近 5 日涨幅列出强势票，并补热榜/涨停/位置标注。"""
    limitations: List[str] = [
        "只按价格排（近 5 日涨幅），不含基本面与消息面；涨得多不等于还能涨。",
        "已剔除北交所、科创板、ST/退市风险股、当日成交额低于 %.1f 亿的票，避免流动性陷阱。"
        % (min_amount / 1e8),
        "「离 20 日高点」= 收盘价 / 最近 20 日最高价 - 1，越接近 0 说明就在高位。",
        "热榜标注来自当日热榜快照，没标注只代表今天还没人搜它，不代表更差。",
    ]
    try:
        raw = _query_bars(as_of, db_path)
    except sqlite3.Error as exc:
        return {
            "schema": SCHEMA,
            "as_of": as_of,
            "status": "error",
            "reason": f"读取行情库失败：{exc}",
            "rows": [],
            "limitations": limitations,
        }

    names = _load_names()
    hot = _hot_index(hot_board)
    review_tag = _review_index(review)

    rows: List[Dict[str, Any]] = []
    scanned = 0
    for (
        code,
        c1,
        c4,
        c6,
        c11,
        c21,
        amount1,
        pct1,
        vr1,
        last_date,
        high20,
        up5,
        _bars,
    ) in raw:
        code = str(code or "")
        if not code or code.startswith(BSE_PREFIXES) or code.startswith(STAR_PREFIXES):
            continue
        if last_date != as_of:
            continue
        name = names.get(code) or ""
        if _is_noise(name):
            continue
        amount = _num(amount1) or 0.0
        if amount < min_amount:
            continue
        scanned += 1
        close = _num(c1)
        ret5 = _ratio(_num(c1), _num(c6))
        if ret5 is None or ret5 <= 0:
            continue
        ret20 = _ratio(_num(c1), _num(c21))
        gap_high = _ratio(close, _num(high20))
        today = _num(pct1)
        hot_meta = hot.get(code) or {}
        keyword = (hot_meta.get("keywords") or [{}])[0]
        rows.append(
            {
                "code": code,
                "name": name,
                "close": close,
                "pct_today": None if today is None else round(today / 100.0, 4),
                "ret3": _ratio(_num(c1), _num(c4)),
                "ret5": ret5,
                "ret20": ret20,
                "amount": amount,
                "volume_ratio": _num(vr1),
                "up_days_5": int(up5 or 0),
                "gap_to_high20": gap_high,
                "stage": _stage(ret20, gap_high),
                "tag": review_tag.get(code),
                "is_limit_up": (today or 0) >= _limit_pct(code) * 100,
                "hot_board": hot_meta.get("board"),
                "hot_rank": hot_meta.get("rank"),
                "hot_keyword": (keyword or {}).get("word"),
                "hot_value": (keyword or {}).get("value"),
            }
        )

    rows.sort(key=lambda item: item["ret5"], reverse=True)
    # 分两组：20 日已经涨超 45%、或从 20 日高点回落超 8% 的，只作参照（空间走得差不多了），
    # 不混进观察名单——否则前排永远被「5 日涨 60%」的票占满，看着热闹但没法跟。
    leaders = [
        row
        for row in rows
        if (row["ret20"] or 0) >= 0.45 or (row["gap_to_high20"] or 0) < -0.08
    ]
    watch = [row for row in rows if row not in leaders and row["ret5"] >= MIN_WATCH_RET5]
    picked = watch[: max(1, int(top))]
    picked_leaders = leaders[: max(1, int(top))]
    spark_bars = _load_spark_bars(
        [row["code"] for row in picked + picked_leaders], as_of, db_path
    )

    def _round(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            **row,
            "ret3": None if row["ret3"] is None else round(row["ret3"], 4),
            "ret5": round(row["ret5"], 4),
            "ret20": None if row["ret20"] is None else round(row["ret20"], 4),
            "gap_to_high20": None
            if row["gap_to_high20"] is None
            else round(row["gap_to_high20"], 4),
            "spark_bars": spark_bars.get(row["code"], []),
        }

    return {
        "schema": SCHEMA,
        "as_of": as_of,
        "status": "ok" if (picked or picked_leaders) else "empty",
        "rows": [_round(row) for row in picked],
        "leader_rows": [_round(row) for row in picked_leaders],
        "coverage": {
            "scanned": scanned,
            "candidates": len(rows),
            "picked": len(picked),
            "leader_picked": len(picked_leaders),
            "with_hot_tag": sum(1 for row in picked if row["hot_board"]),
            "with_limit_up": sum(1 for row in picked if row["is_limit_up"]),
        },
        "limitations": limitations,
    }


def save_strong_watch(as_of: str, payload: Dict[str, Any]) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(as_of)
    payload = {**payload, "generated_at": payload.get("generated_at") or _now()}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_strong_watch(as_of: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(as_of)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def latest_strong_watch(as_of: str, *, max_age_days: int = 7) -> Optional[Dict[str, Any]]:
    """当日没有就退到最近一份（并保留它自己的 ``as_of``，不假装是今天的）。"""
    payload = load_strong_watch(as_of)
    if payload:
        return payload
    if not CACHE_DIR.is_dir():
        return None
    candidates = sorted(CACHE_DIR.glob("strong_*.json"), reverse=True)
    for path in candidates[: max(1, max_age_days)]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        payload["stale"] = True
        return payload
    return None


def _now() -> str:
    from datetime import datetime

    return datetime.now().isoformat(timespec="seconds")


def env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 50) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, value))


def summarize_codes(payload: Dict[str, Any], limit: int = 6) -> str:
    """给日志/调试用的一行摘要。"""
    rows: Iterable[Dict[str, Any]] = payload.get("rows") or []
    picked = [f"{row['code']}{row['name']}({row['ret5'] * 100:.1f}%)" for row in list(rows)[:limit]]
    return " / ".join(picked)
