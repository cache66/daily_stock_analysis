# -*- coding: utf-8 -*-
"""B1-2 跨日观察脚本测试（临时库）。"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import observe_research_tracks as observe  # noqa: E402

SCHEMA = """
CREATE TABLE research_tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id TEXT, market TEXT, code TEXT, hypothesis_key TEXT, title TEXT,
    business_layer TEXT, horizon TEXT, branch TEXT, capital_role TEXT,
    hypothesis TEXT, invalidation TEXT, status TEXT, revision INTEGER,
    last_checked_at TEXT, next_review_at TEXT, closed_reason TEXT,
    created_at TEXT, updated_at TEXT, event_ref TEXT
);
CREATE TABLE research_track_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_pk INTEGER, event_type TEXT, source_type TEXT, source_ref TEXT,
    source_version TEXT, available_at TEXT, observed_at TEXT, quality TEXT,
    limitation TEXT, summary TEXT, payload_json TEXT, created_at TEXT
);
CREATE TABLE stock_daily (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL
);
"""


def _seed(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    refs = {
        "600000": "ev2:cn:600000:2025-12-31:forecast:2026-01-30",
        # 有公告日且锚点靠近行情：两个案都能成功观察，幂等才可比
        "600001": "ev2:cn:600001:2025-12-31:quick_report:2026-02-02",
    }
    for idx, (code, ref) in enumerate(refs.items(), start=1):
        conn.execute(
            "INSERT INTO research_tracks (id, track_id, code, status, event_ref, created_at)"
            " VALUES (?, ?, ?, 'tracking', ?, '2026-01-30 16:00:00')",
            (idx, f"t{idx}", code, ref),
        )
    closes = {
        "600000": [10.0, 11.0, 10.5, 12.0, 11.5, 13.0],
        "600001": [20.0, 19.0, 21.0, 22.0, 20.0, 23.0],
    }
    days = ["2026-02-02", "2026-02-03", "2026-02-04", "2026-02-05", "2026-02-06", "2026-02-09"]
    for code, series in closes.items():
        for day, close in zip(days, series):
            conn.execute(
                "INSERT INTO stock_daily (code, date, close) VALUES (?, ?, ?)",
                (code, day, close),
            )
    conn.commit()
    conn.close()


def test_parse_event_ref() -> None:
    assert observe._parse_event_ref("ev2:cn:600000:2025-12-31:forecast:2026-01-30") == (
        "2026-01-30",
        "2025-12-31",
        "forecast",
    )
    announce, report, kind = observe._parse_event_ref(
        "ev2:cn:600001:2025-12-31:report:unknown_announce"
    )
    assert announce is None and report == "2025-12-31" and kind == "report"
    assert observe._parse_event_ref("legacy") == (None, None, "")


def test_compute_observation_returns_and_drawdown() -> None:
    bars = [("2026-02-02", 10.0), ("2026-02-03", 11.0), ("2026-02-04", 10.0)]
    obs = observe.compute_observation(
        track_pk=1,
        track_id="t1",
        code="600000",
        status="tracking",
        event_ref="ev2:cn:600000:2025-12-31:forecast:2026-01-30",
        bars=bars,
        as_of=date(2026, 2, 4),
    )
    assert obs.quality == "complete"
    assert obs.entry_date == "2026-02-02"
    assert obs.returns_pct["ret1_pct"] == 10.0
    assert obs.returns_pct["ret3_pct"] is None
    assert obs.max_drawdown_pct == pytest.approx(-9.0909, abs=0.01)
    assert obs.days_since_event == (date(2026, 2, 4) - date(2026, 1, 30)).days


def test_compute_observation_report_without_announce_date() -> None:
    bars = [("2026-01-05", 20.0)]
    obs = observe.compute_observation(
        track_pk=1,
        track_id="t1",
        code="600001",
        status="tracking",
        event_ref="ev2:cn:600001:2025-12-31:report:unknown_announce",
        bars=bars,
        as_of=date(2026, 1, 5),
    )
    assert obs.quality == "partial"
    assert obs.event_date == "2025-12-31"
    assert "报告期末" in obs.limitation


def test_compute_observation_uses_announce_hint() -> None:
    bars = [("2026-01-07", 20.0), ("2026-01-08", 22.0)]
    obs = observe.compute_observation(
        track_pk=1,
        track_id="t1",
        code="600001",
        status="tracking",
        event_ref="ev2:cn:600001:2025-12-31:report:unknown_announce",
        bars=bars,
        as_of=date(2026, 1, 8),
        announce_hint="2026-01-06",
    )
    assert obs.quality == "complete"
    assert obs.event_date == "2026-01-06"
    assert obs.entry_date == "2026-01-07"
    assert "事件库补齐" in obs.limitation
    assert obs.days_since_event == 2


def test_resolve_announce_hint_window(tmp_path: Path) -> None:
    events_db = tmp_path / "events.db"
    conn = sqlite3.connect(events_db)
    conn.execute(
        "CREATE TABLE earnings_events ("
        "market TEXT, code TEXT, kind TEXT, report_period TEXT, "
        "announce_date TEXT, extra_json TEXT)"
    )
    rows = [
        ("cn", "600002", "report", "2025-12-31", None,
         '{"latest_announce_date": "2026-01-20"}'),
        # 超出报告期 +180 天窗口，视为"最新公告日期"而非当期公告
        ("cn", "600003", "report", "2025-09-30", None,
         '{"latest_announce_date": "2026-10-31"}'),
        ("cn", "600004", "forecast", "2025-12-31", "2026-01-10", None),
    ]
    conn.executemany(
        "INSERT INTO earnings_events VALUES (?, ?, ?, ?, ?, ?)", rows
    )
    conn.commit()
    conn.close()

    assert observe._resolve_announce_hint(
        events_db, code="600002", report_period="2025-12-31", kind="report"
    ) == "2026-01-20"
    assert observe._resolve_announce_hint(
        events_db, code="600003", report_period="2025-09-30", kind="report"
    ) is None
    assert observe._resolve_announce_hint(
        events_db, code="600004", report_period="2025-12-31", kind="forecast"
    ) == "2026-01-10"
    assert observe._resolve_announce_hint(
        None, code="600002", report_period="2025-12-31", kind="report"
    ) is None


def test_run_marks_code_mismatch(tmp_path: Path) -> None:
    db_path = tmp_path / "mismatch.db"
    _seed(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO research_tracks (id, track_id, code, status, event_ref, created_at)"
        " VALUES (99, 'tm', '600001', 'tracking',"
        " 'ev2:cn:600999:2025-12-31:report:unknown_announce', '2026-01-30 16:00:00')"
    )
    # 锚点（报告期末 2025-12-31）后需有近端行情，否则会先被判为行情缺口
    conn.execute(
        "INSERT INTO stock_daily (code, date, close) VALUES ('600001', '2026-01-05', 20.0)"
    )
    conn.commit()
    conn.close()

    report = observe.run(
        db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=tmp_path / "out"
    )
    hit = [o for o in report["observations"] if o["track_id"] == "tm"][0]
    assert hit["quality"] == "partial"
    assert "标的与跟踪标的不一致" in hit["limitation"]


def test_compute_observation_rejects_stale_first_bar() -> None:
    bars = [("2025-07-29", 12.79), ("2025-07-30", 12.88)]
    obs = observe.compute_observation(
        track_pk=1,
        track_id="t1",
        code="600000",
        status="tracking",
        event_ref="ev2:cn:600000:2022-12-31:quick_report:2024-03-21",
        bars=bars,
        as_of=date(2026, 11, 22),
    )
    assert obs.quality == "missing_price"
    assert obs.entry_date is None
    assert obs.returns_pct == {}
    assert "滞后" in obs.limitation


def test_report_exposes_flat_return_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "flat.db"
    _seed(db_path)
    report = observe.run(
        db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=tmp_path / "out"
    )
    first = report["observations"][0]
    # 读层按扁平键消费；嵌套 returns_pct 与扁平键必须同时存在
    assert first["ret1_pct"] == first["returns_pct"]["ret1_pct"]
    assert set(first["returns_pct"]) == {f"ret{h}_pct" for h in observe.HORIZONS}
    for horizon in observe.HORIZONS:
        assert f"ret{horizon}_pct" in first


def test_rerun_does_not_clobber_existing_report(tmp_path: Path) -> None:
    """同日重跑（全部跳过）不得把已有报告覆盖成空——这是真实踩过的坑。"""
    db_path = tmp_path / "rerun.db"
    _seed(db_path)
    out_root = tmp_path / "out"

    first = observe.run(db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=out_root)
    assert first["observed"] == 2

    second = observe.run(db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=out_root)
    assert second["observed"] == 0

    payload = json.loads((out_root / "2026-02-09" / "observe.json").read_text(encoding="utf-8"))
    assert len(payload["observations"]) == 2, "既有观察结果不能被空跑覆盖"
    assert payload.get("note", "").startswith("本轮全部为同日重复观察")


def test_rebuild_report_from_events(tmp_path: Path) -> None:
    """报告文件损坏/被覆盖时，用 --rebuild-report 从事件库还原。"""
    db_path = tmp_path / "rebuild.db"
    _seed(db_path)
    out_root = tmp_path / "out"
    observe.run(db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=out_root)

    (out_root / "2026-02-09" / "observe.json").unlink()

    rebuilt = observe.run(
        db_path=db_path,
        as_of=date(2026, 2, 9),
        limit=10,
        out_root=out_root,
        rebuild_report=True,
    )
    assert rebuilt["observed"] == 2
    assert rebuilt["rebuilt_from"] == "research_track_events"
    payload = json.loads((out_root / "2026-02-09" / "observe.json").read_text(encoding="utf-8"))
    assert len(payload["observations"]) == 2
    row = payload["observations"][0]
    # 扁平键与嵌套结构都要在，读层才不用猜
    assert row["ret5_pct"] == row["returns_pct"]["ret5_pct"]


def _seed_one(conn, code: str, event_ref: str, due: str = "2026-02-05") -> None:
    conn.execute(
        "INSERT INTO research_tracks (track_id, code, status, event_ref, next_review_at)"
        " VALUES (?, ?, 'tracking', ?, ?)",
        (f"t-{code}", code, event_ref, due),
    )


def test_future_bars_are_not_used(tmp_path: Path) -> None:
    """截止日之后已入库的行情不能参与计算（前视污染）。"""
    db_path = tmp_path / "future.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _seed_one(conn, "600001", "ev2:cn:600001:2025-12-31:forecast:2026-01-30")
    for day, close in [
        ("2026-02-02", 10.0),
        ("2026-02-03", 11.0),
        ("2026-02-04", 10.0),
        ("2026-02-05", 13.0),  # 截止日之后
        ("2026-02-09", 15.0),  # 截止日之后
    ]:
        conn.execute("INSERT INTO stock_daily (code, date, close) VALUES ('600001', ?, ?)", (day, close))
    conn.commit()
    conn.close()

    report = observe.run(db_path=db_path, as_of=date(2026, 2, 4), limit=5, out_root=tmp_path / "out")
    obs = report["observations"][0]
    assert obs["last_date"] == "2026-02-04"
    assert obs["last_close"] == 10.0
    assert obs["ret1_pct"] == 10.0  # 11/10-1，只用 02-03
    assert obs["ret3_pct"] is None  # 02-05 / 02-09 不该被看到


def test_daily_limit_rotates_across_tracks(tmp_path: Path) -> None:
    """限额先排除当日已完成再取额，并按最久没检查轮转，不能天天只观察同一个案。"""
    db_path = tmp_path / "rotate.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    for idx in (1, 2, 3):
        _seed_one(conn, f"60000{idx}", f"ev2:cn:60000{idx}:2025-12-31:forecast:2026-01-30")
        for day in ("2026-02-02", "2026-02-03", "2026-02-04"):
            conn.execute(
                "INSERT INTO stock_daily (code, date, close) VALUES (?, ?, 10.0)",
                (f"60000{idx}", day),
            )
    conn.commit()
    conn.close()

    seen = []
    for day in (2, 3, 4):
        report = observe.run(
            db_path=db_path, as_of=date(2026, 2, day), limit=1, out_root=tmp_path / "out"
        )
        seen.extend(item["code"] for item in report["observations"])
    assert sorted(seen) == ["600001", "600002", "600003"], seen


def test_latest_close_is_not_truncated_by_window(tmp_path: Path) -> None:
    """T+n 用计算窗口，最新价/最新日必须取截止日前最后一根。"""
    db_path = tmp_path / "latest.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _seed_one(conn, "600001", "ev2:cn:600001:2025-12-31:forecast:2026-01-05", due="2026-12-31")
    start = date(2026, 1, 5)
    for idx in range(60):
        day = (start + timedelta(days=idx)).isoformat()
        conn.execute(
            "INSERT INTO stock_daily (code, date, close) VALUES ('600001', ?, ?)",
            (day, 10.0 + idx * 0.1),
        )
    conn.commit()
    latest = conn.execute("SELECT max(date), close FROM stock_daily WHERE code='600001'").fetchone()
    conn.close()

    report = observe.run(db_path=db_path, as_of=date(2026, 4, 24), limit=5, out_root=tmp_path / "out")
    obs = report["observations"][0]
    assert obs["last_date"] == latest[0], "最新日不能被 40/250 根窗口截断"
    assert obs["last_close"] == pytest.approx(latest[1])


def test_missing_price_does_not_advance_watermark(tmp_path: Path) -> None:
    """失败观察（缺行情）不推进水位，补数后同一天可以重跑。"""
    db_path = tmp_path / "retry.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    _seed_one(conn, "600001", "ev2:cn:600001:2025-12-31:forecast:2026-01-30")
    conn.commit()

    first = observe.run(db_path=db_path, as_of=date(2026, 2, 4), limit=5, out_root=tmp_path / "out")
    assert first["observations"][0]["quality"] == "missing_price"
    assert conn.execute("SELECT last_checked_at FROM research_tracks").fetchone()[0] is None
    conn.close()

    conn = sqlite3.connect(db_path)
    for day, close in [("2026-02-03", 10.0), ("2026-02-04", 10.5)]:
        conn.execute(
            "INSERT INTO stock_daily (code, date, close) VALUES ('600001', ?, ?)", (day, close)
        )
    conn.commit()
    conn.close()

    second = observe.run(db_path=db_path, as_of=date(2026, 2, 4), limit=5, out_root=tmp_path / "out")
    assert second["observed"] == 1, "补数后同一天应能重跑"
    assert second["observations"][0]["quality"] == "complete"


def test_run_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    _seed(db_path)
    first = observe.run(
        db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=tmp_path / "out"
    )
    second = observe.run(
        db_path=db_path, as_of=date(2026, 2, 9), limit=10, out_root=tmp_path / "out"
    )
    assert first["observed"] == 2
    assert second["observed"] == 0
    assert second["skipped_already_observed"] == 2

    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute(
            "SELECT count(*) FROM research_track_events WHERE event_type='observe'"
        ).fetchone()[0]
        payload = json.loads(
            conn.execute(
                "SELECT payload_json FROM research_track_events WHERE event_type='observe' LIMIT 1"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert count == 2
    assert payload["as_of"] == "2026-02-09"
    assert (tmp_path / "out" / "2026-02-09" / "observe.md").exists()


def test_run_dry_run_writes_no_events(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    _seed(db_path)
    report = observe.run(
        db_path=db_path,
        as_of=date(2026, 2, 9),
        limit=10,
        out_root=tmp_path / "out",
        dry_run=True,
    )
    assert report["observed"] == 2
    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute("SELECT count(*) FROM research_track_events").fetchone()[0]
    finally:
        conn.close()
    assert count == 0
