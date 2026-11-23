#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""低位横盘扫描：找「跌过一段 + 窄幅横盘 + 之前活跃过」的股票，供定期查看。

三项判断（都可用 CLI 覆盖，不写死在逻辑里）：
1. **低位**：距 250 日高点在 [-max-dist-hi, -min-dist-hi] 区间（默认 -40%~-10%）
2. **横盘**：窗口内（默认 60 日）区间振幅 ≤ max-range、|区间涨幅| ≤ max-ret、年化波动 ≤ max-vol
3. **曾经活跃**：过去 250 日年化波动 ≥ min-prior-vol（默认 0.35）
   —— 这项来自实测：低活跃横盘（银行/高速那类）60 日内涨超 20% 的概率仅 13%，
      高活跃横盘为 34%，所以「横盘前是否活跃过」是必要过滤。

口径与局限：
- 实测该形态的超额有限（60 日中位 +1.7% vs 基准 -0.1%），**不构成买入指令**；
- 市值分档的差异主要来自 2024-2026 的大小盘风格，不要当形态 alpha；
- 市值来自腾讯行情快照（当前值），历史核对请勿直接套用。

用法：
    ./.venv-linux/bin/python scripts/screen_flat_base.py
    ./.venv-linux/bin/python scripts/screen_flat_base.py --window 100
    ./.venv-linux/bin/python scripts/screen_flat_base.py --window 60 --float-mv-max 100
    ./.venv-linux/bin/python scripts/screen_flat_base.py --as-of 2026-11-13 --min-prior-vol 0.45
    ./.venv-linux/bin/python scripts/screen_flat_base.py --no-network   # 只用缓存市值

产物：
    data/strategy_review/flat_base/flat_<日期>.md / .csv
    data/cache/flat_base/mv_map.csv（流通/总市值缓存，默认 7 天）
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
MV_CACHE = PROJECT_ROOT / "data" / "cache" / "flat_base" / "mv_map.csv"
OUT_ROOT = PROJECT_ROOT / "data" / "strategy_review" / "flat_base"
MV_CACHE_DAYS = 7

DEFAULTS: Dict[str, Any] = {
    "window": 60,
    "max_range": 0.22,
    "max_ret": 0.10,
    "max_vol": 0.30,
    "min_prior_vol": 0.35,
    "min_dist_hi": 0.10,   # 距高点至少 -10%
    "max_dist_hi": 0.40,   # 距高点不超过 -40%
    "dist_hi_lookback": 250,
    "prior_vol_lookback": 250,
}


def load_prices(db_path: Path) -> pd.DataFrame:
    with sqlite3.connect(db_path) as conn:
        df = pd.read_sql_query("select code, date, close, amount from stock_daily", conn)
    p = df.pivot_table(index="date", columns="code", values="close").sort_index()
    return p


def compute_metrics(p: pd.DataFrame, window: int, cfg: Dict[str, Any]) -> Dict[str, pd.DataFrame]:
    """横盘与低位指标（全部滚动计算，无未来数据）。"""
    hi = p.rolling(window, min_periods=int(window * 0.8)).max()
    lo = p.rolling(window, min_periods=int(window * 0.8)).min()
    rng = hi / lo - 1
    ret = p / p.shift(window) - 1
    vol = p.pct_change().rolling(window, min_periods=int(window * 0.8)).std() * np.sqrt(250)

    hi_long = p.rolling(cfg["dist_hi_lookback"], min_periods=int(cfg["dist_hi_lookback"] * 0.8)).max()
    dist_hi = p / hi_long - 1

    v_long = (
        p.pct_change()
        .rolling(cfg["prior_vol_lookback"], min_periods=int(cfg["prior_vol_lookback"] * 0.8))
        .std()
        * np.sqrt(250)
    )
    return {"range": rng, "ret": ret, "vol": vol, "dist_hi": dist_hi, "prior_vol": v_long}


def fetch_market_cap(codes: Sequence[str], no_network: bool = False, force: bool = False) -> Optional[pd.DataFrame]:
    """腾讯行情快照：流通市值 / 总市值 / 名称。带 7 天缓存。"""
    if MV_CACHE.exists() and not force:
        age = (time.time() - MV_CACHE.stat().st_mtime) / 86400
        if age <= MV_CACHE_DAYS:
            df = pd.read_csv(MV_CACHE, dtype={"code": str})
            print(f"[cache] 市值 {len(df)} 只（{age:.1f} 天前）")
            return df

    if no_network:
        if MV_CACHE.exists():
            df = pd.read_csv(MV_CACHE, dtype={"code": str})
            print(f"[cache] 市值 {len(df)} 只（--no-network 强制用缓存）")
            return df
        print("[warn] 无市值缓存且指定 --no-network，市值相关筛选将被跳过")
        return None

    import urllib.request as urlreq

    tx = [("sh" if c.startswith("6") else "sz") + c for c in codes]
    rows: List[Dict[str, Any]] = []
    for i in range(0, len(tx), 50):
        batch = tx[i : i + 50]
        try:
            raw = urlreq.urlopen("https://qt.gtimg.cn/q=" + ",".join(batch), timeout=15).read().decode("gbk")
        except Exception as exc:  # noqa: BLE001 - 行情接口异常类型不稳定
            print(f"[warn] 市值批次失败（{type(exc).__name__}），跳过 {batch[0]}...")
            continue
        for line in raw.strip().split(";"):
            f = line.split("~")
            if len(f) > 45 and f[2]:
                try:
                    rows.append(
                        {
                            "code": f[2],
                            "name": f[1],
                            "mv_float": float(f[44]) if f[44] else np.nan,
                            "mv_total": float(f[45]) if f[45] else np.nan,
                        }
                    )
                except ValueError:
                    continue
        time.sleep(0.05)

    if not rows:
        return None
    MV_CACHE.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(MV_CACHE, index=False)
    print(f"[fetch] 市值 {len(df)} 只 -> {MV_CACHE.relative_to(PROJECT_ROOT)}")
    return df


def screen(
    p: pd.DataFrame,
    m: Dict[str, pd.DataFrame],
    as_of: Optional[str],
    cfg: Dict[str, Any],
    mv: Optional[pd.DataFrame],
    float_mv_min: float,
    float_mv_max: float,
    exclude_st: bool,
) -> pd.DataFrame:
    date = as_of or p.index[-1]
    if date not in p.index:
        raise SystemExit(f"[error] {date} 不在行情数据中")

    sel = (
        (m["range"].loc[date] <= cfg["max_range"])
        & (m["ret"].loc[date].abs() <= cfg["max_ret"])
        & (m["vol"].loc[date] <= cfg["max_vol"])
        & (m["dist_hi"].loc[date] <= -cfg["min_dist_hi"])
        & (m["dist_hi"].loc[date] >= -cfg["max_dist_hi"])
        & (m["prior_vol"].loc[date] >= cfg["min_prior_vol"])
    )
    codes = sel[sel.fillna(False)].index.tolist()
    if not codes:
        return pd.DataFrame()

    rows = []
    mv_idx = mv.set_index("code") if mv is not None and len(mv) else None
    for c in codes:
        name, mvf, mvt = c, np.nan, np.nan
        if mv_idx is not None and c in mv_idx.index:
            name = str(mv_idx.loc[c, "name"])
            mvf = float(mv_idx.loc[c, "mv_float"])
            mvt = float(mv_idx.loc[c, "mv_total"])
            if exclude_st and ("ST" in name or "退" in name):
                continue
            if not (float_mv_min <= mvf <= float_mv_max):
                continue
        rows.append(
            {
                "code": c,
                "名称": name,
                "流通亿": round(mvf, 0) if pd.notna(mvf) else None,
                "总市值亿": round(mvt, 0) if pd.notna(mvt) else None,
                "现价": round(float(p.loc[date, c]), 2),
                f"{cfg['window']}日区间%": round(float(m["range"].loc[date, c]) * 100, 1),
                f"{cfg['window']}日涨幅%": round(float(m["ret"].loc[date, c]) * 100, 1),
                f"{cfg['window']}日波动%": round(float(m["vol"].loc[date, c]) * 100, 0),
                "距250日高点%": round(float(m["dist_hi"].loc[date, c]) * 100, 1),
                "250日波动%": round(float(m["prior_vol"].loc[date, c]) * 100, 0),
            }
        )
    out = pd.DataFrame(rows)
    if len(out):
        out = out.sort_values("250日波动%", ascending=False)
    return out


def render_md(df: pd.DataFrame, date: str, cfg: Dict[str, Any], args: argparse.Namespace) -> str:
    lines = [f"# 低位横盘扫描 · {date}", ""]
    lines.append(f"- 横盘窗口：**{cfg['window']} 日**")
    lines.append(
        f"- 判定：区间 ≤{cfg['max_range']*100:.0f}% · |涨幅| ≤{cfg['max_ret']*100:.0f}% · "
        f"波动 ≤{cfg['max_vol']*100:.0f}%"
    )
    lines.append(
        f"- 低位：距 250 日高点 -{cfg['max_dist_hi']*100:.0f}% ~ -{cfg['min_dist_hi']*100:.0f}%"
    )
    lines.append(f"- 活跃度下限：过去 250 日波动 ≥{cfg['min_prior_vol']*100:.0f}%")
    if args.float_mv_max < 1e8:
        lines.append(f"- 流通市值区间：{args.float_mv_min:.0f} ~ {args.float_mv_max:.0f} 亿")
    lines.append(f"- 命中：**{len(df)} 只**")
    lines.append("")
    if not len(df):
        lines.append("（无）")
        return "\n".join(lines)

    lines.append("## 清单")
    lines.append("")
    cols = list(df.columns)
    lines.append("| " + " | ".join(cols) + " |")
    lines.append("| " + " | ".join("---" for _ in cols) + " |")
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
    lines.append("")
    lines.append("## 判读与使用")
    lines.append("")
    lines.append("1. **这是观察池，不是买入清单。** 实测该形态 60 日中位收益 +1.7%、胜率 55%（基准 -0.1%/50%），超额温和。")
    lines.append("2. **买点在横盘期内**，不要等放量突破——实测「横盘+放量」当天买入的中位收益反而低于「横盘无放量」。")
    lines.append("3. **止损**：跌破横盘区间下沿即离场（形态失效）。")
    lines.append("4. **别碰低活跃横盘**：银行/高速这类天生低波动的横盘，60 日内涨超 20% 的概率仅 13%。")
    lines.append("5. **市值不是 alpha**：2024-2026 大市值整体跑赢小市值约 28pp，那是风格收益，别归因到形态上。")
    lines.append("")
    return "\n".join(lines)


def _rel(path: Path) -> str:
    """项目内显示相对路径；--out-dir 指到项目外时退回绝对路径。"""
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="低位横盘扫描（低位 + 窄幅横盘 + 曾经活跃）")
    ap.add_argument("--as-of", default=None, help="交易日，默认最新")
    ap.add_argument("--db", default=str(DB_PATH), help="本地行情库")
    ap.add_argument("--window", type=int, default=DEFAULTS["window"], help="横盘观察窗口（交易日）")
    ap.add_argument("--max-range", type=float, default=DEFAULTS["max_range"], help="窗口区间振幅上限（小数）")
    ap.add_argument("--max-ret", type=float, default=DEFAULTS["max_ret"], help="窗口涨跌幅绝对值上限")
    ap.add_argument("--max-vol", type=float, default=DEFAULTS["max_vol"], help="窗口年化波动上限")
    ap.add_argument("--min-prior-vol", type=float, default=DEFAULTS["min_prior_vol"], help="过去250日波动下限")
    ap.add_argument("--min-dist-hi", type=float, default=DEFAULTS["min_dist_hi"], help="距250日高点最小跌幅")
    ap.add_argument("--max-dist-hi", type=float, default=DEFAULTS["max_dist_hi"], help="距250日高点最大跌幅")
    ap.add_argument("--float-mv-min", type=float, default=10.0, help="流通市值下限（亿）")
    ap.add_argument("--float-mv-max", type=float, default=1e9, help="流通市值上限（亿），默认不限")
    ap.add_argument("--include-st", action="store_true", help="包含 ST/退市风险股")
    ap.add_argument("--no-network", action="store_true", help="不联网，只用市值缓存")
    ap.add_argument("--force-mv", action="store_true", help="强制刷新市值缓存")
    ap.add_argument("--out-dir", default=None, help="产物目录")
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    cfg = dict(DEFAULTS)
    cfg.update(
        {
            "window": args.window,
            "max_range": args.max_range,
            "max_ret": args.max_ret,
            "max_vol": args.max_vol,
            "min_prior_vol": args.min_prior_vol,
            "min_dist_hi": args.min_dist_hi,
            "max_dist_hi": args.max_dist_hi,
        }
    )

    p = load_prices(Path(args.db))
    if p.empty:
        print("[error] 行情库为空", file=sys.stderr)
        return 2
    date = args.as_of or p.index[-1]

    m = compute_metrics(p, cfg["window"], cfg)
    mv = fetch_market_cap(list(p.columns), no_network=args.no_network, force=args.force_mv)

    df = screen(
        p,
        m,
        date,
        cfg,
        mv,
        float_mv_min=args.float_mv_min,
        float_mv_max=args.float_mv_max,
        exclude_st=not args.include_st,
    )

    out_dir = Path(args.out_dir) if args.out_dir else OUT_ROOT
    out_dir.mkdir(parents=True, exist_ok=True)
    # 文件名带上窗口天数，避免不同 --window 的结果互相覆盖
    tag = f"{str(date).replace('-', '')}_w{cfg['window']}"
    report = render_md(df, str(date), cfg, args)
    (out_dir / f"flat_{tag}.md").write_text(report, encoding="utf-8")
    if len(df):
        df.to_csv(out_dir / f"flat_{tag}.csv", index=False)

    print("")
    print(f"=== 低位横盘 · {date} · 窗口 {cfg['window']} 日 ===")
    print(f"命中 {len(df)} 只")
    if len(df):
        rng_col = f"{cfg['window']}日区间%"
        for _, r in df.head(20).iterrows():
            mv_val = r.get("流通亿")
            mv_txt = f"{mv_val:.0f}亿" if pd.notna(mv_val) else "-"
            print(
                f"  {r['code']} {str(r['名称'])[:6]:<7s} {mv_txt:>7s} 价{r['现价']:>7.2f}"
                f" | 区间{r[rng_col]:>5.1f}%"
                f" | 距高{r['距250日高点%']:>6.1f}% | 波动{r['250日波动%']:>3.0f}%"
            )
        if len(df) > 20:
            print(f"  ... 另 {len(df) - 20} 只见 CSV")
    print(f"\n报告 -> {_rel(out_dir / f'flat_{tag}.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
