# -*- coding: utf-8 -*-
"""把现有研究样本聚合成「研究案」（一股一案，见主方案 §8.6）。

背景：旧口径下案身份是 ``signal:{方法}:{日期}``，同一只票跨日/跨方法会变成多条案
（1,116 条样本 → 449 只股票）。新口径是：

- 案 = ``market + code``，只承载状态/复核；
- 样本（``research_tracks``）保持原 key 不动，只挂 ``case_id``，
  这样 ``track_outcome_service`` 的日期解析与 T+N 账本零改动。

用法：

    python scripts/backfill_research_cases.py                 # 默认 dry-run，只打印计划
    python scripts/backfill_research_cases.py --apply         # 执行回填
    python scripts/backfill_research_cases.py --rollback      # 回滚：清 case_id 并删案表行

回滚说明：``--rollback`` 只删 ``research_cases`` 行并把 ``research_tracks.case_id``
置 NULL；样本与事件一条不动。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

STATUS_PRIORITY = {"tracking": 0, "pending": 1, "quiescent": 2, "closed": 3}


def _parse_dt(value: Any) -> Optional[datetime]:
    """统一成 naive UTC：库里有的行带时区、有的不带，直接比较会 TypeError。"""
    if not value:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def build_plan(tracks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 ``market + code`` 聚合样本，产出案计划（纯函数，便于测试）。"""
    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for track in tracks:
        key = (str(track["market"] or "cn"), str(track["code"]))
        grouped.setdefault(key, []).append(track)

    now = datetime.now()
    plan: List[Dict[str, Any]] = []
    for (market, code), samples in sorted(grouped.items()):
        statuses = [str(item.get("status") or "") for item in samples]
        status = min(statuses, key=lambda value: STATUS_PRIORITY.get(value, 9))
        dues = [moment for moment in (_parse_dt(item.get("next_review_at")) for item in samples) if moment]
        future = [due for due in dues if due >= now]
        next_review = min(future) if future else (max(dues) if dues else None)
        checked = [moment for moment in (_parse_dt(item.get("last_checked_at")) for item in samples) if moment]
        plan.append(
            {
                "market": market,
                "code": code,
                "status": status,
                "next_review_at": next_review,
                "last_checked_at": max(checked) if checked else None,
                "sample_ids": [int(item["id"]) for item in samples],
                "samples": len(samples),
            }
        )
    return plan


def _load_tracks(session) -> List[Dict[str, Any]]:
    from sqlalchemy import text

    rows = session.execute(
        text(
            "select id, market, code, status, next_review_at, last_checked_at "
            "from research_tracks"
        )
    ).fetchall()
    return [
        {
            "id": row[0],
            "market": row[1],
            "code": row[2],
            "status": row[3],
            "next_review_at": row[4],
            "last_checked_at": row[5],
        }
        for row in rows
    ]


def apply_plan(session, plan: List[Dict[str, Any]]) -> Dict[str, int]:
    from sqlalchemy import bindparam, text

    created = 0
    linked = 0
    for item in plan:
        inserted = session.execute(
            text(
                "insert into research_cases (market, code, status, next_review_at, last_checked_at, created_at, updated_at) "
                "values (:market, :code, :status, :next_review, :checked, :now, :now) "
                "on conflict(market, code) do nothing"
            ),
            {
                "market": item["market"],
                "code": item["code"],
                "status": item["status"],
                "next_review": item["next_review_at"],
                "checked": item["last_checked_at"],
                "now": datetime.now(),
            },
        )
        created += int(inserted.rowcount or 0)
        case_id = session.execute(
            text("select id from research_cases where market = :market and code = :code"),
            {"market": item["market"], "code": item["code"]},
        ).scalar()
        if case_id is None:
            continue
        result = session.execute(
            text(
                "update research_tracks set case_id = :case_id "
                "where id in :ids and (case_id is null or case_id != :case_id)"
            ).bindparams(bindparam("ids", expanding=True)),
            {"case_id": int(case_id), "ids": item["sample_ids"]},
        )
        linked += int(result.rowcount or 0)
    session.commit()
    return {"cases": created, "linked_samples": linked}


def rollback(session) -> Dict[str, int]:
    from sqlalchemy import text

    cleared = session.execute(text("update research_tracks set case_id = null where case_id is not null"))
    removed = session.execute(text("delete from research_cases"))
    session.commit()
    return {"cleared_samples": int(cleared.rowcount or 0), "removed_cases": int(removed.rowcount or 0)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="按股票聚合研究案（§8.6）")
    parser.add_argument("--apply", action="store_true", help="真正写入；默认只 dry-run")
    parser.add_argument("--rollback", action="store_true", help="清 case_id 并删除案行")
    parser.add_argument("--limit", type=int, default=10, help="dry-run 展示前 N 个案")
    args = parser.parse_args(argv)

    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        if args.rollback:
            print(f"[cases] 回滚完成：{rollback(session)}")
            return 0

        tracks = _load_tracks(session)
        plan = build_plan(tracks)
        total_samples = sum(item["samples"] for item in plan)
        top = sorted(plan, key=lambda item: -item["samples"])[: max(1, args.limit)]

        print(
            f"[cases] 样本 {len(tracks)} 条 → 案 {len(plan)} 个（平均每案 {total_samples / max(1, len(plan)):.1f} 条）"
        )
        print(f"[cases] 状态分布：", end="")
        dist: Dict[str, int] = {}
        for item in plan:
            dist[item["status"]] = dist.get(item["status"], 0) + 1
        print(dist)
        for item in top:
            due = item["next_review_at"].date().isoformat() if item["next_review_at"] else "-"
            print(f"  {item['market']}:{item['code']}  样本 {item['samples']} 条  状态 {item['status']}  下次复核 {due}")

        if not args.apply:
            print("[cases] dry-run：加 --apply 才写入")
            return 0

        result = apply_plan(session, plan)
        print(f"[cases] 已写入：{result}")

    with db.session_scope() as session:
        from sqlalchemy import text

        unlinked = session.execute(
            text("select count(*) from research_tracks where case_id is null")
        ).scalar()
        cases = session.execute(text("select count(*) from research_cases")).scalar()
        print(f"[cases] 校验：案 {cases} 个，未挂样本 {unlinked} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
