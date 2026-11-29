#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按《单票卡规格 v0.1》L0 层跑一遍全市场，只出可读的前若干只。

背景（用户 2026-11-29）：五千只股票全量列出来没法看，需要先剔除再排序：
「北交的不要，ST 的不要，得分差的就不显示」。

只做 **L0 短期卡**（技术观察）。L1 财务卡 / L2 多源合成卡按《单票卡规格》仍须人工判，
这里只把本地已有的 L1 输入项（单季营收/净利同比、ROE、毛利率、连季方向、报告期、公告日）
附在卡上供人看，不自动给 L1 状态。

口径：

- 14 背景窗：20 个交易日收益 + 相对全市场等权的超额；
- 16 量比：当日成交额 ÷ 前 5 个交易日均额；
- 17 均线：收盘 vs MA5 / MA20 / MA60，只判结构，不当买点；
- 18 区间：250 日高低区间分位，区分「刚突破」和「高位追」；
- 趋势标签 `l0_observe_v01`：20 日超额 > 0 且 收盘 > MA20 → 趋势观察，否则不入选。

行业口径：本地 `data/cache/reference/tushare_stock_basic_list.csv`（Tushare stock_basic
快照，110 个细分行业，覆盖股票池 99.5%），不联网。行业内超额 = 个股 20 日收益 −
同行业个股 20 日收益中位数，只做阅读字段，**不进排序分数**（权重未经样本验证）。

价格口径（重要）：

本地 `close_adj` 只更新到 2026-11-23，最后 4 个交易日为空。这里用「最后一日的
`close_adj / close` 比例」把最近几天外推成连续复权序列，避免复权与未复权混用；
同时用未复权收盘价另算一份 20 日收益，两者相差 > 2pp 时标 `dividend_in_window`
（说明窗口内发生过除权/送转，看图对不上是正常的）。

排序分数 = 加权分位（20 日超额 40% + 多头结构 20% + 250 日位置 20% + 量能 20%），
**权重未经样本验证，只用于排序，不是胜率或买点**。

用法：
    ./.venv-linux/bin/python scripts/build_l0_cards.py --as-of 2026-11-27
    ./.venv-linux/bin/python scripts/build_l0_cards.py --top 20 --min-score 70
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.industry_profile import load_industry_map  # noqa: E402

DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
CAP_DIR = PROJECT_ROOT / "data" / "cache" / "market_cap"
OUT_DIR = PROJECT_ROOT / "data" / "cache" / "single_stock_cards"
YJBB_DIR = PROJECT_ROOT / "data" / "cache" / "earnings_divergence"
L1_SIGNAL_TYPE = "earnings_surprise"
QUARTER_MONTHS = (3, 6, 9, 12)

MIN_BARS = 250
RET20_DAYS = 20
MA_FAST = 5
MA_MID = 20
MA_SLOW = 60
RANGE_DAYS = 250
AMOUNT_WINDOW = 5
DIVIDEND_GAP_PCT = 2.0  # 复权与未复权 20 日收益差超过 2pp，视为窗口内除权

SCORE_WEIGHTS = {
    "excess20": 0.40,
    "structure": 0.20,
    "position": 0.20,
    "volume": 0.20,
}


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)


def latest_trade_date(as_of: Optional[str]) -> str:
    conn = _connect()
    try:
        if as_of:
            row = conn.execute("select max(date) from stock_daily where date <= ?", (as_of,)).fetchone()
        else:
            row = conn.execute("select max(date) from stock_daily").fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        raise SystemExit("stock_daily 里没有可用交易日")
    return str(row[0])[:10]


def median_ret20(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """全市场 20 日收益中位数：个股等权、按复权价，避免高价股主导。"""
    values = []
    for row in rows:
        px_now, px_20d = row.get("px_now"), row.get("px_20d")
        if px_now and px_20d and px_20d > 0:
            values.append(px_now / px_20d - 1)
    if not values:
        return {"ret": 0.0, "sample": 0}
    values.sort()
    middle = len(values) // 2
    median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
    return {"ret": median, "sample": len(values)}


def load_rows(as_of: str) -> List[Dict[str, Any]]:
    """一只一行：复权口径的窗口指标 + 未复权的 20 日收益。"""
    conn = _connect()
    try:
        rows = conn.execute(
            f"""
            with w as (
              select code, date, close, close_adj, amount,
                     row_number() over (partition by code order by date desc) as rn
              from stock_daily where date <= ?
            ), adj as (
              select code, close_adj / close as ratio,
                     row_number() over (partition by code order by date desc) as rn2
              from stock_daily
              where date <= ? and close_adj is not null and close > 0
            ), j as (
              select w.*, a.ratio from w left join adj a on a.code = w.code and a.rn2 = 1
            ), p as (
              select code, rn, close, amount, ratio,
                     case when close_adj is not null then close_adj
                          else close * coalesce(ratio, 1.0) end as px
              from (
                select w.code, w.rn, w.close, w.amount, w.close_adj, j.ratio
                from w join j on j.code = w.code and j.rn = w.rn
              ) w
            )
            select code,
                   count(*) as bars,
                   max(case when rn=1 then px end) as px_now,
                   max(case when rn=1 then close end) as close_now,
                   max(case when rn=2 then close end) as close_prev,
                   max(case when rn=1 then amount end) as amount_now,
                   max(case when rn={RET20_DAYS + 1} then px end) as px_20d,
                   max(case when rn={RET20_DAYS + 1} then close end) as close_20d,
                   avg(case when rn<={MA_FAST} then px end) as ma_fast,
                   avg(case when rn<={MA_MID} then px end) as ma_mid,
                   avg(case when rn<={MA_SLOW} then px end) as ma_slow,
                   max(case when rn<={RANGE_DAYS} then px end) as high_range,
                   min(case when rn<={RANGE_DAYS} then px end) as low_range,
                   avg(case when rn<={AMOUNT_WINDOW} then amount end) as amount_avg5,
                   avg(case when rn<={RET20_DAYS} then amount end) as amount_avg20
            from p
            group by code
            """,
            (as_of, as_of),
        ).fetchall()
    finally:
        conn.close()
    keys = (
        "code", "bars", "px_now", "close_now", "close_prev", "amount_now", "px_20d",
        "close_20d", "ma_fast", "ma_mid", "ma_slow", "high_range", "low_range",
        "amount_avg5", "amount_avg20",
    )
    return [dict(zip(keys, row)) for row in rows]


def load_names_and_caps() -> Dict[str, Dict[str, Any]]:
    """最近一份本地市值快照：名称 / 流通市值 / 换手 / 成交额（不含行业）。"""
    files = sorted(CAP_DIR.glob("snapshot_*.json"))
    if not files:
        return {}
    payload = json.loads(files[-1].read_text(encoding="utf-8"))
    rows = payload.get("rows") or {}
    return rows if isinstance(rows, dict) else {}


def load_industries() -> Dict[str, Dict[str, str]]:
    """本地 Tushare stock_basic 快照：code → {name, industry, group}；离线、文件缺失时为空。"""
    return load_industry_map()


def _quarter_index(report_date: str) -> Optional[tuple]:
    try:
        year, month, _ = (int(part) for part in str(report_date).split("-"))
    except (TypeError, ValueError):
        return None
    if month not in QUARTER_MONTHS:
        return None
    return (year, month)


def quarter_streak(series: List[Dict[str, Any]], key: str = "net_profit_yoy") -> Dict[str, Any]:
    """指标 03：相邻季连续改善/恶化季数。

    按《单票卡规格》口径：对相邻季 `g_q` 的增/减连续计数，相等记稳定（计数归零），
    缺值或季报断档即停止，不跨缺口累计。
    """
    pairs: List[float] = []
    previous_index: Optional[tuple] = None
    for item in series or []:
        value = item.get(key)
        index = _quarter_index(item.get("report_date")) if item.get("report_date") else None
        if value is None or index is None:
            break
        if previous_index is not None:
            step = (index[0] - previous_index[0]) * 12 + (index[1] - previous_index[1])
            if step != -3:
                break
        pairs.append(float(value))
        previous_index = index
    if len(pairs) < 2:
        return {"direction": "未知", "quarters": 0, "latest": pairs[0] if pairs else None}
    direction = "稳定"
    count = 0
    for current, previous in zip(pairs, pairs[1:]):
        if current > previous:
            step_direction = "改善"
        elif current < previous:
            step_direction = "恶化"
        else:
            break
        if direction in ("稳定", step_direction):
            direction = step_direction
            count += 1
            continue
        break
    if count == 0:
        return {"direction": "稳定", "quarters": 0, "latest": pairs[0]}
    return {"direction": direction, "quarters": count, "latest": pairs[0]}


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "")
    if not text or text.lower() in ("nan", "none", "-", "--"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_date(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-":
        return text[:10].replace("/", "-")
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return None


def _is_a_share(code: str) -> bool:
    """只保留 A 股代码段；yjbb 文件里混有新三板（83/87/43/40 开头）。"""
    return code[:2] in ("60", "68", "00", "30", "90", "92")


YJBB_METRICS = (
    ("revenue_yoy", "营业总收入-同比增长"),
    ("net_profit_yoy", "净利润-同比增长"),
    ("roe", "净资产收益率"),
    ("gross_margin", "销售毛利率"),
)


def load_quarterly_reports() -> Dict[str, List[Dict[str, Any]]]:
    """code → 按报告期倒序的季报指标，来自本地 `data/cache/earnings_divergence/yjbb_<报告期>.csv`。

    这是东财 `stock_yjbb_em` 的原始落盘结果，离线可读；只取数值指标与公告日，
    不重算、不外推。报告期数量取决于已缓存的文件个数。
    """
    out: Dict[str, List[Dict[str, Any]]] = {}
    for path in sorted(YJBB_DIR.glob("yjbb_*.csv")):
        period = path.stem.split("_", 1)[-1]
        if len(period) != 8 or not period.isdigit():
            continue
        report_date = f"{period[:4]}-{period[4:6]}-{period[6:8]}"
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for raw in csv.DictReader(handle):
                    code = str(raw.get("股票代码") or "").strip().zfill(6)
                    if not _is_a_share(code):
                        continue
                    item: Dict[str, Any] = {"report_date": report_date}
                    for key, column in YJBB_METRICS:
                        item[key] = _to_float(raw.get(column))
                    item["announce_date"] = _to_date(raw.get("最新公告日期"))
                    if item["net_profit_yoy"] is None and item["revenue_yoy"] is None:
                        continue
                    out.setdefault(code, []).append(item)
        except (OSError, csv.Error):
            continue
    for series in out.values():
        series.sort(key=lambda item: item["report_date"], reverse=True)
    return out


def load_snapshot_l1() -> Dict[str, Dict[str, Any]]:
    """业绩快照兜底：季报 CSV 没覆盖的票，用 `signal_fundamental_snapshot` 最新一条。"""
    conn = _connect()
    try:
        rows = conn.execute(
            "select code, snapshot_date, bundle_payload from signal_fundamental_snapshot "
            "where signal_type = ? order by snapshot_date asc",
            (L1_SIGNAL_TYPE,),
        ).fetchall()
    finally:
        conn.close()
    out: Dict[str, Dict[str, Any]] = {}
    for code, _snapshot_date, payload in rows:
        try:
            bundle = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if not isinstance(bundle, dict):
            continue
        growth = bundle.get("growth") or {}
        earnings = bundle.get("earnings") or {}
        report = earnings.get("financial_report") or {}
        series = growth.get("quarterly_series") or []
        out[str(code)] = {
            "report_date": report.get("report_date"),
            "announce_date": earnings.get("report_announcement_date"),
            "revenue_yoy": growth.get("revenue_yoy"),
            "net_profit_yoy": growth.get("net_profit_yoy"),
            "roe": growth.get("roe"),
            "gross_margin": growth.get("gross_margin"),
            "series": series,
        }
    return out


def load_l1_inputs() -> Dict[str, Dict[str, Any]]:
    """code → L1 财务输入项：季报 CSV 优先（新），业绩快照兜底（旧）。"""
    quarterly = load_quarterly_reports()
    snapshot = load_snapshot_l1()
    out: Dict[str, Dict[str, Any]] = {}
    for code in set(quarterly) | set(snapshot):
        series = quarterly.get(code) or []
        if series:
            latest = series[0]
            source = "yjbb"
        else:
            fallback = snapshot.get(code) or {}
            series = fallback.get("series") or []
            latest = fallback
            source = "snapshot"
        if not latest:
            continue
        streak = quarter_streak(series) if series else {"direction": "未知", "quarters": 0, "latest": None}
        out[code] = {
            "report_date": latest.get("report_date"),
            "announce_date": latest.get("announce_date"),
            "revenue_yoy": latest.get("revenue_yoy"),
            "net_profit_yoy": latest.get("net_profit_yoy"),
            "roe": latest.get("roe"),
            "gross_margin": latest.get("gross_margin"),
            "profit_streak": streak,
            "source": source,
        }
    return out


def industry_stats(ret20_by_code: Dict[str, float], industries: Dict[str, Dict[str, str]]) -> Dict[str, Dict[str, float]]:
    """行业 → {median_ret20, peers}；只用本次可打分的票，行业样本不足 3 只不出。"""
    buckets: Dict[str, List[float]] = {}
    for code, ret20 in ret20_by_code.items():
        industry = str((industries.get(code) or {}).get("industry") or "").strip()
        if not industry:
            continue
        buckets.setdefault(industry, []).append(ret20)
    out: Dict[str, Dict[str, float]] = {}
    for industry, values in buckets.items():
        if len(values) < 3:
            continue
        values.sort()
        middle = len(values) // 2
        median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
        out[industry] = {"median_ret20": median, "peers": len(values)}
    return out


def is_bse(code: str) -> bool:
    return code.startswith(("4", "8", "920"))


def is_st(name: str) -> bool:
    upper = (name or "").upper().replace(" ", "")
    return "ST" in upper or "退" in (name or "")


def metrics(row: Dict[str, Any], bench_ret20: float) -> Optional[Dict[str, Any]]:
    px_now, px_20d = row.get("px_now"), row.get("px_20d")
    close_now, close_20d = row.get("close_now"), row.get("close_20d")
    ma_mid, ma_slow = row.get("ma_mid"), row.get("ma_slow")
    high, low = row.get("high_range"), row.get("low_range")
    if not all((px_now, px_20d, close_now, close_20d, ma_mid, ma_slow, high, low)):
        return None
    ret20 = px_now / px_20d - 1
    raw_ret20 = close_now / close_20d - 1
    ma_fast = row.get("ma_fast") or ma_mid
    structure = sum((
        1.0 if px_now > ma_fast else 0.0,
        1.0 if ma_fast > ma_mid else 0.0,
        1.0 if ma_mid > ma_slow else 0.0,
        1.0 if px_now > ma_slow else 0.0,
    )) / 4
    amount_avg5 = float(row.get("amount_avg5") or 0.0)
    volume_ratio = (float(row.get("amount_now") or 0.0) / amount_avg5) if amount_avg5 else 0.0
    prev = row.get("close_prev")
    pct_today = (close_now / prev - 1) if prev else None
    return {
        "ret20": ret20,
        "raw_ret20": raw_ret20,
        "excess20": ret20 - bench_ret20,
        "structure": structure,
        "position": (px_now - low) / (high - low) if high > low else 0.0,
        "volume_ratio": volume_ratio,
        "pct_today": pct_today,
        "high_gap": px_now / high - 1,
        "dividend_in_window": abs(ret20 - raw_ret20) * 100 >= DIVIDEND_GAP_PCT,
    }


def percentile(values: List[float]) -> List[float]:
    """一组数映射到 0~1 的分位（并列取平均位次）。"""
    if not values:
        return []
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        share = (index + end) / 2 / max(1, len(values) - 1)
        for pos in range(index, end + 1):
            ranks[order[pos]] = share
        index = end + 1
    return ranks


def score(rows: List[Dict[str, Any]]) -> None:
    excess_rank = percentile([row["excess20"] for row in rows])
    volume_rank = percentile([row["volume_ratio"] for row in rows])
    for row, excess_pct, volume_pct in zip(rows, excess_rank, volume_rank):
        position = row["position"]
        position_score = min(1.0, position / 0.9) * (0.7 if position >= 0.97 else 1.0)
        row["score"] = round(100 * (
            SCORE_WEIGHTS["excess20"] * excess_pct
            + SCORE_WEIGHTS["structure"] * row["structure"]
            + SCORE_WEIGHTS["position"] * position_score
            + SCORE_WEIGHTS["volume"] * volume_pct
        ), 1)


def build(as_of: Optional[str], *, top: int, min_score: float, min_amount_wan: float,
          include_bse: bool, include_st: bool) -> Dict[str, Any]:
    trade_date = latest_trade_date(as_of)
    caps = load_names_and_caps()
    industries = load_industries()
    l1_map = load_l1_inputs()
    raw_rows = load_rows(trade_date)
    bench = median_ret20(raw_rows)

    stats = {
        "universe": 0, "excluded_bse": 0, "excluded_st": 0,
        "excluded_short_history": 0, "excluded_low_amount": 0,
        "excluded_no_name": 0, "scored": 0, "watch": 0, "dividend_flagged": 0,
        "industry_covered": 0, "l1_covered": 0,
    }
    candidates: List[Dict[str, Any]] = []

    for row in raw_rows:
        code = str(row["code"])
        cap = caps.get(code) or {}
        name = str(cap.get("name") or "")
        stats["universe"] += 1
        if (industries.get(code) or {}).get("industry"):
            stats["industry_covered"] += 1
        if not include_bse and is_bse(code):
            stats["excluded_bse"] += 1
            continue
        if not include_st and is_st(name):
            stats["excluded_st"] += 1
            continue
        if (row.get("bars") or 0) < MIN_BARS:
            stats["excluded_short_history"] += 1
            continue
        amount_avg20 = float(row.get("amount_avg20") or 0.0)
        if amount_avg20 < min_amount_wan * 1e4:
            stats["excluded_low_amount"] += 1
            continue
        if not name:
            stats["excluded_no_name"] += 1
            continue

        item = metrics(row, bench["ret"])
        if not item:
            continue
        stats["scored"] += 1
        if code in l1_map:
            stats["l1_covered"] += 1
        if not (item["excess20"] > 0 and float(row["px_now"]) > float(row["ma_mid"])):
            continue
        stats["watch"] += 1
        if item["dividend_in_window"]:
            stats["dividend_flagged"] += 1
        candidates.append({
            "code": code,
            "name": name,
            "pct_today": None if item["pct_today"] is None else round(item["pct_today"] * 100, 2),
            "ret20_pct": round(item["ret20"] * 100, 2),
            "excess20_pct": round(item["excess20"] * 100, 2),
            "volume_ratio": round(item["volume_ratio"], 2),
            "range_position": round(item["position"], 3),
            "high_gap_pct": round(item["high_gap"] * 100, 1),
            "amount_yi": round(float(row.get("amount_now") or 0.0) / 1e8, 2),
            "amount_avg20_yi": round(amount_avg20 / 1e8, 2),
            "float_mv_yi": cap.get("nmc_yi"),
            "turnover_pct": cap.get("turnover_pct"),
            "dividend_in_window": item["dividend_in_window"],
            "_ret20": item["ret20"],
            "excess20": item["excess20"],
            "structure": item["structure"],
            "position": item["position"],
        })

    industry_table = industry_stats(
        {str(item["code"]): float(item["_ret20"]) for item in candidates}, industries
    )
    for item in candidates:
        profile = industries.get(str(item["code"])) or {}
        industry = str(profile.get("industry") or "").strip()
        item["industry"] = industry or None
        industry_row = industry_table.get(industry)
        if industry_row:
            item["industry_ret20_pct"] = round(industry_row["median_ret20"] * 100, 2)
            item["industry_excess_pct"] = round((item["_ret20"] - industry_row["median_ret20"]) * 100, 2)
            item["industry_peers"] = int(industry_row["peers"])
        else:
            item["industry_ret20_pct"] = None
            item["industry_excess_pct"] = None
            item["industry_peers"] = None

    score(candidates)
    for item in candidates:
        for key in ("excess20", "structure", "position", "_ret20"):
            item.pop(key, None)
    candidates.sort(key=lambda item: -item["score"])
    picked = [item for item in candidates if item["score"] >= min_score][: max(1, top)]
    for item in picked:
        item["l1"] = l1_map.get(item["code"])

    return {
        "schema": 1,
        "layer": "L0",
        "as_of": trade_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "benchmark": {
            "source": "全市场个股 20 日收益中位数（复权价、个股等权）",
            "ret20_pct": round(bench["ret"] * 100, 2),
            "days": RET20_DAYS,
            "sample": bench["sample"],
        },
        "filters": {
            "exclude_bse": not include_bse,
            "exclude_st": not include_st,
            "min_bars": MIN_BARS,
            "min_amount_wan": min_amount_wan,
            "min_score": min_score,
            "note": "本地行情库不含北交所代码；过滤项保留以便将来库内出现时生效",
        },
        "score_rule": (
            "20 日超额 40%（分位）+ 多头结构 20% + 250 日区间位置 20% + 量能 20%（分位）；"
            "权重未经样本验证，只用于排序，不是胜率"
        ),
        "industry": {
            "source": "本地 data/cache/reference/tushare_stock_basic_list.csv（Tushare stock_basic 快照）",
            "rule": "行业内超额 = 个股 20 日收益 − 同行业个股 20 日收益中位数（行业样本 ≥3 只才出）；只作阅读，不进分数",
        },
        "l1": {
            "source": (
                "本地 data/cache/earnings_divergence/yjbb_<报告期>.csv（东财 stock_yjbb_em 落盘）优先，"
                f"缺失时用 signal_fundamental_snapshot（signal_type={L1_SIGNAL_TYPE}）兑底"
            ),
            "rule": "只附原始输入项与指标 03「盈利连季改善/恶化」机械计数；L1 财务卡状态仍按《单票卡规格》§5 人工判",
        },
        "stats": stats,
        "rows": picked,
        "limitations": [
            (
                "只做 L0 技术观察；L1 只附原始输入项，L2 多源合成与三种资格仍须按"
                "《单票卡规格》§5/§6 人工判"
            ),
            (
                "复权价最近 4 个交易日为空，用最后一日的 close_adj/close 比例外推；"
                "若这几天内发生除权会偏差，此时窗口内除权可由 dividend_in_window 识别"
            ),
            "行业内超额取同行业本地可打分个股的中位数，行业样本 <3 只时不计算",
            (
                "行业分类用当期 `stock_basic` 成分等权中位数，不是 PIT 行业指数，"
                "不能充当《单票卡规格》指标 15 的正式判据"
            ),
            (
                "L1 财务输入已缓存的季报报告期个数决定；未披露当期报告的票用上一期，"
                "公告日缺失时留空，不推断"
            ),
            "仓位、买卖点、事件交易资格均不在本脚本输出范围",
        ],
    }


def _fmt(value: Optional[float], pattern: str = ".1f", suffix: str = "") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):{pattern}}{suffix}"
    except (TypeError, ValueError):
        return "—"


def render_markdown(payload: Dict[str, Any]) -> str:
    stats = payload["stats"]
    lines = [
        f"# L0 单票卡（{payload['as_of']}）",
        "",
        f"> 只出 L0 技术观察层。基准：{payload['benchmark']['source']}，"
        f"近 {payload['benchmark']['days']} 个交易日 {payload['benchmark']['ret20_pct']:+.2f}%。",
        f"> 全库 {stats['universe']} 只（有行业分类 {stats['industry_covered']} 只）→ 剔除 ST {stats['excluded_st']}、"
        f"历史不足 {stats['excluded_short_history']}、20 日均额不足 {stats['excluded_low_amount']}"
        f"（北交所 {stats['excluded_bse']}，本地库本身不含）→ 可打分 {stats['scored']} 只"
        f"（有 L1 财务输入 {stats['l1_covered']} 只）→ 趋势观察 {stats['watch']} 只 → "
        f"按分数取 {len(payload['rows'])} 只（窗口内含除权 {stats['dividend_flagged']} 只）。",
        "",
        "## 1. L0 技术卡",
        "",
        "| # | 代码 | 名称 | 行业 | 分数 | 今日 | 20日超额 | 行业内超额 | 量比 | 250日位置 | 距250日高 | 换手 | 成交额(亿) |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for index, row in enumerate(payload["rows"], 1):
        flag = "⚠️" if row.get("dividend_in_window") else ""
        lines.append(
            f"| {index} | {row['code']} | {row['name']}{flag} | {row.get('industry') or '—'} | "
            f"{row['score']:.1f} | {_fmt(row.get('pct_today'), '+.2f', '%')} | "
            f"{row['excess20_pct']:+.1f}pp | {_fmt(row.get('industry_excess_pct'), '+.1f', 'pp')} | "
            f"{row['volume_ratio']:.2f} | {row['range_position']:.2f} | "
            f"{_fmt(row.get('high_gap_pct'), '+.1f', '%')} | "
            f"{_fmt(row.get('turnover_pct'), '.1f', '%')} | {row['amount_yi']:.2f} |"
        )
    lines += [
        "",
        f"口径：{payload['score_rule']}。",
        "⚠️ = 窗口内发生过除权/送转（复权与未复权 20 日收益相差 ≥2pp），看图对不上是正常的。",
        f"行业内超额：{payload['industry']['rule']}",
        "",
        "## 2. L1 财务输入（人工判向用，不给状态）",
        "",
        "| # | 代码 | 名称 | 报告期 | 公告日 | 营收同比 | 净利同比 | ROE | 毛利率 | 净利同比连季 |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for index, row in enumerate(payload["rows"], 1):
        l1 = row.get("l1") or {}
        streak = l1.get("profit_streak") or {}
        direction = streak.get("direction") or "未知"
        quarters = streak.get("quarters") or 0
        streak_text = f"{direction} {quarters} 季" if quarters else direction
        lines.append(
            f"| {index} | {row['code']} | {row['name']} | {l1.get('report_date') or '—'} | "
            f"{l1.get('announce_date') or '—'} | {_fmt(l1.get('revenue_yoy'), '+.1f', '%')} | "
            f"{_fmt(l1.get('net_profit_yoy'), '+.1f', '%')} | {_fmt(l1.get('roe'), '.1f')} | "
            f"{_fmt(l1.get('gross_margin'), '.1f', '%')} | {streak_text} |"
        )
    lines += [
        "",
        f"来源：{payload['l1']['source']}。",
        f"口径：{payload['l1']['rule']}",
        "",
        "限制：",
    ]
    lines += [f"- {item}" for item in payload["limitations"]]
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="跑一遍 L0 单票卡（全市场筛选 + 排序）")
    parser.add_argument("--as-of", default=None, help="交易日 YYYY-MM-DD（默认库内最新）")
    parser.add_argument("--top", type=int, default=30, help="最多输出多少只（默认 30）")
    parser.add_argument("--min-score", type=float, default=60.0, help="低于该分不显示（默认 60）")
    parser.add_argument("--min-amount-wan", type=float, default=5000.0,
                        help="20 日均额下限，单位万元（默认 5000）")
    parser.add_argument("--include-bse", action="store_true", help="保留北交所（本地库通常没有）")
    parser.add_argument("--include-st", action="store_true", help="保留 ST / 退市整理")
    parser.add_argument("--no-write", action="store_true", help="只打印，不落盘")
    args = parser.parse_args(argv)

    payload = build(
        args.as_of,
        top=args.top,
        min_score=args.min_score,
        min_amount_wan=args.min_amount_wan,
        include_bse=args.include_bse,
        include_st=args.include_st,
    )
    text = render_markdown(payload)
    if not args.no_write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = payload["as_of"].replace("-", "")
        json_path = OUT_DIR / f"l0_{stamp}.json"
        md_path = OUT_DIR / f"l0_{stamp}.md"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        md_path.write_text(text, encoding="utf-8")
        print(f"[l0] {json_path.relative_to(PROJECT_ROOT)}")
        print(f"[l0] {md_path.relative_to(PROJECT_ROOT)}")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
