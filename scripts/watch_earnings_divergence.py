#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""业绩连升 × 股价背离监控：找「基本面在改善、股价还在跌」的标的，等它止跌。

核心思路（来自 2026-11 的复盘）：
- "同比高增长" 常常是周期顶（锂电、汽车、有色都是利润在顶 + PE 很低）；
- "连续 3 季增速改善" 才是拐点信号（迎驾贡酒 -18% → -24% → +0.73% → +2.79% → +4.25%）；
- 业绩改善但股价还在创新低 = 市场不认可 → 跟踪到股价止跌，就是分歧转一致的时点。

筛选口径：
1. 业绩：净利润 ≥ 阈值、同比在 [0, yoy-max]（排除低基数妖股）、ROE ≥ 阈值、每股经营现金流 > 0、
   **Q1 同比 < Q2 同比 < Q3 同比**（连续改善）
2. 股价分级：
   - 🔴 深度背离：距 250 日高点 ≤ -40%
   - 🟠 背离中：距 250 日高点 -40%~-20%
   - ⚪ 已修复：距 250 日高点 >-20%（背离已涨回去，再买就是追高，只做记录）
   - 🟢 止跌转好：站上 MA20 且 MA20 > MA60（趋势修复，这才是建仓观察信号）
3. 输出按「背离等级 → 业绩增速」排序。
4. `--compare` 与上一份报告对比，直接列出「🔴/🟠 → 🟢」的升级名单。

用法：
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py --board star
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py --min-np-yi 3 --min-roe 8
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py --as-of 2026-11-13 --refresh
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py --compare
    ./.venv-linux/bin/python scripts/watch_earnings_divergence.py --compare 20261107

产物：
    data/cache/earnings_divergence/yjbb_<报告期>.csv   业绩快照（季报级，自动缓存）
    data/strategy_review/earnings_divergence/div_<日期>.md / .csv / .meta.json
    （--board star|main 时文件名追加板块后缀，避免覆盖全市场报告）
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "earnings_divergence"
OUT_ROOT = PROJECT_ROOT / "data" / "strategy_review" / "earnings_divergence"

DEEP, MID, FIXED, TURNED = "🔴深度背离", "🟠背离中", "⚪已修复", "🟢止跌转好"
LEVELS = (DEEP, MID, FIXED, TURNED)
LEVEL_ORDER = {DEEP: 0, MID: 1, FIXED: 2, TURNED: 3}

DEFAULTS = {
    "min_np_yi": 1.0,
    "min_roe": 5.0,
    "yoy_min": 0.0,
    "yoy_max": 200.0,
    "deep_dist": 40.0,
    "mid_dist": 20.0,
}

# 最近三个已披露季报（按当前时点回推；调用方可用 --quarters 覆盖）
_QUARTER_ENDS = ("0331", "0630", "0930", "1231")


def recent_quarters(as_of: pd.Timestamp, count: int = 3) -> List[str]:
    """从 as_of 往前取 count 个已披露报告期（新 → 旧）。"""
    out: List[str] = []
    lag = {"0331": 35, "0630": 65, "0930": 35, "1231": 120}
    year = as_of.year
    while len(out) < count and year >= 2019:
        for mm in sorted(_QUARTER_ENDS, reverse=True):
            end = pd.Timestamp(f"{year}-{mm[:2]}-{mm[2:]}")
            if end + pd.Timedelta(days=lag[mm]) <= as_of:
                out.append(f"{year}{mm}")
            if len(out) >= count:
                break
        year -= 1
    return out


def _cache_path(q: str) -> Path:
    return CACHE_DIR / f"yjbb_{q}.csv"


def load_earnings(
    q: str, refresh: bool = False, no_network: bool = False, *, max_age_days: Optional[int] = None,
) -> Optional[pd.DataFrame]:
    path = _cache_path(q)
    fresh = path.exists() and (
        max_age_days is None or time.time() - path.stat().st_mtime <= max_age_days * 86400
    )
    if path.exists() and not refresh and (fresh or no_network):
        df = pd.read_csv(path, dtype={"股票代码": str})
        print(f"[cache] {q}: {len(df)} 行")
        return df
    if no_network:
        print(f"[warn] {q} 无缓存且 --no-network，跳过")
        return None

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    import akshare as ak

    for i in range(3):
        try:
            df = ak.stock_yjbb_em(date=q)
            if df is None or df.empty:
                raise ValueError("业绩接口未返回记录，保留旧缓存")
            df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
            df = df.drop_duplicates(subset=["股票代码"])
            df.to_csv(path, index=False)
            print(f"[fetch] {q}: {len(df)} 行 -> {path.relative_to(PROJECT_ROOT)}")
            return df
        except Exception as exc:  # noqa: BLE001 - 三方接口异常类型不稳定
            print(f"[retry] {q} 第 {i + 1} 次失败（{type(exc).__name__}）")
            if i < 2:
                time.sleep(5 * (i + 1))
    print(f"[error] {q} 拉取失败")
    return None


def build_turning(
    frames: Dict[str, pd.DataFrame], cfg: Dict[str, float], board: str
) -> pd.DataFrame:
    """按「三季连升 + 质量门槛」筛出业绩拐点股。frames 需含最新与前一、前二季。"""
    quarters = sorted(frames.keys())
    if len(quarters) < 3:
        raise SystemExit("[error] 业绩快照不足 3 期，无法判断连续改善")
    q_prev2, q_prev1, q_cur = quarters[0], quarters[1], quarters[2]

    cur = frames[q_cur].copy()
    num = lambda s: pd.to_numeric(s, errors="coerce")  # noqa: E731
    cur["np"] = num(cur["净利润-净利润"])
    cur["y3"] = num(cur["净利润-同比增长"])
    cur["qoq"] = num(cur["净利润-季度环比增长"])
    cur["roe"] = num(cur["净资产收益率"])
    cur["cfps"] = num(cur["每股经营现金流量"])
    cur["gm"] = num(cur["销售毛利率"])
    cur["y2"] = cur["股票代码"].map(
        frames[q_prev1].set_index("股票代码")["净利润-同比增长"].pipe(num)
    )
    cur["y1"] = cur["股票代码"].map(
        frames[q_prev2].set_index("股票代码")["净利润-同比增长"].pipe(num)
    )

    mask = (
        (cur["np"] >= cfg["min_np_yi"] * 1e8)
        & cur["y3"].between(cfg["yoy_min"], cfg["yoy_max"])
        & (cur["roe"] >= cfg["min_roe"])
        & (cur["cfps"] > 0)
        & cur["y1"].notna()
        & cur["y2"].notna()
        & (cur["y1"] < cur["y2"])
        & (cur["y2"] < cur["y3"])
    )
    sel = cur[mask].copy()

    if board == "star":
        sel = sel[sel["股票代码"].str.startswith("688")]
    elif board == "main":
        sel = sel[~sel["股票代码"].str.startswith(("688", "300", "301"))]

    sel.attrs["quarters"] = (q_prev2, q_prev1, q_cur)
    return sel


def price_metrics(db_path: Path, codes: Sequence[str]) -> pd.DataFrame:
    """距 250 日高点、60 日新低、MA20/MA60 位置。"""
    with sqlite3.connect(db_path) as conn:
        df = pd.read_sql_query(
            "select code, date, close from stock_daily where code in (%s)"
            % ",".join("?" * len(codes)),
            conn,
            params=list(codes),
        )
    if df.empty:
        return pd.DataFrame(columns=["股票代码", "距250高%", "20日新低", "站上MA20", "MA20>MA60"])
    p = df.pivot_table(index="date", columns="code", values="close").sort_index()
    ma20 = p.rolling(20).mean()
    ma60 = p.rolling(60).mean()
    last = p.index[-1]
    rows = []
    for c in codes:
        if c not in p.columns:
            continue
        s = p[c].dropna()
        if len(s) < 250:
            continue
        dist_hi = (s.iloc[-1] / s.tail(250).max() - 1) * 100
        low20 = s.tail(20).min()
        rows.append(
            {
                "股票代码": c,
                "距250高%": round(float(dist_hi), 1),
                "20日新低": bool(s.iloc[-1] <= low20 * 1.001),
                "站上MA20": bool(pd.notna(ma20.loc[last, c]) and s.iloc[-1] > ma20.loc[last, c]),
                "MA20>MA60": bool(
                    pd.notna(ma20.loc[last, c])
                    and pd.notna(ma60.loc[last, c])
                    and ma20.loc[last, c] > ma60.loc[last, c]
                ),
            }
        )
    return pd.DataFrame(rows)


def classify(row: pd.Series, cfg: Dict[str, float]) -> str:
    """价格位置分级。趋势修复优先于位置：站上 MA20 且多头排列即算「止跌转好」。"""
    if row["站上MA20"] and row["MA20>MA60"]:
        return TURNED
    if row["距250高%"] <= -cfg["deep_dist"]:
        return DEEP
    if row["距250高%"] <= -cfg["mid_dist"]:
        return MID
    return FIXED


def render_md(
    df: pd.DataFrame,
    date: str,
    quarters: Tuple[str, str, str],
    cfg: Dict[str, float],
    compare_md: str = "",
) -> str:
    lines = [f"# 业绩连升 × 股价背离 · {date}", ""]
    lines.append(f"- 业绩口径：{quarters[0]} → {quarters[1]} → {quarters[2]} 净利润同比 **连续改善**")
    lines.append(
        f"- 质量门槛：净利润 ≥{cfg['min_np_yi']:.0f} 亿 · ROE ≥{cfg['min_roe']:.0f}% · "
        f"每股经营现金流 >0 · 同比 ∈[{cfg['yoy_min']:.0f}%, {cfg['yoy_max']:.0f}%]"
    )
    lines.append(
        f"- 股价分级：🔴 距 250 日高点 ≤-{cfg['deep_dist']:.0f}% · 🟠 -{cfg['deep_dist']:.0f}%~"
        f"-{cfg['mid_dist']:.0f}% · ⚪ 距高 >-{cfg['mid_dist']:.0f}% 但趋势未确认 · "
        f"🟢 站上 MA20 且 MA20>MA60"
    )
    lines.append("")
    if compare_md:
        lines.append(compare_md.rstrip())
        lines.append("")
    for level in LEVELS:
        sub = df[df["等级"] == level]
        lines.append(f"## {level} · {len(sub)} 只")
        lines.append("")
        if not len(sub):
            lines.append("（无）")
            lines.append("")
            continue
        cols = ["股票代码", "股票简称", "所处行业", "净利亿", "Q1", "Q2", "Q3", "ROE", "现金流", "距250高%", "20日新低"]
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("| " + " | ".join("---" for _ in cols) + " |")
        for _, r in sub.iterrows():
            lines.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
        lines.append("")

    lines.append("## 怎么用")
    lines.append("")
    lines.append("1. **🔴 深度背离**是观察名单，**不是买入信号** —— 股价还在新低时接刀，胜率很低。")
    lines.append("2. **升级为 🟢 止跌转好**（站上 MA20 且 MA20>MA60）才是分歧转一致，可以考虑建仓。")
    lines.append("3. 单只仓位 ≤2%，止损设在买入价 -10%。")
    lines.append("4. 半导体/元件/锂电这类强周期股，业绩改善可能只是「涨价 + 补库」，别当长期成长。")
    lines.append("5. 现金流弱的（<1）要额外警惕：利润改善但收不到钱，是周期股常见陷阱。")
    lines.append(
        "6. **⚪ 已修复**表示背离已经涨回去了（距高 >-20% 但趋势还没确认），"
        "这时再买就是追高，只做记录不动作。"
    )
    lines.append("")
    return "\n".join(lines)


_MOVE_COLS = ["股票代码", "股票简称", "上次", "本次", "上次距高%", "本次距高%", "Δ距高", "Q3", "_up"]
_CMP_COLS_DELTA = ["股票代码", "股票简称", "上次", "本次", "上次距高%", "本次距高%", "Δ距高", "Q3"]
_CMP_COLS_PLAIN = ["股票代码", "股票简称", "等级", "距250高%", "Q3"]


def _rel(path: Path) -> str:
    """项目内显示相对路径；--out-dir 指到项目外时退回绝对路径。"""
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _report_paths(out_dir: Path, date_str: str, board: str) -> Tuple[Path, Path, Path]:
    """报告三件套路径（md / csv / meta）。非 all 板块追加后缀，避免覆盖全市场报告。"""
    tag = date_str.replace("-", "") + ("" if board == "all" else f"_{board}")
    return out_dir / f"div_{tag}.md", out_dir / f"div_{tag}.csv", out_dir / f"div_{tag}.meta.json"


def find_previous(out_dir: Path, date_str: str, board: str) -> Optional[Tuple[Path, str]]:
    """找同板块、日期早于 date_str 的最近一份报告，返回 (csv 路径, 日期串)。"""
    suffix = "" if board == "all" else f"_{board}"
    pat = re.compile(rf"^div_(\d{{8}}){re.escape(suffix)}\.csv$")
    cur_tag = date_str.replace("-", "")
    hits: List[Tuple[str, Path]] = []
    for path in out_dir.glob("div_*.csv"):
        m = pat.match(path.name)
        if m and m.group(1) < cur_tag:
            hits.append((m.group(1), path))
    if not hits:
        return None
    tag, path = max(hits, key=lambda x: x[0])
    return path, f"{tag[:4]}-{tag[4:6]}-{tag[6:]}"


def _meta_warn(prev_meta_path: Path, cur_meta: Optional[dict]) -> Optional[str]:
    """口径漂移预警：板块或筛选参数变了，等级迁移就不能直接比。"""
    if not cur_meta or not prev_meta_path.exists():
        return None
    try:
        old = json.loads(prev_meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(old, dict):
        return None
    old_board = old.get("board")
    if old_board not in (None, cur_meta.get("board")):
        return f"上次板块 {old_board} ≠ 本次 {cur_meta.get('board')}，等级迁移不可直接比较"
    ocfg, ncfg = old.get("cfg", {}), cur_meta.get("cfg", {})
    keys = ("min_np_yi", "min_roe", "yoy_max", "deep_dist", "mid_dist")
    for key in keys:
        ov, nv = ocfg.get(key), ncfg.get(key)
        if ov is not None and nv is not None and float(ov) != float(nv):
            return f"上次口径 {key}={ov} ≠ 本次 {nv}，等级迁移仅供参考"
    return None


def compare_reports(
    cur: pd.DataFrame,
    prev_path: Path,
    cur_date: str,
    prev_date: str,
    cur_meta: Optional[dict] = None,
) -> Dict[str, object]:
    """把本次与上次报告按「等级迁移」分成五类：升级转好/其他升级/降级/新进入/退出。"""
    prev = pd.read_csv(prev_path, dtype={"股票代码": str})
    cur_idx = cur.set_index("股票代码")
    prev_idx = prev.set_index("股票代码")

    rows: List[dict] = []
    for code in cur_idx.index.intersection(prev_idx.index):
        pc, cc = prev_idx.loc[code], cur_idx.loc[code]
        p_lv, c_lv = str(pc["等级"]), str(cc["等级"])
        p_ord, c_ord = LEVEL_ORDER.get(p_lv), LEVEL_ORDER.get(c_lv)
        if p_ord is None or c_ord is None or p_ord == c_ord:
            continue
        rows.append(
            {
                "股票代码": code,
                "股票简称": cc["股票简称"],
                "上次": p_lv,
                "本次": c_lv,
                "上次距高%": float(pc["距250高%"]),
                "本次距高%": float(cc["距250高%"]),
                "Δ距高": round(float(cc["距250高%"]) - float(pc["距250高%"]), 1),
                "Q3": cc["Q3"],
                "_up": c_ord > p_ord,
            }
        )
    moved = pd.DataFrame(rows, columns=_MOVE_COLS)
    if len(moved):
        moved = moved.sort_values("Q3", ascending=False)

    entered = cur_idx.loc[cur_idx.index.difference(prev_idx.index)].reset_index()
    exited = prev_idx.loc[prev_idx.index.difference(cur_idx.index)].reset_index()
    return {
        "prev_date": prev_date,
        "cur_date": cur_date,
        "prev_total": int(len(prev)),
        "cur_total": int(len(cur)),
        "to_turned": moved[moved["本次"] == TURNED],
        "upgraded": moved[moved["_up"].astype(bool) & (moved["本次"] != TURNED)],
        "downgraded": moved[~moved["_up"].astype(bool)],
        "entered": entered[_CMP_COLS_PLAIN],
        "exited": exited[_CMP_COLS_PLAIN],
        "warn": _meta_warn(prev_path.with_suffix(".meta.json"), cur_meta),
    }


def _md_table(rows: pd.DataFrame, cols: Sequence[str]) -> List[str]:
    out = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    for _, r in rows.iterrows():
        out.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
    return out


def render_compare_md(res: Dict[str, object]) -> str:
    """渲染「与上次对比」章节。"""
    lines = [f"## 🔄 与上次对比（{res['prev_date']} → {res['cur_date']}）", ""]
    lines.append(f"- 上次 **{res['prev_total']}** 只 → 本次 **{res['cur_total']}** 只")
    if res.get("warn"):
        lines.append(f"- ⚠️ {res['warn']}")
    lines.append("")
    blocks = [
        ("🎯 升级到 🟢 止跌转好（这才是要盯的信号）", res["to_turned"], True),
        ("⬆️ 其他升级（背离收敛）", res["upgraded"], True),
        ("⬇️ 降级（背离加重 / 转好失败）", res["downgraded"], True),
        ("➕ 新进入", res["entered"], False),
        ("➖ 退出（业绩掉出连升 / 行情缺失）", res["exited"], False),
    ]
    for title, sub, with_delta in blocks:
        lines.append(f"### {title} · {len(sub)} 只")
        lines.append("")
        if not len(sub):
            lines.append("（无）")
            lines.append("")
            continue
        lines.extend(_md_table(sub, _CMP_COLS_DELTA if with_delta else _CMP_COLS_PLAIN))
        lines.append("")
    return "\n".join(lines)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="业绩连升 × 股价背离监控")
    ap.add_argument("--as-of", default=None, help="日期，默认今天")
    ap.add_argument("--db", default=str(DB_PATH), help="本地行情库")
    ap.add_argument("--board", choices=["all", "star", "main"], default="all", help="板块过滤")
    ap.add_argument("--min-np-yi", type=float, default=DEFAULTS["min_np_yi"], help="净利润下限（亿）")
    ap.add_argument("--min-roe", type=float, default=DEFAULTS["min_roe"], help="ROE 下限（%）")
    ap.add_argument("--yoy-max", type=float, default=DEFAULTS["yoy_max"], help="同比上限（排除低基数）")
    ap.add_argument("--deep-dist", type=float, default=DEFAULTS["deep_dist"], help="深度背离的距高阈值")
    ap.add_argument("--mid-dist", type=float, default=DEFAULTS["mid_dist"], help="背离中的距高阈值")
    ap.add_argument(
        "--compare",
        nargs="?",
        const="auto",
        default=None,
        metavar="YYYYMMDD",
        help="与历史报告对比（不带值=自动找同板块上一份）",
    )
    ap.add_argument("--refresh", action="store_true", help="强制刷新业绩缓存")
    ap.add_argument("--no-network", action="store_true", help="不联网，只用业绩缓存")
    ap.add_argument("--out-dir", default=None, help="产物目录")
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    cfg = dict(DEFAULTS)
    cfg.update(
        {
            "min_np_yi": args.min_np_yi,
            "min_roe": args.min_roe,
            "yoy_max": args.yoy_max,
            "deep_dist": args.deep_dist,
            "mid_dist": args.mid_dist,
        }
    )

    as_of = pd.Timestamp(args.as_of) if args.as_of else pd.Timestamp.now()
    quarters = recent_quarters(as_of, 3)
    if len(quarters) < 3:
        print("[error] 无法确定最近 3 个报告期", file=sys.stderr)
        return 2
    quarters = sorted(quarters)
    print(f"报告期：{quarters[0]} -> {quarters[1]} -> {quarters[2]}")

    frames: Dict[str, pd.DataFrame] = {}
    for q in quarters:
        df = load_earnings(q, refresh=args.refresh, no_network=args.no_network)
        if df is not None and len(df):
            frames[q] = df
    if len(frames) < 3:
        print("[error] 业绩快照不足 3 期（可去掉 --no-network 或加 --refresh）", file=sys.stderr)
        return 2

    sel = build_turning(frames, cfg, args.board)
    print(f"业绩连升命中：{len(sel)} 只")
    if not len(sel):
        print("[warn] 无命中，可放宽 --min-np-yi / --min-roe")
        return 0

    pm = price_metrics(Path(args.db), sel["股票代码"].tolist())
    sel = sel.merge(pm, on="股票代码", how="inner")
    if not len(sel):
        print("[warn] 无行情匹配（本地库缺少这些代码）")
        return 0

    sel["等级"] = sel.apply(lambda r: classify(r, cfg), axis=1)
    out = pd.DataFrame(
        {
            "股票代码": sel["股票代码"],
            "股票简称": sel["股票简称"],
            "所处行业": sel["所处行业"],
            "净利亿": (sel["np"] / 1e8).round(2),
            "Q1": sel["y1"].round(1),
            "Q2": sel["y2"].round(1),
            "Q3": sel["y3"].round(1),
            "ROE": sel["roe"].round(1),
            "现金流": sel["cfps"].round(2),
            "距250高%": sel["距250高%"],
            "20日新低": sel["20日新低"],
            "等级": sel["等级"],
        }
    )
    out["_o"] = out["等级"].map(LEVEL_ORDER)
    out = out.sort_values(["_o", "Q3"], ascending=[True, False]).drop(columns="_o")

    date_str = str(pd.Timestamp(args.as_of).date()) if args.as_of else str(as_of.date())
    out_dir = Path(args.out_dir) if args.out_dir else OUT_ROOT
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path, csv_path, meta_path = _report_paths(out_dir, date_str, args.board)

    cur_meta = {"date": date_str, "board": args.board, "cfg": cfg, "quarters": list(quarters)}
    compare_md = ""
    cmp_res: Optional[Dict[str, object]] = None
    if args.compare:
        prev = None
        if args.compare == "auto":
            prev = find_previous(out_dir, date_str, args.board)
        else:
            prev_tag = str(args.compare).replace("-", "")
            cand = _report_paths(out_dir, prev_tag, args.board)[1]
            if cand.exists():
                prev = (cand, f"{prev_tag[:4]}-{prev_tag[4:6]}-{prev_tag[6:]}")
            else:
                print(f"[warn] 找不到 {cand.name}")
        if prev is None:
            print("[warn] 无可对比的历史报告（首次运行或板块不同）")
        else:
            cmp_res = compare_reports(out, prev[0], date_str, prev[1], cur_meta)
            compare_md = render_compare_md(cmp_res)

    md_path.write_text(
        render_md(out, date_str, (quarters[0], quarters[1], quarters[2]), cfg, compare_md),
        encoding="utf-8",
    )
    out.to_csv(csv_path, index=False)
    meta_path.write_text(json.dumps(cur_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print("")
    for level in LEVELS:
        sub = out[out["等级"] == level]
        print(f"{level}: {len(sub)} 只")
        for _, r in sub.head(6).iterrows():
            print(
                f"  {r['股票代码']} {str(r['股票简称'])[:6]:<7s} Q3 {r['Q3']:>7.1f}%"
                f" | 距高 {r['距250高%']:>6.1f}% | ROE {r['ROE']:>4.1f}% | 现金流 {r['现金流']:.2f}"
            )
    if cmp_res is not None:
        print("")
        print(f"—— 与上次（{cmp_res['prev_date']}）对比 ——")
        up = cmp_res["to_turned"]
        print(f"🎯 升级到 🟢: {len(up)} 只")
        for _, r in up.iterrows():
            print(
                f"  {r['股票代码']} {str(r['股票简称'])[:6]:<7s} {r['上次']} → {r['本次']}"
                f" | 距高 {r['上次距高%']:>6.1f}% → {r['本次距高%']:>6.1f}%"
                f" | Q3 {r['Q3']:>7.1f}%"
            )
        print(
            f"⬆️ 其他升级 {len(cmp_res['upgraded'])} · ⬇️ 降级 {len(cmp_res['downgraded'])}"
            f" · ➕ 新进入 {len(cmp_res['entered'])} · ➖ 退出 {len(cmp_res['exited'])}"
        )
    print(f"\n报告 -> {_rel(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
