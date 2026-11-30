# -*- coding: utf-8 -*-
"""B2-2 研究案到期复核：人工决定 + 逾期降频（D6）。

对应 `docs/个人策略文档/实现/个人投研工作台重构方案.md` §3：

- 到期 = ``status=tracking`` 且 ``next_review_at <= as_of``；
- 逾期次数 = ``research_track_events`` 里 ``event_type='overdue'`` 的条数（每天最多 1 条）；
- 连续 ``--threshold``（默认 3）次逾期仍没人复核 → 自动降 ``quiescent`` + 下次复核顺延 7 天，
  **不自动关闭**；
- 人工 ``continue`` 会把 ``quiescent`` 拉回 ``tracking``；``extend`` 只延后，不改状态；
- 所有决定都写 ``research_track_events(event_type='review')``，错误靠追加纠正。

用法：

    python scripts/review_research_tracks.py list --as-of 2026-11-20
    python scripts/review_research_tracks.py sweep --as-of 2026-11-20 [--threshold 3] [--dry-run]
    python scripts/review_research_tracks.py decide --track-id <id> --decision continue \
        [--next-review 2026-12-01] [--note "量能仍在，再看一周"]

不做的事情：不重算资格、不改判定结论、不自动生成买卖建议。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 默认只处理「已在跟踪 / 已降频」的案；pending 是发现后还没确认的存量，需要 --include-pending 才看
REVIEW_STATUSES = ("tracking", "quiescent")
REVIEW_DAYS = 7


def _as_of_moment(value: str) -> datetime:
    return datetime.combine(date.fromisoformat(value), time.max)


def _overdue_stats(service: Any, track: Any) -> Dict[str, Any]:
    events = [
        event
        for event in service.repo.list_events(track.id, limit=500)
        if event.event_type == "overdue"
    ]
    last_as_of = None
    if events:
        last_as_of = max(str(event.source_ref or "") for event in events) or None
    return {"count": len(events), "last_as_of": last_as_of}


def _row(service: Any, track: Any, as_of: datetime) -> Dict[str, Any]:
    due = track.next_review_at
    stats = _overdue_stats(service, track)
    return {
        "track_id": track.track_id,
        "code": track.code,
        "status": track.status,
        "hypothesis_key": track.hypothesis_key,
        "event_ref": getattr(track, "event_ref", None),
        "due": due.date().isoformat() if due else None,
        "overdue_days": (as_of.date() - due.date()).days if due else None,
        "overdue_count": stats["count"],
        "last_overdue_as_of": stats["last_as_of"],
        "invalidation": track.invalidation,
    }


def _due_tracks(service: Any, as_of: datetime, *, include_pending: bool = False) -> List[Any]:
    statuses = REVIEW_STATUSES + (("pending",) if include_pending else ())
    rows = []
    for track in service.repo.list_tracks(limit=5000):
        if track.status not in statuses or not track.next_review_at:
            continue
        if track.next_review_at > as_of:
            continue
        rows.append(track)
    rows.sort(key=lambda track: (track.next_review_at, track.code))
    return rows


def _tracks_with_recent_observation(cutoff_date: str) -> set:
    """近 ``cutoff_date`` 之后有 observe 事件的 track_pk（按日期前缀比较，避免时区格式差异）。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select distinct track_pk from research_track_events "
                "where event_type = 'observe' and substr(coalesce(observed_at, ''), 1, 10) >= :c"
            ),
            {"c": cutoff_date},
        ).fetchall()
    return {int(row[0]) for row in rows if row[0] is not None}


def cmd_methods(args: argparse.Namespace) -> int:
    """方法级预登记（§6.2）：责任人 / 日历复核日 / 成熟样本目标 / 观察期。"""
    from src.services.shortline import registry

    config = registry.load_config() or {}
    rows = []
    for item in config.get("methods") or []:
        due = str(item.get("review_due") or "")[:10]
        rows.append(
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "enabled": bool(item.get("enabled", True)),
                "owner": item.get("owner"),
                "review_due": due or None,
                "overdue": bool(due) and due <= args.as_of,
                "min_mature_samples": item.get("min_mature_samples"),
                "observation_days": item.get("observation_days"),
            }
        )
    rows.sort(key=lambda row: (not row["overdue"], row["review_due"] or "9999"))
    if args.json:
        print(json.dumps({"as_of": args.as_of, "methods": rows}, ensure_ascii=False, indent=2))
        return 0
    overdue = [row for row in rows if row["overdue"]]
    print(f"[review] as_of={args.as_of} 方法 {len(rows)} 个，其中到复核日 {len(overdue)} 个")
    for row in rows:
        flag = "到期" if row["overdue"] else "未到期" if row["review_due"] else "未登记"
        print(
            "  {id:15s} {flag:4s} 复核日={due} 责任人={owner} 成熟样本目标={samples} 观察期={days}天".format(
                id=str(row["id"]),
                flag=flag,
                due=row["review_due"] or "—",
                owner=row["owner"] or "—",
                samples=row["min_mature_samples"] if row["min_mature_samples"] is not None else "—",
                days=row["observation_days"] if row["observation_days"] is not None else "—",
            )
        )
    return 0


def cmd_bulk_quiescent(args: argparse.Namespace) -> int:
    """存量清账：到期的 tracking 案，近 N 天没有观察的一律降 quiescent（不关闭）。

    用于「历史存量长期挂着没人复核」的一次性收敛：降频后仍会被首页置顶可见，
    observe 改为周查，随时可 `decide --decision continue` 拉回。
    """
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    as_of = _as_of_moment(args.as_of)
    cutoff = (as_of.date() - timedelta(days=max(0, args.keep_recent_days))).isoformat()
    recent = _tracks_with_recent_observation(cutoff)

    due_tracks = [
        track
        for track in _due_tracks(service, as_of, include_pending=args.include_pending)
        if track.status == "tracking"
    ]
    kept = [track for track in due_tracks if track.id in recent]
    candidates = [track for track in due_tracks if track.id not in recent]
    if args.limit and args.limit > 0:
        candidates = candidates[: args.limit]

    demoted = 0
    for track in candidates:
        note = f"存量降频：逾期未复核且近 {args.keep_recent_days} 天无观察"
        if args.dry_run:
            print(f"[review] dry-run 降频：{track.code} {track.hypothesis_key}（到期 {track.next_review_at.date()}）")
            continue
        service.record_review(
            track.track_id,
            decision="quiescent",
            note=note,
            next_review_at=as_of + timedelta(days=REVIEW_DAYS),
        )
        demoted += 1

    payload = {
        "as_of": args.as_of,
        "keep_recent_days": args.keep_recent_days,
        "due": len(due_tracks),
        "kept_recent_observation": len(kept),
        "demoted": demoted if not args.dry_run else len(candidates),
        "dry_run": bool(args.dry_run),
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    as_of = _as_of_moment(args.as_of)
    rows = [
        _row(service, track, as_of)
        for track in _due_tracks(service, as_of, include_pending=args.include_pending)
    ]
    # 已降频的排最后（它们已经周查），其余按逾期天数倒序
    rows.sort(key=lambda row: (row["status"] == "quiescent", -(row["overdue_days"] or 0)))

    if args.json:
        print(json.dumps({"as_of": args.as_of, "total": len(rows), "rows": rows[: args.limit]}, ensure_ascii=False, indent=2))
        return 0
    print(f"[review] as_of={args.as_of} 到期 {len(rows)} 案（展示前 {min(len(rows), args.limit)} 条）")
    for row in rows[: args.limit]:
        print(
            "  {code}  {status:9s} 到期 {due}  逾期 {days} 天  已逾期 {cnt} 次  {key}".format(
                code=row["code"],
                status=row["status"],
                due=row["due"],
                days=row["overdue_days"],
                cnt=row["overdue_count"],
                key=row["hypothesis_key"],
            )
        )
    if rows:
        print(f"  · 失效条件示例：{rows[0]['invalidation'] or '未登记'}")
    return 0


def cmd_sweep(args: argparse.Namespace) -> int:
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    as_of = _as_of_moment(args.as_of)
    applied = 0
    skipped = 0
    demoted: List[Dict[str, Any]] = []
    due_tracks = [
        track
        for track in _due_tracks(service, as_of, include_pending=args.include_pending)
        if track.status == "tracking"
    ]
    for track in due_tracks[: max(1, args.limit)]:
        stats = _overdue_stats(service, track)
        if stats["last_as_of"] == args.as_of:
            skipped += 1
            continue
        if args.dry_run:
            print(
                f"[review] dry-run 将记逾期：{track.code} {track.hypothesis_key} "
                f"第 {stats['count'] + 1} 次"
            )
            applied += 1
            continue
        _, count, was_demoted = service.mark_overdue(
            track.track_id, as_of=as_of, threshold=max(1, args.threshold)
        )
        applied += 1
        print(f"[review] 记逾期：{track.code} 第 {count} 次" + ("（已降 quiescent）" if was_demoted else ""))
        if was_demoted:
            demoted.append({"track_id": track.track_id, "code": track.code, "count": count})

    print(
        "[review] sweep 完成 as_of={as_of} 记逾期={applied} 同日已记={skipped} 降频={n}".format(
            as_of=args.as_of, applied=applied, skipped=skipped, n=len(demoted)
        )
    )
    if demoted:
        print(json.dumps({"demoted": demoted}, ensure_ascii=False))
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    track = service.repo.get_by_track_id(args.track_id)
    if track is None:
        print(f"[review] 找不到 track：{args.track_id}", file=sys.stderr)
        return 2

    next_review: Optional[datetime] = None
    if args.next_review:
        next_review = datetime.combine(date.fromisoformat(args.next_review), time.min)
    elif args.decision in ("continue", "extend", "quiescent"):
        base = track.next_review_at or datetime.combine(date.fromisoformat(args.as_of), time.min)
        next_review = base + timedelta(days=REVIEW_DAYS)

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "track_id": track.track_id,
                    "code": track.code,
                    "decision": args.decision,
                    "next_review_at": next_review.isoformat() if next_review else None,
                    "note": args.note,
                },
                ensure_ascii=False,
            )
        )
        return 0

    updated = service.record_review(
        track.track_id,
        decision=args.decision,
        note=args.note,
        next_review_at=next_review,
    )
    print(
        json.dumps(
            {
                "track_id": updated.track_id,
                "code": updated.code,
                "status": updated.status,
                "next_review_at": updated.next_review_at.isoformat() if updated.next_review_at else None,
                "decision": args.decision,
                "note": args.note,
            },
            ensure_ascii=False,
        )
    )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="研究案到期复核（人工决定 + 逾期降频）")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("list", "sweep"):
        sub_parser = sub.add_parser(name)
        sub_parser.add_argument("--as-of", default=date.today().isoformat())
        sub_parser.add_argument("--limit", type=int, default=50, help="list 展示条数 / sweep 单次处理上限")
        sub_parser.add_argument("--json", action="store_true")
        sub_parser.add_argument(
            "--include-pending",
            action="store_true",
            help="连 pending（发现后未确认）的存量一起看；默认只看 tracking/quiescent",
        )
        if name == "sweep":
            sub_parser.add_argument("--threshold", type=int, default=3, help="连续逾期多少次自动降 quiescent")
            sub_parser.add_argument("--dry-run", action="store_true")

    methods = sub.add_parser("methods")
    methods.add_argument("--as-of", default=date.today().isoformat())
    methods.add_argument("--json", action="store_true")

    bulk = sub.add_parser("bulk-quiescent")
    bulk.add_argument("--as-of", default=date.today().isoformat())
    bulk.add_argument("--keep-recent-days", type=int, default=14, help="近 N 天有 observe 的案保留 tracking")
    bulk.add_argument("--limit", type=int, default=0, help="最多处理多少案；0 表示全部")
    bulk.add_argument("--include-pending", action="store_true")
    bulk.add_argument("--dry-run", action="store_true")

    decide = sub.add_parser("decide")
    decide.add_argument("--track-id", required=True)
    decide.add_argument("--decision", required=True, choices=("continue", "extend", "close", "quiescent"))
    decide.add_argument("--note", default="")
    decide.add_argument("--next-review", default=None)
    decide.add_argument("--as-of", default=date.today().isoformat())
    decide.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "list":
        return cmd_list(args)
    if args.command == "sweep":
        return cmd_sweep(args)
    if args.command == "bulk-quiescent":
        return cmd_bulk_quiescent(args)
    if args.command == "methods":
        return cmd_methods(args)
    return cmd_decide(args)


if __name__ == "__main__":
    raise SystemExit(main())
