#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股票分组扫描：把讨论过的股票按「低波业绩 / 高股息 / 连续阳线 / 银行」固定下来。

为什么不直接看涨幅榜：涨幅榜会把主题 beta 当成 alpha；这里先看 Q3 有没有利润，
再看相对指数的回撤、波动、成交额和连续阳线，最后才看短期涨幅。

用法：
    # 看 config/stock_watch_groups.json 里的全部分组
    ./.venv-linux/bin/python scripts/scan_stock_groups.py

    # 只看某几个分组
    ./.venv-linux/bin/python scripts/scan_stock_groups.py --group high_dividend --group steady_upstreak

    # 全市场按「中谷物流同类」筛
    ./.venv-linux/bin/python scripts/scan_stock_groups.py --screen steady --limit 30

    # 高股息 / 伊利式连续阳线
    ./.venv-linux/bin/python scripts/scan_stock_groups.py --screen dividend --min-dy 4
    ./.venv-linux/bin/python scripts/scan_stock_groups.py --screen upstreak --min-streak 4

数据：
- 行情：本地 `data/stock_analysis.db`（最后交易日；默认自动取库内最新日）
- 业绩：`scripts/watch_earnings_divergence.py` 的 `stock_yjbb_em` 缓存，默认 20260930
- 分红：`stock_fhps_em` 年度 + 中期，缓存到 `data/cache/stock_groups/`
- 结果：`data/strategy_review/stock_group_scan_<日期>.md`（可选 JSON）

注意：
- 股息率是 TTM 口径（上一年度分红 + 当年中期分红）/ 最新价，未扣红利税；
- 连续阳线是动量信号，不代表便宜；低波股票也不适合每天高频 T；
- 本地行情若出现周末行/近似直线，会标 `local_data_suspect`，不参与筛选。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pandas as pd  # noqa: E402

from scripts.watch_earnings_divergence import load_earnings  # noqa: E402

DEFAULT_DB = PROJECT_ROOT / "data" / "stock_analysis.db"
DEFAULT_WATCHLIST = PROJECT_ROOT / "config" / "stock_watch_groups.json"
DEFAULT_OUT_DIR = PROJECT_ROOT / "data" / "strategy_review"
DIVIDEND_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "stock_groups"
ST_MARKERS = ("ST", "退")
BSE_PREFIXES = ("4", "8", "920")


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: Any, digits: int = 1, suffix: str = "") -> str:
    number = _num(value)
    return "—" if number is None else f"{number:.{digits}f}{suffix}"


def _int(value: Any) -> str:
    number = _num(value)
    return "—" if number is None else str(int(number))


def _is_st(name: Any) -> bool:
    text = str(name or "").upper()
    return any(marker in text for marker in ST_MARKERS)


def _is_bse(code: Any) -> bool:
    return str(code or "").startswith(BSE_PREFIXES)


def _valid_a_share(code: Any) -> bool:
    text = str(code or "")
    return len(text) == 6 and text[0] in ("0", "3", "6")


def load_watchlist(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("groups"), dict):
        raise SystemExit(f"[error] 分组文件格式无效: {path}")
    return payload


def _latest_db_date(db_path: Path) -> str:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("select max(date) from stock_daily").fetchone()
    if not row or not row[0]:
        raise SystemExit(f"[error] 行情库没有数据: {db_path}")
    return str(row[0])


def _cycle_start(db_path: Path, as_of: str) -> str:
    """默认用沪深300 当年最高收盘日作为「本轮下跌起点」；没有指数数据再用 6/22。"""
    year_start = f"{int(as_of[:4]) - 1}-12-31"
    with sqlite3.connect(db_path) as conn:
        rows = pd.read_sql_query(
            "select date, close from stock_daily where code='000300' and date>=? and date<=? order by date",
            conn,
            params=(year_start, as_of),
        )
    if rows.empty:
        return f"{int(as_of[:4])}-06-22"
    rows["close"] = pd.to_numeric(rows["close"], errors="coerce")
    peak = rows.loc[rows["close"].idxmax()]
    return str(peak["date"])


def _load_prices(db_path: Path, codes: Optional[Sequence[str]], as_of: str) -> pd.DataFrame:
    year_start = f"{int(as_of[:4]) - 1}-12-31"
    sql = (
        "select code, date, open, high, low, close, amount, pct_chg "
        "from stock_daily where date>=? and date<=? "
    )
    params: List[Any] = [year_start, as_of]
    if codes:
        sql += "and code in (%s) " % ",".join("?" * len(codes))
        params.extend(list(codes))
    sql += "order by code, date"
    with sqlite3.connect(db_path) as conn:
        df = pd.read_sql_query(sql, conn, params=params)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"])
    for col in ("open", "high", "low", "close", "amount", "pct_chg"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _ret(last: float, series: pd.Series, dates: pd.Series, base: str) -> Optional[float]:
    mask = dates <= pd.Timestamp(base)
    if not mask.any():
        return None
    base_close = series[mask].iloc[-1]
    return (last / base_close - 1) * 100 if base_close else None


def price_metrics(
    db_path: Path,
    codes: Optional[Sequence[str]],
    *,
    as_of: str,
    cycle_start: str,
) -> pd.DataFrame:
    prices = _load_prices(db_path, codes, as_of)
    if prices.empty:
        return pd.DataFrame(
            columns=[
                "code", "name", "close", "r20", "r60", "since_cycle", "dd",
                "vol", "amp", "amount_yi", "up20", "up10", "max_streak",
                "current_streak", "price_date", "data_quality",
            ]
        )
    rows: List[dict] = []
    for code, group in prices.groupby("code"):
        group = group.sort_values("date").drop_duplicates("date")
        if len(group) < 120:
            continue
        last_row = group.iloc[-1]
        last = float(last_row["close"])
        if not math.isfinite(last) or last <= 0:
            continue
        dates = group["date"]
        close = group["close"]
        # 本地库偶尔会把指数/ETF 或合成序列混进股票代码；先标记，不参与筛选。
        weekend = int((dates.dt.weekday >= 5).sum())
        abs_pct = pd.to_numeric(group["pct_chg"], errors="coerce").abs()
        linear = bool(len(group) > 50 and abs_pct.max() < 0.5)
        quality = "local_data_suspect" if weekend > 0 or linear else "ok"

        high = group.loc[dates >= pd.Timestamp(f"{int(as_of[:4])}-01-01"), "high"].max()
        drawdown = (last / high - 1) * 100 if high and math.isfinite(high) else None
        pct = pd.to_numeric(group["pct_chg"], errors="coerce").tail(60).dropna()
        vol = float(pct.std() * math.sqrt(250)) if len(pct) > 5 else None
        amp_series = ((group["high"] - group["low"]) / close.shift(1)).tail(20)
        amp = float(amp_series.mean() * 100) if amp_series.notna().any() else None
        amount_yi = float(group["amount"].tail(20).mean() / 1e8) if group["amount"].notna().any() else None

        up = (close > close.shift(1)).astype(int)
        up20 = int(up.tail(20).sum())
        up10 = int(up.tail(10).sum())
        max_streak = 0
        streak = 0
        for value in up.tail(30):
            streak = streak + 1 if value else 0
            max_streak = max(max_streak, streak)
        current_streak = 0
        for value in up.tail(30):
            current_streak = current_streak + 1 if value else 0

        row = {
            "code": str(code),
            "close": last,
            "r20": _ret(last, close, dates, str(group.iloc[-21]["date"])) if len(group) > 21 else None,
            "r60": _ret(last, close, dates, str(group.iloc[-61]["date"])) if len(group) > 61 else None,
            "since_cycle": _ret(last, close, dates, cycle_start),
            "dd": drawdown,
            "vol": vol,
            "amp": amp,
            "amount_yi": amount_yi,
            "up20": up20,
            "up10": up10,
            "max_streak": max_streak,
            "current_streak": current_streak,
            "price_date": str(last_row["date"].date()),
            "data_quality": quality,
        }
        if quality != "ok":
            # 周末行/直线的本地序列不能用来算收益和回撤，保留代码和现价供核对。
            for field in ("r20", "r60", "since_cycle", "dd", "vol", "amp", "up20", "up10", "max_streak", "current_streak"):
                row[field] = None
        rows.append(row)
    return pd.DataFrame(rows)


def _fetch_dividend_table(date_key: str, *, refresh: bool, no_network: bool) -> Optional[pd.DataFrame]:
    DIVIDEND_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = DIVIDEND_CACHE_DIR / f"fhps_{date_key}.csv"
    if path.exists() and not refresh:
        return pd.read_csv(path, dtype={"代码": str})
    if no_network:
        print(f"[warn] 分红缓存不存在且 --no-network: {path}")
        return None
    try:
        import akshare as ak
    except ImportError:
        print("[warn] 未安装 akshare，跳过分红")
        return None
    for attempt in range(3):
        try:
            df = ak.stock_fhps_em(date=date_key)
            if df is None or df.empty:
                raise ValueError("empty")
            df["代码"] = df["代码"].astype(str).str.zfill(6)
            df.to_csv(path, index=False)
            print(f"[fetch] 分红 {date_key}: {len(df)} 行 -> {path.relative_to(PROJECT_ROOT)}")
            return df
        except Exception as exc:  # noqa: BLE001
            print(f"[retry] 分红 {date_key} 第 {attempt + 1} 次失败（{type(exc).__name__}）")
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    return None


def load_dividends(year: int, *, refresh: bool = False, no_network: bool = False) -> pd.DataFrame:
    annual = _fetch_dividend_table(f"{year - 1}1231", refresh=refresh, no_network=no_network)
    interim = _fetch_dividend_table(f"{year}0630", refresh=refresh, no_network=no_network)
    parts: List[pd.DataFrame] = []
    for table in (annual, interim):
        if table is None:
            continue
        table = table[table["方案进度"].astype(str).str.contains("实施", na=False)].copy()
        if table.empty:
            continue
        table["div_ps"] = pd.to_numeric(table["现金分红-现金分红比例"], errors="coerce").fillna(0) / 10
        parts.append(table[["代码", "div_ps"]].rename(columns={"代码": "code"}))
    if not parts:
        return pd.DataFrame(columns=["code", "div_ps"])
    result = pd.concat(parts, ignore_index=True)
    return result.groupby("code", as_index=False)["div_ps"].sum()


def load_financials(
    report_date: str,
    *,
    refresh: bool = False,
    no_network: bool = False,
) -> pd.DataFrame:
    df = load_earnings(report_date, refresh=refresh, no_network=no_network)
    if df is None or df.empty:
        return pd.DataFrame(columns=["code", "name", "np", "np_yoy", "rev_yoy", "roe", "eps", "cfps", "industry"])
    out = df.copy()
    out["code"] = out["股票代码"].astype(str).str.zfill(6)
    out["name"] = out["股票简称"].astype(str)
    out["np"] = pd.to_numeric(out.get("净利润-净利润"), errors="coerce")
    out["np_yoy"] = pd.to_numeric(out.get("净利润-同比增长"), errors="coerce")
    out["rev_yoy"] = pd.to_numeric(out.get("营业总收入-同比增长"), errors="coerce")
    out["roe"] = pd.to_numeric(out.get("净资产收益率"), errors="coerce")
    out["eps"] = pd.to_numeric(out.get("每股收益"), errors="coerce")
    out["cfps"] = pd.to_numeric(out.get("每股经营现金流量"), errors="coerce")
    out["industry"] = out.get("所处行业", "").astype(str)
    return out[["code", "name", "np", "np_yoy", "rev_yoy", "roe", "eps", "cfps", "industry"]].drop_duplicates("code")


def build_metrics(
    db_path: Path,
    codes: Optional[Sequence[str]],
    *,
    as_of: str,
    cycle_start: str,
    report_date: str,
    dividend_year: int,
    refresh: bool,
    no_network: bool,
) -> pd.DataFrame:
    price = price_metrics(db_path, codes, as_of=as_of, cycle_start=cycle_start)
    financial = load_financials(report_date, refresh=refresh, no_network=no_network)
    dividends = load_dividends(dividend_year, refresh=refresh, no_network=no_network)
    if price.empty:
        return price
    merged = price.merge(financial, on="code", how="left")
    merged = merged.merge(dividends, on="code", how="left")
    merged["div_ps"] = pd.to_numeric(merged.get("div_ps"), errors="coerce").fillna(0)
    merged["dy"] = merged["div_ps"] / merged["close"] * 100
    return merged


def _screen_mask(df: pd.DataFrame, args: argparse.Namespace) -> pd.Series:
    mask = (
        (pd.to_numeric(df["np"], errors="coerce") > 0)
        & (pd.to_numeric(df["roe"], errors="coerce") >= args.min_roe)
        & (pd.to_numeric(df["eps"], errors="coerce") > 0)
        & (~df["name"].map(_is_st))
        & (~df["code"].map(_is_bse))
        & (df["data_quality"] == "ok")
        & (pd.to_numeric(df["amount_yi"], errors="coerce") >= args.min_amount_yi)
        & (pd.to_numeric(df["vol"], errors="coerce") < args.max_vol)
        & (pd.to_numeric(df["dd"], errors="coerce") >= -args.max_dd)
    )
    if not args.include_financial:
        financial = df["industry"].astype(str).str.contains(
            "银行|保险|证券|多元金融|金融服务", regex=True, na=False
        )
        mask &= ~financial
    if args.screen == "steady":
        mask &= (
            (pd.to_numeric(df["np_yoy"], errors="coerce") > 0)
            & (pd.to_numeric(df["rev_yoy"], errors="coerce") > 0)
            & (pd.to_numeric(df["since_cycle"], errors="coerce") >= 0)
            & (pd.to_numeric(df["amp"], errors="coerce") >= args.min_amp)
        )
    elif args.screen == "dividend":
        mask &= (
            (pd.to_numeric(df["dy"], errors="coerce") >= args.min_dy)
            & (pd.to_numeric(df["since_cycle"], errors="coerce") >= 0)
        )
    elif args.screen == "upstreak":
        mask &= (
            (pd.to_numeric(df["up20"], errors="coerce") >= args.min_up20)
            & (pd.to_numeric(df["max_streak"], errors="coerce") >= args.min_streak)
            & (pd.to_numeric(df["r20"], errors="coerce") >= args.min_r20)
            & (pd.to_numeric(df["since_cycle"], errors="coerce") >= 0)
        )
    return mask


def _watchlist_rows(
    metrics: pd.DataFrame,
    watchlist: dict,
    group_names: Sequence[str],
    limit: int,
) -> List[dict]:
    by_code = metrics.set_index("code").to_dict("index")
    out: List[dict] = []
    for group_name in group_names:
        group = watchlist["groups"].get(group_name)
        if not group:
            continue
        rows = []
        for stock in group.get("stocks", []):
            code = str(stock.get("code") or "").zfill(6)
            metric = by_code.get(code, {})
            rows.append(
                {
                    "code": code,
                    "name": stock.get("name") or metric.get("name") or "",
                    "note": stock.get("note") or "",
                    **metric,
                }
            )
        out.append(
            {
                "name": group_name,
                "label": group.get("label", group_name),
                "description": group.get("description", ""),
                "rows": rows[:limit] if limit else rows,
            }
        )
    return out


def _screen_rows(metrics: pd.DataFrame, args: argparse.Namespace) -> List[dict]:
    selected = metrics[_screen_mask(metrics, args)].copy()
    sort_col = {"steady": "r60", "dividend": "dy", "upstreak": "r20"}[args.screen]
    selected = selected.sort_values(sort_col, ascending=False, na_position="last")
    if args.limit:
        selected = selected.head(args.limit)
    return selected.to_dict("records")


def _md_table(rows: Sequence[dict]) -> str:
    headers = [
        "代码", "名称", "行业", "收盘", "20日%", "60日%", "6/22%", "回撤%",
        "波动%", "振幅%", "成交亿", "Q3净利%", "Q3营收%", "ROE%", "股息率%",
        "20日阳线", "最长连阳", "备注",
    ]
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        note = row.get("note") or ""
        if row.get("data_quality") == "local_data_suspect":
            note = (note + "；本地行情疑似异常").strip("；")
        lines.append(
            "| "
            + " | ".join(
                [
                    str(row.get("code") or "—"),
                    str(row.get("name") or "—"),
                    str(row.get("industry") or "—"),
                    _fmt(row.get("close"), 2),
                    _fmt(row.get("r20"), 1),
                    _fmt(row.get("r60"), 1),
                    _fmt(row.get("since_cycle"), 1),
                    _fmt(row.get("dd"), 1),
                    _fmt(row.get("vol"), 1),
                    _fmt(row.get("amp"), 2),
                    _fmt(row.get("amount_yi"), 2),
                    _fmt(row.get("np_yoy"), 1),
                    _fmt(row.get("rev_yoy"), 1),
                    _fmt(row.get("roe"), 1),
                    _fmt(row.get("dy"), 2),
                    f"{_int(row.get('up20'))}/20",
                    _int(row.get("max_streak")),
                    note.replace("|", "／"),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def render_markdown(
    *,
    as_of: str,
    cycle_start: str,
    report_date: str,
    groups: Sequence[dict],
    screen: Optional[Sequence[dict]],
    args: argparse.Namespace,
) -> str:
    lines = [
        "# 股票分组扫描",
        "",
        f"- 行情日期：**{as_of}**",
        f"- 本轮起点：**{cycle_start}**（沪深300 当年最高收盘日）",
        f"- 业绩报告期：**{report_date}**",
        f"- 股息口径：上一年度 + 当年中期现金分红 / 最新价，未扣红利税",
        f"- 筛选范围：{'含金融' if args.include_financial else '剔除银行/保险/证券等金融股'}",
        f"- 说明：低波/连续阳线只作观察，不构成买入建议；`local_data_suspect` 不参与筛选。",
        "",
    ]
    if screen is not None:
        profile = {"steady": "中谷物流同类", "dividend": "东阿阿胶同类", "upstreak": "伊利股份同类"}[args.screen]
        lines.extend([f"## 全市场筛选：{profile}（{len(screen)} 只）", "", _md_table(screen), ""])
    for group in groups:
        lines.extend(
            [
                f"## {group['label']}（{group['name']}，{len(group['rows'])} 只）",
                "",
                group["description"],
                "",
                _md_table(group["rows"]),
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="股票分组扫描 / 低波高股息 / 连续阳线筛选")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="本地行情库")
    parser.add_argument("--watchlist", default=str(DEFAULT_WATCHLIST), help="分组 JSON")
    parser.add_argument("--group", action="append", choices=None, help="只输出指定分组，可重复")
    parser.add_argument("--screen", choices=("steady", "dividend", "upstreak"), help="全市场筛选画像")
    parser.add_argument("--as-of", help="行情截止日，默认库内最新日")
    parser.add_argument("--cycle-start", help="本轮下跌起点，默认沪深300 当年最高收盘日")
    parser.add_argument("--report-date", default="20260930", help="业绩报告期，如 20260930")
    parser.add_argument("--dividend-year", type=int, default=2026, help="股息年度，默认当年")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="输出目录")
    parser.add_argument("--limit", type=int, default=0, help="每组/筛选最多显示多少只，0=全部")
    parser.add_argument("--min-amount-yi", type=float, default=1.0, help="20 日日均成交额下限（亿）")
    parser.add_argument("--max-vol", type=float, default=35.0, help="60 日年化波动上限（%）")
    parser.add_argument("--max-dd", type=float, default=12.0, help="距年内高点回撤上限（%）")
    parser.add_argument("--min-amp", type=float, default=2.5, help="20 日平均振幅下限（%）")
    parser.add_argument("--min-dy", type=float, default=4.0, help="股息率下限（%）")
    parser.add_argument("--min-up20", type=int, default=12, help="20 日上涨天数下限")
    parser.add_argument("--min-streak", type=int, default=4, help="最长连阳下限")
    parser.add_argument("--min-r20", type=float, default=8.0, help="20 日涨幅下限（%）")
    parser.add_argument("--min-roe", type=float, default=5.0, help="ROE 下限（%）")
    parser.add_argument("--include-financial", action="store_true", help="筛选时包含银行/保险/证券等金融股")
    parser.add_argument("--refresh", action="store_true", help="强制刷新业绩/分红缓存")
    parser.add_argument("--no-network", action="store_true", help="只用缓存，不请求外部接口")
    parser.add_argument("--json", action="store_true", help="同时写 JSON")
    parser.add_argument("--print", dest="print_output", action="store_true", help="直接打印 Markdown")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    watchlist = load_watchlist(Path(args.watchlist))
    group_names = args.group or list(watchlist["groups"])
    for name in group_names:
        if name not in watchlist["groups"]:
            raise SystemExit(f"[error] 未知分组: {name}; 可选: {', '.join(watchlist['groups'])}")

    db_path = Path(args.db)
    as_of = args.as_of or _latest_db_date(db_path)
    cycle_start = args.cycle_start or _cycle_start(db_path, as_of)

    needed_codes: Optional[List[str]]
    if args.screen:
        needed_codes = None
    else:
        needed_codes = sorted(
            {
                str(stock.get("code") or "").zfill(6)
                for name in group_names
                for stock in watchlist["groups"][name].get("stocks", [])
            }
        )

    metrics = build_metrics(
        db_path,
        needed_codes,
        as_of=as_of,
        cycle_start=cycle_start,
        report_date=args.report_date,
        dividend_year=args.dividend_year,
        refresh=args.refresh,
        no_network=args.no_network,
    )
    if metrics.empty:
        raise SystemExit("[error] 没有算出任何行情指标")

    groups = [] if args.screen else _watchlist_rows(metrics, watchlist, group_names, args.limit)
    screen = _screen_rows(metrics, args) if args.screen else None
    markdown = render_markdown(
        as_of=as_of,
        cycle_start=cycle_start,
        report_date=args.report_date,
        groups=groups,
        screen=screen,
        args=args,
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix_parts = []
    if args.group:
        suffix_parts.append("group_" + "_".join(args.group))
    if args.screen:
        suffix_parts.append(args.screen)
    suffix = f"_{'_'.join(suffix_parts)}" if suffix_parts else ""
    out_path = out_dir / f"stock_group_scan_{as_of.replace('-', '')}{suffix}.md"
    out_path.write_text(markdown, encoding="utf-8")
    print(f"[output] {out_path.relative_to(PROJECT_ROOT) if out_path.is_relative_to(PROJECT_ROOT) else out_path}")
    if args.json:
        json_path = out_path.with_suffix(".json")
        json_path.write_text(
            json.dumps(
                {
                    "as_of": as_of,
                    "cycle_start": cycle_start,
                    "report_date": args.report_date,
                    "groups": groups,
                    "screen": {"profile": args.screen, "rows": screen} if screen is not None else None,
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"[output] {json_path.relative_to(PROJECT_ROOT) if json_path.is_relative_to(PROJECT_ROOT) else json_path}")
    if args.print_output:
        print(markdown)
    if screen is not None:
        print(f"[summary] screen={args.screen} rows={len(screen)}")
    else:
        print(f"[summary] groups={len(groups)} rows={sum(len(group['rows']) for group in groups)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
