# -*- coding: utf-8 -*-
"""读层案级聚合（§8.6：一只股票一案）。

口径：
1. 同股跨日多条样本，在待办/等待/逾期里只算一次；
2. 复核日只取名下**仍在跟踪**的样本（已关闭样本的旧日期不能把案拖成逾期）；
3. 降频案总数按案算，不按样本算。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

import pytest

from api.v1.endpoints import workbench as wb


def _row(
    pk: int,
    code: str,
    *,
    status: str = "tracking",
    due: Optional[datetime] = None,
    checked: Optional[datetime] = None,
    market: str = "cn",
    case_id: Optional[int] = None,
) -> Any:
    return (
        pk,
        f"track-{pk}",
        market,
        code,
        "跌破事件前低",
        status,
        due,
        checked,
        f"signal:hotspot:{code}",
        case_id,
        1,  # revision
    )


def test_same_stock_multiple_samples_count_once() -> None:
    rows: List[Any] = [
        _row(1, "600519", due=datetime(2026, 11, 10), checked=datetime(2026, 11, 9)),
        _row(2, "600519", due=datetime(2026, 11, 1), checked=datetime(2026, 11, 20)),
        _row(3, "600000", due=datetime(2026, 11, 10)),
    ]
    cases = wb._aggregate_cases("2026-11-23", rows, {1: 2, 2: 1})
    by_code = {case["code"]: case for case in cases}

    assert len(cases) == 2, "同一只股票只能有一个案"
    assert by_code["600519"]["samples"] == 2
    # 复核日取最早到期（11-01），逾期次数跨样本累加
    assert by_code["600519"]["due"] == "2026-11-01"
    assert by_code["600519"]["overdue_days"] == 22
    assert by_code["600519"]["overdue_count"] == 3
    # 最近一次观察来自 11-20 那条样本
    assert by_code["600519"]["track_id"] == "track-2"

    todos = wb._todos("2026-11-23", cases=cases)
    assert [item["code"] for item in todos] == ["600519", "600000"]
    assert all(item["type"] == "review_due" for item in todos)


def test_closed_samples_do_not_make_case_overdue() -> None:
    rows: List[Any] = [
        # 已关闭样本带着很老的日期：不能把案拖成逾期
        _row(1, "600519", status="closed", due=datetime(2026, 9, 1)),
        _row(2, "600519", due=datetime(2026, 12, 1)),
    ]
    cases = wb._aggregate_cases("2026-11-23", rows, {})
    case = cases[0]

    assert case["status"] == "tracking", "状态取名下最活跃样本"
    assert case["due"] == "2026-12-01", "复核日只看仍在跟踪的样本"
    assert case["overdue_days"] is None or case["overdue_days"] < 0
    assert wb._overdue_summary("2026-11-23", cases=cases)["cases"] == 0
    assert [item["code"] for item in wb._waiting_tracks("2026-11-23", cases=cases)] == ["600519"]


def test_all_closed_stock_drops_out_of_waiting() -> None:
    rows = [_row(1, "600519", status="closed", due=datetime(2026, 12, 1))]
    cases = wb._aggregate_cases("2026-11-23", rows, {})

    assert cases[0]["status"] == "closed"
    assert cases[0]["due"] is None, "没有仍在跟踪的样本就没有复核日"
    assert wb._waiting_tracks("2026-11-23", cases=cases) == []
    assert wb._todos("2026-11-23", cases=cases) == []
    assert wb._quiescent_total(cases) == 0


def test_quiescent_total_counts_cases_not_samples() -> None:
    rows = [
        _row(1, "600519", status="quiescent", due=datetime(2026, 11, 24)),
        _row(2, "600519", status="quiescent", due=datetime(2026, 11, 24)),
        _row(3, "600000", status="quiescent", due=datetime(2026, 11, 24)),
        _row(4, "600001"),
    ]
    cases = wb._aggregate_cases("2026-11-23", rows, {})

    assert wb._quiescent_total(cases) == 2, "两只股票降频 → 2 个案，不是 3 条样本"


def test_market_is_part_of_case_identity() -> None:
    rows = [
        _row(1, "00700", market="hk", due=datetime(2026, 12, 1)),
        _row(2, "00700", market="us", due=datetime(2026, 12, 2)),
    ]
    cases = wb._aggregate_cases("2026-11-23", rows, {})

    assert len(cases) == 2, "同代码不同市场不是同一个案"


def test_case_snapshot_reads_strings_from_raw_sql(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """原始 SQL 可能把时间列读成字符串，聚合要能解析，不能抛 AttributeError。"""
    from src.config import Config
    from src.services.research_tracking_service import ResearchTrackingService
    from src.storage import DatabaseManager

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "snapshot.db"))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    try:
        service = ResearchTrackingService()
        for as_of in ("2026-11-10", "2026-11-11"):
            track, _ = service.create_or_get(
                market="cn",
                code="600519",
                hypothesis_key=f"signal:snap:{as_of}",
                next_review_at=datetime(2026, 11, 5),
            )
            service.change_status(track.track_id, "tracking", reason="test")

        cases = wb._case_snapshot("2026-11-23")
        assert len(cases) == 1
        assert cases[0]["samples"] == 2
        assert cases[0]["due"] == "2026-11-05"
        assert cases[0]["overdue_days"] == 18
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()


def test_pending_cases_are_not_counted_as_overdue() -> None:
    """pending = 发现后还没确认要不要跟：单列，不混进「逾期未复核」。"""
    rows = [
        _row(1, "600519", status="pending", due=datetime(2026, 11, 1)),
        _row(2, "600000", status="tracking", due=datetime(2026, 11, 10)),
    ]
    cases = wb._aggregate_cases("2026-11-23", rows, {})
    summary = wb._overdue_summary("2026-11-23", cases=cases)

    assert summary["cases"] == 1, "只有 tracking/quiescent 算逾期"
    assert summary["pending_due"] == 1
    assert summary["oldest_due"] == "2026-11-10"


def test_all_active_orphans_keep_independent_review_identities_in_mixed_case() -> None:
    rows = [
        _row(1, "600519", case_id=42, status="pending"),
        _row(2, "600519", status="pending"),
        _row(3, "600519", status="quiescent"),
        _row(4, "600519", status="closed", checked=datetime(2026, 11, 29)),
    ]
    case = wb._aggregate_cases("2026-11-30", rows, {})[0]
    assert case["case_id"] == 42
    assert case["track_id"] == "track-3", "已关闭的最新记录不是可操作的代表"
    assert case["review_tracks"] == [
        {"track_id": "track-2", "hypothesis_key": "signal:hotspot:600519", "status": "pending", "revision": 1},
        {"track_id": "track-3", "hypothesis_key": "signal:hotspot:600519", "status": "quiescent", "revision": 1},
    ]
    assert wb._todos("2026-11-30", cases=[case])[0]["review_tracks"] == case["review_tracks"]
