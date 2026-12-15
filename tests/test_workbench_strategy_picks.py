# -*- coding: utf-8 -*-
"""首页「策略矩阵观察」分区：只读策略矩阵产物，历史日期绝不读未来。"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.v1.endpoints import workbench as wb


def _touch_overview(root: Path, day: str) -> None:
    review_dir = root / day / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    (review_dir / "fast_review_stock_overview.csv").write_text("code,name\n", encoding="utf-8")


@pytest.fixture()
def matrix_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "matrix"
    monkeypatch.setattr(wb, "MATRIX_RUNS_DIR", root)
    return root


def test_matrix_snapshot_takes_latest_not_after_as_of(matrix_dir: Path) -> None:
    _touch_overview(matrix_dir, "2026-11-20")
    _touch_overview(matrix_dir, "2026-11-27")

    assert wb._matrix_snapshot("2026-11-27") == "2026-11-27"
    # 11-25 当天没有产物：退到 11-20，而不是用 11-27 的未来结果
    assert wb._matrix_snapshot("2026-11-25") == "2026-11-20"
    assert wb._matrix_snapshot("2026-11-01") is None


def test_picks_pending_without_artifacts(matrix_dir: Path) -> None:
    section = wb._strategy_picks("2026-11-27")

    assert section["status"] == "pending"
    assert "run_personal_strategy_matrix" in section["reason"]
    assert section["rows"] == []
    assert section["total"] == 0


def test_picks_maps_strategy_labels_and_rows(matrix_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _touch_overview(matrix_dir, "2026-11-27")
    payload = {
        "snapshot_date": "2026-11-27",
        "total": 2,
        "market_regime": "balanced",
        "lane_summary": {"图形优先": 1, "吸筹观察": 1},
        "strategy_summary": {"hundred_day_high": 2, "earnings_surprise": 0},
        "strategies": [
            {"id": "hundred_day_high", "short_name": "新高"},
            {"id": "earnings_surprise", "short_name": "业绩"},
        ],
        "items": [
            {
                "code": "600410",
                "name": "华胜天成",
                "priority_score": 321.02,
                "view_lane_label": "短线主升",
                "matched_strategy_ids": ["hundred_day_high"],
                "display_reason_summary": "创出 80 日新高",
                "quality_flags": ["图形质检未通过", "资金承接偏弱", "第三个不该被带上"],
            },
            {
                "code": "002155",
                "name": "湖南黄金",
                "priority_score": None,
                "stock_review_lane_label": "吸筹观察",
                "matched_strategy_ids": [],
                "chart_evidence_summary": "横盘后放量",
                "quality_flags": [],
            },
        ],
    }

    from src.services import personal_strategy_matrix_service as matrix_module

    monkeypatch.setattr(
        matrix_module, "PersonalStrategyMatrixService", lambda: _FakeService(payload)
    )

    section = wb._strategy_picks("2026-11-27")

    assert section["status"] == "ok"
    assert section["as_of"] == "2026-11-27"
    assert section["stale"] is False
    assert section["total"] == 2
    assert section["by_strategy"][0] == {"id": "hundred_day_high", "label": "新高", "count": 2}
    assert section["by_strategy"][1] == {"id": "earnings_surprise", "label": "业绩", "count": 0}
    assert "策略矩阵观察" in section["note"]

    first, second = section["rows"]
    assert first["strategies"] == ["新高"]
    assert first["lane"] == "短线主升"
    assert first["risks"] == ["图形质检未通过", "资金承接偏弱"]  # 只带前两条
    assert second["strategies"] == []
    assert second["lane"] == "吸筹观察"  # 没有 view_lane_label 时退到 review lane
    assert second["summary"] == "横盘后放量"


def test_picks_marks_stale_when_matrix_is_older(matrix_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _touch_overview(matrix_dir, "2026-07-10")
    payload = {
        "snapshot_date": "2026-07-10",
        "total": 1,
        "strategy_summary": {},
        "strategies": [],
        "items": [],
    }

    from src.services import personal_strategy_matrix_service as matrix_module

    monkeypatch.setattr(
        matrix_module, "PersonalStrategyMatrixService", lambda: _FakeService(payload)
    )

    section = wb._strategy_picks("2026-09-01")

    assert section["status"] == "ok"
    assert section["as_of"] == "2026-07-10"
    assert section["stale"] is True


def test_picks_degrades_when_service_errors(matrix_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _touch_overview(matrix_dir, "2026-11-27")

    from src.services import personal_strategy_matrix_service as matrix_module

    def _boom() -> None:
        raise RuntimeError("csv 损坏")

    monkeypatch.setattr(matrix_module, "PersonalStrategyMatrixService", _boom)

    section = wb._strategy_picks("2026-11-27")

    assert section["status"] == "error"
    assert "csv 损坏" in section["reason"]
    assert section["rows"] == []


def test_picks_quality_summary_counts_all_items_not_just_top_n(
    matrix_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _touch_overview(matrix_dir, "2026-11-27")
    items = [
        {
            "code": f"6001{index:02d}",
            "name": f"票{index}",
            "priority_score": 100 - index,
            "view_lane_label": "短线主升",
            "quality_label": "偏弱",
            "quality_flags": ["图形质检未通过", "单策略孤证" if index % 2 == 0 else "突破质量偏弱"],
            "matched_strategy_ids": ["hundred_day_high"],
        }
        for index in range(12)
    ]
    payload = {
        "snapshot_date": "2026-11-27",
        "total": 12,
        "strategy_summary": {"hundred_day_high": 12},
        "strategies": [{"id": "hundred_day_high", "short_name": "新高"}],
        "items": items,
    }

    from src.services import personal_strategy_matrix_service as matrix_module

    monkeypatch.setattr(
        matrix_module, "PersonalStrategyMatrixService", lambda: _FakeService(payload)
    )

    section = wb._strategy_picks("2026-11-27")

    assert len(section["rows"]) == 8  # 默认只摘前 8 只
    assert section["quality_summary"]["bands"] == {"偏弱": 12}  # 质检按全部 12 只统计
    assert section["quality_summary"]["top_flags"][0] == {"flag": "图形质检未通过", "count": 12}


class _FakeService:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def get_matrix(self, *, snapshot_date, code=None, strategy_ids=None) -> dict:  # noqa: ANN001
        return self._payload
