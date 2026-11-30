# -*- coding: utf-8 -*-
"""长线跟踪：建案入口 + 披露指纹（有新披露才产生新内容）。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException

from api.v1.endpoints import workbench as wb
from src.services import longterm_evidence as le


class _FakeEvent:
    def __init__(self, source_type: str, source_ref: str, observed_at: datetime, payload: Dict[str, Any]):
        self.source_type = source_type
        self.source_ref = source_ref
        self.observed_at = observed_at
        self.payload_json = json.dumps(payload, ensure_ascii=False)


class _FakeRepo:
    def __init__(self) -> None:
        self.events: List[_FakeEvent] = []
        self.writes: List[Dict[str, Any]] = []

    def latest_source_event(self, track_pk: int, source_type: str) -> Optional[_FakeEvent]:
        for event in reversed(self.events):
            if event.source_type == source_type:
                return event
        return None


class _FakeService:
    def __init__(self) -> None:
        self.repo = _FakeRepo()

    def append_evidence(self, track_id: str, **kwargs: Any) -> _FakeEvent:
        self.repo.writes.append({"track_id": track_id, **kwargs})
        event = _FakeEvent(
            kwargs["source_type"],
            kwargs["source_ref"],
            kwargs.get("observed_at") or datetime(2026, 11, 30, 18, 0),
            kwargs.get("payload") or {},
        )
        self.repo.events.append(event)
        return event


class _FakeTrack:
    def __init__(self, *, last_checked_at: Optional[datetime] = None) -> None:
        self.id = 1
        self.track_id = "track-1"
        self.code = "600519"
        self.hypothesis_key = "earnings_improve"
        self.horizon = "long"
        self.business_layer = "longterm"
        self.status = "tracking"
        self.title = "600519 贵州茅台 · 长线 · 业绩改善"
        self.hypothesis = "净利同比转正"
        self.invalidation = "净利同比再次转负"
        self.next_review_at = datetime(2027, 2, 28)
        self.last_checked_at = last_checked_at


def _sections(report_period: str = "2026-09-30", ann_date: str = "2026-10-28") -> Dict[str, Any]:
    return {
        "earnings": {"status": "ok", "report_period": report_period, "ann_date": ann_date},
        "institution": {"status": "ok", "report_period": report_period},
        "holders": {"status": "ok", "holder_asof": "2026-09-30"},
    }


# ------------------------------------------------------------------ 指纹


def test_evidence_fingerprint_parts_and_digest() -> None:
    fingerprint = le.evidence_fingerprint(_sections())

    assert fingerprint["parts"]["earnings_report_period"] == "2026-09-30"
    assert fingerprint["parts"]["earnings_ann_date"] == "2026-10-28"
    assert fingerprint["digest"] == (
        "earnings_report_period=2026-09-30|earnings_ann_date=2026-10-28"
        "|institution_report_period=2026-09-30|holders_asof=2026-09-30"
    )


def test_evidence_fingerprint_empty_when_no_disclosure() -> None:
    fingerprint = le.evidence_fingerprint({})

    assert fingerprint["digest"] == "empty"
    assert le.describe_fingerprint(fingerprint["parts"]) == ""


def test_note_fingerprint_writes_once_then_skips_unchanged() -> None:
    service = _FakeService()
    track = _FakeTrack()

    first = le.note_fingerprint(service, track, _sections())
    second = le.note_fingerprint(service, track, _sections())

    assert first["changed"] is True
    assert second["changed"] is False
    # 没变化不写第二条：同一天重跑不会刷出假事件
    assert len(service.repo.writes) == 1


def test_note_fingerprint_records_previous_digest_on_change() -> None:
    service = _FakeService()
    track = _FakeTrack()
    le.note_fingerprint(service, track, _sections("2026-06-30", "2026-07-28"))

    le.note_fingerprint(service, track, _sections("2026-09-30", "2026-10-28"))

    assert len(service.repo.writes) == 2
    latest = service.repo.events[-1]
    payload = json.loads(latest.payload_json)
    assert payload["previous_digest"].startswith("earnings_report_period=2026-06-30")
    assert latest.source_ref.startswith("earnings_report_period=2026-09-30")


def test_disclosure_state_marks_new_disclosure_after_fingerprint() -> None:
    service = _FakeService()
    track = _FakeTrack(last_checked_at=datetime(2026, 11, 1, 9, 0))
    le.note_fingerprint(service, track, _sections("2026-06-30", "2026-07-28"))
    le.note_fingerprint(service, track, _sections("2026-09-30", "2026-10-28"))

    state = le.disclosure_state(service, track)

    # 指纹变化发生时间晚于人工复核 → 有新披露
    assert state["status"] == "ok"
    assert state["is_change"] is True
    assert state["has_new_disclosure"] is True


def test_disclosure_state_quiet_when_reviewed_after_change() -> None:
    service = _FakeService()
    track = _FakeTrack(last_checked_at=datetime(2026, 12, 1, 9, 0))
    le.note_fingerprint(service, track, _sections("2026-06-30", "2026-07-28"))
    le.note_fingerprint(service, track, _sections("2026-09-30", "2026-10-28"))

    state = le.disclosure_state(service, track)

    assert state["is_change"] is True
    assert state["has_new_disclosure"] is False


def test_disclosure_state_baseline_is_not_new_disclosure() -> None:
    service = _FakeService()
    track = _FakeTrack(last_checked_at=datetime(2026, 11, 1, 9, 0))
    le.note_fingerprint(service, track, _sections())

    state = le.disclosure_state(service, track)

    # 第一条只是基线，不能因为「第一次记录」就报新披露
    assert state["is_change"] is False
    assert state["has_new_disclosure"] is False


def test_disclosure_state_pending_without_fingerprint() -> None:
    state = le.disclosure_state(_FakeService(), _FakeTrack())

    assert state["status"] == "pending"
    assert state["has_new_disclosure"] is False


# ------------------------------------------------------------------ 配置与建案


@pytest.fixture()
def hypotheses_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "longterm_hypotheses.json"
    path.write_text(
        json.dumps(
            {
                "default_review_days": 90,
                "items": [
                    {"key": "earnings_improve", "label": "业绩改善", "hint": "净利同比连续改善"},
                    {"key": "dividend_stable", "label": "分红稳定"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(wb, "LONGTERM_HYPOTHESES_FILE", path)
    return path


def test_hypothesis_options_read_from_config(hypotheses_file: Path) -> None:
    options = wb._longterm_hypothesis_options()

    assert [item["key"] for item in options] == ["earnings_improve", "dividend_stable"]
    assert options[1]["label"] == "分红稳定"
    assert wb._longterm_review_days() == 90


def test_hypothesis_options_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wb, "LONGTERM_HYPOTHESES_FILE", tmp_path / "nope.json")

    assert wb._longterm_hypothesis_options() == []
    assert wb._longterm_review_days() == 90
    assert wb.workbench_longterm_hypotheses()["status"] == "missing"


def test_create_rejects_missing_fields(hypotheses_file: Path) -> None:
    with pytest.raises(HTTPException) as exc:
        wb.workbench_create_longterm_track({"code": "600519"})

    assert exc.value.status_code == 400


def test_create_rejects_unknown_hypothesis_key(hypotheses_file: Path) -> None:
    with pytest.raises(HTTPException) as exc:
        wb.workbench_create_longterm_track({"code": "600519", "hypothesis_key": "made_up"})

    assert exc.value.status_code == 400
    assert "hypothesis_key" in str(exc.value.detail)


def test_create_rejects_unknown_code(hypotheses_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wb, "_stock_name", lambda code: None)

    with pytest.raises(HTTPException) as exc:
        wb.workbench_create_longterm_track({"code": "999999", "hypothesis_key": "earnings_improve"})

    assert exc.value.status_code == 404


def test_stock_name_reads_stock_basic_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    # 代码校验必须走 stock_basic CSV 快照（库内没有 stock_basic 表）
    monkeypatch.setattr(
        "src.services.profile_card_service.basic_info", lambda code: {"name": "贵州茅台"} if code == "600519" else None
    )

    assert wb._stock_name("600519") == "贵州茅台"
    assert wb._stock_name("999999") is None


def test_create_longterm_track_creates_then_reports_existing(
    hypotheses_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wb, "_stock_name", lambda code: "贵州茅台")
    monkeypatch.setattr(wb, "_invalidate_home_cache", lambda: None)

    calls: List[Dict[str, Any]] = []

    class _Service:
        def create_or_get(self, **kwargs: Any):
            calls.append(kwargs)
            return _FakeTrack(), len(calls) == 1

        def record_review(self, track_id: str, **kwargs: Any):
            return _FakeTrack()

    monkeypatch.setattr(
        "src.services.research_tracking_service.ResearchTrackingService", lambda *a, **kw: _Service()
    )
    payload = {"code": "600519", "hypothesis_key": "earnings_improve", "review_days": 120}

    created = wb.workbench_create_longterm_track(payload)
    existing = wb.workbench_create_longterm_track(payload)

    assert created["status"] == "created"
    assert created["track"]["horizon"] == "long"
    assert created["track"]["business_layer"] == "longterm"
    assert created["track"]["next_review_at"]
    assert existing["status"] == "existing"
    assert existing["reason"]
    # 建案必须显式声明长线身份，不能沿用默认 short
    assert calls[0]["horizon"] == "long"
    assert calls[0]["business_layer"] == "longterm"
    assert calls[0]["hypothesis"] == "净利同比连续改善"


@pytest.mark.parametrize("section", ["earnings", "institution", "holders"])
@pytest.mark.parametrize("kind", ["missing", "rollback", "error"])
def test_missing_or_older_source_never_replaces_baseline(section, kind):
    service, track = _FakeService(), _FakeTrack()
    baseline = _sections()
    le.note_fingerprint(service, track, baseline)
    incoming = _sections()
    if kind == "missing":
        incoming[section] = {"status": "pending"}
    elif kind == "error":
        incoming[section]["status"] = "error"  # 即便失败载荷残留日期也不能当有效披露
    else:
        incoming[section] = {"status": "ok", "report_period": "2026-06-30", "ann_date": "2026-08-28", "holder_asof": "2026-06-30"}
    result = le.note_fingerprint(service, track, incoming)
    assert result["changed"] is False
    assert result["issues"]
    assert len(service.repo.events) == 1
    state = le.disclosure_state(service, track, sections=incoming)
    assert state["status"] == "limited"
    assert state["has_new_disclosure"] is False
    assert "待更新" in state["reason"]
    # 恢复原数据不是又一次「新披露」。
    assert le.note_fingerprint(service, track, baseline)["changed"] is False


def test_good_source_can_advance_while_another_source_is_missing():
    service, track = _FakeService(), _FakeTrack()
    le.note_fingerprint(service, track, _sections("2026-06-30", "2026-08-28"))
    incoming = _sections()
    incoming["institution"] = {"status": "pending"}
    result = le.note_fingerprint(service, track, incoming)
    assert result["changed"] is True
    assert result["fingerprint"]["parts"]["institution_report_period"] == "2026-06-30"
    state = le.disclosure_state(service, track, sections=incoming)
    assert state["has_new_disclosure"] is True
    assert state["status"] == "limited"


def test_fingerprint_normalizes_dates_and_keeps_known_announcement():
    service, track = _FakeService(), _FakeTrack()
    le.note_fingerprint(service, track, _sections())
    incoming = _sections("20260930", "20261028")
    incoming["holders"]["holder_asof"] = "20260930"
    assert le.note_fingerprint(service, track, incoming)["changed"] is False
    incoming["earnings"]["ann_date"] = ""
    result = le.note_fingerprint(service, track, incoming)
    assert result["changed"] is False
    assert result["fingerprint"]["parts"]["earnings_ann_date"] == "2026-10-28"
