# -*- coding: utf-8 -*-
"""工作台单条人工复核：使用隔离 SQLite，覆盖状态、事件、并发和撤销。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient as ApiClient

from api.v1.endpoints import workbench as wb
from src.config import Config
from src.services.research_tracking_service import ResearchTrackingService
from src.storage import DatabaseManager


TODAY = date(2026, 11, 30)


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 30)


@pytest.fixture()
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "track_review.db"))
    monkeypatch.setattr(wb, "HOME_CACHE_DIR", tmp_path / "home_cache")
    monkeypatch.setattr(wb, "_HOME_MEMO", {})
    monkeypatch.setattr(wb, "date", FixedDate)
    monkeypatch.setattr(wb, "_longterm_review_days", lambda: 90)
    Config.reset_instance()
    DatabaseManager.reset_instance()
    app = FastAPI()
    app.include_router(wb.router, prefix="/workbench")
    try:
        with ApiClient(app) as client:
            yield client, ResearchTrackingService()
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()


def _seed(service, *, key="test:orphan", horizon="long", status="pending", due=None, case_id=None):
    track, _ = service.create_or_get(
        market="cn", code="600519", hypothesis_key=key,
        business_layer="longterm" if horizon == "long" else "review", horizon=horizon,
        next_review_at=due,
    )
    if case_id is not None:
        service.repo.update_track(track.id, {"case_id": case_id})
        track = service.repo.get_by_track_id(track.track_id)
    if status != "pending":
        track = service.change_status(track.track_id, status, reason="测试准备")
    return track


def _review(client, track, decision, **extra):
    return client.post(f"/workbench/tracks/{track.track_id}/review", json={
        "decision": decision, "expected_revision": track.revision, **extra,
    })


@pytest.mark.parametrize("status", ["pending", "tracking", "quiescent"])
def test_extend_keeps_status_and_moves_future_due_forward(context, status):
    client, service = context
    due = datetime(2026, 12, 10)
    track = _seed(service, status=status, due=due)
    response = _review(client, track, "extend", days=7)
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == status
    assert payload["next_review_at"] == "2026-12-17T00:00:00"
    event = service.repo.list_events(track.id)[-1]
    assert event.event_type == "review"
    assert event.source_ref == "extend"
    assert event.source_type == "manual"
    assert json.loads(event.payload_json)["action_id"] == payload["action_id"]


@pytest.mark.parametrize("horizon,days", [("long", 90), ("short", 7)])
def test_confirm_orphan_only_changes_the_selected_hypothesis(context, horizon, days):
    client, service = context
    target = _seed(service, horizon=horizon)
    other = _seed(service, key="test:another", case_id=42)
    response = _review(client, target, "continue")
    assert response.status_code == 200
    assert response.json()["status"] == "tracking"
    updated = service.repo.get_by_track_id(target.track_id)
    assert updated.case_id is None
    assert updated.next_review_at.date() == TODAY + timedelta(days=days)
    assert updated.revision == target.revision + 1
    untouched = service.repo.get_by_track_id(other.track_id)
    assert untouched.status == "pending"
    assert untouched.revision == other.revision
    assert len(service.history(other.track_id)) == 1


def test_extend_overdue_uses_today_and_does_not_confirm(context):
    client, service = context
    track = _seed(service, due=datetime(2026, 10, 1))
    response = _review(client, track, "extend", days=7)
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert response.json()["next_review_at"] == "2026-12-07T00:00:00"


def test_close_requires_real_reason_and_can_undo_after_row_disappears(context):
    client, service = context
    track = _seed(service, due=datetime(2026, 12, 10))
    assert _review(client, track, "close", note="  ").status_code == 400
    assert len(service.history(track.track_id)) == 1
    result = _review(client, track, "close", note="  季报证伪  ")
    assert result.status_code == 200
    closed = service.repo.get_by_track_id(track.track_id)
    assert closed.status == "closed"
    assert closed.closed_reason == "季报证伪"
    assert closed.next_review_at is None
    undo = client.post(f"/workbench/tracks/{track.track_id}/undo", json={
        "action_id": result.json()["action_id"], "expected_revision": closed.revision,
    })
    assert undo.status_code == 200
    restored = service.repo.get_by_track_id(track.track_id)
    assert restored.status == "pending"
    assert restored.next_review_at == track.next_review_at
    assert restored.last_checked_at == track.last_checked_at
    assert restored.closed_reason is None
    assert service.history(track.track_id)[-1]["event_type"] == "revert"


def test_stale_review_and_undo_do_not_overwrite_new_evidence(context):
    client, service = context
    track = _seed(service)
    first = _review(client, track, "continue").json()
    service.append_evidence(track.track_id, source_type="test", source_ref="new:1")
    before = service.repo.get_by_track_id(track.track_id)
    events_before = len(service.history(track.track_id))
    assert _review(client, track, "extend").status_code == 409
    response = client.post(f"/workbench/tracks/{track.track_id}/undo", json={
        "action_id": first["action_id"], "expected_revision": first["revision"],
    })
    assert response.status_code == 409
    after = service.repo.get_by_track_id(track.track_id)
    assert after.status == before.status
    assert after.revision == before.revision
    assert len(service.history(track.track_id)) == events_before


@pytest.mark.parametrize("patch", [
    {"decision": "invented"}, {"days": 0}, {"days": 366}, {"expected_revision": 0},
    {"note": "x" * 1001},
])
def test_invalid_review_request_is_rejected_without_writes(context, patch):
    client, service = context
    track = _seed(service)
    response = client.post(f"/workbench/tracks/{track.track_id}/review", json={
        "decision": "continue", "expected_revision": track.revision, **patch,
    })
    assert response.status_code == 422
    assert len(service.history(track.track_id)) == 1


def test_missing_track_revision_and_finished_track_are_rejected(context):
    client, service = context
    track = _seed(service, status="closed")
    assert _review(client, track, "continue").status_code == 409
    assert client.post(f"/workbench/tracks/{track.track_id}/review", json={
        "decision": "continue",
    }).status_code == 422
    assert client.post("/workbench/tracks/missing/review", json={
        "decision": "continue", "expected_revision": 1,
    }).status_code == 404
    assert client.post(f"/workbench/tracks/{track.track_id}/undo", json={
        "action_id": "missing", "expected_revision": track.revision,
    }).status_code == 404


def test_existing_case_snooze_keeps_pending_and_close_can_be_undone(context):
    client, service = context
    track = _seed(service, case_id=42)
    snooze = client.post("/workbench/cases/42/action", json={"action": "snooze"})
    assert snooze.status_code == 200
    assert service.repo.get_by_track_id(track.track_id).status == "pending"
    close = client.post("/workbench/cases/42/action", json={"action": "close", "note": "已证伪"})
    assert close.status_code == 200
    assert service.repo.get_by_track_id(track.track_id).status == "closed"
    undo = client.post("/workbench/cases/42/undo", json={"action_id": close.json()["action_id"]})
    assert undo.json()["reverted"] == 1
    assert service.repo.get_by_track_id(track.track_id).status == "pending"


def test_longterm_rows_expose_every_hypothesis_and_count_tracks_not_stocks(context, monkeypatch):
    _, service = context
    first = _seed(service)
    second = _seed(service, key="test:second", status="tracking")
    _seed(service, key="test:short", horizon="short")
    from src.services import profile_card_service

    monkeypatch.setattr(profile_card_service, "build_profile_card", lambda *args, **kwargs: {"sections": {}})
    monkeypatch.setattr(wb, "_longterm_watchlist", lambda: [])
    result = wb._longterm_changes("2026-11-30")
    assert result["tracking_count"] == 2
    assert result["count"] == 1
    identities = {item["track_id"]: item for item in result["rows"][0]["review_tracks"]}
    assert identities[first.track_id]["status"] == "pending"
    assert identities[first.track_id]["revision"] == first.revision
    assert identities[second.track_id]["status"] == "tracking"


def test_longterm_hides_earnings_improver_without_launch_trace(context, monkeypatch):
    """业绩改善但长期没涨（广汇能源型）不展示；启动中的生益科技型保留。"""
    _, service = context
    flat, _ = service.create_or_get(
        market="cn", code="600256", hypothesis_key="test:flat", business_layer="longterm",
        horizon="long", next_review_at=datetime(2027, 2, 28),
    )
    launched, _ = service.create_or_get(
        market="cn", code="600183", hypothesis_key="test:launched", business_layer="longterm",
        horizon="long", next_review_at=datetime(2027, 2, 28),
    )
    from src.services import longterm_launch, profile_card_service

    monkeypatch.setattr(profile_card_service, "build_profile_card", lambda *args, **kwargs: {"sections": {}})
    monkeypatch.setattr(wb, "_longterm_watchlist", lambda: [])

    def fake_launch(code, as_of, **kwargs):
        if code == flat.code:
            return {"state": "none", "reason": "近10日仅 1.8%，长期横盘；业绩好不等于会涨"}
        return {"state": "extended", "reason": "近10日 +27.8%、近5日 +33.2%，已加速"}

    monkeypatch.setattr(longterm_launch, "launch_metrics", fake_launch)
    result = wb._longterm_changes("2026-11-30")

    assert [row["code"] for row in result["rows"]] == [launched.code]
    assert result["visible_count"] == 1
    assert result["hidden_no_launch"] == 1
    assert result["hidden_rows"][0]["code"] == flat.code
    assert "业绩好不等于会涨" in result["hidden_rows"][0]["reason"]


@pytest.mark.parametrize("checked_at", [None, datetime(2026, 10, 15)])
def test_extend_does_not_acknowledge_disclosure_and_undo_restores_alert(context, checked_at):
    from src.services.longterm_evidence import disclosure_state, note_fingerprint

    client, service = context
    track = _seed(service)
    if checked_at is not None:
        service.repo.update_track(track.id, {"last_checked_at": checked_at})
        track = service.repo.get_by_track_id(track.track_id)
    old = {"earnings": {"status": "ok", "report_period": "2026-06-30", "ann_date": "2026-08-28"}}
    new = {"earnings": {"status": "ok", "report_period": "2026-09-30", "ann_date": "2026-10-28"}}
    note_fingerprint(service, track, old, observed_at=datetime(2026, 10, 1))
    note_fingerprint(service, track, new, observed_at=datetime(2026, 11, 1))
    assert disclosure_state(service, track)["has_new_disclosure"] is True
    track = service.repo.get_by_track_id(track.track_id)  # 证据事件也推进revision
    extended = _review(client, track, "extend", days=7)
    assert extended.status_code == 200
    track = service.repo.get_by_track_id(track.track_id)
    assert track.last_checked_at == checked_at
    assert disclosure_state(service, track)["has_new_disclosure"] is True
    confirmed = _review(client, track, "continue")
    assert confirmed.status_code == 200
    track = service.repo.get_by_track_id(track.track_id)
    assert disclosure_state(service, track)["has_new_disclosure"] is False
    undone = client.post(f"/workbench/tracks/{track.track_id}/undo", json={
        "action_id": confirmed.json()["action_id"], "expected_revision": track.revision,
    })
    assert undone.status_code == 200
    track = service.repo.get_by_track_id(track.track_id)
    assert track.last_checked_at == checked_at
    assert disclosure_state(service, track)["has_new_disclosure"] is True


def test_longterm_query_filters_before_limit_and_dry_run_writes_nothing(context, monkeypatch):
    from scripts import refresh_longterm_evidence as refresh_script
    from src.services import profile_card_service as profile
    from src.storage import ResearchTrack

    _, service = context
    target = _seed(service, key="old:long")
    _seed(service, key="closed:long", status="closed")
    # 旧实现先取最近300/1000条再筛，短线足够多时会挤掉所有长线。
    with service.repo.db.get_session() as session:
        session.add_all([ResearchTrack(
            track_id=f"short-{index}", code="000001", hypothesis_key=f"short:{index}",
            horizon="short", status="pending", updated_at=datetime(2099, 1, 1),
        ) for index in range(1001)])
        session.commit()
    sections = {"earnings": {"status": "ok", "report_period": "2026-09-30", "ann_date": "2026-10-28"}}
    monkeypatch.setattr(profile, "build_profile_card", lambda *a, **kw: {"sections": sections})
    monkeypatch.setattr(refresh_script, "build_profile_card", profile.build_profile_card)
    monkeypatch.setattr(wb, "_longterm_watchlist", lambda: [])
    result = wb._longterm_changes("2026-11-30")
    assert [row["code"] for row in result["rows"]] == [target.code]
    assert result["tracking_count"] == 1

    def must_not_refresh(*args, **kwargs):
        pytest.fail("dry-run must not fetch or write source caches")

    monkeypatch.setattr(refresh_script, "_refresh_sources", must_not_refresh)
    before = len(service.repo.list_events(target.id))
    result = refresh_script.refresh(as_of="2026-11-30", limit=1, dry_run=True, refresh_sources=True)
    assert result["scanned"] == 1
    assert result["rows"][0]["track_id"] == target.track_id
    assert len(service.repo.list_events(target.id)) == before
    # 实际刷新也查询长线而非最近任意1000条；本测试不联网。
    result = refresh_script.refresh(as_of="2026-11-30", limit=1)
    assert result["scanned"] == result["changed"] == 1
    assert result["failed"] == 0
    assert len(service.repo.list_events(target.id)) == before + 1


def test_longterm_evidence_read_failure_is_explicit(context, monkeypatch):
    from src.services import profile_card_service as profile

    _, service = context
    _seed(service)
    monkeypatch.setattr(wb, "_longterm_watchlist", lambda: [])

    def broken_card(*args, **kwargs):
        raise OSError("isolated unreadable cache")

    monkeypatch.setattr(profile, "build_profile_card", broken_card)
    row = wb._longterm_changes("2026-11-30")["rows"][0]
    assert row["evidence_status"] == row["disclosure"]["status"] == "error"
    assert "待更新" in row["disclosure"]["reason"]
