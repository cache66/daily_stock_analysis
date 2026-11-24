# -*- coding: utf-8 -*-
"""B2：第二类事件锚点 + 到期复核/逾期降频 + 案例对照。

覆盖：
1. `runner._resolve_event_ref` 按方法声明的 `event_kind` 选择事件源；
2. 服务层 `record_review` / `mark_overdue`（含 3 次逾期自动降 quiescent）；
3. `scripts/review_research_tracks.py sweep` 同日幂等；
4. observe 只对「到期未查」的 quiescent 案做周查；
5. `scripts/compare_research_cases.py` 的取样与统计口径（earnings 别名 = report/forecast/quick_report）。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import compare_research_cases as cases_mod  # noqa: E402
import observe_research_tracks as observe  # noqa: E402
import review_research_tracks as review_mod  # noqa: E402
from src.config import Config  # noqa: E402
from src.services.research_tracking_service import ResearchTrackingService  # noqa: E402
from src.services.shortline import runner  # noqa: E402
from src.storage import DatabaseManager  # noqa: E402


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "b2.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    DatabaseManager.get_instance()
    yield tmp_path / "b2.db"
    DatabaseManager.reset_instance()
    Config.reset_instance()


def _track(service: ResearchTrackingService, *, code: str = "600519", key: str = "signal:x:2026-11-18", due: date | None = None):
    track, _ = service.create_or_get(
        market="cn",
        code=code,
        hypothesis_key=key,
        title="t",
        next_review_at=datetime.combine(due or date(2026, 11, 20), datetime.min.time()),
        event_ref="ev2:cn:600519:2026-09-30:report:unknown_announce",
    )
    service.change_status(track.track_id, "tracking", reason="test")
    return service._require(track.track_id)


# ----------------------------------------------------------------- 1) 事件锚点
def test_resolve_event_ref_uses_market_event_for_lhb() -> None:
    ref = runner._resolve_event_ref({"id": "lhb_seat", "event_kind": "lhb"}, "000530", "2026-11-18")
    assert ref == "ev2:cn:000530:2026-11-18:lhb:2026-11-18"


def test_resolve_event_ref_defaults_to_earnings(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {}

    def fake_resolve(code, as_of, **kwargs):
        calls["args"] = (code, as_of)
        return {"event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce"}

    monkeypatch.setattr("src.services.earnings_event_store.resolve_event_ref", fake_resolve)
    ref = runner._resolve_event_ref({"id": "hotspot"}, "600519", "2026-11-18")
    assert ref == "ev2:cn:600519:2026-09-30:report:unknown_announce"
    assert calls["args"] == ("600519", "2026-11-18")


def test_resolve_event_ref_returns_empty_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("events db down")

    monkeypatch.setattr("src.services.earnings_event_store.resolve_event_ref", boom)
    assert runner._resolve_event_ref({"id": "hotspot"}, "600519", "2026-11-18") == ""


def test_lhb_method_declares_seat_stats_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """lhb_seat 读当日 seat_stats：缺输入要说「未运行」，不能显示成「没候选」。"""
    from src.services.shortline import registry

    config = registry.load_config() or {}
    by_id = {item["id"]: item for item in config.get("methods") or []}
    assert by_id["lhb_seat"].get("requires") == ["seat_stats"]
    assert all(not item.get("requires") for key, item in by_id.items() if key != "lhb_seat")

    monkeypatch.setattr(runner, "LHB_DIR", tmp_path)
    method = {"id": "lhb_seat", "requires": ["seat_stats"]}
    assert runner._missing_requirements(method, "2026-11-20") == ["seat_stats"]
    (tmp_path / "seat_stats_20261120.json").write_text("{}", encoding="utf-8")
    assert runner._missing_requirements(method, "2026-11-20") == []
    # 未登记的依赖名要报出来，不能静默当成满足
    assert runner._missing_requirements({"id": "x", "requires": ["unknown_dep"]}, "2026-11-20") == [
        "unknown_dep(未登记)"
    ]


# ------------------------------------------------------- 2) 复核与逾期降频
def test_record_review_continue_pulls_back_from_quiescent(db) -> None:
    service = ResearchTrackingService()
    track = _track(service)
    service.change_status(track.track_id, "quiescent", reason="降频")

    updated = service.record_review(
        track.track_id,
        decision="continue",
        note="量能还在",
        next_review_at=datetime(2026, 11, 27),
    )
    assert updated.status == "tracking"
    assert updated.next_review_at.date() == date(2026, 11, 27)
    events = [e["event_type"] for e in service.history(track.track_id)]
    assert "review" in events


def test_record_review_close_requires_note(db) -> None:
    service = ResearchTrackingService()
    track = _track(service)
    with pytest.raises(ValueError):
        service.record_review(track.track_id, decision="close")

    closed = service.record_review(track.track_id, decision="close", note="跌破失效位")
    assert closed.status == "closed"
    assert closed.next_review_at is None


def test_mark_overdue_demotes_after_threshold(db) -> None:
    service = ResearchTrackingService()
    track = _track(service, due=date(2026, 11, 10))

    _, count1, demoted1 = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 18, 23), threshold=3)
    _, count2, demoted2 = service.mark_overdue(track.track_id, as_of=datetime(2026, 11, 19, 23), threshold=3)
    updated, count3, demoted3 = service.mark_overdue(
        track.track_id, as_of=datetime(2026, 11, 20, 23), threshold=3
    )

    assert (count1, demoted1) == (1, False)
    assert (count2, demoted2) == (2, False)
    assert (count3, demoted3) == (3, True)
    assert updated.status == "quiescent"
    # 降频后按周查顺延，不自动关闭
    assert updated.next_review_at.date() == date(2026, 11, 27)


def test_sweep_is_idempotent_same_day(db, capsys: pytest.CaptureFixture[str]) -> None:
    service = ResearchTrackingService()
    track = _track(service, due=date(2026, 11, 10))

    args = review_mod.argparse.Namespace(
        as_of="2026-11-20", limit=50, threshold=3, dry_run=False, include_pending=False, json=False
    )
    assert review_mod.cmd_sweep(args) == 0
    assert review_mod.cmd_sweep(args) == 0

    overdue = [e for e in service.history(track.track_id) if e["event_type"] == "overdue"]
    assert len(overdue) == 1, "同一天不应重复记逾期"


def test_sweep_skips_pending_by_default(db) -> None:
    service = ResearchTrackingService()
    pending, _ = service.create_or_get(
        market="cn",
        code="000001",
        hypothesis_key="signal:y:2026-11-10",
        next_review_at=datetime(2026, 11, 10),
    )
    assert pending.status == "pending"

    args = review_mod.argparse.Namespace(
        as_of="2026-11-20", limit=50, threshold=3, dry_run=False, include_pending=False, json=False
    )
    review_mod.cmd_sweep(args)
    assert [e for e in service.history(pending.track_id) if e["event_type"] == "overdue"] == []


# ------------------------------------------------------------- 3) 观察周查
def test_select_tracks_includes_quiescent_only_when_stale(tmp_path: Path) -> None:
    db_path = tmp_path / "observe.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE research_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id TEXT, code TEXT, status TEXT, event_ref TEXT,
            next_review_at TEXT, last_checked_at TEXT
        );
        CREATE TABLE research_track_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_pk INTEGER, event_type TEXT, quality TEXT, payload_json TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO research_tracks (track_id, code, status, event_ref, next_review_at, last_checked_at)"
        " VALUES ('fresh', '600001', 'quiescent', 'ev2:cn:600001:2026-09-30:report:unknown_announce', NULL, '2026-11-19T10:00:00')"
    )
    conn.execute(
        "INSERT INTO research_tracks (track_id, code, status, event_ref, next_review_at, last_checked_at)"
        " VALUES ('stale', '600002', 'quiescent', 'ev2:cn:600002:2026-09-30:report:unknown_announce', NULL, '2026-11-10T10:00:00')"
    )
    conn.execute(
        "INSERT INTO research_tracks (track_id, code, status, event_ref, next_review_at, last_checked_at)"
        " VALUES ('live', '600003', 'tracking', 'ev2:cn:600003:2026-09-30:report:unknown_announce', NULL, NULL)"
    )
    conn.commit()

    rows, skipped = observe.select_tracks(
        conn, limit=10, as_of="2026-11-20", quiescent_before="2026-11-13"
    )
    conn.close()
    assert skipped == 0
    codes = {row[2] for row in rows}
    assert codes == {"600002", "600003"}, codes


# ------------------------------------------------------------- 4) 案例对照
def test_compare_cases_earnings_alias_and_stats(tmp_path: Path) -> None:
    db_path = tmp_path / "cases.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE research_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, status TEXT, event_ref TEXT, hypothesis_key TEXT, invalidation TEXT
        );
        CREATE TABLE research_track_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_pk INTEGER, event_type TEXT, payload_json TEXT, quality TEXT, observed_at TEXT
        );
        """
    )
    payload = json.dumps(
        {"event_date": "2026-10-30", "entry_date": "2026-10-30", "ret5_pct": 8.0, "max_drawdown_pct": -5.0},
        ensure_ascii=False,
    )
    for idx, code in enumerate(("600001", "600002", "600003"), start=1):
        conn.execute(
            "INSERT INTO research_tracks (code, status, event_ref, hypothesis_key, invalidation)"
            " VALUES (?, 'tracking', ?, 'k', '跌破前低')",
            (code, f"ev2:cn:{code}:2026-09-30:report:unknown_announce"),
        )
        conn.execute(
            "INSERT INTO research_track_events (track_pk, event_type, payload_json, quality, observed_at)"
            " VALUES (?, 'observe', ?, 'complete', '2026-11-20T10:00:00')",
            (idx, payload),
        )
    # 另一条 lhb 事件不该被 earnings 别名捞进来
    conn.execute(
        "INSERT INTO research_tracks (code, status, event_ref, hypothesis_key, invalidation)"
        " VALUES ('000530', 'tracking', 'ev2:cn:000530:2026-11-18:lhb:2026-11-18', 'k', '')"
    )
    conn.commit()
    conn.close()

    earnings_cases = cases_mod.load_cases(str(db_path), "earnings", 20)
    assert {case["code"] for case in earnings_cases} == {"600001", "600002", "600003"}
    summary = cases_mod.summarize(earnings_cases)
    assert summary["cases"] == 3
    assert summary["ret5_median"] == 8.0
    assert summary["ret5_win_rate"] == 1.0
    assert "不足" in summary["limitation"]

    lhb_cases = cases_mod.load_cases(str(db_path), "lhb", 20)
    assert [case["code"] for case in lhb_cases] == ["000530"]
    assert lhb_cases[0]["has_observation"] is False
