#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A股股权质押风险快扫（最小版）。

用户口径（2026-12-09）：
- 只想知道「大股东质押情况 + 再跌多少触及平仓线」，用来判断下跌是否会自我强化；
- 不做全市场 257 页逐笔明细（约 6 分钟），只对质押比例靠前的一批股票拉明细；
- 输出事实与名单，不预测指数点位。

数据源（akshare / 东方财富）：
- ``stock_gpzy_pledge_ratio_em(date=YYYYMMDD)``：全市场周频质押比例；
- ``stock_gpzy_individual_pledge_ratio_detail_em(symbol=code)``：个股逐笔质押，
  含股东名称 / 质押机构 / 质押日收盘价 / 预估平仓线 / 状态。

口径限制：
- 东财「预估平仓线」实测恒为「质押日收盘价 × 0.56」（相当于质押率 40% × 平仓线
  140% 的中位假设），不是质押合同里的真实平仓线，只能用于横向排序与情景参考；
- 质押明细有滞后，且可能提前解押、补充质押；停牌股最新价缺失时不参与计算。

用法：
    ./.venv-linux/bin/python scripts/pledge_risk_scan.py
    ./.venv-linux/bin/python scripts/pledge_risk_scan.py --date 20261204 --top 50 --min-ratio 40
    ./.venv-linux/bin/python scripts/pledge_risk_scan.py --no-detail
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import akshare as ak  # noqa: E402

from data_provider.akshare_fetcher import akshare_call_with_timeout_retry  # noqa: E402

OUT_DIR = PROJECT_ROOT / "data" / "pledge"
CALL_TIMEOUT_SECONDS = 60.0
CALL_ATTEMPTS = 2
CALL_BACKOFF_SECONDS = 1.5

BUCKET_ORDER: Tuple[str, ...] = (">=50%", "40-50%", "30-40%", "20-30%", "<20%")

logger = logging.getLogger("pledge_risk")


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A股股权质押风险快扫（最小版）")
    parser.add_argument("--date", help="质押比例数据日 YYYYMMDD；缺省自动回溯最近可用日")
    parser.add_argument("--top", type=int, default=50, help="拉取逐笔明细的高质押股数量（默认 50）")
    parser.add_argument(
        "--min-ratio",
        type=float,
        default=30.0,
        help="进入明细抽样的最低质押比例，单位 %%（默认 30）",
    )
    parser.add_argument(
        "--alert-buffer",
        type=float,
        default=15.0,
        help="距估算平仓线缓冲低于该值列入提示，单位 %%（默认 15）",
    )
    parser.add_argument("--no-detail", action="store_true", help="只统计全市场比例，不拉个股明细")
    parser.add_argument("--lookback-days", type=int, default=15, help="自动回溯天数（默认 15）")
    parser.add_argument("--refresh", action="store_true", help="忽略本地缓存重新拉取")
    return parser.parse_args(argv)


def _call(func, call_name: str, **kwargs: Any):
    return akshare_call_with_timeout_retry(
        func,
        timeout=CALL_TIMEOUT_SECONDS,
        call_name=call_name,
        attempts=CALL_ATTEMPTS,
        backoff_seconds=CALL_BACKOFF_SECONDS,
        **kwargs,
    )


def _ratio_cache_path(day: str) -> Path:
    return OUT_DIR / f"pledge_ratio_{day}.csv"


def _fetch_ratio(day: str, refresh: bool) -> Optional[pd.DataFrame]:
    cache = _ratio_cache_path(day)
    if cache.exists() and not refresh:
        try:
            df = pd.read_csv(cache, dtype={"股票代码": str})
            if not df.empty:
                return df
        except Exception as exc:  # 缓存损坏时回退到远端
            logger.warning("读取质押比例缓存失败 %s: %s", cache, exc)
    try:
        df = _call(ak.stock_gpzy_pledge_ratio_em, f"pledge_ratio_{day}", date=day)
    except Exception as exc:
        logger.warning("质押比例 %s 拉取失败: %s", day, exc)
        return None
    if df is None or df.empty:
        return None
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache, index=False, encoding="utf-8-sig")
    return df


def _find_latest_ratio(
    start_day: str,
    lookback_days: int,
    refresh: bool,
) -> Tuple[Optional[str], Optional[pd.DataFrame]]:
    cursor = datetime.strptime(start_day, "%Y%m%d").date()
    for _ in range(max(1, int(lookback_days))):
        if cursor.weekday() < 5:
            day = cursor.strftime("%Y%m%d")
            df = _fetch_ratio(day, refresh)
            if df is not None:
                return day, df
        cursor -= timedelta(days=1)
    return None, None


def _normalize_ratio_df(df: pd.DataFrame) -> pd.DataFrame:
    work = df.copy()
    work["股票代码"] = work["股票代码"].astype(str).str.zfill(6)
    for column in (
        "质押比例",
        "质押股数",
        "质押市值",
        "质押笔数",
        "无限售股质押数",
        "限售股质押数",
        "近一年涨跌幅",
    ):
        if column in work.columns:
            work[column] = pd.to_numeric(work[column], errors="coerce")
    return work


def _bucket_label(ratio: float) -> str:
    if ratio >= 50:
        return ">=50%"
    if ratio >= 40:
        return "40-50%"
    if ratio >= 30:
        return "30-40%"
    if ratio >= 20:
        return "20-30%"
    return "<20%"


def _market_summary(df: pd.DataFrame) -> Dict[str, Any]:
    ratio = df["质押比例"].fillna(0.0)
    # 东财「质押市值」单位为万元，这里统一换算成亿元
    mv_yi = (df["质押市值"].fillna(0.0) / 10000.0).astype(float)

    buckets: Dict[str, Dict[str, Any]] = {}
    labels = ratio.map(_bucket_label)
    for label in BUCKET_ORDER:
        mask = labels == label
        buckets[label] = {
            "count": int(mask.sum()),
            "mv_yi": round(float(mv_yi[mask].sum()), 2),
        }

    total_mv = float(mv_yi.sum())
    summary: Dict[str, Any] = {
        "pledged_count": int(len(df)),
        "total_pledge_mv_yi": round(total_mv, 2),
        "mv_weighted_ratio_pct": round(
            float((ratio * mv_yi).sum() / total_mv), 2
        )
        if total_mv > 0
        else None,
        "buckets": buckets,
    }

    if "所属行业" in df.columns:
        industry = (
            pd.DataFrame({"industry": df["所属行业"].fillna("未分类"), "mv": mv_yi})
            .groupby("industry")["mv"]
            .sum()
            .sort_values(ascending=False)
            .head(8)
        )
        summary["top_industries"] = [
            {"industry": str(name), "mv_yi": round(float(value), 2)}
            for name, value in industry.items()
        ]
    return summary


def _detail_cache_path(day: str, code: str) -> Path:
    return OUT_DIR / "detail" / day / f"{code}.json"


def _fetch_detail(day: str, code: str, refresh: bool) -> Optional[pd.DataFrame]:
    cache = _detail_cache_path(day, code)
    if cache.exists() and not refresh:
        try:
            records = json.loads(cache.read_text(encoding="utf-8"))
            if records:
                return pd.DataFrame(records)
        except Exception as exc:
            logger.warning("读取质押明细缓存失败 %s: %s", cache, exc)
    try:
        df = _call(
            ak.stock_gpzy_individual_pledge_ratio_detail_em,
            f"pledge_detail_{code}",
            symbol=code,
        )
    except Exception as exc:
        logger.warning("%s 质押明细拉取失败: %s", code, exc)
        return None
    if df is None or df.empty:
        return None
    cache.parent.mkdir(parents=True, exist_ok=True)
    records = json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso"))
    cache.write_text(
        json.dumps(records, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return df


def _years_since(start_text: str, today: date) -> Optional[float]:
    raw = (start_text or "").strip()[:10]
    if not raw:
        return None
    try:
        start = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None
    return round((today - start).days / 365.25, 1)


def _detail_metrics(df: pd.DataFrame, today: date) -> Optional[Dict[str, Any]]:
    if df is None or df.empty:
        return None
    work = df.copy()
    if "状态" in work.columns:
        status = work["状态"].astype(str).str.strip()
        work = work[(status == "未解押") | (status.isin(["", "nan", "None", "NaT"]))]
    if work.empty:
        return None

    for column in (
        "质押股份数量",
        "占所持股份比例",
        "占总股本比例",
        "最新价",
        "质押日收盘价",
        "预估平仓线",
    ):
        if column in work.columns:
            work[column] = pd.to_numeric(work[column], errors="coerce")
    work = work[(work["最新价"] > 0) & (work["预估平仓线"] > 0)]
    if work.empty:
        return None

    # 缓冲 = 现价相对预估平仓线还有多少下跌空间；负数表示已跌破估算线
    work["buffer_pct"] = (work["最新价"] - work["预估平仓线"]) / work["最新价"] * 100.0
    work["price_vs_pledge_pct"] = (
        work["最新价"] / work["质押日收盘价"] - 1.0
    ) * 100.0

    nearest = work.loc[work["buffer_pct"].idxmin()]
    top = work.loc[work["质押股份数量"].idxmax()]

    def _num(row: pd.Series, key: str, nd: int = 2) -> Optional[float]:
        value = row.get(key)
        if value is None or pd.isna(value):
            return None
        return round(float(value), nd)

    def _text(row: pd.Series, key: str) -> str:
        value = row.get(key)
        if value is None or pd.isna(value):
            return ""
        return str(value)

    return {
        "price": _num(nearest, "最新价", 2),
        "nearest_buffer_pct": _num(nearest, "buffer_pct", 2),
        "nearest_line": _num(nearest, "预估平仓线", 3),
        "nearest_pledge_close": _num(nearest, "质押日收盘价", 3),
        "price_vs_pledge_pct": _num(nearest, "price_vs_pledge_pct", 2),
        "nearest_holder": _text(nearest, "股东名称"),
        "nearest_pledgor": _text(nearest, "质押机构"),
        "nearest_start": _text(nearest, "质押开始日期")[:10],
        "nearest_years": _years_since(_text(nearest, "质押开始日期"), today),
        "active_pledges": int(len(work)),
        "active_shares_wan": round(float(work["质押股份数量"].fillna(0).sum()), 2),
        "pledged_pct_max": _num(top, "占总股本比例", 2),
        "top_holder": _text(top, "股东名称"),
        "top_holder_ratio_pct": _num(top, "占所持股份比例", 2),
    }


def _scan_details(
    ratio_df: pd.DataFrame,
    day: str,
    args: argparse.Namespace,
    today: date,
) -> List[Dict[str, Any]]:
    candidates = ratio_df[ratio_df["质押比例"] >= float(args.min_ratio)]
    candidates = candidates.sort_values("质押比例", ascending=False).head(max(1, int(args.top)))
    total = len(candidates)
    records: List[Dict[str, Any]] = []
    for index, (_, row) in enumerate(candidates.iterrows(), start=1):
        code = str(row["股票代码"]).zfill(6)
        name = str(row.get("股票简称") or "")
        logger.info("[%d/%d] %s %s 质押比例 %.2f%%", index, total, code, name, row["质押比例"])
        detail = _fetch_detail(day, code, args.refresh)
        metrics = _detail_metrics(detail, today) if detail is not None else None
        if metrics is None:
            logger.warning("%s %s 无可用未解押明细，跳过", code, name)
            continue
        records.append(
            {
                "code": code,
                "name": name,
                "industry": str(row.get("所属行业") or ""),
                "pledge_ratio_pct": round(float(row["质押比例"]), 2),
                "pledge_mv_yi": round(float(row.get("质押市值") or 0.0) / 10000.0, 2),
                **metrics,
            }
        )
    records.sort(key=lambda item: (item["nearest_buffer_pct"], -item["pledge_ratio_pct"]))
    return records


def _fmt(value: Any, nd: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{nd}f}"
    return str(value)


def _buffer_text(item: Dict[str, Any]) -> str:
    buffer = item.get("nearest_buffer_pct")
    if buffer is None:
        return "-"
    if buffer <= 0:
        return "已跌破"
    return f"+{buffer:.2f}%"


def _pct_text(value: Any, nd: int = 2) -> str:
    if value is None:
        return "-"
    return f"{float(value):.{nd}f}%"


def _render_markdown(payload: Dict[str, Any], args: argparse.Namespace) -> str:
    market = payload["market"]
    records = payload["stocks"]
    alerts = payload["alerts"]

    lines: List[str] = []
    lines.append(f"# A股质押风险快扫（数据日 {payload['data_date']}）")
    lines.append("")
    lines.append(
        "> 口径：全市场周频质押比例 + 高质押股逐笔明细；"
        "「预估平仓线」= 东财按质押日收盘价 × 0.56 的固定估算，"
        "不是质押合同里的真实平仓线，只能做横向排序与情景参考。"
    )
    lines.append(
        "> 注意：多年前的质押未做除权调整，质押日收盘价会明显偏高，"
        "估算线容易显示「已跌破」；优先看「现价较质押日」和「质押日」两列，"
        "再结合估算线判断新旧质押的安全垫。"
    )
    lines.append("")

    lines.append("## 全市场")
    lines.append("")
    lines.append(
        f"- 有质押股票：**{market['pledged_count']}** 只；"
        f"质押市值合计：**{_fmt(market['total_pledge_mv_yi'])}** 亿元"
    )
    if market.get("mv_weighted_ratio_pct") is not None:
        lines.append(
            f"- 市值加权平均质押比例：**{_fmt(market['mv_weighted_ratio_pct'])}%**"
        )
    for label in BUCKET_ORDER:
        bucket = market["buckets"][label]
        lines.append(
            f"- 质押比例 {label}：{bucket['count']} 只 / {_fmt(bucket['mv_yi'])} 亿元"
        )
    if market.get("top_industries"):
        top_industries = "、".join(
            f"{item['industry']} {_fmt(item['mv_yi'])} 亿"
            for item in market["top_industries"][:5]
        )
        lines.append(f"- 质押市值前五行业：{top_industries}")
    lines.append("")

    if not args.no_detail:
        lines.append(f"## 距估算平仓线最近的高质押股（抽样 {len(records)} 只）")
        lines.append("")
        lines.append(
            f"抽样口径：质押比例 ≥ {_fmt(args.min_ratio, 0)}%，按质押比例降序取前 "
            f"{args.top} 只，再按「现价距预估平仓线缓冲」升序排列。"
        )
        lines.append("")
        if records:
            lines.append(
                "| 代码 | 名称 | 质押比例 | 现价较质押日 | 距估算线 | 现价 | 估算线 | "
                "最近一笔股东 | 质押日 | 质押年数 | 质押机构 | 未解押笔数 |"
            )
            lines.append(
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: | --- | ---: |"
            )
            for item in records:
                lines.append(
                    "| {code} | {name} | {ratio}% | {drop} | {buffer} | {price} | {line} | "
                    "{holder} | {start} | {years} | {pledgor} | {count} |".format(
                        code=item["code"],
                        name=item["name"],
                        ratio=_fmt(item["pledge_ratio_pct"]),
                        drop=_pct_text(item["price_vs_pledge_pct"]),
                        buffer=_buffer_text(item),
                        price=_fmt(item["price"]),
                        line=_fmt(item["nearest_line"], 3),
                        holder=item["nearest_holder"] or "-",
                        start=item["nearest_start"] or "-",
                        years=_fmt(item.get("nearest_years"), 1),
                        pledgor=item["nearest_pledgor"] or "-",
                        count=item["active_pledges"],
                    )
                )
        else:
            lines.append("_本次没有拉到可用的未解押明细。_")
        lines.append("")

        lines.append("## 提示名单")
        lines.append("")
        if alerts:
            lines.append(
                f"缓冲 ≤ {_fmt(args.alert_buffer, 0)}% 的股票 **{len(alerts)}** 只"
                f"（合计质押市值 {_fmt(sum(item['pledge_mv_yi'] for item in alerts))} 亿元）："
            )
            lines.append("")
            for item in alerts:
                if item["nearest_buffer_pct"] <= 0:
                    state = (
                        "已跌破估算线（现价较质押日 "
                        f"{_pct_text(item['price_vs_pledge_pct'])}）"
                    )
                else:
                    state = f"距估算线 {item['nearest_buffer_pct']:.2f}%"
                years = item.get("nearest_years")
                age = f"，约 {years:.1f} 年" if years is not None else ""
                lines.append(
                    f"- {item['code']} {item['name']}：质押比例 "
                    f"{item['pledge_ratio_pct']:.2f}%，{state}；最近一笔为 "
                    f"{item['nearest_holder'] or '未知股东'} 质押给 "
                    f"{item['nearest_pledgor'] or '未知机构'}"
                    f"（{item['nearest_start'] or '日期未知'}{age}）"
                )
        else:
            lines.append(f"_抽样范围内没有缓冲 ≤ {_fmt(args.alert_buffer, 0)}% 的股票。_")
        lines.append("")

    below = sum(1 for item in records if item["nearest_buffer_pct"] <= 0)
    near = sum(1 for item in records if 0 < item["nearest_buffer_pct"] <= args.alert_buffer)
    recent = [
        item
        for item in records
        if item.get("nearest_years") is not None and item["nearest_years"] <= 3
    ]
    recent_below = sum(1 for item in recent if item["nearest_buffer_pct"] <= 0)
    recent_near = sum(
        1 for item in recent if 0 < item["nearest_buffer_pct"] <= args.alert_buffer
    )
    if below + near >= 10:
        label = "偏高（局部）"
    elif below + near >= 5:
        label = "需要留意（局部）"
    else:
        label = "暂不突出"
    lines.append("## 一句话结论")
    lines.append("")
    lines.append(
        f"- 抽样范围内：已跌破估算线 **{below}** 只，仍在线上但缓冲 ≤ "
        f"{_fmt(args.alert_buffer, 0)}% 的另有 **{near}** 只，风险温度判断为 **{label}**。"
    )
    lines.append(
        f"- 其中近 3 年内质押的 **{len(recent)}** 只：已跌破 **{recent_below}** 只，"
        f"缓冲 ≤ {_fmt(args.alert_buffer, 0)}% 的另有 **{recent_near}** 只；"
        "这一组受除权失真影响小，更值得跟踪。"
    )
    lines.append(
        "- 这只说明「哪些高质押股离强平更近」，不说明大盘点位；"
        "真实平仓线以质押合同为准，估算线仅用于排序。"
    )
    lines.append("")
    return "\n".join(lines)


def _write_outputs(payload: Dict[str, Any], markdown: str) -> Tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    day = payload["data_date"]
    json_path = OUT_DIR / f"pledge_risk_{day}.json"
    md_path = OUT_DIR / f"pledge_risk_{day}.md"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    md_path.write_text(markdown, encoding="utf-8")
    return md_path, json_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    today = date.today()
    if args.date:
        day: Optional[str] = args.date
        ratio_df = _fetch_ratio(day, args.refresh)
        if ratio_df is None:
            logger.error("数据日 %s 没有可用质押比例，请换一个交易日", day)
            return 2
    else:
        day, ratio_df = _find_latest_ratio(
            today.strftime("%Y%m%d"),
            args.lookback_days,
            args.refresh,
        )
        if day is None or ratio_df is None:
            logger.error("最近 %s 天没有可用质押比例数据", args.lookback_days)
            return 2

    ratio_df = _normalize_ratio_df(ratio_df)
    market = _market_summary(ratio_df)
    records = [] if args.no_detail else _scan_details(ratio_df, day, args, today)
    alerts = [item for item in records if item["nearest_buffer_pct"] <= args.alert_buffer]

    payload: Dict[str, Any] = {
        "data_date": day,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "params": {
            "top": args.top,
            "min_ratio": args.min_ratio,
            "alert_buffer": args.alert_buffer,
            "detail": not args.no_detail,
        },
        "method": (
            "东方财富周频质押比例 + 个股逐笔质押明细；"
            "预估平仓线=质押日收盘价×0.56（固定估算，非合同真实值）"
        ),
        "market": market,
        "stocks": records,
        "alerts": alerts,
    }

    markdown = _render_markdown(payload, args)
    md_path, json_path = _write_outputs(payload, markdown)

    print("")
    print(f"数据日: {day}")
    print(
        f"全市场: {market['pledged_count']} 只有质押，"
        f"质押市值 {_fmt(market['total_pledge_mv_yi'])} 亿元"
    )
    for label in BUCKET_ORDER:
        bucket = market["buckets"][label]
        print(f"  {label}: {bucket['count']} 只 / {_fmt(bucket['mv_yi'])} 亿元")
    if records:
        below = sum(1 for item in records if item["nearest_buffer_pct"] <= 0)
        print(
            f"抽样 {len(records)} 只高质押股：已跌破估算线 {below} 只，"
            f"缓冲 ≤{_fmt(args.alert_buffer, 0)}% 共 {len(alerts)} 只"
        )
    print(f"报告: {md_path}")
    print(f"JSON: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
