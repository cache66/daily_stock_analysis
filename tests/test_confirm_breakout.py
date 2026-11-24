# -*- coding: utf-8 -*-
"""走强待确认的次日复核（§8.6.2 下半段）：续强 + 量没塌 + 有大单。"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import confirm_breakout as cb  # noqa: E402

SETTINGS = {
    "min_chg_pct": 1.0,
    "require_new_high": True,
    "min_volume_ratio": 0.8,
    "min_lhb_net_wan": 3000.0,
}


def _bar(close: float, high: float, chg: float, ratio: float | None = 1.5) -> dict:
    return {"close": close, "high": high, "pct_chg": chg, "volume_ratio": ratio}


def test_missing_today_bar_is_no_data() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), None, None, SETTINGS)
    assert verdict["status"] == "no_data"


def test_faded_when_change_too_small() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.05, 10.3, 0.5), 9000.0, SETTINGS)
    assert verdict["status"] == "faded"
    assert "涨幅" in verdict["reasons"][0]


def test_faded_when_not_new_high() -> None:
    verdict = cb.judge(_bar(10.0, 10.5, 5.0), _bar(10.4, 10.45, 2.0), 9000.0, SETTINGS)
    assert verdict["status"] == "faded"
    assert "昨日高点" in verdict["reasons"][0]


def test_faded_when_volume_collapses() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.6, 10.7, 3.0, ratio=0.5), 9000.0, SETTINGS)
    assert verdict["status"] == "faded"
    assert "量比" in verdict["reasons"][0]


def test_pending_when_lhb_missing() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.6, 10.7, 3.0), None, SETTINGS)
    assert verdict["status"] == "pending_data", "没有龙虎榜就记未知，不猜成 confirmed"


def test_no_big_order_when_net_small() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.6, 10.7, 3.0), 500.0, SETTINGS)
    assert verdict["status"] == "no_big_order"
    assert verdict["lhb_net_wan"] == 500


def test_confirmed_when_strong_and_big_order() -> None:
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.6, 10.7, 3.0), 8500.0, SETTINGS)
    assert verdict["status"] == "confirmed"
    assert verdict["lhb_net_wan"] == 8500


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "create table stock_daily (code text, date text, open real, high real, low real, "
        "close real, volume real, amount real, pct_chg real, volume_ratio real)"
    )
    rows = [
        # 前一日（扫描日）：收 10.0，高 10.2
        ("600001", "2026-11-19", 9.8, 10.2, 9.7, 10.0, 1000, 1e8, 4.0, 2.0),
        # 次日：续强 + 过昨日高点
        ("600001", "2026-11-20", 10.3, 10.7, 10.2, 10.6, 2000, 2e8, 6.0, 2.5),
        # 另一只：次日走弱
        ("600002", "2026-11-19", 9.8, 10.2, 9.7, 10.0, 1000, 1e8, 4.0, 2.0),
        ("600002", "2026-11-20", 9.9, 10.0, 9.5, 9.6, 900, 9e7, -4.0, 0.7),
    ]
    conn.executemany("insert into stock_daily values (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def _write_scan(directory: Path, day: str, codes: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "as_of": day,
        "items": {"breakout_pending": [{"code": code, "board": "main"} for code in codes]},
    }
    (directory / f"scan_{day.replace('-', '')}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _write_lhb(directory: Path, day: str, seats: list[dict]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"seats_{day.replace('-', '')}.json").write_text(
        json.dumps({"seats": seats}, ensure_ascii=False), encoding="utf-8"
    )


def test_run_end_to_end(tmp_path: Path) -> None:
    db_path = tmp_path / "market.db"
    _make_db(db_path)
    scan_dir = tmp_path / "triggers"
    lhb_dir = tmp_path / "lhb"
    _write_scan(scan_dir, "2026-11-19", ["600001", "600002", "600003"])
    _write_lhb(
        lhb_dir,
        "2026-11-20",
        [
            {"code": "600001", "net": 85_000_000.0},  # 8500 万 → 算大单
            {"code": "600002", "net": 5_000_000.0},
        ],
    )

    payload = cb.run(
        "2026-11-20",
        db_path=db_path,
        config={"breakout": {"confirm": SETTINGS}},
        scan_dir=scan_dir,
        lhb_dir=lhb_dir,
    )

    assert payload["prev_scan_date"] == "2026-11-19"
    assert payload["candidates"] == 3
    by_code = {item["code"]: item["status"] for item in payload["items"]}
    assert by_code["600001"] == "confirmed"
    assert by_code["600002"] == "faded"
    assert by_code["600003"] == "no_data", "没有次日行情就是 no_data，不算失败"
    assert payload["counts"]["confirmed"] == 1


def test_run_without_scan_snapshot_is_pending(tmp_path: Path) -> None:
    db_path = tmp_path / "market.db"
    _make_db(db_path)
    payload = cb.run(
        "2026-11-20",
        db_path=db_path,
        config={"breakout": {"confirm": SETTINGS}},
        scan_dir=tmp_path / "empty_triggers",
        lhb_dir=tmp_path / "empty_lhb",
    )

    assert payload["status"] == "pending"
    assert payload["items"] == []
    assert any("没有 2026-11-19 的触发扫描快照" in line for line in payload["limitations"])


def test_missing_volume_ratio_is_pending_not_confirmed() -> None:
    """量比是三条门槛之一：缺了只能记数据不足，不能当满足。"""
    verdict = cb.judge(_bar(10.0, 10.2, 5.0), _bar(10.6, 10.7, 3.0, ratio=None), 9000.0, SETTINGS)
    assert verdict["status"] == "pending_data"
    assert "量比" in verdict["reasons"][0]


def test_lhb_net_prefers_stock_event_level(tmp_path: Path) -> None:
    """有股票事件级 net_buy 时用它，避免席位买卖榜重复累加。"""
    lhb = tmp_path / "lhb"
    lhb.mkdir()
    (lhb / "events_20261120.json").write_text(
        json.dumps({"events": [{"code": "600001", "net_buy": 20_000_000.0}]}), encoding="utf-8"
    )
    (lhb / "seats_20261120.json").write_text(
        json.dumps(
            {
                "seats": [
                    {"code": "600001", "agency": "某营业部", "side": "buy", "net": 20_000_000.0},
                    {"code": "600001", "agency": "某营业部", "side": "sell", "net": 20_000_000.0},
                ]
            }
        ),
        encoding="utf-8",
    )

    totals = cb._load_lhb_net("2026-11-20", lhb)
    assert totals is not None
    assert totals["600001"] == pytest.approx(2000.0), "事件级口径就是 2000 万，不能翻倍"


def test_lhb_seat_fallback_dedupes_same_seat(tmp_path: Path) -> None:
    """只有席位明细时，同席位买卖两行要按 (code, 席位) 去重。"""
    lhb = tmp_path / "lhb_only_seats"
    lhb.mkdir()
    (lhb / "seats_20261120.json").write_text(
        json.dumps(
            {
                "seats": [
                    {"code": "600001", "agency": "某营业部", "side": "buy", "net": 20_000_000.0},
                    {"code": "600001", "agency": "某营业部", "side": "sell", "net": 20_000_000.0},
                    {"code": "600001", "agency": "另一个营业部", "side": "buy", "net": 5_000_000.0},
                ]
            }
        ),
        encoding="utf-8",
    )

    totals = cb._load_lhb_net("2026-11-20", lhb)
    assert totals is not None
    assert totals["600001"] == pytest.approx(2500.0)
