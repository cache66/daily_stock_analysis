# -*- coding: utf-8 -*-
"""首页动作按钮的服务层合同：确认跟 / 关闭 / 延后，以及按 action_id 撤销。"""

from __future__ import annotations

import os
from datetime import datetime

import pytest

from src.config import Config
from src.repositories.research_tracking_repo import ResearchTrackingRepository
from src.services.research_tracking_service import ResearchTrackingService
from src.storage import DatabaseManager


@pytest.fixture()
def service(tmp_path):
    old_database_path = os.environ.get("DATABASE_PATH")
    os.environ["DATABASE_PATH"] = str(tmp_path / "case_actions.db")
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
        code="601857",
        hypothesis_key="signal:hotspot:2026-09-28",
        business_layer="review",
        horizon="short",
        next_review_at=datetime(2026, 9, 24),
    )
    kwargs.update(overrides)
    return service.create_or_get(**kwargs)[0]


def test_confirm_track_promotes_pending_to_tracking(service) -> None:
    track = _create(service)
    assert track.status == "pending"

    updated = service.record_review(
        track.track_id,
        decision="continue",
        next_review_at=datetime(2026, 11, 30),
        action_id="act-1",
    )

    assert updated.status == "tracking", "「确认跟」要把 pending 推进到 tracking"
    assert updated.next_review_at.date().isoformat() == "2026-11-30"


def test_close_sets_reason_and_clears_due(service) -> None:
    track = _create(service)
    closed = service.record_review(track.track_id, decision="close", note="首页人工关闭", action_id="act-2")

    assert closed.status == "closed"
    assert closed.next_review_at is None
    assert closed.closed_reason == "首页人工关闭"


def test_undo_restores_previous_status_and_due(service) -> None:
    track = _create(service)
    before_status, before_due = track.status, track.next_review_at

    service.record_review(track.track_id, decision="continue", next_review_at=datetime(2026, 11, 30), action_id="act-3")
    reverted = service.revert_action(track.track_id, "act-3")

    assert reverted is not None
    assert reverted.status == before_status
    assert reverted.next_review_at == before_due


def test_undo_unknown_action_returns_none(service) -> None:
    track = _create(service)
    assert service.revert_action(track.track_id, "not-exists") is None


def test_undo_after_close_restores_open_state(service) -> None:
    track = _create(service)
    service.change_status(track.track_id, "tracking", reason="先跟踪")
    service.record_review(track.track_id, decision="close", note="关闭", action_id="act-4")

    reverted = service.revert_action(track.track_id, "act-4")

    assert reverted is not None
    assert reverted.status == "tracking"
    assert reverted.next_review_at is not None
