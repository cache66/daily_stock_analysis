# -*- coding: utf-8 -*-
"""Fetch quarterly shareholder data for the sub-new pool (idempotent, retryable).

Data sources (akshare, all East Money / exchange disclosure based):
- ``stock_gdfx_free_holding_analyse_em(date=YYYYMMDD)``: market-wide top-10 float-holder
  detail per quarter (股东名称/股东类型/期末持股/变动/公告日).
- ``stock_institute_hold(symbol=YYYYQ)``: THS institutional aggregate (best effort).
- ``stock_zh_a_gdhs(symbol=YYYYMMDD)``: market-wide shareholder-count table (best effort);
  falls back to per-stock ``stock_zh_a_gdhs_detail_em`` for the watch pool.

Outputs under ``data/cache/gdfx/``:
- ``free_analyse_<quarter>.csv``
- ``institute_hold_<quarter>.csv`` (best effort)
- ``gdhs_<date>.csv`` (best effort) / ``gdhs_detail_pool.csv`` (per-stock fallback)

Usage:
  ``./.venv-linux/bin/python scripts/fetch_sub_new_holders.py``                       # 默认季度抓取
  ``./.venv-linux/bin/python scripts/fetch_sub_new_holders.py --gdhs-quarters 12``    # 回补近 12 个季度户数
  ``./.venv-linux/bin/python scripts/fetch_sub_new_holders.py --detail-refresh``      # 关注池逐票历史户数
  ``... --detail-refresh --tushare-crosscheck``                                       # 再用 Tushare 交叉校验
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, List, Optional

import akshare as ak

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "cache" / "gdfx"
OUT.mkdir(parents=True, exist_ok=True)

QUARTERS = ["20241231", "20250331", "20250630", "20250930", "20251231", "20260331", "20260630"]
INSTITUTE_QUARTERS = ["20252", "20261", "20262"]
GDHS_DATES = ["20250930", "20251231", "20260331", "20260630"]
POOL_CSV = ROOT / "data" / "sub_new_watch" / "sub_new_watch_20260925.csv"
WORKBENCH_LONGTERM = ROOT / "config" / "workbench_longterm.json"
DETAIL_MAX_AGE_DAYS = 7


def log(msg: str) -> None:
    print(msg, flush=True)


def fetch_with_retry(label: str, fn, *, retries: int = 3, sleep: float = 5.0):
    for attempt in range(1, retries + 1):
        try:
            t0 = time.time()
            df = fn()
            elapsed = time.time() - t0
            log(f"[OK] {label}: shape={getattr(df, 'shape', None)} elapsed={elapsed:.1f}s")
            return df
        except Exception as exc:  # noqa: BLE001 - keep robust for unattended run
            log(f"[RETRY {attempt}/{retries}] {label}: {type(exc).__name__}: {exc}")
            time.sleep(sleep)
    log(f"[FAIL] {label}")
    return None


def fetch_quarterly_float_holders(
    *, quarters: Optional[Iterable[str]] = None, max_age_days: Optional[int] = None,
) -> List[str]:
    """默认沿用历史补齐模式；长线调用可指定报告期和缓存有效期。"""
    failed = []
    for quarter in QUARTERS if quarters is None else quarters:
        path = OUT / f"free_analyse_{quarter}.csv"
        if path.exists() and path.stat().st_size > 0 and (
            max_age_days is None or _detail_is_fresh(path, max_age_days)
        ):
            log(f"[SKIP] {path.name} exists")
            continue
        df = fetch_with_retry(
            f"free_analyse {quarter}",
            lambda quarter=quarter: ak.stock_gdfx_free_holding_analyse_em(date=quarter),
        )
        if df is not None and not df.empty:
            df.to_csv(path, index=False)
            log(f"[SAVE] {path}")
        else:
            failed.append(quarter)
    return failed


def fetch_institute_hold() -> None:
    for quarter in INSTITUTE_QUARTERS:
        path = OUT / f"institute_hold_{quarter}.csv"
        if path.exists():
            continue
        df = fetch_with_retry(
            f"institute_hold {quarter}",
            lambda quarter=quarter: ak.stock_institute_hold(symbol=quarter),
            retries=1,
            sleep=1.0,
        )
        if df is not None and not df.empty:
            df.to_csv(path, index=False)
            log(f"[SAVE] {path}")


def fetch_gdhs() -> None:
    for date_str in GDHS_DATES:
        path = OUT / f"gdhs_{date_str}.csv"
        if path.exists():
            continue
        df = fetch_with_retry(
            f"gdhs {date_str}",
            lambda date_str=date_str: ak.stock_zh_a_gdhs(symbol=date_str),
            retries=2,
        )
        if df is not None and not df.empty:
            df.to_csv(path, index=False)
            log(f"[SAVE] {path}")


def fetch_gdhs_detail_pool() -> None:
    combined_path = OUT / "gdhs_detail_pool.csv"
    if combined_path.exists() and combined_path.stat().st_size > 0:
        log(f"[SKIP] {combined_path.name} exists")
        return
    if not POOL_CSV.exists():
        log(f"[WARN] pool csv missing: {POOL_CSV}")
        return

    import pandas as pd

    pool = pd.read_csv(POOL_CSV, dtype={"code": str})
    codes = [str(code).zfill(6) for code in pool["code"].dropna()]
    frames = []
    for idx, code in enumerate(codes, 1):
        try:
            df = ak.stock_zh_a_gdhs_detail_em(symbol=code)
            if df is not None and not df.empty:
                df = df.copy()
                df["code"] = code
                frames.append(df)
        except Exception as exc:  # noqa: BLE001
            log(f"[WARN] gdhs {code}: {type(exc).__name__}: {exc}")
        if idx % 25 == 0:
            log(f"[..] gdhs pool {idx}/{len(codes)}")
        time.sleep(0.2)

    if frames:
        pd.concat(frames, ignore_index=True).to_csv(combined_path, index=False)
        log(f"[SAVE] {combined_path} rows={sum(len(f) for f in frames)}")
    else:
        log("[WARN] gdhs pool: no data collected")


_QUARTER_END_DAYS = {3: 31, 6: 30, 9: 30, 12: 31}
_GDHS_PUBLISH_LAG_DAYS = 45


def quarter_ends(count: int, *, today: Optional[date] = None) -> List[str]:
    """近 ``count`` 个已结束且大概率已披露的季度末（yyyymmdd，升序）。

    户数季度表在季末后一段时间才披露，因此只回补「季末 + 45 天」已过去的季度。
    """
    if count <= 0:
        return []
    current = today or date.today()
    ends: List[date] = []
    year = current.year
    while len(ends) < count:
        for month in (12, 9, 6, 3):
            candidate = date(year, month, _QUARTER_END_DAYS[month])
            if candidate + timedelta(days=_GDHS_PUBLISH_LAG_DAYS) <= current:
                ends.append(candidate)
        year -= 1
        if current.year - year > 30:  # 防御：避免异常参数死循环
            break
    return [item.strftime("%Y%m%d") for item in sorted(ends)[-count:]]


def _read_pool_codes() -> List[str]:
    codes: List[str] = []
    if POOL_CSV.exists():
        import pandas as pd

        pool = pd.read_csv(POOL_CSV, dtype={"code": str})
        codes.extend(str(code).zfill(6) for code in pool["code"].dropna())
    if WORKBENCH_LONGTERM.exists():
        try:
            payload = json.loads(WORKBENCH_LONGTERM.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        watch = payload.get("watch_codes") if isinstance(payload, dict) else None
        if isinstance(watch, list):
            codes.extend(str(code).zfill(6) for code in watch if str(code).strip())
    seen: set[str] = set()
    deduped: List[str] = []
    for code in codes:
        if code and code not in seen:
            seen.add(code)
            deduped.append(code)
    return deduped


def fetch_gdhs_quarters(count: int) -> None:
    """回补近 N 个季度末的全市场户数表（与既有 gdhs_<date>.csv 同 schema）。"""
    for date_str in quarter_ends(count):
        path = OUT / f"gdhs_{date_str}.csv"
        if path.exists() and path.stat().st_size > 0:
            log(f"[SKIP] {path.name} exists")
            continue
        df = fetch_with_retry(
            f"gdhs {date_str}",
            lambda date_str=date_str: ak.stock_zh_a_gdhs(symbol=date_str),
            retries=2,
        )
        if df is not None and not df.empty:
            df.to_csv(path, index=False)
            log(f"[SAVE] {path}")
        time.sleep(0.5)


def _detail_path(code: str) -> Path:
    return OUT / f"gdhs_detail_{code}.csv"


# 东财户数明细只支持 A 股：B 股（沪 900xxx / 深 200xxx）返回空响应并在 akshare
# 内部抛 TypeError（'NoneType' object is not subscriptable），按「不支持」跳过而不是失败。
B_SHARE_PREFIXES = ("900", "200")


def _is_b_share(code: str) -> bool:
    return str(code or "").startswith(B_SHARE_PREFIXES)


def _detail_is_fresh(path: Path, max_age_days: int) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    age = time.time() - path.stat().st_mtime
    return age <= max_age_days * 86400


def fetch_gdhs_detail_codes(
    codes: Iterable[str],
    *,
    force: bool = False,
    max_age_days: int = DETAIL_MAX_AGE_DAYS,
) -> List[str]:
    """逐票拉完整户数历史（东财 detail 接口，通常 10+ 年）。"""
    codes = list(codes)
    code_total = len(codes)
    failed = []
    for idx, code in enumerate(codes, 1):
        if _is_b_share(code):
            log(f"[SKIP] gdhs detail {code}: B 股无东财户数明细")
            continue
        path = _detail_path(code)
        if not force and _detail_is_fresh(path, max_age_days):
            continue
        df = fetch_with_retry(
            f"gdhs detail {code}",
            lambda code=code: ak.stock_zh_a_gdhs_detail_em(symbol=code),
            retries=2,
            sleep=2.0,
        )
        if df is not None and not df.empty:
            df = df.copy()
            df["code"] = code
            df.to_csv(path, index=False)
            log(f"[SAVE] {path.name} rows={len(df)}")
        else:
            failed.append(code)
        if idx % 10 == 0:
            log(f"[..] gdhs detail {idx}/{code_total}")
        time.sleep(0.3)
    return failed


def _tushare_token() -> Optional[str]:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except Exception:  # noqa: BLE001 - dotenv 不可用时只读进程环境变量
        pass
    token = os.getenv("TUSHARE_PRO_TOKEN") or os.getenv("TUSHARE_TOKEN")
    if token:
        return token
    try:
        from src.config import get_config

        return getattr(get_config(), "tushare_token", None)
    except Exception:  # noqa: BLE001 - 配置不可用时直接跳过
        return None


def fetch_tushare_crosscheck(
    codes: Iterable[str],
    *,
    limit: int = 3,
    interval_seconds: float = 61.0,
) -> None:
    """用 Tushare stk_holdernumber 抽查交叉校验东财户数（第二数据源）。

    当前 token 该接口实测限额为 1 次/小时，因此只做抽样（默认 1 只），
    不做全池同步。
    """
    token = _tushare_token()
    if not token:
        log("[WARN] tushare token missing, skip crosscheck")
        return
    try:
        import pandas as pd
        import tushare as ts

        pro = ts.pro_api(token)
    except Exception as exc:  # noqa: BLE001
        log(f"[WARN] tushare init failed: {type(exc).__name__}: {exc}")
        return

    targets = list(codes)[: max(0, int(limit))]
    if not targets:
        log("[WARN] tushare crosscheck: no target codes")
        return
    frames = []
    for index, code in enumerate(targets):
        if index:
            time.sleep(max(0.0, interval_seconds))
        ts_code = f"{code}.SH" if code.startswith(("6", "9")) else f"{code}.SZ"
        try:
            df = pro.stk_holdernumber(ts_code=ts_code)
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            log(f"[WARN] tushare {code}: {type(exc).__name__}: {message[:80]}")
            if "频率超限" in message or "每分钟" in message:
                log("[WARN] tushare 限频，停止本轮抽查（下一轮再补）")
                break
            continue
        if df is None or df.empty:
            continue
        df = df.copy()
        df["code"] = code
        frames.append(df)

    if not frames:
        log("[WARN] tushare crosscheck: no data")
        return
    import pandas as pd

    combined = pd.concat(frames, ignore_index=True)
    path = OUT / "gdhs_tushare_pool.csv"
    combined.to_csv(path, index=False)
    log(f"[SAVE] {path} rows={len(combined)}")

    mismatch = 0
    for code in {str(item) for item in combined["code"]}:
        detail_path = _detail_path(code)
        if not detail_path.exists():
            continue
        try:
            local = pd.read_csv(detail_path, dtype={"代码": str})
        except Exception:  # noqa: BLE001
            continue
        if local.empty:
            continue
        latest = local.sort_values("股东户数统计截止日").iloc[-1]
        end_date = str(latest.get("股东户数统计截止日") or "").replace("-", "")
        remote = combined[(combined["code"] == code) & (combined["end_date"] == end_date)]
        if remote.empty:
            continue
        try:
            local_num = int(float(latest.get("股东户数-本次")))
            remote_num = int(float(remote.iloc[0]["holder_num"]))
        except (TypeError, ValueError):
            continue
        if local_num != remote_num:
            mismatch += 1
            log(f"[DIFF] {code} {end_date}: em={local_num} tushare={remote_num}")
    log(f"[OK] tushare crosscheck codes={combined['code'].nunique()} mismatch={mismatch}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抓取次新股/关注池股东数据（akshare + tushare）")
    parser.add_argument("--gdhs-quarters", type=int, default=0, help="回补近 N 个季度末全市场户数表")
    parser.add_argument("--detail-refresh", action="store_true", help="逐票刷新关注池历史户数（东财 detail）")
    parser.add_argument("--detail-max-age-days", type=int, default=DETAIL_MAX_AGE_DAYS, help="detail 文件视为新鲜的天数")
    parser.add_argument("--tushare-crosscheck", action="store_true", help="用 Tushare stk_holdernumber 抽查交叉校验")
    parser.add_argument("--tushare-limit", type=int, default=1, help="Tushare 抽查最多几只（接口实测 1 次/小时）")
    parser.add_argument("--codes", default="", help="逗号分隔的补充代码（不含池内代码也可）")
    parser.add_argument("--skip-legacy", action="store_true", help="跳过原有季度全量抓取")
    args = parser.parse_args(argv)

    log(f"== fetch sub-new holders start | out={OUT}")
    if not args.skip_legacy:
        fetch_quarterly_float_holders()
        fetch_institute_hold()
        fetch_gdhs()
        fetch_gdhs_detail_pool()

    codes = _read_pool_codes()
    extra = [code.strip().zfill(6) for code in str(args.codes).split(",") if code.strip()]
    for code in extra:
        if code not in codes:
            codes.append(code)

    if args.gdhs_quarters:
        fetch_gdhs_quarters(args.gdhs_quarters)
    if args.detail_refresh:
        fetch_gdhs_detail_codes(codes, force=False, max_age_days=args.detail_max_age_days)
    if args.tushare_crosscheck:
        # 显式 --codes 时只抽查这些代码，避免误跑全池（Tushare 该接口 1 次/分钟）
        fetch_tushare_crosscheck(
            extra or codes,
            limit=args.tushare_limit,
        )

    log("ALL DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
