# -*- coding: utf-8 -*-
"""日线覆盖率守卫的离线测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from scripts import check_daily_coverage as cov


def _make_db(path: Path, rows_by_date: dict[str, int]) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE stock_daily (date TEXT, code TEXT, close REAL, PRIMARY KEY (date, code))"
        )
        for day, count in rows_by_date.items():
            conn.executemany(
                "INSERT INTO stock_daily (date, code, close) VALUES (?, ?, ?)",
                [(day, f"{index:06d}", 10.0) for index in range(count)],
            )
        conn.commit()
    finally:
        conn.close()
    return path


def test_collect_counts_recent_days_ascending(tmp_path) -> None:
    db = _make_db(
        tmp_path / "t.db",
        {"2026-11-17": 5000, "2026-11-18": 200, "2026-11-19": 5100},
    )

    counts = cov.collect_counts(db, days=10)

    assert [item["date"] for item in counts] == ["2026-11-17", "2026-11-18", "2026-11-19"]
    assert counts[1]["rows"] == 200


def test_evaluate_marks_gap_day_degraded() -> None:
    counts = [
        {"date": "2026-11-17", "rows": 5000},
        {"date": "2026-11-18", "rows": 200},
        {"date": "2026-11-19", "rows": 5100},
    ]

    payload = cov.evaluate(counts, as_of="2026-11-19", min_rows=4500)

    assert payload["status"] == "degraded"
    assert payload["today_rows"] == 5100
    assert payload["gaps"] == [{"date": "2026-11-18", "rows": 200}]


def test_evaluate_ok_when_all_days_complete() -> None:
    counts = [
        {"date": "2026-11-18", "rows": 5100},
        {"date": "2026-11-19", "rows": 5000},
    ]

    payload = cov.evaluate(counts, as_of="2026-11-19", min_rows=4500)

    assert payload["status"] == "ok"
    assert payload["gaps"] == []


def test_save_and_load_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cov, "CACHE_DIR", tmp_path)
    payload = cov.evaluate(
        [{"date": "2026-11-19", "rows": 5000}], as_of="2026-11-19"
    )

    path = cov.save_coverage(payload)

    assert path.is_file()
    assert cov.load_coverage("2026-11-19") == payload
    assert cov.load_coverage("2026-11-18") is None


def test_recent_gaps_uses_db(tmp_path) -> None:
    db = _make_db(tmp_path / "t.db", {"2026-11-18": 100, "2026-11-19": 5000})

    payload = cov.recent_gaps(db, days=10, min_rows=4500)

    assert payload["status"] == "degraded"
    assert payload["gaps"][0]["date"] == "2026-11-18"
