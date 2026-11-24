# -*- coding: utf-8 -*-
"""§8.6.4 事件判定 + §6.2 逾期周期 + 并发口径。

三条用户口径：
1. 业绩「预告 / 快报 / 正式」是一条线，不重复建样本；同一内容（转载）不重复记证据；
2. 逾期按本轮复核重新计数，复核过就清零；同一天重复调用不重复计数；
3. 并发写不强求 CAS：不传 expected_revision 就都写进去（事件为准），显式传才拦。
"""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from src.config import Config
from src.repositories.research_tracking_repo import ResearchTrackingRepository
from src.services.research_tracking_service import (
    ResearchTrackingService,
    TrackRevisionConflict,
)
from src.storage import DatabaseManager


@pytest.fixture()
def service(tmp_path):
    old_database_path = os.environ.get("DATABASE_PATH")
    os.environ["DATABASE_PATH"] = str(tmp_path / "track_identity.db")
    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()
    try:
        yield ResearchTrackingService(ResearchTrackingRepository(db))
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        if old_database_path is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old_database_path


def _create(service, **overrides):
    kwargs = dict(
        market="cn",
        code="600519",
        hypothesis_key="signal:earnings_forecast:2026-10-20",
        title="贵州茅台 业绩预告",
        business_layer="review",
        horizon="short",
        branch="measurement_only",
        capital_role="watch",
        hypothesis="预告增速超预期",
        invalidation="正式报告低于预告下限",
        next_review_at=datetime(2026, 11, 1),
        source_type="shortline:earnings_forecast",
        source_ref="earnings_forecast:2026-10-20:600519",
        event_ref="ev2:cn:600519:2026-09-30:forecast:2026-10-20",
        event_text="预计前三季度净利润同比增长50%",
    )
    kwargs.update(overrides)
    return service.create_or_get(**kwargs)


def test_same_report_period_stages_merge_into_one_track(service) -> None:
    track, created = _create(service)
    assert created is True

    merged, created_again = _create(
        service,
        hypothesis_key="signal:earnings_forecast:2026-11-20",
        source_type="shortline:earnings_report",
        source_ref="earnings_report:2026-11-20:600519",
        event_ref="ev2:cn:600519:2026-09-30:report:2026-11-20",
        event_text="前三季度净利润实际同比增长48%",
    )

    assert created_again is False, "同一报告期的正式报告不该另建样本"
    assert merged.track_id == track.track_id
    events = service.repo.list_events(track.id)
    stage_events = [
        event for event in events if "merged_stage" in (event.payload_json or "")
    ]
    assert len(stage_events) == 1, "阶段更新要留一条证据"
    assert "report" in stage_events[0].payload_json


def test_same_content_does_not_duplicate_evidence(service) -> None:
    track, _ = _create(service)
    before = len(service.repo.list_events(track.id))

    # 同报告期、同内容、不同公告日（转载/重复公告）→ 不新增样本也不新增证据
    again, created = _create(
        service,
        hypothesis_key="signal:earnings_forecast:2026-10-21",
        event_ref="ev2:cn:600519:2026-09-30:forecast:2026-10-21",
        event_text="预计前三季度净利润同比增长50%",
    )

    assert created is False
    assert again.track_id == track.track_id
    assert len(service.repo.list_events(track.id)) == before


def test_different_methods_keep_separate_samples(service) -> None:
    """同一报告期、不同方法：各自要有独立可测量样本，不能被阶段归并吞掉。"""
    first, created_first = _create(service)
    second, created_second = _create(
        service,
        hypothesis_key="signal:other_method:2026-10-21",
        source_type="shortline:other_method",
        source_ref="other_method:2026-10-21:600519",
        event_ref="ev2:cn:600519:2026-09-30:forecast:2026-10-21",
        event_text="同一事件，另一个方法也要有自己的样本",
    )

    assert created_first is True and created_second is True
    assert second.track_id != first.track_id
    assert service.repo.get_by_identity("cn", "600519", "signal:other_method:2026-10-21") is not None


def test_same_key_content_change_appends_evidence(service) -> None:
    """同日同 key、内容从「增长50%」改成「增长80%」：不能静默丢弃。"""
    track, _ = _create(service)
    before = len(service.repo.list_events(track.id))

    again, created = _create(service, event_text="预计前三季度净利润同比增长80%")

    assert created is False, "身份命中不新建样本"
    assert again.track_id == track.track_id
    events = service.repo.list_events(track.id)
    assert len(events) == before + 1, "内容变了要追加证据"
    assert any("content_update" in (event.payload_json or "") for event in events)


def test_different_report_period_creates_separate_track(service) -> None:
    first, _ = _create(service)
    second, created = _create(
        service,
        hypothesis_key="signal:earnings_forecast:2026-07-20",
        event_ref="ev2:cn:600519:2026-06-30:forecast:2026-07-20",
        event_text="半年度预计增长30%",
    )

    assert created is True, "不同报告期是不同事件线"
    assert second.track_id != first.track_id


def test_market_events_have_no_stage_line(service) -> None:
    """龙虎榜这类市场事件没有阶段线：同日同股只按 event_ref 去重。"""
    lhb_ref = "ev2:cn:600519:2026-11-20:lhb:2026-11-20"
    first, created = _create(
        service,
        hypothesis_key="signal:lhb_seat:2026-11-20",
        event_ref=lhb_ref,
        event_text="机构净买入 8500 万",
    )
    assert created is True

    again, created_again = _create(
        service,
        hypothesis_key="signal:lhb_seat:2026-11-20",
        event_ref=lhb_ref,
        event_text="机构净买入 8500 万",
    )
    assert created_again is False
    assert again.track_id == first.track_id


def test_overdue_counter_resets_after_review(service) -> None:
    track, _ = _create(service)

    _, count1, _ = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 5))
    _, count2, _ = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 6))
    assert (count1, count2) == (1, 2)

    service.record_review(track.track_id, decision="continue", note="再看一轮", next_review_at=datetime(2026, 11, 20))

    _, count3, _ = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 25))
    assert count3 == 1, "复核过就重新从 1 开始数，不让历史逾期一直压着"


def test_mark_overdue_same_day_is_idempotent(service) -> None:
    track, _ = _create(service)
    _, first, _ = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 5))
    events_before = len(service.repo.list_events(track.id))

    _, second, demoted = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 5))

    assert second == first, "同一天重跑不再计数"
    assert demoted is False
    assert len(service.repo.list_events(track.id)) == events_before


def test_third_overdue_in_cycle_demotes_to_quiescent(service) -> None:
    track, _ = _create(service)
    service.change_status(track.track_id, "tracking", reason="纳入跟踪")
    service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 5))
    service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 6))
    updated, count, demoted = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 7))

    assert count == 3 and demoted is True
    assert updated.status == "quiescent"


def test_updates_without_expected_revision_do_not_conflict(service) -> None:
    """用户口径：并发写互相不阻塞，多记一条事件没关系。"""
    track, _ = _create(service)
    stale_revision = track.revision  # 故意不再刷新

    service.append_evidence(track.track_id, source_type="manual", source_ref="a", summary="观察一")
    service.append_evidence(track.track_id, source_type="manual", source_ref="b", summary="观察二")

    events = service.repo.list_events(track.id)
    assert [event.source_ref for event in events if event.event_type == "evidence"] == ["a", "b"]
    assert service._require(track.track_id).revision > stale_revision


def test_explicit_expected_revision_still_conflicts(service) -> None:
    track, _ = _create(service)
    stale = track.revision
    service.append_evidence(track.track_id, source_type="manual", source_ref="a", summary="先写一条")

    with pytest.raises(TrackRevisionConflict):
        service.change_status(track.track_id, "tracking", reason="显式 CAS", expected_revision=stale)
