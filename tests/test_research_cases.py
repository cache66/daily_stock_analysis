# -*- coding: utf-8 -*-
"""§8.6 研究案：按股票聚合样本的迁移逻辑。

覆盖：
1. 同股跨日样本聚成一个案，状态取最活跃、复核日取最早未到期；
2. 时区混用时也能比较（库里既有 naive 也有 +08:00）；
3. 回填可回滚（清 case_id + 删案行，样本与事件不动）。
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backfill_research_cases as backfill  # noqa: E402
from src.config import Config  # noqa: E402
from src.services.research_tracking_service import ResearchTrackingService  # noqa: E402
from src.storage import DatabaseManager  # noqa: E402


def test_build_plan_groups_samples_by_stock() -> None:
    tracks = [
        {"id": 1, "market": "cn", "code": "600519", "status": "closed",
         "next_review_at": None, "last_checked_at": "2026-11-01T10:00:00"},
        {"id": 2, "market": "cn", "code": "600519", "status": "tracking",
         "next_review_at": "2026-12-01T00:00:00", "last_checked_at": "2026-11-20T10:00:00"},
        {"id": 3, "market": "cn", "code": "000001", "status": "quiescent",
         "next_review_at": "2026-11-10T00:00:00", "last_checked_at": None},
    ]
    plan = backfill.build_plan(tracks)
    by_code = {item["code"]: item for item in plan}

    assert len(plan) == 2, "同股应聚成一个案"
    assert by_code["600519"]["samples"] == 2
    assert by_code["600519"]["sample_ids"] == [1, 2]
    # 状态取最活跃：有 tracking 就不该是 closed
    assert by_code["600519"]["status"] == "tracking"
    assert by_code["600519"]["next_review_at"] == datetime(2026, 12, 1)
    assert by_code["600519"]["last_checked_at"] == datetime(2026, 11, 20, 10)
    assert by_code["000001"]["status"] == "quiescent"


def test_build_plan_handles_mixed_timezones() -> None:
    tracks = [
        {"id": 1, "market": "cn", "code": "600519", "status": "tracking",
         "next_review_at": "2026-01-05T00:00:00+08:00", "last_checked_at": None},
        {"id": 2, "market": "cn", "code": "600519", "status": "tracking",
         "next_review_at": "2026-01-06T00:00:00", "last_checked_at": None},
    ]
    plan = backfill.build_plan(tracks)
    # 不应抛 TypeError；全部过期时取最晚一个
    assert plan[0]["next_review_at"] is not None
    assert plan[0]["next_review_at"].tzinfo is None


def test_backfill_and_rollback_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "cases.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    try:
        service = ResearchTrackingService()
        for as_of in ("2026-11-18", "2026-11-19"):
            service.create_or_get(
                market="cn",
                code="600519",
                hypothesis_key=f"signal:hotspot:{as_of}",
                next_review_at=datetime(2026, 11, 25),
            )
        db = DatabaseManager.get_instance()
        with db.session_scope() as session:
            tracks = backfill._load_tracks(session)
            plan = backfill.build_plan(tracks)
            assert len(plan) == 1 and plan[0]["samples"] == 2

            result = backfill.apply_plan(session, plan)
            assert result["cases"] == 1
            assert result["linked_samples"] == 2

        with db.session_scope() as session:
            from sqlalchemy import text

            unlinked = session.execute(
                text("select count(*) from research_tracks where case_id is null")
            ).scalar()
            assert unlinked == 0

        with db.session_scope() as session:
            cleared = backfill.rollback(session)
            assert cleared["removed_cases"] == 1
            assert cleared["cleared_samples"] == 2

        with db.session_scope() as session:
            from sqlalchemy import text

            assert session.execute(text("select count(*) from research_cases")).scalar() == 0
            assert (
                session.execute(
                    text("select count(*) from research_tracks where case_id is null")
                ).scalar()
                == 2
            )
            # 样本本身一条不删
            assert session.execute(text("select count(*) from research_tracks")).scalar() == 2
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
