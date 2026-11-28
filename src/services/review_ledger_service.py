# -*- coding: utf-8 -*-
"""复盘验证账本：把「每天复盘里说能看 / 不能看的票」用真实前向收益结账。

数据来源不新建表：直接读 ``replay_stats_service.collect_samples``（内部是
``research_tracks`` + ``research_track_events`` 的 T+1/T+3/T+5 测量），
再按「来源（signal）」与「当日情绪档」切分。

口径：
- 只统计 ``sample_kind=forward``（真实前向；回放样本另算）；
- 收益为「信号日次一交易日开盘进场」，与回测一致；
- ``T+3`` 未到期的不计入均值，只计入「待到期」列，避免用半截数据自我安慰。
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services import market_breadth, turn_signal_context
from src.services.lhb_review_tracking import bucket_labels, bucket_signal_map
from src.services.replay_stats_service import (
    DEFAULT_DB,
    SIGNAL_LABELS,
    collect_samples,
    signal_label,
)

DEFAULT_WINDOW = 60
LHB_PREFIX = "lhb_"
COLD_LABEL = "退潮"


def _trading_dates(db_path: Path, as_of: str, window: int) -> List[str]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT date FROM stock_daily WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (as_of, window),
        ).fetchall()
    finally:
        con.close()
    return [str(row[0])[:10] for row in reversed(rows)]


def _stat(values: List[float]) -> Optional[Dict[str, float]]:
    if not values:
        return None
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean": sum(values) / len(values),
        "median": ordered[len(ordered) // 2],
        "win": sum(1 for v in values if v > 0) / len(values),
    }


def _label_of(source: str) -> str:
    return bucket_labels().get(source) or signal_label(source) or SIGNAL_LABELS.get(source, source)


def build_ledger(
    as_of: str,
    *,
    window: int = DEFAULT_WINDOW,
    db_path: Path = DEFAULT_DB,
    detail_limit: Optional[int] = None,
) -> Dict[str, Any]:
    dates = _trading_dates(db_path, as_of, window)
    keep = set(dates)
    all_samples = [s for s in collect_samples(db_path, as_of=as_of) if str(s.get("signal_date")) in keep]
    samples = [s for s in all_samples if s.get("sample_kind") == "forward"]
    replay_samples = [s for s in all_samples if s.get("sample_kind") != "forward"]
    breadth = market_breadth.compute_map(db_path, dates)
    sample_days = sorted({str(s.get("signal_date")) for s in samples + replay_samples})
    verdicts: Dict[str, str] = {}
    for day in sample_days:
        try:
            verdicts[day] = turn_signal_context.state_of(turn_signal_context.evaluate_for(day))
        except Exception:  # noqa: BLE001 - 缺复盘缓存时该日按「其它阶段」处理
            verdicts[day] = ""

    def _group(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return _aggregate(items, breadth, verdicts, detail_limit=detail_limit)

    rows = _group(samples)
    replay_rows = [row for row in _group(replay_samples) if row["family"] == "lhb"]

    return {
        "as_of": as_of,
        "window": window,
        "dates": len(dates),
        "generated_at": date.today().isoformat(),
        "coverage": {
            "samples": len(samples),
            "replay_samples": len(replay_samples),
            "sources": len(rows),
            "matured": sum(r["matured"] for r in rows),
            "replay_matured": sum(r["matured"] for r in replay_rows),
            "cold_days": sum(1 for day in dates if (breadth.get(day) or {}).get("label") == COLD_LABEL),
            "verdicts": {day: verdict for day, verdict in verdicts.items() if verdict},
        },
        "rows": rows,
        "replay_rows": replay_rows,
        "breadth_latest": breadth.get(as_of) or (breadth.get(dates[-1]) if dates else {}),
    }


def _aggregate(
    samples: List[Dict[str, Any]],
    breadth: Dict[str, Dict[str, Any]],
    verdicts: Optional[Dict[str, str]] = None,
    *,
    detail_limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    bucket_of = bucket_signal_map()
    by_source: Dict[str, Dict[str, Any]] = {}
    for sample in samples:
        source = str(sample.get("source") or "")
        if not source:
            continue
        item = by_source.setdefault(
            source,
            {"source": source, "label": _label_of(source), "family": "lhb" if source.startswith(LHB_PREFIX) else "signal",
             "samples": [], "cold": [], "warm": [], "flushing": [], "other": []},
        )
        item["samples"].append(sample)
        day = str(sample.get("signal_date"))
        day_label = (breadth.get(day) or {}).get("label")
        if day_label == COLD_LABEL:
            item["cold"].append(sample)
        else:
            item["warm"].append(sample)
        verdict = (verdicts or {}).get(day) or ""
        if verdict == "flushing":
            item["flushing"].append(sample)
        else:
            item["other"].append(sample)

    rows: List[Dict[str, Any]] = []
    for source, item in by_source.items():
        def _collect(group: List[Dict[str, Any]], field: str) -> List[float]:
            return [float(s[field]) for s in group if s.get(field) is not None]

        r3_all = _collect(item["samples"], "ret3")
        # 明细：只给具体是哪一只、哪一天进的、后来多少，界面才能点进去看
        # detail_limit=None 表示不截断（用户要求账本里能看到全部样本）
        detail_source = sorted(
            (sample for sample in item["samples"] if sample.get("code")),
            key=lambda sample: (str(sample.get("signal_date") or ""), str(sample.get("code") or "")),
            reverse=True,
        )
        if detail_limit is not None:
            detail_source = detail_source[: max(0, detail_limit)]
        rows.append(
            {
                "source": source,
                "label": item["label"],
                "family": item["family"],
                "bucket": bucket_of.get(source),
                "n": len(item["samples"]),
                "matured": len(r3_all),
                "pending": len(item["samples"]) - len(r3_all),
                "ret1": _stat(_collect(item["samples"], "ret1")),
                "ret3": _stat(r3_all),
                "cold_ret3": _stat(_collect(item["cold"], "ret3")),
                "warm_ret3": _stat(_collect(item["warm"], "ret3")),
                "flushing_ret3": _stat(_collect(item["flushing"], "ret3")),
                "other_ret3": _stat(_collect(item["other"], "ret3")),
                "details": [
                    {
                        "code": sample.get("code"),
                        "signal_date": sample.get("signal_date"),
                        "entry_close": sample.get("entry_close"),
                        "ret1": sample.get("ret1"),
                        "ret3": sample.get("ret3"),
                        "ret5": sample.get("ret5"),
                        "matured": sample.get("ret3") is not None,
                        "quality": sample.get("quality"),
                        "sample_kind": sample.get("sample_kind"),
                    }
                    for sample in detail_source
                ],
            }
        )
    rows.sort(key=lambda r: (-r["n"], r["source"]))
    return rows


def _pct(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:+.{digits}f}%"


def _cell(item: Optional[Dict[str, float]]) -> str:
    if not item:
        return "—"
    return f"{_pct(item['mean'])}(n={item['n']})"


def _verdict_brief(verdicts: Dict[str, str]) -> str:
    if not verdicts:
        return "—"
    counts: Dict[str, int] = {}
    for verdict in verdicts.values():
        counts[verdict] = counts.get(verdict, 0) + 1
    labels = {"confirmed": "确认", "emerging": "初现", "flushing": "出清中"}
    return "、".join(f"{labels.get(k, k)} {v} 天" for k, v in sorted(counts.items(), key=lambda x: -x[1]))


def render_markdown(payload: Dict[str, Any]) -> str:
    cov = payload["coverage"]
    lines: List[str] = []
    lines.append(f"# 复盘验证账本（截至 {payload['as_of']}，近 {payload['window']} 个交易日）")
    lines.append("")
    lines.append(
        f"真实前向样本 {cov['samples']} 条 / {cov['sources']} 个来源（已到期 {cov['matured']} 条）；"
        f"补录样本 {cov.get('replay_samples', 0)} 条（已到期 {cov.get('replay_matured', 0)} 条）；"
        f"窗口内退潮日 {cov['cold_days']} 天；样本日阶段分布 {_verdict_brief(cov.get('verdicts') or {})}。"
    )
    lines.append("")
    lines.append(
        "> 这是**账本不是榜单**：只回答「之前复盘说的名单，后来到底赚没赚」。"
        "T+3 未到期的不计入均值；`出清中/其它阶段` 按信号当日的转折确认信号（market_turn_signal）。"
    )
    lines.append("")

    lhb = [r for r in payload["rows"] if r["family"] == "lhb"]
    others = [r for r in payload["rows"] if r["family"] != "lhb"]
    replay = payload.get("replay_rows") or []

    lines.append("## 一、龙虎榜分档（真实前向样本）")
    lines.append("")
    if not lhb:
        lines.append(
            "还没有真实前向样本（今晚新建的跟踪要等下一交易日回填后才会出现）。"
            "下面 1.2 是**补录**出来的历史回溯，可先用它判断分档有没有区分度。"
        )
    else:
        lines.append("| 分档 | 样本 | 已到期 | T+1 | T+3 | T+3 胜率 | 出清中 T+3 | 其它阶段 T+3 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for row in lhb:
            lines.append(
                "| {label} | {n} | {matured} | {r1} | {r3} | {win} | {cold} | {warm} |".format(
                    label=row["label"],
                    n=row["n"],
                    matured=row["matured"],
                    r1=_pct((row["ret1"] or {}).get("mean")) if row["ret1"] else "—",
                    r3=_pct((row["ret3"] or {}).get("mean")) if row["ret3"] else "—",
                    win=_pct((row["ret3"] or {}).get("win"), 0) if row["ret3"] else "—",
                    cold=_cell(row.get("flushing_ret3")),
                    warm=_cell(row.get("other_ret3")),
                )
            )
    lines.append("")

    if replay:
        lines.append("### 1.2 补录样本（用今天的规则回溯最近名单，历史性质）")
        lines.append("")
        lines.append("| 分档 | 样本 | 已到期 | T+1 | T+3 | T+3 中位 | T+3 胜率 | 出清中 T+3 | 其它阶段 T+3 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for row in replay:
            lines.append(
                "| {label} | {n} | {matured} | {r1} | {r3} | {med} | {win} | {cold} | {warm} |".format(
                    label=row["label"],
                    n=row["n"],
                    matured=row["matured"],
                    r1=_pct((row["ret1"] or {}).get("mean")) if row["ret1"] else "—",
                    r3=_pct((row["ret3"] or {}).get("mean")) if row["ret3"] else "—",
                    med=_pct((row["ret3"] or {}).get("median")) if row["ret3"] else "—",
                    win=_pct((row["ret3"] or {}).get("win"), 0) if row["ret3"] else "—",
                    cold=_cell(row.get("flushing_ret3")),
                    warm=_cell(row.get("other_ret3")),
                )
            )
        lines.append("")
        lines.append("> 补录 = 事后用同一套规则给历史日期打标签再测收益，**不是**当时的实时判断；")
        lines.append("> 用来判断「分档有没有区分度」，不能当成实盘成绩。")
        lines.append("")

    if others:
        lines.append("## 二、方法层 / 其它信号")
        lines.append("")
        lines.append("| 来源 | 样本 | 已到期 | T+1 | T+3 | T+3 胜率 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for row in others:
            lines.append(
                "| {label} | {n} | {matured} | {r1} | {r3} | {win} |".format(
                    label=row["label"],
                    n=row["n"],
                    matured=row["matured"],
                    r1=_pct((row["ret1"] or {}).get("mean")) if row["ret1"] else "—",
                    r3=_pct((row["ret3"] or {}).get("mean")) if row["ret3"] else "—",
                    win=_pct((row["ret3"] or {}).get("win"), 0) if row["ret3"] else "—",
                )
            )
        lines.append("")

    lines.append("## 三、怎么读")
    lines.append("")
    lines.append("- 看 **已到期** 列：样本太少的档位（n < 20）先不下结论；")
    lines.append("- 比较 **出清中 vs 其它阶段**：出清中明显更差，说明这一档要按情绪打折；")
    lines.append("- 「不看档 / 在撤档」是对照组：如果它们和观察档差不多，说明这套分档没有区分度；")
    lines.append("- 账本会随每个交易日自动变长，不需要手填。")
    lines.append("")
    return "\n".join(lines)
