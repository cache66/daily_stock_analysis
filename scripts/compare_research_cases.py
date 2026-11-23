# -*- coding: utf-8 -*-
"""B2-3 案例对照：同一类事件下，多个研究案的前向表现横向对照。

用途：判断「这类事件值不值得继续跟」。只读，不改任何研究状态。

用法：

    python scripts/compare_research_cases.py --kind lhb
    python scripts/compare_research_cases.py --kind earnings --limit 30 --json
    python scripts/compare_research_cases.py --kind lhb --out data/strategy_review/cases

口径：

- 每个案取**最新一条** ``research_track_events(event_type='observe')`` 的价格路径；
- 事件锚点来自 ``research_tracks.event_ref``（``ev2:<market>:<code>:<report>:<kind>:<announce>``）；
- 样本 < 5 只做展示、不下结论（``limitation`` 里写明）；
- T+5 / T+20 用观察产物里的百分数（11.6 表示 +11.6%），未到期记 ``—``。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = os.environ.get("DATABASE_PATH") or str(PROJECT_ROOT / "data" / "stock_analysis.db")
DEFAULT_OUT = PROJECT_ROOT / "data" / "strategy_review" / "cases"
MIN_SAMPLE = 5
# event_ref 第 5 段是「事件类型」：财报类细分 report/forecast/quick_report，市场事件如 lhb
KIND_ALIASES = {
    "earnings": ("report", "forecast", "quick_report"),
}


def _metric(payload: Dict[str, Any], key: str) -> Optional[float]:
    value = payload.get(key)
    if value is not None:
        return value
    returns = payload.get("returns_pct") or {}
    return returns.get(key)


def load_cases(db_path: str, kind: str, limit: int) -> List[Dict[str, Any]]:
    kinds = KIND_ALIASES.get(kind, (kind,))
    where = " OR ".join("t.event_ref LIKE ?" for _ in kinds)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            f"""
            SELECT t.code, t.status, t.event_ref, t.hypothesis_key, t.invalidation,
                   e.payload_json, e.quality, e.observed_at
            FROM research_tracks t
            LEFT JOIN research_track_events e
                   ON e.id = (SELECT MAX(x.id) FROM research_track_events x
                              WHERE x.track_pk = t.id AND x.event_type = 'observe')
            WHERE {where}
            ORDER BY t.code
            LIMIT ?
            """,
            (*[f"%:{item}:%" for item in kinds], limit),
        ).fetchall()
    finally:
        conn.close()

    cases: List[Dict[str, Any]] = []
    for code, status, event_ref, key, invalidation, payload_raw, quality, observed_at in rows:
        try:
            payload = json.loads(payload_raw or "{}")
        except (TypeError, ValueError):
            payload = {}
        cases.append(
            {
                "code": code,
                "status": status,
                "event_ref": event_ref,
                "kind": str(event_ref or "").split(":")[4] if event_ref else "",
                "hypothesis_key": key,
                "invalidation": invalidation,
                "event_date": payload.get("event_date"),
                "entry_date": payload.get("entry_date"),
                "ret1_pct": _metric(payload, "ret1_pct"),
                "ret5_pct": _metric(payload, "ret5_pct"),
                "ret20_pct": _metric(payload, "ret20_pct"),
                "max_drawdown_pct": payload.get("max_drawdown_pct"),
                "days_since_event": payload.get("days_since_event"),
                "quality": quality,
                "observed_at": observed_at,
                "has_observation": bool(payload),
            }
        )
    return cases


def summarize(cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    ret5 = [c["ret5_pct"] for c in cases if c.get("ret5_pct") is not None]
    ret20 = [c["ret20_pct"] for c in cases if c.get("ret20_pct") is not None]
    dd = [c["max_drawdown_pct"] for c in cases if c.get("max_drawdown_pct") is not None]
    summary: Dict[str, Any] = {
        "cases": len(cases),
        "observed": sum(1 for c in cases if c["has_observation"]),
        "status": dict(Counter(c["status"] for c in cases)),
        "quality": dict(Counter(c["quality"] or "unknown" for c in cases)),
        "ret5_n": len(ret5),
        "ret5_median": round(statistics.median(ret5), 4) if ret5 else None,
        "ret5_win_rate": round(sum(1 for v in ret5 if v > 0) / len(ret5), 4) if ret5 else None,
        "ret20_n": len(ret20),
        "ret20_median": round(statistics.median(ret20), 4) if ret20 else None,
        "ret20_win_rate": round(sum(1 for v in ret20 if v > 0) / len(ret20), 4) if ret20 else None,
        "max_drawdown_median": round(statistics.median(dd), 4) if dd else None,
    }
    if summary["observed"] < MIN_SAMPLE:
        summary["limitation"] = (
            f"有效观察样本 {summary['observed']} < {MIN_SAMPLE}，只作展示，不足以判断这类事件是否有优势"
        )
    else:
        summary["limitation"] = "同事件类型内的对照，不等于可交易策略；未计入成本与滑点"
    return summary


def render_markdown(kind: str, cases: List[Dict[str, Any]], summary: Dict[str, Any]) -> str:
    def fmt(value: Optional[float]) -> str:
        return "—" if value is None else f"{value:+.2f}%"

    def win(value: Optional[float]) -> str:
        return "—" if value is None else f"{value * 100:.0f}%"

    lines = [
        f"# 案例对照：{kind}",
        "",
        f"- 案例数 {summary['cases']}（有观察 {summary['observed']}）"
        f" · 状态 {summary['status']} · 质量 {summary['quality']}",
        f"- T+5 样本 {summary['ret5_n']} 中位 {fmt(summary['ret5_median'])}"
        f" 胜率 {win(summary['ret5_win_rate'])}",
        f"- T+20 样本 {summary['ret20_n']} 中位 {fmt(summary['ret20_median'])}"
        f" 胜率 {win(summary['ret20_win_rate'])}",
        f"- 回撤中位 {fmt(summary['max_drawdown_median'])}",
        f"- 口径：{summary['limitation']}",
        "",
        "| 代码 | 状态 | 事件日 | 入场 | T+1 | T+5 | T+20 | 回撤 | 质量 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in cases:
        lines.append(
            "| {code} | {status} | {event} | {entry} | {r1} | {r5} | {r20} | {dd} | {q} |".format(
                code=case["code"],
                status=case["status"],
                event=case["event_date"] or "—",
                entry=case["entry_date"] or "—",
                r1=fmt(case["ret1_pct"]),
                r5=fmt(case["ret5_pct"]),
                r20=fmt(case["ret20_pct"]),
                dd=fmt(case["max_drawdown_pct"]),
                q=case["quality"] or "未观察",
            )
        )
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="同类事件的案例横向对照（只读）")
    parser.add_argument("--kind", required=True, help="事件类型：earnings / lhb / …（取 event_ref 第 5 段）")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    cases = load_cases(args.db, args.kind, max(1, args.limit))
    summary = summarize(cases)
    payload = {"kind": args.kind, "summary": summary, "cases": cases}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        md = render_markdown(args.kind, cases, summary)
        print(md)
        out_dir = Path(args.out).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"cases_{args.kind}.md").write_text(md, encoding="utf-8")
        (out_dir / f"cases_{args.kind}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[cases] 已写入 {out_dir}/cases_{args.kind}.md|json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
