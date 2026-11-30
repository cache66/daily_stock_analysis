# -*- coding: utf-8 -*-
"""工作台研究观察 section（B1-4）：产物读取、与上一轮的差、等待条件裁剪。

只测 read 层装配：不启动服务、不依赖真实库（等待条件用 monkeypatch 打桩）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.v1.endpoints import workbench as wb


def _write_observe(root: Path, day: str, observations: list, **extra) -> None:
    out_dir = root / day
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "as_of": day,
        "candidates": len(observations),
        "observed": len(observations),
        "skipped_already_observed": 0,
        "by_quality": {},
        "observations": observations,
        **extra,
    }
    (out_dir / "observe.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture()
def observe_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "observe"
    monkeypatch.setattr(wb, "OBSERVE_DIR", root)
    monkeypatch.setattr(wb, "_waiting_tracks", lambda as_of, limit=10, cases=None: [])
    monkeypatch.setattr(wb, "_case_snapshot", lambda as_of: [])
    return root


def test_pending_when_no_artifact(observe_root: Path) -> None:
    section = wb._research_observe("2026-11-20")
    assert section["status"] == "pending"
    assert section["as_of"] is None
    assert section["rows"] == []
    assert "observe_research_tracks" in section["reason"]


def test_dates_ignore_future_and_incomplete(observe_root: Path) -> None:
    _write_observe(observe_root, "2026-11-19", [])
    _write_observe(observe_root, "2026-11-20", [])
    # 没有 observe.json 的目录、晚于复盘日的目录都不该被选中
    (observe_root / "2026-11-21").mkdir(parents=True)
    _write_observe(observe_root, "2026-11-25", [])

    assert wb._observe_dates("2026-11-20") == ["2026-11-19", "2026-11-20"]
    assert wb._observe_dates("2026-11-18") == []
    assert wb._research_observe("2026-11-20")["as_of"] == "2026-11-20"


def test_delta_against_previous_round(observe_root: Path) -> None:
    _write_observe(
        observe_root,
        "2026-11-19",
        [
            {
                "track_pk": 1,
                "code": "600519",
                "status": "tracking",
                "event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce",
                "event_date": "2026-10-31",
                "ret5_pct": 1.0,
                "ret20_pct": None,
            }
        ],
    )
    _write_observe(
        observe_root,
        "2026-11-20",
        [
            {
                "track_pk": 1,
                "code": "600519",
                "status": "tracking",
                "event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce",
                "event_date": "2026-10-31",
                "entry_date": "2026-11-02",
                "quality": "complete",
                "ret1_pct": 2.84,
                "ret5_pct": 3.5,
                "ret20_pct": 6.0,
                "max_drawdown_pct": -5.25,
                "days_since_event": 20,
            },
            {
                "track_pk": 2,
                "code": "000001",
                "status": "tracking",
                "event_ref": "ev2:cn:000001:2026-06-30:forecast:2026-08-15",
                "event_date": "2026-08-15",
                "quality": "missing_price",
                "limitation": "事件后首个行情滞后 200 天，无法做事件窗统计",
                "ret5_pct": None,
                "ret20_pct": None,
            },
        ],
    )

    section = wb._research_observe("2026-11-20")
    assert section["status"] == "ok"
    assert section["previous_as_of"] == "2026-11-19"
    assert section["total"] == 2
    assert section["matured"] == 1
    assert section["changed"] == 1

    rows = {row["code"]: row for row in section["rows"]}
    assert rows["600519"]["prev_ret5_pct"] == 1.0
    assert rows["600519"]["delta_ret5_pct"] == pytest.approx(2.5)
    assert rows["600519"]["delta_ret20_pct"] is None
    # 无历史行情样本：不出收益但保留质量与原因，不静默丢弃
    assert rows["000001"]["quality"] == "missing_price"
    assert rows["000001"]["ret20_pct"] is None
    assert "滞后" in rows["000001"]["limitation"]


def test_reader_accepts_nested_returns_shape(observe_root: Path) -> None:
    """早期产物只有 returns_pct 嵌套，读层不能因此把收益读成 None。"""
    _write_observe(
        observe_root,
        "2026-11-19",
        [
            {
                "track_pk": 7,
                "code": "600519",
                "status": "tracking",
                "event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce",
                "event_date": "2026-10-31",
                "returns_pct": {"ret5_pct": 2.0, "ret20_pct": None},
            }
        ],
    )
    _write_observe(
        observe_root,
        "2026-11-20",
        [
            {
                "track_pk": 7,
                "code": "600519",
                "status": "tracking",
                "event_ref": "ev2:cn:600519:2026-09-30:report:unknown_announce",
                "event_date": "2026-10-31",
                "returns_pct": {"ret5_pct": 5.5, "ret20_pct": 9.0},
            }
        ],
    )
    section = wb._research_observe("2026-11-20")
    row = section["rows"][0]
    assert row["ret5_pct"] == 5.5
    assert row["ret20_pct"] == 9.0
    assert row["delta_ret5_pct"] == pytest.approx(3.5)
    assert section["matured"] == 1
    assert section["changed"] == 1


def test_first_round_has_no_previous(observe_root: Path) -> None:
    _write_observe(
        observe_root,
        "2026-11-20",
        [
            {
                "track_pk": 3,
                "code": "300750",
                "status": "tracking",
                "event_ref": "ev2:cn:300750:2026-09-30:report:unknown_announce",
                "event_date": "2026-10-31",
                "ret5_pct": 4.2,
            }
        ],
    )
    section = wb._research_observe("2026-11-20")
    assert section["previous_as_of"] is None
    assert section["changed"] == 0
    assert section["rows"][0]["prev_as_of"] is None
    assert section["rows"][0]["delta_ret5_pct"] is None
    assert section["rows"][0]["ret5_pct"] == 4.2


def test_rows_are_limited_and_sorted(observe_root: Path) -> None:
    observations = [
        {
            "track_pk": idx,
            "code": f"60000{idx}",
            "status": "tracking",
            "event_ref": f"ev2:cn:60000{idx}:2026-09-30:report:unknown_announce",
            "event_date": f"2026-10-{10 + idx:02d}",
            "ret5_pct": float(idx),
        }
        for idx in range(1, 6)
    ]
    _write_observe(observe_root, "2026-11-20", observations)

    section = wb._research_observe("2026-11-20", limit=3)
    assert section["total"] == 5
    assert len(section["rows"]) == 3
    assert [row["event_date"] for row in section["rows"]] == [
        "2026-10-15",
        "2026-10-14",
        "2026-10-13",
    ]


def test_overdue_summary_counts_cases_and_oldest_due(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """§6.2：要报案数 + 最老到期日；方法级没登记就返回 None，不冒充 0。"""
    from datetime import datetime

    from src.config import Config
    from src.services.research_tracking_service import ResearchTrackingService
    from src.storage import DatabaseManager

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "overdue.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    try:
        service = ResearchTrackingService()
        for code, due in (("600001", "2026-11-10"), ("600002", "2026-09-24"), ("600003", "2026-12-01")):
            track, _ = service.create_or_get(
                market="cn",
                code=code,
                hypothesis_key=f"signal:o:{code}",
                next_review_at=datetime.fromisoformat(due),
            )
            service.change_status(track.track_id, "tracking", reason="test")

        summary = wb._overdue_summary("2026-11-20")
        assert summary["cases"] == 2  # 12-01 还没到期
        assert summary["oldest_due"] == "2026-09-24"
        # 方法级：与配置文件解耦，这里只要求结构存在且是整数
        assert isinstance(summary["methods"], int)
        assert "method_detail" in summary
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()


def test_waiting_tracks_use_due_date_and_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """等待条件按 next_review_at 直接查库：未到期才进，且受 limit 约束。"""
    from datetime import datetime

    from src.config import Config
    from src.services.research_tracking_service import ResearchTrackingService
    from src.storage import DatabaseManager

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "waiting.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    try:
        service = ResearchTrackingService()
        for code, due in (("600003", "2026-12-01"), ("600001", "2026-11-25"), ("600002", "2026-11-20")):
            track, _ = service.create_or_get(
                market="cn",
                code=code,
                hypothesis_key=f"signal:x:{code}",
                next_review_at=datetime.fromisoformat(due),
                invalidation="跌破事件前低",
            )
            service.change_status(track.track_id, "tracking", reason="test")

        rows = wb._waiting_tracks("2026-11-20", limit=5)
        assert [row["code"] for row in rows] == ["600001", "600003"]
        assert rows[0]["invalidation"] == "跌破事件前低"
        assert rows[0]["due"] == "2026-11-25"

        assert [row["code"] for row in wb._waiting_tracks("2026-11-20", limit=1)] == ["600001"]
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()


def test_changed_summary_and_rows_are_filtered_before_display_limit(observe_root: Path) -> None:
    """变化在总明细第20条以外，且仅T+20小于3pp的变化，也不能漏报。"""
    previous = [
        {"track_pk": idx, "code": f"{600000 + idx}", "event_date": "2026-10-01",
         "ret5_pct": 1.0, "ret20_pct": 2.0}
        for idx in range(25)
    ]
    current = [dict(row) for row in previous]
    # code倒序：变化这两行排在通常明细的末尾。
    current[0]["ret20_pct"] = 2.1
    current[1]["ret5_pct"] = 1.01
    _write_observe(observe_root, "2026-11-19", previous)
    _write_observe(observe_root, "2026-11-20", current)
    section = wb._research_observe("2026-11-20")
    assert section["total"] == 25
    assert len(section["rows"]) == 20
    assert all(row["code"] not in {"600000", "600001"} for row in section["rows"])
    assert section["changed"] == 2
    assert {row["code"] for row in section["changed_rows"]} == {"600000", "600001"}
    assert wb._research_observe("2026-11-20", limit=1)["changed"] == 2
    assert len(wb._research_observe("2026-11-20", limit=1)["changed_rows"]) == 1


def test_first_observation_has_no_comparable_changes(observe_root: Path) -> None:
    _write_observe(observe_root, "2026-11-20", [
        {"track_pk": 1, "code": "600519", "ret5_pct": 5.0, "ret20_pct": 10.0},
        {"track_pk": 2, "code": "000001", "ret5_pct": None, "ret20_pct": None},
    ])
    section = wb._research_observe("2026-11-20")
    assert section["total"] == 2
    assert section["changed"] == 0
    assert section["changed_rows"] == []
