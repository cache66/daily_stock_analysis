# -*- coding: utf-8 -*-
"""B0 事件身份回放：用真实缓存与信号快照检验 v2 身份的稳定性（只读）。

对应 `docs/个人策略文档/个人投研工作台重构方案.md` §8.4.2/§8.4.8：

1. **缓存回放**：扫描 `data/cache/earnings_fundamental_context/*.json`，对同一
   `(code, kind)` 的多次观测构造 v2 身份，检查是否出现「同一事件不同 key」的
   错误分裂，以及 key 不一致时的文本判定结果。
2. **旧 key 分布**：读取 `kline_signal_snapshot` 中业绩信号行的 `event_key`，
   统计现有粒度下的重复分布（只读快照库）。

只读：不写缓存、不写业务库、不改研究状态；仅输出报告。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.event_identity import EventIdentity, build_event_identity, compare_events

DEFAULT_CACHE_DIR = "data/cache/earnings_fundamental_context"
DEFAULT_SNAPSHOT = "data/strategy_review/b0/20261122-223639/snapshot.db"
DEFAULT_OUT = "data/strategy_review/b0"

EARNINGS_SIGNAL_TYPES = ("earnings_surprise", "earnings_surprise_relaxed")


@dataclass
class Observation:
    code: str
    kind: str
    identity: EventIdentity
    summary: str
    announce_date: Optional[str]
    report_date: Optional[str]
    source_file: str


@dataclass
class GroupStats:
    observations: int = 0
    keys: Counter = field(default_factory=Counter)
    verdicts: Counter = field(default_factory=Counter)
    reasons: Counter = field(default_factory=Counter)
    examples: List[Dict[str, Any]] = field(default_factory=list)


def _load_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _code_from_name(path: Path) -> str:
    return path.name.split("_", 1)[0]


def collect_observations(cache_dir: Path) -> Tuple[List[Observation], Dict[str, int]]:
    """从缓存收集观测；返回 (观测列表, 计数器)。"""
    obs: List[Observation] = []
    counters: Counter = Counter()
    for path in sorted(cache_dir.glob("*.json")):
        payload = _load_json(path)
        if not isinstance(payload, dict):
            counters["invalid_json"] += 1
            continue
        earnings = (payload.get("context") or {}).get("earnings") or {}
        if earnings.get("status") != "ok":
            counters["status_not_ok"] += 1
            continue
        counters["cache_ok"] += 1
        data = earnings.get("data") or {}
        code = _code_from_name(path)
        report_date = ((data.get("financial_report") or {}).get("report_date"))

        for kind, prefix in (("forecast", "forecast"), ("quick_report", "quick_report")):
            announce = data.get(f"{prefix}_announcement_date")
            summary = data.get(f"{prefix}_summary") or ""
            if not announce and not summary:
                continue
            identity = build_event_identity(
                market="cn",
                code=code,
                kind=kind,
                # 旧缓存没有预告/快报各自的报告期，这里只用公告日，避免串用正式财报报告期
                report_date=None,
                announcement_date=announce,
                text=summary,
            )
            obs.append(
                Observation(
                    code=code,
                    kind=kind,
                    identity=identity,
                    summary=summary,
                    announce_date=identity.announcement_date,
                    report_date=report_date,
                    source_file=path.name,
                )
            )
            counters[f"obs_{kind}"] += 1
    return obs, dict(counters)


def group_observations(obs: Iterable[Observation]) -> Dict[Tuple[str, str], List[Observation]]:
    grouped: Dict[Tuple[str, str], List[Observation]] = defaultdict(list)
    for item in obs:
        grouped[(item.code, item.kind)].append(item)
    return dict(grouped)


def evaluate_groups(grouped: Dict[Tuple[str, str], List[Observation]]) -> Dict[str, Any]:
    """统计错误分裂与文本判定结果。"""
    stats = GroupStats()
    multi_groups = 0
    stable_groups = 0
    unstable_groups = 0
    unstable_list: List[Dict[str, Any]] = []

    for (code, kind), items in grouped.items():
        if len(items) < 2:
            continue
        multi_groups += 1
        keys = {item.identity.key for item in items}
        if len(keys) == 1:
            stable_groups += 1
            continue
        unstable_groups += 1
        if len(unstable_list) < 30:
            unstable_list.append(
                {
                    "code": code,
                    "kind": kind,
                    "keys": sorted(keys),
                    "announce_dates": sorted({str(i.announce_date) for i in items}),
                    "files": [i.source_file for i in items][:5],
                }
            )
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                left, right = items[i], items[j]
                if left.identity.key == right.identity.key:
                    continue
                result = compare_events(
                    left.identity, right.identity, left_text=left.summary, right_text=right.summary
                )
                stats.verdicts[result.verdict] += 1
                stats.reasons[result.reason] += 1

    return {
        "groups_total": len(grouped),
        "groups_with_multiple_observations": multi_groups,
        "groups_with_single_key": stable_groups,
        "groups_with_multiple_keys": unstable_groups,
        "unstable_examples": unstable_list,
        "pair_verdicts": dict(stats.verdicts),
        "pair_reasons": dict(stats.reasons),
    }


def confidence_distribution(obs: Iterable[Observation]) -> Dict[str, int]:
    counter: Counter = Counter()
    for item in obs:
        counter[item.identity.confidence] += 1
    return dict(counter)


def event_key_distribution(conn: sqlite3.Connection, limit_examples: int = 10) -> Dict[str, Any]:
    """统计业绩信号行里现有 event_key 的重复情况（只读）。"""
    placeholders = ",".join("?" for _ in EARNINGS_SIGNAL_TYPES)
    rows = conn.execute(
        f"""
        SELECT signal_type, code, signal_date, metrics_payload
        FROM kline_signal_snapshot
        WHERE signal_type IN ({placeholders})
        """,
        EARNINGS_SIGNAL_TYPES,
    ).fetchall()

    counter: Counter = Counter()
    rows_with_key = 0
    for signal_type, code, signal_date, payload in rows:
        event_key = ""
        if payload:
            try:
                value = json.loads(payload)
                if isinstance(value, dict):
                    event_key = str(value.get("event_key") or "")
            except (TypeError, ValueError):
                event_key = ""
        if not event_key:
            continue
        rows_with_key += 1
        counter[event_key] += 1

    distribution = Counter(counter.values())
    top = [
        {"event_key": key, "rows": count}
        for key, count in counter.most_common(limit_examples)
    ]
    return {
        "rows_scanned": len(rows),
        "rows_with_event_key": rows_with_key,
        "distinct_event_keys": len(counter),
        "rows_per_key_distribution": {str(k): v for k, v in sorted(distribution.items())},
        "top_duplicated_keys": top,
        "note": "旧 key 依次取 event_date → report_date → 文本/数值 hash，不含 code/kind",
    }


def legacy_vs_v2(conn: sqlite3.Connection) -> Dict[str, Any]:
    """量化旧 event_key 把多少个 v2 身份合并到了一起（只读）。

    这是「合并风险」的直接证据：同一 code 下，一个旧 key 对应多个 v2 身份，
    说明旧 key 粒度过粗，会把不同公告当成同一事件。
    """
    rows = conn.execute(
        """
        SELECT signal_type, code, metrics_payload
        FROM kline_signal_snapshot
        WHERE signal_type IN ('earnings_surprise', 'earnings_surprise_relaxed')
        """
    ).fetchall()

    per_key: Dict[str, set] = defaultdict(set)
    per_key_code: Dict[Tuple[str, str], set] = defaultdict(set)
    kind_counter: Counter = Counter()
    missing_key = 0

    for _signal_type, code, payload in rows:
        if not payload:
            missing_key += 1
            continue
        try:
            metrics = json.loads(payload)
        except (TypeError, ValueError):
            missing_key += 1
            continue
        if not isinstance(metrics, dict):
            missing_key += 1
            continue
        legacy_key = str(metrics.get("event_key") or "")
        if not legacy_key:
            missing_key += 1
            continue
        forecast_date = metrics.get("forecast_announcement_date")
        quick_date = metrics.get("quick_report_announcement_date")
        if forecast_date:
            kind, announce, summary = "forecast", forecast_date, metrics.get("forecast_summary")
        elif quick_date:
            kind, announce, summary = "quick_report", quick_date, metrics.get("quick_report_summary")
        else:
            kind, announce, summary = "report", metrics.get("event_date"), metrics.get("reason_summary")
        kind_counter[kind] += 1
        identity = build_event_identity(
            market="cn",
            code=code,
            kind=kind,
            report_date=metrics.get("report_date"),
            announcement_date=announce,
            text=summary or "",
        )
        per_key[legacy_key].add(identity.key)
        per_key_code[(legacy_key, str(code))].add(identity.key)

    key_sizes = Counter(len(v) for v in per_key.values())
    code_key_sizes = Counter(len(v) for v in per_key_code.values())
    merged_examples = [
        {
            "event_key": key,
            "distinct_v2_identities": len(values),
            "sample_v2_keys": sorted(values)[:3],
        }
        for key, values in sorted(per_key.items(), key=lambda kv: -len(kv[1]))
        if len(values) > 1
    ][:10]

    return {
        "rows_scanned": len(rows),
        "rows_without_legacy_key": missing_key,
        "legacy_keys": len(per_key),
        "legacy_to_v2_identity_distribution": {str(k): v for k, v in sorted(key_sizes.items())},
        "same_code_legacy_to_v2_distribution": {
            str(k): v for k, v in sorted(code_key_sizes.items())
        },
        "codes_with_inner_merge": sum(1 for v in per_key_code.values() if len(v) > 1),
        "kind_mix": dict(kind_counter),
        "merged_examples": merged_examples,
        "note": "同一 code 下出现 >1 个 v2 身份，说明旧 key 把不同公告合并；反之为重复快照",
    }


def split_and_content_check(conn: sqlite3.Connection) -> Dict[str, Any]:
    """拆分风险与内容冲突：判断旧 key 是否把同一事件拆成多条、或内容自相矛盾。

    - 拆分风险：同一 `(code, v2_key)` 对应多个旧 `event_key` → 一件事被记成多条；
    - 内容冲突：同一 `(code, 旧 key)` 内出现多个不同的报告期或摘要 → 可能合并了两件事。
    """
    rows = conn.execute(
        """
        SELECT code, metrics_payload
        FROM kline_signal_snapshot
        WHERE signal_type IN ('earnings_surprise', 'earnings_surprise_relaxed')
        """
    ).fetchall()

    v2_to_legacy: Dict[Tuple[str, str], set] = defaultdict(set)
    content: Dict[Tuple[str, str], Dict[str, set]] = defaultdict(
        lambda: {"report_dates": set(), "summaries": set()}
    )
    merge_detail: Dict[Tuple[str, str], set] = defaultdict(set)

    for code, payload in rows:
        if not payload:
            continue
        try:
            metrics = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if not isinstance(metrics, dict):
            continue
        legacy_key = str(metrics.get("event_key") or "")
        if not legacy_key:
            continue
        forecast_date = metrics.get("forecast_announcement_date")
        quick_date = metrics.get("quick_report_announcement_date")
        if forecast_date:
            kind, announce, summary = "forecast", forecast_date, metrics.get("forecast_summary")
        elif quick_date:
            kind, announce, summary = "quick_report", quick_date, metrics.get("quick_report_summary")
        else:
            kind, announce, summary = "report", metrics.get("event_date"), metrics.get("reason_summary")
        identity = build_event_identity(
            market="cn",
            code=code,
            kind=kind,
            report_date=metrics.get("report_date"),
            announcement_date=announce,
            text=summary or "",
        )
        code_text = str(code)
        v2_to_legacy[(code_text, identity.key)].add(legacy_key)
        merge_detail[(code_text, legacy_key)].add(identity.key)

        bucket = content[(code_text, legacy_key)]
        report_date = identity.report_date
        if report_date:
            bucket["report_dates"].add(report_date)
        # 只对真实的公告摘要比较；kind=report 的 reason_summary 属于分析文本，
        # 会随日期变化，不能当作“合并证据”。
        if kind in ("forecast", "quick_report") and identity.digest:
            bucket["summaries"].add(identity.digest)

    split_groups = [
        {
            "code": code,
            "v2_key": key,
            "legacy_keys": sorted(keys),
        }
        for (code, key), keys in v2_to_legacy.items()
        if len(keys) > 1
    ]
    content_conflicts = []
    for (code, legacy_key), bucket in content.items():
        date_conflict = len(bucket["report_dates"]) > 1
        text_conflict = len(bucket["summaries"]) > 1
        if date_conflict or text_conflict:
            content_conflicts.append(
                {
                    "code": code,
                    "legacy_key": legacy_key,
                    "report_dates": sorted(bucket["report_dates"]),
                    "distinct_summaries": len(bucket["summaries"]),
                }
            )

    merge_cases = [
        {
            "code": code,
            "legacy_key": legacy_key,
            "v2_identities": sorted(values),
        }
        for (code, legacy_key), values in merge_detail.items()
        if len(values) > 1
    ]

    return {
        "rows_scanned": len(rows),
        "split_risk_groups": len(split_groups),
        "split_examples": split_groups[:10],
        "content_conflicts": len(content_conflicts),
        "content_conflict_examples": content_conflicts[:10],
        "merge_risk_groups": len(merge_cases),
        "merge_risk_detail": merge_cases[:10],
        "note": "拆分=同一 v2 身份多个旧 key；合并=同一 (code,旧 key) 多个 v2 身份；内容冲突按报告期/摘要 digest 判定",
    }


def render_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    add = lines.append
    add("# B0 事件身份回放报告（只读）")
    add("")
    add(f"- 生成时间：{report['generated_at']}")
    add(f"- 缓存目录：`{report['cache_dir']}`")
    add(f"- 快照库：`{report.get('snapshot_db')}`")
    add("")
    add("## 1. 缓存回放")
    add("")
    add("| 指标 | 值 |")
    add("| --- | --- |")
    for key, value in report["cache_counters"].items():
        add(f"| {key} | {value} |")
    add("")
    add("## 2. 身份置信度")
    add("")
    add(json.dumps(report["confidence"], ensure_ascii=False))
    add("")
    add("## 3. 分组稳定性")
    add("")
    add(json.dumps(report["groups"], ensure_ascii=False, indent=2))
    add("")
    add("## 4. 旧 event_key 分布")
    add("")
    add(json.dumps(report.get("legacy_event_keys", {}), ensure_ascii=False, indent=2))
    add("")
    add("## 5. 旧 key 与 v2 身份的合并关系")
    add("")
    add(json.dumps(report.get("legacy_vs_v2", {}), ensure_ascii=False, indent=2))
    add("")
    add("## 6. 拆分风险与内容冲突")
    add("")
    add(json.dumps(report.get("split_and_content", {}), ensure_ascii=False, indent=2))
    add("")
    add("## 限制")
    add("")
    add("- 旧缓存没有预告/快报各自的报告期，v2 身份只能带公告日，置信度以 medium/low 为主。")
    add("- 旧缓存文本摘要覆盖率极低（修复前 0.02%），文本判定多为 undecided。")
    add("- 本报告只做只读回放，不代表 B0 关联质量已达标。")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="B0 事件身份回放（只读）")
    parser.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR)
    parser.add_argument("--db", default=DEFAULT_SNAPSHOT, help="只读快照库路径")
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    cache_dir = Path(args.cache_dir).expanduser()
    if not cache_dir.exists():
        print(f"[replay] 缓存目录不存在: {cache_dir}")
        return 2

    obs, counters = collect_observations(cache_dir)
    grouped = group_observations(obs)
    report: Dict[str, Any] = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "cache_dir": str(cache_dir),
        "cache_counters": counters,
        "observations": len(obs),
        "confidence": confidence_distribution(obs),
        "groups": evaluate_groups(grouped),
        "snapshot_db": None,
        "legacy_event_keys": {},
    }

    db_path = Path(args.db).expanduser()
    if db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            report["snapshot_db"] = str(db_path)
            report["legacy_event_keys"] = event_key_distribution(conn)
            report["legacy_vs_v2"] = legacy_vs_v2(conn)
            report["split_and_content"] = split_and_content_check(conn)
        finally:
            conn.close()
    else:
        report["legacy_event_keys"] = {"note": f"快照库不存在，跳过: {db_path}"}
        report["legacy_vs_v2"] = {"note": f"快照库不存在，跳过: {db_path}"}
        report["split_and_content"] = {"note": f"快照库不存在，跳过: {db_path}"}

    out_dir = Path(args.out).expanduser() / f"identity-replay-{datetime.now():%Y%m%d-%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")

    groups = report["groups"]
    print(f"[replay] observations={len(obs)} groups={groups['groups_total']}")
    print(
        "[replay] multi-obs groups={multi} stable={stable} unstable={unstable}".format(
            multi=groups["groups_with_multiple_observations"],
            stable=groups["groups_with_single_key"],
            unstable=groups["groups_with_multiple_keys"],
        )
    )
    print(f"[replay] confidence={report['confidence']}")
    print(f"[replay] pair_verdicts={groups['pair_verdicts']}")
    print(f"[replay] report={out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
