# -*- coding: utf-8 -*-
"""事件身份回放的纯函数测试（临时库，不触碰真实数据）。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import b0_event_identity_replay as replay  # noqa: E402


def _build_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """
        CREATE TABLE kline_signal_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_type TEXT, signal_date TEXT, code TEXT,
            metrics_payload TEXT
        )
        """
    )

    def add(code: str, payload: dict) -> None:
        conn.execute(
            "INSERT INTO kline_signal_snapshot (signal_type, signal_date, code, metrics_payload)"
            " VALUES ('earnings_surprise', '2026-04-30', ?, ?)",
            (code, json.dumps(payload)),
        )

    # 同一 code 同日：预告 + 快报，旧 key 相同但 v2 类型不同 → 内部合并 1 组
    add(
        "600000",
        {
            "event_key": "event_date:2026-04-30",
            "event_date": "2026-04-30",
            "forecast_announcement_date": "2026-04-30",
            "quick_report_announcement_date": None,
            "report_date": "2026-03-31",
            "forecast_summary": "预计增长",
        },
    )
    add(
        "600000",
        {
            "event_key": "event_date:2026-04-30",
            "event_date": "2026-04-30",
            "forecast_announcement_date": None,
            "quick_report_announcement_date": "2026-04-30",
            "report_date": "2026-03-31",
            "quick_report_summary": "快报增长",
        },
    )
    # 不同 code 共用同一旧 key：跨 code 合并，但同 code 内不合并
    for code in ("600001", "600002"):
        add(
            code,
            {
                "event_key": "event_date:2026-04-30",
                "event_date": "2026-04-30",
                "forecast_announcement_date": "2026-04-30",
                "report_date": "2026-03-31",
                "forecast_summary": "预计增长",
            },
        )
    conn.commit()
    return conn


def test_legacy_key_merges_across_codes() -> None:
    conn = _build_db()
    try:
        result = replay.legacy_vs_v2(conn)
    finally:
        conn.close()
    assert result["rows_scanned"] == 4
    assert result["legacy_keys"] == 1
    assert result["legacy_to_v2_identity_distribution"]["4"] == 1  # 4 个 v2 身份共用 1 个旧 key
    assert result["codes_with_inner_merge"] == 1  # 只有 600000 内部被合并


def test_legacy_key_scope_per_code_distribution() -> None:
    conn = _build_db()
    try:
        result = replay.legacy_vs_v2(conn)
    finally:
        conn.close()
    distribution = result["same_code_legacy_to_v2_distribution"]
    assert distribution["1"] == 2  # 600001、600002 各只有 1 个 v2 身份
    assert distribution["2"] == 1  # 600000 同一旧 key 下有 2 个 v2 身份（预告/快报）


def test_event_key_distribution_counts_rows_per_key() -> None:
    conn = _build_db()
    try:
        result = replay.event_key_distribution(conn)
    finally:
        conn.close()
    assert result["rows_with_event_key"] == 4
    assert result["distinct_event_keys"] == 1
    assert result["rows_per_key_distribution"] == {"4": 1}
