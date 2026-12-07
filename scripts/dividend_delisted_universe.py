#!/usr/bin/env python3
"""退市股补充池：数据准备（Baostock），用于消除吃股息回测的幸存者偏差。

背景：``scripts/backtest_dividend_income.py`` 的池子直接取自本地行情缓存，
2026-07 之后的缓存里没有退市股，因此回测天然只看到「活下来的公司」，
收益偏乐观。本模块负责把窗口内退市的股票补回来：

1. ``build_delisted_universe`` 取窗口内退市的股票清单（``status=0``、``type=1``）；
2. ``ensure_delisted_prices`` 抓这些股票的日线（上市日 ~ 退市日）写入
   ``data/cache/backtest_history/cn/<code>.csv``，与既有深历史同格式（date,close）；
3. ``fetch_delisted_dividends`` 抓每股现金分红（税前）与除权除息日；
4. ``load_delisted_streams`` / ``load_delisted_basic`` 组装成回测脚本认的形状。

全部为本地缓存优先：缓存存在即直接读，``refresh=True`` 才联网。
"""
from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = REPO_ROOT / "data" / "cache" / "dividend_income"
DEEP_HISTORY_DIR = REPO_ROOT / "data" / "cache" / "backtest_history" / "cn"
UNIVERSE_CACHE = CACHE_DIR / "delisted_universe.csv"
DIVIDEND_DIR = CACHE_DIR / "delisted_dividends"

DIV_PROC_IMPLEMENTED = "实施"

# Baostock 的 query_stock_basic 字段顺序是固定的，这里按名取，避免位置耦合。
_BS_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")


def _bs_code(code6: str) -> str:
    """600068 -> sh.600068；000001 -> sz.000001。"""
    return ("sh." if code6.startswith(("5", "6", "9")) else "sz.") + code6


def _bs_login():
    import baostock as bs  # type: ignore

    result = bs.login()
    if getattr(result, "error_code", "1") != "0":
        raise RuntimeError(f"Baostock 登录失败: {getattr(result, 'error_msg', '')}")
    return bs


def build_delisted_universe(
    start: date,
    end: date,
    *,
    refresh: bool = False,
) -> pd.DataFrame:
    """窗口内退市的 A 股清单：code / name / ipo_date / out_date。

    判定：退市日落在 [start, end] 内，且上市日早于 end（期间确实存在过）。
    缓存到 ``CACHE_DIR/delisted_universe.csv``。
    """
    if UNIVERSE_CACHE.exists() and not refresh:
        cached = pd.read_csv(UNIVERSE_CACHE, dtype={"code": str})
        if not cached.empty:
            cached["code"] = cached["code"].str.zfill(6)
            return cached

    bs = _bs_login()
    try:
        rs = bs.query_stock_basic()
        rows: List[List[str]] = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
    finally:
        bs.logout()

    frame = pd.DataFrame(rows, columns=list(rs.fields))
    if frame.empty:
        return pd.DataFrame(columns=["code", "name", "ipo_date", "out_date"])

    # type=1 是股票；status=0 是已退市。指数(type=2)/可转债(type=4)/ETF(type=5) 排除。
    frame = frame[(frame["type"] == "1") & (frame["status"] == "0")].copy()
    frame["code"] = frame["code"].str.split(".").str[-1].str.zfill(6)
    frame = frame.rename(columns={"code_name": "name", "ipoDate": "ipo_date", "outDate": "out_date"})
    frame = frame[["code", "name", "ipo_date", "out_date"]]

    start_text, end_text = start.isoformat(), end.isoformat()
    keep = (
        frame["out_date"].fillna("") .between(start_text, end_text)
        & (frame["ipo_date"].fillna("9999-12-31") <= end_text)
    )
    frame = frame[keep].sort_values("out_date").reset_index(drop=True)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    frame.to_csv(UNIVERSE_CACHE, index=False, encoding="utf-8-sig")
    return frame


def _price_cache_path(code6: str) -> Path:
    return DEEP_HISTORY_DIR / f"{code6}.csv"


def ensure_delisted_prices(
    codes: Iterable[str],
    start: Optional[date] = None,
    end: Optional[date] = None,
    *,
    sleep: float = 0.05,
) -> int:
    """抓退市股日线，写入 ``DEEP_HISTORY_DIR``（date,close，不复权）。

    已有缓存文件不重复抓取。返回新写入的文件数。
    """
    bs = _bs_login()
    written = 0
    DEEP_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    try:
        for index, code in enumerate(codes, start=1):
            path = _price_cache_path(code)
            if path.exists():
                continue
            kwargs: Dict[str, Any] = {}
            if start is not None:
                kwargs["start_date"] = start.isoformat()
            if end is not None:
                kwargs["end_date"] = end.isoformat()
            try:
                rs = bs.query_history_k_data_plus(
                    _bs_code(code), "date,close", frequency="d", **kwargs
                )
                rows: List[List[str]] = []
                while rs.error_code == "0" and rs.next():
                    rows.append(rs.get_row_data())
            except Exception:  # noqa: BLE001 - 单票失败跳过
                continue
            if not rows:
                continue
            pd.DataFrame(rows, columns=["date", "close"]).to_csv(path, index=False)
            written += 1
            if index % 25 == 0:
                print(f"[退市股] 价格抓取 {index}（新写 {written}）...")
            time.sleep(sleep)
    finally:
        bs.logout()
    return written


def fetch_delisted_dividends(
    code6: str,
    *,
    first_year: int,
    last_year: int,
    refresh: bool = False,
) -> pd.DataFrame:
    """抓单只股票的现金分红（当年报告期口径）。

    返回列：``end_date`` / ``div_proc`` / ``cash_div`` / ``cash_div_tax`` / ``ex_date``，
    与 ``DividendIncomeService`` 的 fhps 帧兼容。无分红数据返回空表。
    """
    DIVIDEND_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = DIVIDEND_DIR / f"{code6}.csv"
    if cache_path.exists() and not refresh:
        return pd.read_csv(cache_path, dtype={"end_date": str, "ex_date": str})

    bs = _bs_login()
    records: List[Dict[str, Any]] = []
    try:
        for year in range(first_year, last_year + 1):
            try:
                rs = bs.query_dividend_data(
                    code=_bs_code(code6), year=str(year), yearType="report"
                )
                rows: List[List[str]] = []
                fields = list(rs.fields)
                while rs.error_code == "0" and rs.next():
                    rows.append(rs.get_row_data())
            except Exception:  # noqa: BLE001 - 单年失败跳过
                continue
            for row in rows:
                item = dict(zip(fields, row))
                ex_date = (item.get("dividOperateDate") or "").strip()
                cash_text = (item.get("dividCashPsBeforeTax") or "").strip()
                if not ex_date or not cash_text:
                    continue
                try:
                    cash = float(cash_text)
                except ValueError:
                    continue
                if cash <= 0:
                    continue
                records.append(
                    {
                        "end_date": f"{year}-12-31",
                        "div_proc": DIV_PROC_IMPLEMENTED,
                        "cash_div": cash,
                        "cash_div_tax": cash,
                        "ex_date": ex_date,
                    }
                )
            time.sleep(0.03)
    finally:
        bs.logout()

    frame = pd.DataFrame(
        records, columns=["end_date", "div_proc", "cash_div", "cash_div_tax", "ex_date"]
    )
    frame.to_csv(cache_path, index=False, encoding="utf-8-sig")
    return frame


def build_stream(dividend_df: pd.DataFrame) -> Dict[str, Any]:
    """把分红帧组装成回测脚本认的 stream 形状（与 load_dividend_streams 一致）。"""
    if dividend_df is None or dividend_df.empty:
        ex_arr = np.array([], dtype="datetime64[ns]")
        cash_arr = np.array([], dtype=float)
        return {
            "dividend_df": pd.DataFrame(),
            "eps_map": {},
            "ex_dates": ex_arr,
            "cash": cash_arr,
            "cum": np.array([0.0]),
        }

    frame = dividend_df.copy()
    ex_parsed = pd.to_datetime(frame["ex_date"], errors="coerce")
    payout = pd.to_numeric(frame["cash_div_tax"], errors="coerce")
    payout = payout.where(payout > 0, pd.to_numeric(frame["cash_div"], errors="coerce"))
    valid = ex_parsed.notna() & payout.fillna(0).gt(0)
    frame = frame[valid].copy()
    if frame.empty:
        return build_stream(pd.DataFrame())

    order = np.argsort(pd.to_datetime(frame["ex_date"]).to_numpy(dtype="datetime64[ns]"))
    frame = frame.iloc[order].reset_index(drop=True)
    ex_arr = pd.to_datetime(frame["ex_date"]).to_numpy(dtype="datetime64[ns]")
    cash_arr = payout[valid].to_numpy(dtype=float)[order]
    return {
        "dividend_df": frame,
        "eps_map": {},
        "ex_dates": ex_arr,
        "cash": cash_arr,
        "cum": np.concatenate([[0.0], np.cumsum(cash_arr)]),
    }


def load_delisted_streams(codes: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """读取已缓存的退市股分红，组装成 streams。"""
    streams: Dict[str, Dict[str, Any]] = {}
    for code in codes:
        path = DIVIDEND_DIR / f"{code}.csv"
        if not path.exists():
            continue
        try:
            frame = pd.read_csv(path, dtype={"end_date": str, "ex_date": str})
        except Exception:  # noqa: BLE001
            continue
        stream = build_stream(frame)
        if len(stream["cash"]):
            streams[code] = stream
    return streams


def load_delisted_basic(universe: pd.DataFrame) -> Dict[str, Dict[str, str]]:
    """把退市清单转成 stock_basic 形状（ts_code / name / industry / market）。"""
    info: Dict[str, Dict[str, str]] = {}
    if universe is None or universe.empty:
        return info
    for _, row in universe.iterrows():
        raw = str(row.get("code") or "").strip()
        if not raw.isdigit():
            continue
        code = raw.zfill(6)
        suffix = "SH" if code.startswith(("5", "6", "9")) else "SZ"
        info[code] = {
            "ts_code": f"{code}.{suffix}",
            "name": str(row.get("name") or "").strip(),
            "industry": "",
            "market": "",
            "act_ent_type": "",
        }
    return info


def prepare(
    start: date,
    end: date,
    *,
    refresh_universe: bool = False,
    fetch_prices: bool = True,
    fetch_dividends: bool = True,
    limit: int = 0,
) -> Dict[str, Any]:
    """一站式准备：清单 → 价格 → 分红。返回统计。"""
    universe = build_delisted_universe(start, end, refresh=refresh_universe)
    codes = list(universe["code"])
    if limit:
        codes = codes[:limit]
    written = ensure_delisted_prices(codes, start=None, end=None) if fetch_prices else 0
    dividend_count = 0
    if fetch_dividends:
        for index, code in enumerate(codes, start=1):
            frame = fetch_delisted_dividends(
                code, first_year=start.year - 6, last_year=end.year
            )
            if not frame.empty:
                dividend_count += 1
            if index % 25 == 0:
                print(f"[退市股] 分红抓取 {index}/{len(codes)}（有分红 {dividend_count}）...")
    return {
        "universe": len(universe),
        "prices_written": written,
        "dividends_with_data": dividend_count,
        "codes": codes,
    }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="退市股补充池：数据准备")
    parser.add_argument("--start", default="2024-06-30")
    parser.add_argument("--end", default="2026-06-30")
    parser.add_argument("--refresh-universe", action="store_true", help="重新拉退市清单")
    parser.add_argument("--no-prices", action="store_true", help="跳过价格抓取")
    parser.add_argument("--no-dividends", action="store_true", help="跳过分红抓取")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 只（调试）")
    args = parser.parse_args()

    start = pd.Timestamp(args.start).date()
    end = pd.Timestamp(args.end).date()
    stats = prepare(
        start,
        end,
        refresh_universe=args.refresh_universe,
        fetch_prices=not args.no_prices,
        fetch_dividends=not args.no_dividends,
        limit=args.limit,
    )
    print(
        f"[退市股] 清单 {stats['universe']} 只 | 新写价格 {stats['prices_written']} 只 |"
        f" 有分红 {stats['dividends_with_data']} 只"
    )
    print(f"[退市股] 清算单：{UNIVERSE_CACHE}")
    print(f"[退市股] 分红目录：{DIVIDEND_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
