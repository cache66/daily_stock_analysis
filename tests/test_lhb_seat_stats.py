# -*- coding: utf-8 -*-
"""龙虎榜采集与席位统计的离线测试。"""

from __future__ import annotations

import json

import pytest

from scripts import lhb_seat_stats as stats
from scripts import sync_lhb


# ---------------------------------------------------------------- sync


def test_sync_day_writes_cache_and_is_idempotent(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sync_lhb, "CACHE_DIR", tmp_path)
    calls = {"events": 0, "seats": 0}

    def fake_events(day):
        calls["events"] += 1
        return [{"date": day, "code": "600519", "name": "贵州茅台", "close": 100.0}]

    def fake_seats(day, events, sides=("buy",), workers=4):
        calls["seats"] += 1
        return (
            [{"date": day, "code": "600519", "side": "buy", "agency": "某营业部", "buy": 1.0}],
            0,
        )

    monkeypatch.setattr(sync_lhb, "fetch_events", fake_events)
    monkeypatch.setattr(sync_lhb, "fetch_seats", fake_seats)

    first = sync_lhb.sync_day("2026-11-19")
    second = sync_lhb.sync_day("2026-11-19")

    assert first["events"] == 1 and first["seats"] == 1
    assert second["events"] == 1 and second["seats"] == 1
    assert second["skipped"] is True
    assert calls == {"events": 1, "seats": 1}
    payload = json.loads((tmp_path / "events_20261119.json").read_text(encoding="utf-8"))
    assert payload["events"][0]["code"] == "600519"


def test_sync_day_refresh_refetches(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sync_lhb, "CACHE_DIR", tmp_path)
    calls = {"events": 0}

    def fake_events(day):
        calls["events"] += 1
        return [{"date": day, "code": "600519", "name": "A", "close": 1.0}]

    monkeypatch.setattr(sync_lhb, "fetch_events", fake_events)
    monkeypatch.setattr(sync_lhb, "fetch_seats", lambda day, events, sides=("buy",), workers=4: ([], 0))

    sync_lhb.sync_day("2026-11-19")
    sync_lhb.sync_day("2026-11-19", refresh=True)

    assert calls["events"] == 2


# ---------------------------------------------------------------- labels


DATES = ["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]


def test_compute_labels_premium_and_returns() -> None:
    events = [{"date": "2026-11-17", "code": "600519", "close": 10.0}]
    prices = {
        ("2026-11-18", "600519"): (10.5, 10.2),
        ("2026-11-20", "600519"): (11.0, 10.8),
    }

    labels = stats.compute_labels(events, DATES, prices, as_of="2026-11-20")
    result = labels[("2026-11-17", "600519")]

    assert result["next_open_premium"] == pytest.approx(0.05)
    assert result["ret1"] == pytest.approx(0.02)
    assert result["ret3"] == pytest.approx(0.08)
    assert result["ret5"] is None


def test_compute_labels_respects_as_of_and_missing_prices() -> None:
    events = [
        {"date": "2026-11-19", "code": "600519", "close": 10.0},
        {"date": "2026-11-17", "code": "000001", "close": 5.0},
    ]
    prices = {("2026-11-18", "000001"): (None, 5.2)}

    labels = stats.compute_labels(events, DATES, prices, as_of="2026-11-19")

    # 11-19 的下一交易日 11-20 晚于 as_of → 不可用
    assert labels[("2026-11-19", "600519")]["next_open_premium"] is None
    # 缺开盘价 → 溢价不可算，但收盘收益可算
    assert labels[("2026-11-17", "000001")]["next_open_premium"] is None
    assert labels[("2026-11-17", "000001")]["ret1"] == pytest.approx(0.04)


# ---------------------------------------------------------------- stats


def test_aggregate_seats_win_rate_payoff() -> None:
    seats = [
        {"date": "2026-11-17", "code": "A", "side": "buy", "agency": "甲营业部", "buy": 100.0},
        {"date": "2026-11-18", "code": "B", "side": "buy", "agency": "甲营业部", "buy": 50.0},
        {"date": "2026-11-19", "code": "C", "side": "buy", "agency": "甲营业部", "buy": 10.0},
        {"date": "2026-11-17", "code": "A", "side": "sell", "agency": "乙营业部", "buy": 0.0},
    ]
    labels = {
        ("2026-11-17", "A"): {"next_open_premium": 0.02},
        ("2026-11-18", "B"): {"next_open_premium": -0.01},
        ("2026-11-19", "C"): {"next_open_premium": 0.06},
    }

    result = stats.aggregate_seats(seats, labels)

    assert set(result) == {"甲营业部"}
    item = result["甲营业部"]
    assert item["samples"] == 3
    assert item["win_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert item["mean_premium"] == pytest.approx((0.02 - 0.01 + 0.06) / 3, abs=1e-4)
    assert item["payoff"] > 1.0


def test_aggregate_seats_skips_missing_labels() -> None:
    seats = [
        {"date": "2026-11-19", "code": "A", "side": "buy", "agency": "甲", "buy": 1.0},
    ]

    result = stats.aggregate_seats(seats, {})

    assert result == {}


def test_seat_score_is_bounded() -> None:
    assert 0.0 <= stats.seat_score(0.0, -0.1, 0) <= 100.0
    assert stats.seat_score(1.0, 0.2, 30) == pytest.approx(100.0)
    assert stats.seat_score(0.0, -0.5, 0) == pytest.approx(0.0)


def test_institution_marker_detection() -> None:
    assert stats._is_institution("机构专用")
    assert stats._is_institution("某某基金专用席位")
    assert not stats._is_institution("华泰证券股份有限公司南京中山北路证券营业部")


# ---------------------------------------------------------------- adapter / API


def test_adapter_filters_by_thresholds(tmp_path, monkeypatch) -> None:
    import pandas as pd

    from src.services.shortline.adapters import lhb_seat

    monkeypatch.setattr(lhb_seat, "STATS_DIR", tmp_path)
    (tmp_path / "seat_stats_20261119.json").write_text(
        json.dumps(
            {
                "today": [
                    {"code": "600100", "seat": "甲", "samples": 5, "win_rate": 0.8,
                     "mean_premium": 0.03, "score": 70.0, "institution": False,
                     "net_buy": 1e8, "reason": "日涨幅7%"},
                    {"code": "600200", "seat": "乙", "samples": 1, "win_rate": 1.0,
                     "mean_premium": 0.05, "score": 80.0, "institution": False,
                     "net_buy": 1e8, "reason": "日涨幅7%"},
                    {"code": "600300", "seat": "丙", "samples": 5, "win_rate": 0.5,
                     "mean_premium": -0.01, "score": 40.0, "institution": False,
                     "net_buy": 1e8, "reason": "日涨幅7%"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        lhb_seat.base,
        "universe",
        lambda as_of, method: pd.DataFrame(
            {"close": [1.0, 2.0, 3.0]}, index=["600100", "600200", "600300"]
        ),
    )
    monkeypatch.setattr(
        lhb_seat.base,
        "build_candidate",
        lambda code, row, **kwargs: {"code": code, "why": kwargs.get("why")},
    )

    method = {"id": "lhb_seat", "params": {"min_samples": 3, "min_score": 55.0}}
    picks = lhb_seat.discover("2026-11-19", method)

    assert [item["code"] for item in picks] == ["600100"]
    assert "不是买入信号" in picks[0]["why"][-1]


def test_adapter_returns_empty_without_stats(tmp_path, monkeypatch) -> None:
    from src.services.shortline.adapters import lhb_seat

    monkeypatch.setattr(lhb_seat, "STATS_DIR", tmp_path)

    assert lhb_seat.discover("2026-11-19", {"id": "lhb_seat", "params": {}}) == []


def test_workbench_lhb_section(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench
    from src.services.shortline.adapters import lhb_seat

    monkeypatch.setattr(lhb_seat, "STATS_DIR", tmp_path)
    (tmp_path / "seat_stats_20261119.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-11-19T23:00:00",
                "window": 12,
                "coverage": {"events": 928, "buy_seats": 3724, "label_ready": 631},
                "leaderboard": [{"agency": "甲", "samples": 5, "score": 70.0}],
                "today": [{"code": "600100", "seat": "甲", "score": 70.0, "samples": 5}],
                "limitations": ["观察层"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    section = workbench._lhb("2026-11-19")

    assert section["status"] == "ok"
    assert section["coverage"]["events"] == 928
    assert section["today"][0]["code"] == "600100"


def test_workbench_lhb_pending(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench
    from src.services.shortline.adapters import lhb_seat

    monkeypatch.setattr(lhb_seat, "STATS_DIR", tmp_path)

    section = workbench._lhb("2026-11-19")

    assert section["status"] == "pending"
    assert section["today"] == []
