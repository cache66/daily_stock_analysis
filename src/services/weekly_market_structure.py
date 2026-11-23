# -*- coding: utf-8 -*-
"""周度市场结构：行业、风格、抱团与「路边」板块（本地日线 + daily_basic 快照）。

为什么不直接用指数：本地 `stock_daily` 里的 000300/000905/000922 与深市个股同号
（000905 厦门港务、000922 佳电股份），只有 `data_source=baostock_index_backfill`
的行才是指数，而且与个股序列口径不一致（11-16~11-20 个股中位 −12%、指数行 −0.8%）。
所以风格维度一律**用全市场个股自建篮子**（股息率 / 市值 / 板块），口径统一、不依赖外网。

数据来源：
- 个股日线：`stock_daily`（pct_chg / amount / high / low / close）；
- 行业：`shortline.base.industry_map`（tushare stock_basic 的 110 个细分行业，含白酒/银行）；
- 股息率与市值：tushare `daily_basic` 每日快照，落 CSV 缓存；取不到时红利/大小盘篮子缺失。

口径：
- 周收益 = 本周最后交易日收盘 / 上周最后交易日收盘 − 1；
- 板块周收益取**中位数**（避免个别小票拉偏）；
- 成交额占比 = 板块本周成交额 / 全市场；占比变化 = 本周占比 − 上周占比（同长度窗口）；
- 涨停/跌停按板块幅度判定（主板 10%、创业板/科创 20%、ST 5%），剔除北交所与 ST。
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd

from src.services.replay_stats_service import DEFAULT_DB

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DAILY_BASIC_DIR = PROJECT_ROOT / "data" / "cache" / "daily_basic"

# 分类阈值（集中定义，避免散落魔数）
SHARE_CROWDED = 3.0            # 成交额占全市场 ≥3% = 「主战场」
SHARE_DESERTED = 1.0           # 占比 <1% 且无涨停 = 「路边」
SHARE_DELTA_ACTIVE = 0.10      # 占比周环比 +0.10pp 以上 = 「在吸金」
SHARE_DELTA_FADING = -0.10     # −0.10pp 以下 = 「在失血」
AMP_HOT_RATIO = 0.25           # 振幅前 25% = 波动大
UP_RATIO_BALANCED = (0.35, 0.65)
FLAT_RET = 0.025               # |周涨跌| <2.5% = 「几乎不动」
LIMIT_TOLERANCE = 0.3          # 涨跌停判定容差（百分点）
DIVIDEND_YIELD_MIN = 3.0
DIVIDEND_MV_MIN = 500_000.0    # tushare total_mv 单位万元 → 50 亿
LARGE_CAP_TOP = 300
SMALL_CAP_BOTTOM_RATIO = 0.4
TOP_N = 15
RATE_LIMIT_WAIT = 65           # tushare 单接口 1 次/分钟

BASKET_LABELS = {
    "dividend": "红利（股息率≥3%·市值≥50亿）",
    "dividend_proxy": "红利代理（银行+煤电油+路桥港铁+保险）",
    "large_cap": "大盘（市值前 300）",
    "small_cap": "小盘（市值后 40%）",
    "main_board": "主板",
    "gem": "创业板",
    "star": "科创板",
}

# 红利代理行业：中证红利成分主要落在这几块，daily_basic 取不到时用它保证「红利」
# 这一栏始终有数（口径差异在文字里写清楚，不假装是股息率加权指数）。
DIVIDEND_PROXY_INDUSTRIES = (
    "银行", "保险", "煤炭开采", "火力发电", "水力发电", "石油开采",
    "路桥", "港口", "铁路",
)

# 用户常问的重点板块：固定列出，不依赖是否进榜单
FOCUS_INDUSTRIES = (
    "白酒", "银行", "证券", "保险", "半导体", "元器件", "通信设备", "软件服务",
    "电气设备", "汽车配件", "化学制药", "医疗保健", "煤炭开采", "火力发电",
    "水力发电", "石油开采", "黄金", "普钢", "水泥", "港口",
)


def _is_bse(code: str) -> bool:
    return str(code).startswith(("4", "8", "920"))


def _is_st(name: str) -> bool:
    text = str(name or "").upper()
    return "ST" in text or "退" in text


def _limit_pct(code: str, name: str = "") -> float:
    if _is_st(name):
        return 5.0
    text = str(code)
    if text.startswith(("30", "68")):
        return 20.0
    if _is_bse(text):
        return 30.0
    return 10.0


def load_daily_basic(
    as_of: str,
    *,
    cache_dir: Path = DAILY_BASIC_DIR,
    allow_fetch: bool = True,
    wait_seconds: float = RATE_LIMIT_WAIT,
) -> pd.DataFrame:
    """股息率 + 总市值快照（columns: code, dv_ttm, total_mv）。

    缓存优先；当天缺失且允许联网时拉一次；命中频率限制等一次再试；仍失败则回落到
    最近一份更早的缓存（加 `stale=True` 列），都没有就返回空表（红利/大小盘篮子缺失）。
    """
    day = as_of.replace("-", "")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"daily_basic_{day}.csv"
    if path.is_file():
        return _read_basic(path)
    if allow_fetch:
        for attempt in range(2):
            try:
                frame = _fetch_daily_basic(day)
                if not frame.empty:
                    frame.to_csv(path, index=False)
                    return frame
                break
            except Exception as exc:  # noqa: BLE001 - 快照失败不应让周总结失败
                message = str(exc)
                limited = "频率超限" in message or "每分钟" in message or "每小时" in message
                per_minute = limited and "小时" not in message
                logger.warning("[周结构] daily_basic 失败（第 %s 次）：%s", attempt + 1, message[:120])
                if per_minute and attempt == 0 and wait_seconds > 0:
                    time.sleep(wait_seconds)
                    continue
                break
    candidates = sorted(cache_dir.glob("daily_basic_*.csv"))
    if candidates:
        logger.warning("[周结构] 使用过期 daily_basic 快照：%s", candidates[-1].name)
        frame = _read_basic(candidates[-1])
        frame["stale"] = True
        return frame
    return pd.DataFrame(columns=["code", "dv_ttm", "total_mv"])


def _read_basic(path: Path) -> pd.DataFrame:
    try:
        frame = pd.read_csv(path, dtype={"code": str})
    except Exception:  # noqa: BLE001 - 损坏缓存按空处理
        return pd.DataFrame(columns=["code", "dv_ttm", "total_mv"])
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    return frame


def _fetch_daily_basic(day: str) -> pd.DataFrame:
    import os

    token = os.getenv("TUSHARE_TOKEN")
    if not token:
        return pd.DataFrame(columns=["code", "dv_ttm", "total_mv"])
    import tushare as ts

    ts.set_token(token)
    api = ts.pro_api()
    raw = api.query("daily_basic", trade_date=day, fields="ts_code,dv_ttm,total_mv")
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["code", "dv_ttm", "total_mv"])
    return pd.DataFrame(
        {
            "code": raw["ts_code"].astype(str).str.split(".").str[0].str.zfill(6),
            "dv_ttm": pd.to_numeric(raw["dv_ttm"], errors="coerce"),
            "total_mv": pd.to_numeric(raw["total_mv"], errors="coerce"),
        }
    )


def _trade_dates(db_path: Path, as_of: str, count: int) -> List[str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (as_of, count),
        ).fetchall()
    finally:
        con.close()
    return [str(row[0])[:10] for row in reversed(rows)]


def _load_window(db_path: Path, start: str, end: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        frame = pd.read_sql(
            "SELECT code, date, close, pct_chg, amount, high, low FROM stock_daily "
            "WHERE date BETWEEN ? AND ? AND data_source NOT LIKE '%index%'",
            con,
            params=(start, end),
        )
    finally:
        con.close()
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    for column in ("close", "pct_chg", "amount", "high", "low"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    # groupby().last() 取的是行序最后一个，必须按 (code, date) 排序，否则「周收盘」会取到周中某天
    frame = frame.sort_values(["code", "date"]).reset_index(drop=True)
    frame["amp"] = (frame["high"] - frame["low"]) / frame["close"].replace(0, pd.NA)
    return frame


def _stock_week(frame: pd.DataFrame, days: Sequence[str], base_day: Optional[str]) -> pd.DataFrame:
    """每只票在给定窗口内的周收益、成交额、振幅、上涨天数占比。"""
    window = frame[frame["date"].isin(set(days))]
    if window.empty:
        return pd.DataFrame()
    agg = window.groupby("code").agg(
        amount=("amount", "sum"),
        amp=("amp", "median"),
        up_days=("pct_chg", lambda s: int((s > 0).sum())),
        days=("pct_chg", "count"),
        close_end=("close", "last"),
    )
    base = frame[frame["date"] == base_day].set_index("code")["close"] if base_day else pd.Series(dtype=float)
    agg["prev_close"] = base.reindex(agg.index)
    agg["week_ret"] = agg["close_end"] / agg["prev_close"] - 1.0
    agg.loc[agg["prev_close"].isna() | (agg["prev_close"] <= 0), "week_ret"] = pd.NA
    agg["up_ratio"] = agg["up_days"] / agg["days"].replace(0, pd.NA)
    return agg


def _baskets(
    stock: pd.DataFrame,
    prev_stock: pd.DataFrame,
    basic: pd.DataFrame,
    names: Dict[str, str],
) -> List[Dict[str, Any]]:
    """风格篮子：红利 / 大盘 / 小盘 / 主板 / 创业板 / 科创板（含上周对照）。"""
    if stock.empty:
        return []
    frame = stock.reset_index()
    frame = frame[
        ~frame["code"].map(_is_bse)
        & ~frame["code"].map(lambda code: _is_st(names.get(code, "")))
        & frame["week_ret"].notna()
    ]
    if frame.empty:
        return []
    merged = (
        frame.merge(basic[["code", "dv_ttm", "total_mv"]], on="code", how="left")
        if not basic.empty and {"dv_ttm", "total_mv"} <= set(basic.columns)
        else frame.assign(dv_ttm=pd.NA, total_mv=pd.NA)
    )

    definitions: Dict[str, pd.DataFrame] = {}
    dividend = merged[(merged["dv_ttm"] >= DIVIDEND_YIELD_MIN) & (merged["total_mv"] >= DIVIDEND_MV_MIN)]
    if not dividend.empty:
        definitions["dividend"] = dividend
    proxy = merged[merged["industry"].isin(DIVIDEND_PROXY_INDUSTRIES)] if "industry" in merged else None
    if proxy is not None and not proxy.empty:
        definitions["dividend_proxy"] = proxy
    by_mv = merged[merged["total_mv"].notna()].sort_values("total_mv", ascending=False)
    if len(by_mv) >= LARGE_CAP_TOP:
        definitions["large_cap"] = by_mv.head(LARGE_CAP_TOP)
        definitions["small_cap"] = by_mv.tail(max(int(len(by_mv) * SMALL_CAP_BOTTOM_RATIO), 1))
    definitions["main_board"] = merged[merged["code"].str.startswith(("60", "00"))]
    definitions["gem"] = merged[merged["code"].str.startswith("30")]
    definitions["star"] = merged[merged["code"].str.startswith("68")]

    out: List[Dict[str, Any]] = []
    for key, group in definitions.items():
        if group is None or group.empty:
            continue
        prev_values = (
            prev_stock["week_ret"].reindex(group["code"]).dropna()
            if not prev_stock.empty
            else pd.Series(dtype=float)
        )
        out.append(
            {
                "key": key,
                "label": BASKET_LABELS.get(key, key),
                "n": int(len(group)),
                "week_ret": _nan_to_none(group["week_ret"].median()),
                "prev_week_ret": _nan_to_none(prev_values.median()) if not prev_values.empty else None,
                "amount_yi": round(float(group["amount"].sum() / 1e8), 1),
                "up_ratio": _nan_to_none(float((group["week_ret"] > 0).mean())),
            }
        )
    return out


def build(
    as_of: str,
    *,
    days: int = 5,
    db_path: Path = DEFAULT_DB,
    allow_fetch: bool = True,
) -> Dict[str, Any]:
    """算出一周的行业 / 风格 / 抱团结构。"""
    dates = _trade_dates(db_path, as_of, days * 2 + 1)
    if len(dates) < days + 2:
        return {"as_of": as_of, "week": [], "empty": True}
    week = dates[-days:]
    prev = dates[-2 * days:-days]
    base_now = dates[-days - 1]
    base_prev = dates[-2 * days - 1] if len(dates) >= 2 * days + 1 else None
    frame = _load_window(db_path, dates[0], dates[-1])
    if frame.empty:
        return {"as_of": as_of, "week": week, "empty": True}

    from src.services.profile_card_service import _basic_map  # 延迟导入，避免循环依赖

    basic_map = _basic_map()
    codes = frame["code"].unique()
    names = {code: (basic_map.get(code) or {}).get("name") or "" for code in codes}
    industry_of = {code: (basic_map.get(code) or {}).get("industry") or "" for code in codes}

    stock = _stock_week(frame, week, base_now)
    prev_stock = _stock_week(frame, prev, base_prev)
    if stock.empty:
        return {"as_of": as_of, "week": week, "empty": True}
    stock["industry"] = [industry_of.get(code, "") for code in stock.index]
    stock["name"] = [names.get(code, "") for code in stock.index]
    stock = stock[stock["industry"].astype(bool)]
    if prev_stock is not None and not prev_stock.empty:
        prev_stock["industry"] = [industry_of.get(code, "") for code in prev_stock.index]

    week_rows = frame[frame["date"].isin(set(week))]
    prev_rows = frame[frame["date"].isin(set(prev))]
    total_amount = float(week_rows["amount"].sum() or 0.0)
    prev_amount_total = float(prev_rows["amount"].sum() or 0.0)

    limits = week_rows.assign(
        limit_pct=[_limit_pct(code, names.get(code, "")) for code in week_rows["code"]]
    )
    limits = limits[
        ~limits["code"].map(_is_bse) & ~limits["code"].map(lambda c: _is_st(names.get(c, "")))
    ]
    up_hits = limits[limits["pct_chg"] >= limits["limit_pct"] - LIMIT_TOLERANCE].groupby("code").size()
    down_hits = limits[limits["pct_chg"] <= -(limits["limit_pct"] - LIMIT_TOLERANCE)].groupby("code").size()

    rows: List[Dict[str, Any]] = []
    for industry, group in stock.groupby("industry"):
        amount = float(group["amount"].sum() or 0.0)
        prev_amount = float(prev_rows[prev_rows["code"].isin(group.index)]["amount"].sum() or 0.0)
        share = amount / total_amount * 100.0 if total_amount else 0.0
        prev_share = prev_amount / prev_amount_total * 100.0 if prev_amount_total else 0.0
        prev_ret = (
            _nan_to_none(prev_stock["week_ret"].reindex(group.index).median())
            if prev_stock is not None and not prev_stock.empty
            else None
        )
        rows.append(
            {
                "industry": industry,
                "n": int(len(group)),
                "week_ret": _nan_to_none(group["week_ret"].median()),
                "prev_week_ret": prev_ret,
                "amount_yi": round(amount / 1e8, 2),
                "share": round(share, 2),
                "prev_share": round(prev_share, 2),
                "share_delta": round(share - prev_share, 2),
                "up_ratio": _nan_to_none(float((group["week_ret"] > 0).mean())),
                "amp": _nan_to_none(group["amp"].median()),
                "limit_up": int(up_hits.reindex(group.index).fillna(0).sum()),
                "limit_down": int(down_hits.reindex(group.index).fillna(0).sum()),
            }
        )
    rows.sort(key=lambda row: -(row["week_ret"] if row["week_ret"] is not None else -9))

    universe_median = float(stock["week_ret"].median())
    amp_cut = _quantile([row["amp"] for row in rows if row["amp"] is not None], 1 - AMP_HOT_RATIO)
    for row in rows:
        row["tags"] = _classify(row, universe_median, amp_cut)

    basic = load_daily_basic(as_of, allow_fetch=allow_fetch)
    return {
        "as_of": as_of,
        "week": week,
        "prev_week": prev,
        "universe": {
            "stocks": int(len(stock)),
            "median_ret": round(universe_median * 100, 2),
            "up_ratio": _nan_to_none(float((stock["week_ret"] > 0).mean())),
            "amount_yi": round(total_amount / 1e8, 1),
            "prev_amount_yi": round(prev_amount_total / 1e8, 1),
            "limit_up": int(up_hits.sum()),
            "limit_down": int(down_hits.sum()),
        },
        "baskets": _baskets(stock, prev_stock, basic, names),
        "sectors": rows,
        "focus": [row for row in rows if row["industry"] in FOCUS_INDUSTRIES],
        "crowding": _crowding(stock, total_amount),
        "dividend_source": (
            "missing" if basic.empty else ("stale" if "stale" in basic.columns else "ok")
        ),
    }


def _classify(row: Dict[str, Any], universe_median: float, amp_cut: Optional[float]) -> List[str]:
    """板块标签：抱团 / 吸金未涨 / 缩量走强 / 失血 / 路边 / 博弈中。"""
    tags: List[str] = []
    ret = row.get("week_ret")
    if ret is None:
        return tags
    share = row.get("share") or 0.0
    delta = row.get("share_delta") or 0.0
    up_ratio = row.get("up_ratio")
    amp = row.get("amp")
    limit_up = row.get("limit_up") or 0

    strong = ret > universe_median and ret > 0
    weak = ret <= universe_median and ret < 0
    if share >= SHARE_CROWDED and delta >= SHARE_DELTA_ACTIVE and strong and limit_up >= 2:
        tags.append("抱团")
    elif delta >= SHARE_DELTA_ACTIVE and not strong:
        tags.append("抱团未涨" if limit_up >= 2 else "吸金未涨")
    elif delta <= SHARE_DELTA_FADING and strong:
        tags.append("缩量走强")
    elif delta <= SHARE_DELTA_FADING and weak:
        tags.append("失血")
    if (
        share < SHARE_DESERTED
        and limit_up == 0
        and delta < SHARE_DELTA_ACTIVE
        and abs(ret) < FLAT_RET
        and (up_ratio is None or 0.25 <= up_ratio <= 0.75)
    ):
        tags.append("路边")
    if (
        amp_cut is not None
        and amp is not None
        and amp >= amp_cut
        and limit_up >= 3
        and (row.get("limit_down") or 0) >= 3
        and share >= SHARE_DESERTED
    ):
        tags.append("博弈中")
    return tags


def _crowding(stock: pd.DataFrame, total_amount: float) -> Dict[str, Any]:
    """抱团度：成交额集中度、龙头个股、板块集中度。"""
    if stock.empty or not total_amount:
        return {}
    top20 = stock.sort_values("amount", ascending=False).head(20)
    by_industry = (
        stock.groupby("industry")["amount"].sum().sort_values(ascending=False) / total_amount * 100.0
    )
    return {
        "cr20": round(float(top20["amount"].sum()) / total_amount * 100.0, 1),
        "hhi": round(float(((by_industry / 100.0) ** 2).sum()) * 10000, 1),
        "top_industries": [
            {"industry": key, "share": round(float(value), 2)} for key, value in by_industry.head(10).items()
        ],
        "leaders": [
            {
                "code": str(code),
                "name": str(row.get("name") or ""),
                "industry": str(row.get("industry") or ""),
                "amount_yi": round(float(row["amount"]) / 1e8, 1),
                "week_ret": _nan_to_none(row.get("week_ret")),
            }
            for code, row in top20.iterrows()
        ],
    }


def _quantile(values: Sequence[float], q: float) -> Optional[float]:
    clean = sorted(v for v in values if v is not None)
    if not clean:
        return None
    if not 0 <= q <= 1:
        return clean[-1]
    pos = (len(clean) - 1) * q
    low = int(pos)
    high = min(low + 1, len(clean) - 1)
    return clean[low] + (clean[high] - clean[low]) * (pos - low)


def _nan_to_none(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def summarize(payload: Dict[str, Any], *, top_n: int = TOP_N) -> Dict[str, Any]:
    """挑出要看的榜单：强/弱、成交额、标签分组、重点板块。"""
    sectors = [row for row in payload.get("sectors") or [] if row.get("week_ret") is not None]
    if not sectors:
        return {}
    by_ret = sorted(sectors, key=lambda row: -row["week_ret"])
    by_share = sorted(sectors, key=lambda row: -row["share"])
    tag_map: Dict[str, List[Dict[str, Any]]] = {}
    for row in sectors:
        for tag in row.get("tags") or []:
            tag_map.setdefault(tag, []).append(row)
    for tag, rows in tag_map.items():
        tag_map[tag] = sorted(rows, key=lambda row: -row["share"])[:top_n]
    return {
        "leaders": by_ret[:top_n],
        "laggards": list(reversed(by_ret[-top_n:])),
        "by_amount": by_share[:top_n],
        "tags": tag_map,
        "focus": sorted(payload.get("focus") or [], key=lambda row: -row["share"]),
    }


TAG_TITLES = {
    "抱团": "资金抱团（占比 ≥3% 且在升 + 价格强于中位 + 涨停 ≥2）",
    "抱团未涨": "钱在里面反复做、价格还没起来（抱团未散，半导体/元件这种）",
    "吸金未涨": "钱在进但价格没跟（占比升、价格弱：低吸或承接）",
    "缩量走强": "缩量走强（占比降、价格强：接力或惜售）",
    "失血": "失血（占比降 + 价格跌）",
    "路边": "路边（占比 <1%、无涨停、几乎不动）",
    "博弈中": "还有资金博弈（振幅大 + 涨跌家数胶着）",
}

BAR_WIDTH = 24


def render_markdown(
    payload: Dict[str, Any],
    *,
    title: str = "市场结构",
    level: int = 2,
    with_tags: bool = True,
) -> str:
    """纯文本结构图：方块字符条形图 + 表格，任何编辑器都能读。"""
    summary = summarize(payload)
    week = payload.get("week") or []
    if not summary:
        return f"{'#' * level} {title}\n\n本周没有可用的结构数据。\n"
    universe = payload.get("universe") or {}
    lines = [f"{'#' * level} {title}（{week[0]} ~ {week[-1]}）", ""]
    lines.append(
        "全市场 {n} 只：周涨跌幅中位 {mid}，上涨占比 {up}，本周成交额 {amt} 亿（上周 {pamt} 亿），"
        "涨停 {lu} 家 / 跌停 {ld} 家。".format(
            n=universe.get("stocks"),
            mid=_pct_text(universe.get("median_ret")),
            up=_ratio_text(universe.get("up_ratio")),
            amt=universe.get("amount_yi"),
            pamt=universe.get("prev_amount_yi"),
            lu=universe.get("limit_up"),
            ld=universe.get("limit_down"),
        )
    )
    lines.append("")
    lines.append(
        "口径：行业 = tushare 110 个细分行业（与东财行业不同，不合并）；板块周收益取**中位数**；"
        "成交额占比 = 板块本周成交额 / 全市场；占比变化 = 本周 − 上周（同长度窗口）。"
    )
    lines.append("")

    baskets = payload.get("baskets") or []
    if baskets:
        span = max(abs(item.get("week_ret") or 0.0) for item in baskets)
        span = max(span, 0.01)
        lines.append("### 风格与主题（周涨跌幅中位，右侧为上周）")
        lines.append("")
        lines.append("```")
        for item in baskets:
            lines.append(
                f"{_pad(item['label'], 34)}{_bar(item['week_ret'], span=span)}"
                f" {_pct_text(_pct(item['week_ret']))}  上周 {_pct_text(_pct(item.get('prev_week_ret')))}"
            )
        lines.append("```")
        lines.append("")

    lines.append("### 强势板块（周涨幅前 15）")
    if summary["leaders"] and (summary["leaders"][0].get("week_ret") or 0) < 0:
        lines.append("")
        lines.append("> 本周全部板块都在跌，这里的「强势」只是**跌得少**，不要当成主线。")
    lines.append("")
    lines.extend(_sector_table(summary["leaders"]))
    lines.append("")
    lines.append("### 弱势板块（周涨幅后 15）")
    lines.append("")
    lines.extend(_sector_table(summary["laggards"]))
    lines.append("")
    lines.append("### 成交额最大（钱在哪儿）")
    lines.append("")
    lines.extend(_sector_table(summary["by_amount"]))
    lines.append("")

    focus = summary.get("focus") or []
    if focus:
        lines.append("### 重点板块盯盘（白酒 / 银行 / 半导体 / 煤电油 等）")
        lines.append("")
        lines.extend(_sector_table(focus))
        lines.append("")

    for tag, heading in (TAG_TITLES.items() if with_tags else ()):
        rows = summary["tags"].get(tag) or []
        if not rows:
            continue
        lines.append(f"### {heading}")
        lines.append("")
        lines.extend(_sector_table(rows))
        lines.append("")

    crowding = payload.get("crowding") or {}
    if crowding.get("leaders"):
        lines.append(
            f"### 抱团度：成交额前 20 只占全市场 {crowding.get('cr20')}%（行业 HHI {crowding.get('hhi')}）"
        )
        lines.append("")
        lines.append("| 代码 | 名称 | 行业 | 成交额(亿) | 周涨跌 |")
        lines.append("| --- | --- | --- | ---: | ---: |")
        for item in crowding["leaders"]:
            lines.append(
                f"| {item['code']} | {item['name']} | {item['industry']} | {item['amount_yi']} | "
                f"{_pct_text(_pct(item['week_ret']))} |"
            )
        lines.append("")
    return "\n".join(lines)


def _sector_table(rows: Sequence[Dict[str, Any]]) -> List[str]:
    out = [
        "| 板块 | 只数 | 本周 | 上周 | 成交额(亿) | 占比 | 占比变化 | 涨停 | 跌停 | 上涨占比 | 标签 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in rows:
        delta = row.get("share_delta")
        out.append(
            "| {name} | {n} | {ret} | {prev} | {amt} | {share}% | {delta} | {lu} | {ld} | {up} | {tags} |".format(
                name=row["industry"],
                n=row["n"],
                ret=_pct_text(_pct(row.get("week_ret"))),
                prev=_pct_text(_pct(row.get("prev_week_ret"))),
                amt=row["amount_yi"],
                share=row["share"],
                delta=f"{delta:+.2f}pp" if delta is not None else "—",
                lu=row.get("limit_up", 0),
                ld=row.get("limit_down", 0),
                up=_ratio_text(row.get("up_ratio")),
                tags="/".join(row.get("tags") or []) or "—",
            )
        )
    return out


def _pad(text: str, width: int = 22) -> str:
    display = sum(2 if ord(ch) > 127 else 1 for ch in text)
    return text + " " * max(width - display, 0)


def _bar(value: Optional[float], width: int = BAR_WIDTH, span: float = 0.05) -> str:
    """方块条形图：0 在中间，按 span（默认 ±5%）截断。"""
    if value is None:
        return " " * width
    half = width // 2
    ratio = max(-1.0, min(1.0, value / max(span, 0.0001)))
    units = int(round(abs(ratio) * half))
    if units == 0:
        return " " * half + "|" + " " * half
    if value >= 0:
        return " " * half + "█" * units + " " * max(half - units, 0)
    return " " * max(half - units, 0) + "█" * units + " " * half


def _pct(value: Optional[float]) -> Optional[float]:
    return None if value is None else value * 100.0


def _pct_text(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def _ratio_text(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.0f}%"
