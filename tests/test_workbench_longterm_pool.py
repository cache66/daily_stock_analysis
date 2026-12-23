# -*- coding: utf-8 -*-
"""首页 ⑦ 长线观察：只读不晚于 as_of 的月度长线池快照。"""
from __future__ import annotations

import json

from api.v1.endpoints import workbench as wb


def _write_snapshot(root, day: str) -> None:
    directory = root / "data" / "cache" / "workbench" / "longterm_pool"
    directory.mkdir(parents=True, exist_ok=True)
    body = {
        "status": "ok",
        "schema": 1,
        "rule_version": "longterm-pool-v1",
        "as_of": day,
        "next_review_month": "2027-01",
        "pool_size": 12,
        "qualified_count": 20,
        "rows": [{"code": "002648", "name": "卫星化学", "industry": "化工原料", "score": 75.6, "rank": 1}],
        "exits": [],
        "alternatives": [],
    }
    (directory / f"longterm_pool_{day.replace('-', '')}.json").write_text(
        json.dumps(body, ensure_ascii=False), encoding="utf-8"
    )


def test_longterm_pool_reads_snapshot_not_future(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_snapshot(tmp_path, "2026-12-18")
    result = wb._longterm_pool("2026-12-18")
    assert result["status"] == "ok"
    assert [row["code"] for row in result["rows"]] == ["002648"]
    assert result["needs_review"] is False
    earlier = wb._longterm_pool("2026-12-17")
    assert earlier["status"] == "pending"
    assert earlier["rows"] == []


def test_longterm_pool_marks_monthly_review_needed_after_new_month(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_snapshot(tmp_path, "2026-12-18")
    result = wb._longterm_pool("2027-01-05")
    assert result["status"] == "ok"
    assert result["needs_review"] is True


def test_longterm_pool_rows_carry_30_day_spark_bars(tmp_path, monkeypatch):
    """2026-12-21：长线池行补近 30 个交易日复权 OHLC，页面列表画迷你日 K。"""
    import sqlite3

    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_snapshot(tmp_path, "2026-12-18")
    db = tmp_path / "data" / "stock_analysis.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "create table stock_daily (code text, date text, open real, high real, low real, "
            "close real, close_adj real, high_adj real, low_adj real, pct_chg real)"
        )
        for day in range(1, 31):
            conn.execute(
                "insert into stock_daily values (?,?,?,?,?,?,?,?,?,?)",
                ("002648", f"2026-11-{day:02d}", 20 + day * 0.1, 20.5 + day * 0.1,
                 19.8 + day * 0.1, 20.1 + day * 0.1, None, None, None, 1.0),
            )
    result = wb._longterm_pool("2026-12-18")
    row = result["rows"][0]
    assert len(row["spark_bars"]) == 30
    assert row["spark_bars"][-1][3] == 23.1
