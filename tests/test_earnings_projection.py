# -*- coding: utf-8 -*-
"""单股分析链路（fundamental_bundle）的事件库投影测试。"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_provider import fundamental_adapter as adapter_module  # noqa: E402
from data_provider.fundamental_adapter import (  # noqa: E402
    AkshareFundamentalAdapter,
    _apply_earnings_projection,
    _resolve_earnings_adapter_source,
)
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
        ("600519", "forecast", "2026-06-30", "2026-07-15", "贵州茅台", "预计增长 15%", {"net_profit_yoy": 15.0}),
        ("600519", "quick_report", "2026-06-30", "2026-07-20", "贵州茅台", "quick report revenue_yoy=12.0", {"revenue_yoy": 12.0, "net_profit_yoy": 16.0, "roe": 30.0}),
        ("600519", "report", "2026-06-30", "2026-08-25", "贵州茅台", "actual report revenue_yoy=11.0", {"revenue": 1.0e11, "net_profit": 5.0e10, "roe": 29.0}),
        ("600520", "report", "2026-06-30", "2026-08-26", "无预告公司", "", {"revenue_yoy": 3.0}),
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
                f"h-{code}-{kind}",
                f"{code}|{kind}",
            ),
        )
    conn.commit()
    conn.close()


@pytest.fixture()
def events_db(tmp_path: Path) -> Path:
    path = tmp_path / "events.db"
    _seed(path)
    return path


def test_resolve_adapter_source() -> None:
    assert _resolve_earnings_adapter_source("events-db") == "events_db"
    assert _resolve_earnings_adapter_source("akshare") == "akshare"
    assert _resolve_earnings_adapter_source("whatever") == "events_db"
    assert _resolve_earnings_adapter_source("auto") == "auto"


def test_build_projection(events_db: Path) -> None:
    projection = store.build_earnings_projection("600519", db_path=str(events_db))
    assert projection is not None
    earnings = projection["earnings"]
    assert earnings["forecast_announcement_date"] == "2026-07-15"
    assert earnings["quick_report_announcement_date"] == "2026-07-20"
    assert earnings["report_announcement_date"] == "2026-08-25"
    assert earnings["forecast_event_identity"]["key"].startswith("ev2:cn:600519")
    assert projection["report_date"] == "2026-06-30"
    assert projection["report_metrics"]["net_profit"] == 5.0e10
    assert any(item.startswith("earnings_events_db:forecast") for item in projection["sources"])


def test_build_projection_missing_code(events_db: Path) -> None:
    projection = store.build_earnings_projection("000001", db_path=str(events_db))
    assert projection is not None
    assert projection["earnings"] == {}
    assert projection["sources"] == []


def test_apply_projection_keeps_existing_financial_metrics() -> None:
    result = {
        "growth": {"revenue_yoy": 9.0},
        "earnings": {
            "financial_report": {
                "report_date": "2026-03-31",
                "revenue": 1.0,
                "net_profit_parent": 2.0,
                "roe": 3.0,
            }
        },
        "source_chain": ["growth:stock_financial_abstract"],
        "errors": [],
    }
    projection = {
        "earnings": {
            "forecast_announcement_date": "2026-07-15",
            "forecast_summary": "预计增长",
            "quick_report_announcement_date": "2026-07-20",
            "quick_report_summary": "快报",
            "report_announcement_date": "2026-08-25",
            "report_summary": "正式财报",
        },
        "report_date": "2026-06-30",
        "report_metrics": {"revenue": 9.9, "net_profit": 9.9, "roe": 9.9},
        "sources": ["earnings_events_db:report:2026-06-30"],
    }
    _apply_earnings_projection(result, projection)

    earnings = result["earnings"]
    assert earnings["forecast_announcement_date"] == "2026-07-15"
    assert earnings["quick_report_announcement_date"] == "2026-07-20"
    assert earnings["report_announcement_date"] == "2026-08-25"
    # 已有 financial_report 不被覆盖
    assert earnings["financial_report"]["report_date"] == "2026-03-31"
    assert earnings["financial_report"]["revenue"] == 1.0
    assert earnings["financial_report"]["net_profit_parent"] == 2.0
    assert "earnings_events_db:report:2026-06-30" in result["source_chain"]


def test_apply_projection_fills_missing_financial_report() -> None:
    result = {"earnings": {}, "source_chain": [], "errors": []}
    projection = {
        "earnings": {"report_announcement_date": "2026-08-25"},
        "report_date": "2026-06-30",
        "report_metrics": {"revenue": 100.0, "net_profit": 50.0, "roe": 20.0},
        "sources": [],
    }
    _apply_earnings_projection(result, projection)
    financial_report = result["earnings"]["financial_report"]
    assert financial_report["report_date"] == "2026-06-30"
    assert financial_report["revenue"] == 100.0
    assert financial_report["net_profit_parent"] == 50.0
    assert financial_report["roe"] == 20.0


def test_adapter_skips_network_earnings_when_projection_available(
    events_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "DEFAULT_EVENTS_DB", str(events_db))
    monkeypatch.setenv("EARNINGS_ADAPTER_SOURCE", "events_db")

    adapter = AkshareFundamentalAdapter()
    monkeypatch.setattr(
        adapter,
        "_call_df_candidates",
        lambda candidates: (_ for _ in ()).throw(AssertionError("network path must be skipped")),
    )

    result = adapter.get_fundamental_bundle("600519", enabled_blocks=["forecast", "quick_report"])

    assert result["earnings"]["forecast_announcement_date"] == "2026-07-15"
    assert result["earnings"]["quick_report_announcement_date"] == "2026-07-20"
    assert any(item.startswith("earnings_events_db:") for item in result["source_chain"])


def test_adapter_falls_back_when_db_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(store, "DEFAULT_EVENTS_DB", str(tmp_path / "missing.db"))
    monkeypatch.setenv("EARNINGS_ADAPTER_SOURCE", "events_db")

    adapter = AkshareFundamentalAdapter()
    called = {"n": 0}

    def _fake(candidates):
        called["n"] += 1
        return None, None, []

    monkeypatch.setattr(adapter, "_call_df_candidates", _fake)
    result = adapter.get_fundamental_bundle("600519", enabled_blocks=["forecast", "quick_report"])

    assert called["n"] >= 1  # 回落到原联网路径
    assert isinstance(result, dict)


def test_adapter_default_source_is_events_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EARNINGS_ADAPTER_SOURCE", raising=False)
    assert adapter_module._resolve_earnings_adapter_source() == "events_db"


def test_projection_returns_none_for_missing_db(tmp_path: Path) -> None:
    assert store.build_earnings_projection("600519", db_path=str(tmp_path / "missing.db")) is None
