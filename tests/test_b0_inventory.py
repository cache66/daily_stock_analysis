# -*- coding: utf-8 -*-
"""B0 存量盘点脚本的纯函数测试（不触碰真实库）。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import b0_inventory  # noqa: E402


def _build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE research_tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id TEXT, market TEXT, code TEXT, hypothesis_key TEXT,
            title TEXT, business_layer TEXT, horizon TEXT, branch TEXT,
            capital_role TEXT, hypothesis TEXT, invalidation TEXT,
            status TEXT, revision INTEGER, last_checked_at TEXT,
            next_review_at TEXT, closed_reason TEXT,
            created_at TEXT, updated_at TEXT
        );
        CREATE TABLE research_track_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_pk INTEGER, event_type TEXT, source_type TEXT,
            source_ref TEXT, source_version TEXT, available_at TEXT,
            observed_at TEXT, quality TEXT, limitation TEXT, summary TEXT,
            payload_json TEXT, created_at TEXT
        );
        """
    )
    rows = [
        # (code, key, status, branch, created_at)
        ("600000", "signal:m1:2026-11-20", "tracking", "measurement_only", "2026-11-20 16:00:00"),
        ("600000", "signal:m2:2026-11-20", "tracking", "measurement_only", "2026-11-20 16:00:00"),
        ("600001", "research:signal:m1:2026-11-19", "closed", "hundred_day_high", "2026-11-19 16:00:00"),
        ("600002", "legacy:whatever", "pending", "screening", "2026-11-18 16:00:00"),
        ("600003", None, "closed", None, "2026-11-17 16:00:00"),
    ]
    for code, key, status, branch, created in rows:
        conn.execute(
            "INSERT INTO research_tracks (code, hypothesis_key, status, branch, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, key, status, branch, created),
        )
    events = [
        # track 1: 首事件带候选 ID 字段
        (1, "created", "src_a", json.dumps({"art_code": "A1", "method_id": "m1"})),
        (1, "evidence", "stock_daily_qfq", json.dumps({"ret5": 0.03})),
        # track 2: 无 payload
        (2, "created", "src_a", None),
        # track 3: payload 非法 JSON
        (3, "created", "src_b", "{not-json"),
        # track 4: payload 非 dict
        (4, "created", "src_b", json.dumps([1, 2])),
    ]
    for track_pk, event_type, source_type, payload in events:
        conn.execute(
            "INSERT INTO research_track_events (track_pk, event_type, source_type, payload_json)"
            " VALUES (?, ?, ?, ?)",
            (track_pk, event_type, source_type, payload),
        )
    conn.commit()
    conn.close()


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "b0.db"
    _build_db(path)
    return path


def _query(db_path: Path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {
            "counts": b0_inventory._collect_counts(conn),
            "breakdown": b0_inventory._collect_breakdown(conn),
            "other_keys": b0_inventory._collect_other_keys(conn),
            "without_events": b0_inventory._collect_without_events(conn),
            "distribution": b0_inventory._collect_event_distribution(conn),
            "payload": b0_inventory._collect_payload_keys(conn),
        }
    finally:
        conn.close()


def test_counts_and_breakdown(db_path: Path) -> None:
    data = _query(db_path)
    assert data["counts"] == {"research_tracks": 5, "research_track_events": 5}
    by_prefix = {}
    for row in data["breakdown"]:
        by_prefix[row["key_prefix"]] = by_prefix.get(row["key_prefix"], 0) + row["tracks"]
    assert by_prefix == {"signal:": 2, "research:signal:": 1, "other": 1, "null": 1}
    assert sum(by_prefix.values()) == 5


def test_other_keys_keep_raw_value(db_path: Path) -> None:
    data = _query(db_path)
    assert data["other_keys"] == [{"hypothesis_key": "legacy:whatever", "tracks": 1}]


def test_tracks_without_events(db_path: Path) -> None:
    data = _query(db_path)
    assert data["without_events"]["tracks_without_events"] == 1
    assert data["without_events"]["tracks_total"] == 5


def test_event_distribution_buckets(db_path: Path) -> None:
    data = _query(db_path)
    # track1 有 2 个事件；其余 4 个 track 各 1 或 0
    assert data["distribution"]["1"] == 3
    assert data["distribution"]["2-5"] == 1
    assert data["distribution"]["0"] == 1


def test_payload_candidate_id_only_counts_first_event(db_path: Path) -> None:
    data = _query(db_path)
    payload = data["payload"]
    assert payload["events_with_payload"] == 2  # 两条可解析为 dict
    assert payload["first_event_with_candidate_id"] == 1
    assert payload["first_event_with_candidate_id_ratio"] == pytest.approx(0.2)
    assert payload["candidate_id_key_hits"] == [{"key": "art_code", "events": 1}]


def test_same_day_multi_groups(db_path: Path) -> None:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        result = b0_inventory._collect_same_day_multi(conn)
    finally:
        conn.close()
    assert result["same_day_multi_groups"] == 1
    assert result["top_groups"][0]["code"] == "600000"
    assert result["top_groups"][0]["tracks"] == 2


def test_main_writes_reports_without_snapshot(db_path: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    rc = b0_inventory.main(["--db", str(db_path), "--out", str(out), "--no-snapshot"])
    assert rc == 0
    reports = list(out.glob("*/report.json"))
    assert len(reports) == 1
    report = json.loads(reports[0].read_text(encoding="utf-8"))
    assert report["counts"]["research_tracks"] == 5
    assert report["snapshot"]["method"] == "no-snapshot (direct read-only)"
    assert reports[0].with_suffix(".md").exists()
