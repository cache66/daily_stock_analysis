# -*- coding: utf-8 -*-
"""业绩事件库读取层测试（临时库，不联网）。"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services import earnings_event_store as store  # noqa: E402

SCHEMA = """
CREATE TABLE earnings_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT, code TEXT, kind TEXT, report_period TEXT, announce_date TEXT,
    name TEXT, summary TEXT, metrics_json TEXT, extra_json TEXT, source TEXT,
    content_hash TEXT, natural_key TEXT UNIQUE, first_seen_at TEXT, last_seen_at TEXT
);
"""


def _seed(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    rows = [
        # code, kind, period, announce, name, summary, metrics
        ("600000", "forecast", "2024-03-31", "2024-04-20", "浦发银行", "预计增长", {"revenue_yoy": 10.0, "net_profit_yoy": 20.0}),
        ("600000", "quick_report", "2024-03-31", "2024-04-25", "浦发银行", "", {"revenue_yoy": 12.0, "net_profit_yoy": 25.0, "roe": 9.0}),
        ("600000", "report", "2024-03-31", "2024-04-27", "浦发银行", "", {"revenue_yoy": 11.0, "net_profit_yoy": 22.0, "roe": 8.5}),
        # 同 code 两个报告期：新期应覆盖旧期
        ("600001", "report", "2023-12-31", "2024-01-10", "测试A", "", {"revenue_yoy": 1.0}),
        ("600001", "report", "2024-03-31", "2024-04-15", "测试A", "", {"revenue_yoy": 2.0}),
        # 窗口外
        ("600002", "report", "2023-09-30", "2023-10-25", "测试B", "", {"revenue_yoy": 3.0}),
    ]
    for code, kind, period, announce, name, summary, metrics in rows:
        extra = {"latest_announce_date": announce} if kind == "report" else {}
        conn.execute(
            "INSERT INTO earnings_events (market, code, kind, report_period, announce_date,"
            " name, summary, metrics_json, extra_json, source, content_hash, natural_key,"
            " first_seen_at, last_seen_at)"
            " VALUES ('cn', ?, ?, ?, ?, ?, ?, ?, ?, 'test', ?, ?, 'x', 'x')",
            (
                code,
                kind,
                period,
                None if kind == "report" else announce,
                name,
                summary,
                json.dumps(metrics, ensure_ascii=False),
                json.dumps(extra, ensure_ascii=False),
                f"h-{code}-{kind}-{period}-{announce}",
                f"{code}|{kind}|{period}|{announce}",
            ),
        )
    conn.commit()
    conn.close()


@pytest.fixture()
def events_db(tmp_path: Path) -> Path:
    path = tmp_path / "events.db"
    _seed(path)
    return path


def test_events_db_available(events_db: Path, tmp_path: Path) -> None:
    assert store.events_db_available(str(events_db)) is True
    assert store.events_db_available(str(tmp_path / "missing.db")) is False


def test_catalog_merges_kinds_and_keeps_latest(events_db: Path) -> None:
    catalog = store.fetch_catalog_from_events_db(
        snapshot_date=date(2024, 4, 30),
        lookback_start=date(2024, 2, 1),
        period_list=["20240331", "20231231"],
        db_path=str(events_db),
    )
    assert catalog is not None
    assert set(catalog) == {"600000", "600001"}  # 窗口外 600002 被排除

    first = catalog["600000"]
    assert first["report_announcement_date"] == "2024-04-27"
    assert first["report_date"] == "2024-03-31"
    assert first["report_summary"].startswith("actual report")
    # 三个类型的最新值都保留
    assert first["forecast_announcement_date"] == "2024-04-20"
    assert first["quick_report_announcement_date"] == "2024-04-25"
    assert first["source_name"] == "recent_actual_report_catalog"
    assert "stock_yjbb_em:20240331" in first["sources"]
    assert "20240331" in first["report_periods"]


def test_catalog_prefers_newer_report_period(events_db: Path) -> None:
    catalog = store.fetch_catalog_from_events_db(
        snapshot_date=date(2024, 4, 30),
        lookback_start=date(2024, 2, 1),
        period_list=["20240331", "20231231"],
        db_path=str(events_db),
    )
    assert catalog is not None
    assert catalog["600001"]["report_date"] == "2024-03-31"
    assert catalog["600001"]["report_announcement_date"] == "2024-04-15"


def test_catalog_returns_none_when_db_missing(tmp_path: Path) -> None:
    assert (
        store.fetch_catalog_from_events_db(
            snapshot_date=date(2024, 4, 30),
            lookback_start=date(2024, 2, 1),
            period_list=["20240331"],
            db_path=str(tmp_path / "missing.db"),
        )
        is None
    )


def test_resolve_event_ref_before_and_after_event(events_db: Path) -> None:
    before = store.resolve_event_ref("600000", "2024-04-01", db_path=str(events_db))
    assert before is None
    after = store.resolve_event_ref("600000", "2024-04-26", db_path=str(events_db))
    assert after is not None
    assert after["kind"] == "quick_report"
    assert after["event_ref"].startswith("ev2:cn:600000:")


def test_latest_event(events_db: Path) -> None:
    latest = store.latest_event("600000", db_path=str(events_db))
    assert latest is not None
    # report 事件没有当期公告日（NULL），按已知公告日排序最新的是快报
    assert latest["kind"] == "quick_report"
    assert latest["announce_date"] == "2024-04-25"
    report = store.latest_event("600000", kind="report", db_path=str(events_db))
    assert report is not None and report["kind"] == "report"
    assert report["announce_date"] is None
    assert report["extra"]["latest_announce_date"] == "2024-04-27"


def test_script_catalog_source_resolution() -> None:
    from scripts.select_earnings_surprise_candidates import _resolve_catalog_source

    assert _resolve_catalog_source("events-db") == "events_db"
    assert _resolve_catalog_source("events_db") == "events_db"
    assert _resolve_catalog_source("akshare") == "akshare"
    assert _resolve_catalog_source("auto") == "auto"
    assert _resolve_catalog_source("whatever") == "events_db"


def test_build_catalog_from_events_db_offline(
    events_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """端到端：build_recent_earnings_event_catalog 走事件库，不需要 akshare。"""
    from scripts.select_earnings_surprise_candidates import (
        build_recent_earnings_event_catalog,
    )

    monkeypatch.setattr(store, "DEFAULT_EVENTS_DB", str(events_db))
    cache_dir = tmp_path / "cache"
    catalog = build_recent_earnings_event_catalog(
        date(2024, 4, 30),
        lookback_days=120,
        cache_dir=cache_dir,
        force_refresh=True,
        period_list_override=["20240331"],
        catalog_source="events_db",
    )
    assert "600000" in catalog
    cache_files = list(cache_dir.glob("*.json"))
    assert cache_files
    cached = json.loads(cache_files[0].read_text(encoding="utf-8"))
    assert cached["catalog_source"] == "events_db"
