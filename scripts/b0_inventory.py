# -*- coding: utf-8 -*-
"""B0 取证脚本：研究库一致性快照与全量盘点（只读）。

对应 `docs/个人策略文档/个人投研工作台重构方案.md` §8.4.1：

1. 用 SQLite backup API 生成一致性快照（不直接复制活跃库主文件，避免漏掉
   WAL 中尚未 checkpoint 的提交）；
2. 在快照上做全量盘点：两张研究表的行数、状态/分支/key 前缀分布、
   `other` 前缀原值、无事件 track、事件数分布、同日同码多案（代理指标）、
   事件 payload 中候选原生 ID 字段的频次；
3. 输出 JSON + Markdown 报告，并打印摘要。

脚本只读：除写入 `--out` 目录下的快照与报告外，不改动源库、不推进任何水位、
不修改研究状态。

用法::

    python scripts/b0_inventory.py
    python scripts/b0_inventory.py --db data/stock_analysis.db --out data/strategy_review/b0
    python scripts/b0_inventory.py --no-snapshot   # 直接只读查询活跃库（仅调试用）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_DB = os.getenv("DATABASE_PATH", "./data/stock_analysis.db")
DEFAULT_OUT = "data/strategy_review/b0"

# 候选原生 ID 字段：只用于统计「字段是否出现」，不代表该字段已被核实可用。
CANDIDATE_ID_KEYS = (
    "art_code",
    "announcement_id",
    "announcementid",
    "notice_id",
    "noticeid",
    "ann_id",
    "disclosure_id",
    "event_id",
    "eventid",
    "source_event_id",
    "report_period",
    "report_date",
    "ann_date",
    "f_ann_date",
)

KEY_PREFIX_SQL = """
CASE
    WHEN hypothesis_key LIKE 'research:signal:%' THEN 'research:signal:'
    WHEN hypothesis_key LIKE 'signal:%' THEN 'signal:'
    WHEN hypothesis_key LIKE 'research:%' THEN 'research:'
    WHEN hypothesis_key IS NULL THEN 'null'
    ELSE 'other'
END
"""


def _connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fetch_all(conn: sqlite3.Connection, sql: str, params: Iterable[Any] = ()) -> List[Tuple[Any, ...]]:
    return list(conn.execute(sql, tuple(params)))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _make_snapshot(source: Path, target: Path) -> Dict[str, Any]:
    """用 backup API 从只读连接生成一致性快照。"""
    if target.exists():
        raise FileExistsError(f"快照目标已存在，拒绝覆盖: {target}")
    started_local = datetime.now().astimezone()
    started_utc = datetime.now(timezone.utc)

    src = _connect_ro(source)
    try:
        journal_mode = src.execute("PRAGMA journal_mode").fetchone()[0]
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    finished_local = datetime.now().astimezone()
    finished_utc = datetime.now(timezone.utc)
    snap = _connect_ro(target)
    try:
        integrity = snap.execute("PRAGMA integrity_check").fetchone()[0]
        snap_journal_mode = snap.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        snap.close()

    return {
        "source_db": str(source),
        "snapshot_path": str(target),
        "snapshot_bytes": target.stat().st_size,
        "snapshot_sha256": _sha256(target),
        "source_journal_mode": journal_mode,
        "snapshot_journal_mode": snap_journal_mode,
        "sqlite_version": sqlite3.sqlite_version,
        "started_at_local": started_local.isoformat(),
        "finished_at_local": finished_local.isoformat(),
        "started_at_utc": started_utc.isoformat(),
        "finished_at_utc": finished_utc.isoformat(),
        "duration_sec": round((finished_utc - started_utc).total_seconds(), 3),
        "integrity_check": integrity,
        "method": "sqlite3.Connection.backup (read-only source)",
    }


def _collect_metadata(conn: sqlite3.Connection) -> Dict[str, Any]:
    meta: Dict[str, Any] = {"sqlite_version": sqlite3.sqlite_version}
    if _table_exists(conn, "schema_migrations"):
        rows = _fetch_all(conn, "SELECT * FROM schema_migrations")
        meta["schema_migrations"] = [
            {"id": row[0], "description": row[1] if len(row) > 1 else None,
             "applied_at": row[2] if len(row) > 2 else None}
            for row in rows
        ]
    else:
        meta["schema_migrations"] = None
    return meta


def _collect_counts(conn: sqlite3.Connection) -> Dict[str, Any]:
    counts: Dict[str, Any] = {}
    for table in ("research_tracks", "research_track_events"):
        if _table_exists(conn, table):
            counts[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        else:
            counts[table] = None
    return counts


def _collect_breakdown(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = _fetch_all(
        conn,
        f"""
        SELECT status, branch, {KEY_PREFIX_SQL} AS key_prefix, count(*) AS tracks
        FROM research_tracks
        GROUP BY status, branch, key_prefix
        ORDER BY status, branch, key_prefix
        """,
    )
    return [
        {"status": r[0], "branch": r[1], "key_prefix": r[2], "tracks": r[3]}
        for r in rows
    ]


def _collect_other_keys(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = _fetch_all(
        conn,
        f"""
        SELECT hypothesis_key, count(*) AS tracks
        FROM research_tracks
        WHERE {KEY_PREFIX_SQL} = 'other'
        GROUP BY hypothesis_key
        ORDER BY tracks DESC, hypothesis_key
        """,
    )
    return [{"hypothesis_key": r[0], "tracks": r[1]} for r in rows]


def _collect_without_events(conn: sqlite3.Connection) -> Dict[str, Any]:
    if not _table_exists(conn, "research_track_events"):
        return {"tracks_without_events": None, "note": "research_track_events 不存在"}
    rows = _fetch_all(
        conn,
        """
        SELECT count(*) FROM research_tracks t
        WHERE NOT EXISTS (
            SELECT 1 FROM research_track_events e WHERE e.track_pk = t.id
        )
        """,
    )
    no_event = rows[0][0]
    total = conn.execute("SELECT count(*) FROM research_tracks").fetchone()[0]
    return {
        "tracks_without_events": no_event,
        "tracks_total": total,
        "tracks_without_events_ratio": round(no_event / total, 4) if total else None,
    }


def _collect_event_distribution(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = _fetch_all(
        conn,
        """
        SELECT bucket, count(*) AS tracks FROM (
            SELECT t.id,
                   CASE
                       WHEN c.cnt IS NULL OR c.cnt = 0 THEN '0'
                       WHEN c.cnt = 1 THEN '1'
                       WHEN c.cnt BETWEEN 2 AND 5 THEN '2-5'
                       WHEN c.cnt BETWEEN 6 AND 20 THEN '6-20'
                       ELSE '>20'
                   END AS bucket
            FROM research_tracks t
            LEFT JOIN (
                SELECT track_pk, count(*) AS cnt
                FROM research_track_events
                GROUP BY track_pk
            ) c ON c.track_pk = t.id
        )
        GROUP BY bucket
        ORDER BY bucket
        """,
    )
    return {r[0]: r[1] for r in rows}


def _collect_same_day_multi(conn: sqlite3.Connection) -> Dict[str, Any]:
    """同日同码多案：代理指标，不等于「同根重复」。

    hypothesis_key 以日期结尾，同一天同一代码出现多条记录时，既可能是同日
    多个不同问题，也可能是同日重复建案；此处只报告规模，供后续人工判定。
    """
    rows = _fetch_all(
        conn,
        """
        SELECT substr(created_at, 1, 10) AS day, code, count(*) AS tracks
        FROM research_tracks
        GROUP BY day, code
        HAVING count(*) > 1
        ORDER BY tracks DESC, day DESC
        LIMIT 50
        """,
    )
    total = conn.execute(
        """
        SELECT count(*) FROM (
            SELECT substr(created_at, 1, 10) AS day, code, count(*) AS c
            FROM research_tracks
            GROUP BY day, code
            HAVING count(*) > 1
        )
        """
    ).fetchone()[0]
    return {
        "same_day_multi_groups": total,
        "top_groups": [
            {"day": r[0], "code": r[1], "tracks": r[2]} for r in rows
        ],
        "note": "代理指标，非『同根重复率』；需按 §8.4.2 归组键人工判定",
    }


def _collect_event_sources(conn: sqlite3.Connection) -> Dict[str, Any]:
    if not _table_exists(conn, "research_track_events"):
        return {}
    rows = _fetch_all(
        conn,
        """
        SELECT coalesce(source_type, 'null') AS source_type,
               coalesce(event_type, 'null') AS event_type,
               count(*) AS events
        FROM research_track_events
        GROUP BY source_type, event_type
        ORDER BY events DESC
        LIMIT 50
        """,
    )
    return {
        "source_event_pairs": [
            {"source_type": r[0], "event_type": r[1], "events": r[2]} for r in rows
        ]
    }


def _iter_payloads(conn: sqlite3.Connection) -> Iterable[Tuple[int, Optional[dict]]]:
    for track_pk, raw in conn.execute(
        "SELECT track_pk, payload_json FROM research_track_events"
    ):
        if not raw:
            yield track_pk, None
            continue
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            yield track_pk, None
            continue
        yield track_pk, value if isinstance(value, dict) else None


def _collect_payload_keys(conn: sqlite3.Connection) -> Dict[str, Any]:
    """统计 payload 顶层字段频次，判断「原生 ID 字段是否存在」。"""
    key_counter: Counter = Counter()
    candidate_counter: Counter = Counter()
    events_with_payload = 0
    first_event_candidates: Dict[int, bool] = {}

    first_event_to_track = {
        event_id: track_pk
        for track_pk, event_id in conn.execute(
            "SELECT track_pk, min(id) FROM research_track_events GROUP BY track_pk"
        )
    }

    for event_id, raw in conn.execute(
        "SELECT id, payload_json FROM research_track_events"
    ):
        if not raw:
            continue
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(value, dict):
            continue
        events_with_payload += 1
        keys = {str(k) for k in value.keys()}
        key_counter.update(keys)
        lowered = {k.lower() for k in keys}
        hits = sorted(k for k in CANDIDATE_ID_KEYS if k in lowered)
        if hits:
            candidate_counter.update(hits)
        track_pk = first_event_to_track.get(event_id)
        if track_pk is not None:
            first_event_candidates[track_pk] = bool(hits)

    total_tracks = conn.execute("SELECT count(*) FROM research_tracks").fetchone()[0]
    first_hit = sum(1 for v in first_event_candidates.values() if v)
    return {
        "events_with_payload": events_with_payload,
        "top_payload_keys": [
            {"key": k, "events": v} for k, v in key_counter.most_common(30)
        ],
        "candidate_id_key_hits": [
            {"key": k, "events": v} for k, v in candidate_counter.most_common()
        ],
        "first_event_with_candidate_id": first_hit,
        "first_event_with_candidate_id_ratio": (
            round(first_hit / total_tracks, 4) if total_tracks else None
        ),
        "note": (
            "字段出现不等于可核身份；仅用于判断是否需要补原生 ID，"
            "真实映射按 §3.1.1 受控对照核实"
        ),
    }


def _render_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    add = lines.append
    add("# B0 存量盘点报告（只读）")
    add("")
    add(f"- 生成时间：{report['generated_at_local']}")
    add(f"- 源库：`{report['snapshot']['source_db']}`")
    add(f"- 快照：`{report['snapshot']['snapshot_path']}`")
    add(f"- 快照方法：{report['snapshot']['method']}")
    add(f"- integrity_check：`{report['snapshot']['integrity_check']}`")
    add(f"- 源库 journal_mode：`{report['snapshot']['source_journal_mode']}`")
    add("")
    add("## 1. 总量")
    add("")
    add("| 表 | 行数 |")
    add("| --- | --- |")
    for table, count in report["counts"].items():
        add(f"| `{table}` | {count} |")
    add("")
    add("## 2. status × branch × key 前缀")
    add("")
    add("| status | branch | key_prefix | tracks |")
    add("| --- | --- | --- | --- |")
    for row in report["breakdown"]:
        add(
            f"| {row['status']} | {row['branch']} | {row['key_prefix']} | {row['tracks']} |"
        )
    add("")
    add("## 3. other 前缀原值")
    add("")
    if report["other_keys"]:
        add("| hypothesis_key | tracks |")
        add("| --- | --- |")
        for row in report["other_keys"]:
            add(f"| `{row['hypothesis_key']}` | {row['tracks']} |")
    else:
        add("无")
    add("")
    add("## 4. 无事件 track")
    add("")
    add(json.dumps(report["without_events"], ensure_ascii=False))
    add("")
    add("## 5. 每 track 事件数分布")
    add("")
    add(json.dumps(report["event_distribution"], ensure_ascii=False))
    add("")
    add("## 6. 同日同码多案（代理指标）")
    add("")
    add(json.dumps(report["same_day_multi"], ensure_ascii=False, indent=2))
    add("")
    add("## 7. payload 顶层字段与候选原生 ID")
    add("")
    add(json.dumps(report["payload_keys"], ensure_ascii=False, indent=2))
    add("")
    add("## 8. 事件来源分布（前 20）")
    add("")
    for row in report["event_sources"].get("source_event_pairs", [])[:20]:
        add(f"- `{row['source_type']}` / `{row['event_type']}`：{row['events']}")
    add("")
    add("## 限制")
    add("")
    add("- 本报告只做存量盘点，不代表关联质量已达标；precision/recall 需按 §8.4.2 人工标定。")
    add("- `same_day_multi` 是代理指标，不等于同根重复率。")
    add("- payload 中出现的候选 ID 字段未经核实，不能直接当原生事件 ID 使用。")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="B0 研究库一致性快照与全量盘点（只读）")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"源库路径（默认 {DEFAULT_DB}）")
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"输出目录（默认 {DEFAULT_OUT}）")
    parser.add_argument(
        "--no-snapshot",
        action="store_true",
        help="跳过快照，直接只读查询活跃库（仅调试；报告会记录该限制）",
    )
    args = parser.parse_args(argv)

    source = Path(args.db).expanduser()
    if not source.exists():
        print(f"[b0] 源库不存在: {source}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out).expanduser() / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.no_snapshot:
        probe = _connect_ro(source)
        try:
            journal_mode = probe.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            probe.close()
        snapshot_meta = {
            "source_db": str(source),
            "snapshot_path": None,
            "method": "no-snapshot (direct read-only)",
            "source_journal_mode": journal_mode,
            "integrity_check": "skipped",
            "limitation": "未生成一致性快照，总量可能不含未 checkpoint 的 WAL 提交",
        }
        target_db = source
    else:
        snapshot_path = out_dir / "snapshot.db"
        snapshot_meta = _make_snapshot(source, snapshot_path)
        target_db = snapshot_path

    conn = _connect_ro(target_db)
    try:
        report: Dict[str, Any] = {
            "generated_at_local": datetime.now().astimezone().isoformat(),
            "snapshot": snapshot_meta,
            "metadata": _collect_metadata(conn),
            "counts": _collect_counts(conn),
            "breakdown": _collect_breakdown(conn),
            "other_keys": _collect_other_keys(conn),
            "without_events": _collect_without_events(conn),
            "event_distribution": _collect_event_distribution(conn),
            "same_day_multi": _collect_same_day_multi(conn),
            "payload_keys": _collect_payload_keys(conn),
            "event_sources": _collect_event_sources(conn),
        }
    finally:
        conn.close()

    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(_render_markdown(report), encoding="utf-8")

    total = report["counts"].get("research_tracks")
    print(f"[b0] snapshot      : {snapshot_meta.get('snapshot_path')}")
    print(f"[b0] tracks/events : {report['counts']}")
    print(f"[b0] status×branch : {len(report['breakdown'])} 组")
    print(f"[b0] other keys    : {len(report['other_keys'])} 个")
    print(f"[b0] no-event      : {report['without_events'].get('tracks_without_events')}")
    print(
        "[b0] first-event candidate id: "
        f"{report['payload_keys'].get('first_event_with_candidate_id')}"
        f" / {total} ({report['payload_keys'].get('first_event_with_candidate_id_ratio')})"
    )
    print(f"[b0] report        : {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
