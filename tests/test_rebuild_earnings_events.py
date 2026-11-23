# -*- coding: utf-8 -*-
"""业绩事件重建脚本的纯函数测试（不联网）。"""

from __future__ import annotations

import sqlite3
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import rebuild_earnings_events as rebuild  # noqa: E402


def test_quarter_ends_inclusive() -> None:
    periods = rebuild.quarter_ends(date(2025, 4, 1), date(2026, 1, 1))
    assert periods == ["2025-06-30", "2025-09-30", "2025-12-31"]


def test_normalize_forecast_merges_indicators_per_announcement() -> None:
    rows = [
        {
            "股票代码": "600000",
            "股票简称": "浦发银行",
            "公告日期": "2026-01-30",
            "预测指标": "净利润",
            "业绩变动": "预计增长 50%",
            "业绩变动幅度": 50.0,
            "业绩变动原因": "主营改善",
            "预告类型": "预增",
        },
        {
            "股票代码": "600000",
            "股票简称": "浦发银行",
            "公告日期": "2026-01-30",
            "预测指标": "营业收入",
            "业绩变动": "预计增长 10%",
            "业绩变动幅度": 10.0,
            "预告类型": "预增",
        },
        {
            "股票代码": "600001",
            "股票简称": "测试",
            "公告日期": "2026-01-31",
            "预测指标": "净利润",
            "业绩变动": "预计扭亏",
            "业绩变动幅度": None,
        },
    ]
    events = rebuild.normalize_forecast(rows, "2025-12-31")
    assert len(events) == 2
    first = [e for e in events if e["code"] == "600000"][0]
    assert first["announce_date"] == "2026-01-30"
    assert len(first["metrics"]["indicators"]) == 2
    assert "预计增长 50%" in first["summary"]
    assert first["content_hash"]


def test_normalize_quick_and_report_map_metrics() -> None:
    quick = rebuild.normalize_quick(
        [
            {
                "股票代码": "000001",
                "公告日期": "2026-02-28",
                "营业收入-同比增长": 40.1,
                "净利润-同比增长": 149.2,
                "净资产收益率": 22.3,
            }
        ],
        "2025-12-31",
    )
    assert quick[0]["kind"] == rebuild.KIND_QUICK
    assert quick[0]["metrics"]["net_profit_yoy"] == 149.2

    report = rebuild.normalize_report(
        [
            {
                "股票代码": "000001",
                "最新公告日期": "2026-04-27",
                "营业总收入-营业总收入": 131.38e8,
                "营业总收入-同比增长": 52.72,
                "净利润-净利润": 11.1e8,
                "净利润-同比增长": 143.47,
                "净资产收益率": 6.62,
                "每股收益": 1.1,
            }
        ],
        "2026-03-31",
    )
    assert report[0]["kind"] == rebuild.KIND_REPORT
    # 最新公告日期不是当期公告日，只作为额外参考保存
    assert report[0]["announce_date"] is None
    assert report[0]["extra"]["latest_announce_date"] == "2026-04-27"
    assert report[0]["metrics"]["revenue_yoy"] == 52.72


def test_rows_without_code_or_date_are_dropped() -> None:
    rows = [
        {"股票代码": "", "公告日期": "2026-01-30"},
        {"股票代码": "600000", "公告日期": ""},
        {"股票代码": "600000", "公告日期": "not-a-date"},
    ]
    assert rebuild.normalize_quick(rows, "2025-12-31") == []


def test_upsert_is_idempotent_and_counts_updates() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(rebuild.SCHEMA)
    events = rebuild.normalize_quick(
        [{"股票代码": "000001", "公告日期": "2026-02-28", "净利润-同比增长": 10.0}],
        "2025-12-31",
    )
    first = rebuild.upsert_events(conn, events)
    second = rebuild.upsert_events(conn, events)
    count = conn.execute("SELECT count(*) FROM earnings_events").fetchone()[0]
    conn.close()

    assert first["inserted"] == 1 and first["updated"] == 0
    assert second["inserted"] == 0 and second["updated"] == 1
    assert count == 1


def test_content_change_creates_revision() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(rebuild.SCHEMA)
    base = [{"股票代码": "000001", "公告日期": "2026-02-28", "净利润-同比增长": 10.0}]
    revised = [{"股票代码": "000001", "公告日期": "2026-02-28", "净利润-同比增长": 12.0}]
    rebuild.upsert_events(conn, rebuild.normalize_quick(base, "2025-12-31"))
    stats = rebuild.upsert_events(conn, rebuild.normalize_quick(revised, "2025-12-31"))
    count = conn.execute("SELECT count(*) FROM earnings_events").fetchone()[0]
    conn.close()

    assert stats["inserted"] == 1
    assert count == 2  # 同日同类型，内容不同 → 新 revision


def test_dry_run_prints_plan(capsys) -> None:
    rc = rebuild.main(["--dry-run", "--start", "2026-01-01", "--end", "2026-12-31"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "periods=4" in out
    assert "预计调用次数 = periods × 3" in out
