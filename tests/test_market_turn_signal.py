# -*- coding: utf-8 -*-
"""market_turn_signal 的离线单测：三态判定、缺数据与阈值覆盖。"""

from __future__ import annotations

from src.services import market_turn_signal as turn


def _summary(
    limit_up: int = 40,
    broken: int = 20,
    limit_down: int = 30,
    highest: int = 3,
) -> dict:
    return {
        "limit_up": limit_up,
        "broken": broken,
        "limit_down": limit_down,
        "seal_rate": round(limit_up / (limit_up + broken), 4),
        "highest_boards": highest,
    }


def test_flushing_when_index_up_but_breadth_broken() -> None:
    """2026-11-19 实盘口径：指数涨，但跌停 68、封板率 48.9%、宽度 11.6%。"""
    result = turn.evaluate(
        _summary(limit_up=23, broken=24, limit_down=68, highest=3),
        {"above_ma20_ratio": 0.1159, "universe": 5212},
        {"limit_down": 40},
    )
    assert result["verdict"] == turn.VERDICT_FLUSHING
    assert result["verdict_label"] == "出清中（左侧）"
    assert result["red"] == 4
    assert result["green"] == 0
    states = {item["key"]: item["state"] for item in result["conditions"]}
    assert states["limit_down"] == turn.RED
    assert states["seal_rate"] == turn.RED
    assert states["above_ma20"] == turn.RED
    assert states["highest_boards"] == turn.YELLOW
    assert "较前日 +28 家（扩大）" == result["conditions"][0]["note"]


def test_confirmed_needs_no_red_and_four_greens() -> None:
    result = turn.evaluate(
        _summary(limit_up=80, broken=20, limit_down=15, highest=5),
        {"above_ma20_ratio": 0.35, "universe": 5000},
        {"limit_down": 30},
    )
    assert result["verdict"] == turn.VERDICT_CONFIRMED
    assert result["red"] == 0
    assert result["green"] == 5
    assert result["score"] == 1.0


def test_emerging_when_no_red_but_greens_below_four() -> None:
    result = turn.evaluate(
        _summary(limit_up=40, broken=40, limit_down=18, highest=4),
        {"above_ma20_ratio": 0.19, "universe": 5000},
    )
    assert result["verdict"] == turn.VERDICT_EMERGING
    assert result["red"] == 0
    assert result["green"] == 3
    states = {item["key"]: item["state"] for item in result["conditions"]}
    assert states["seal_rate"] == turn.YELLOW
    assert states["above_ma20"] == turn.YELLOW


def test_one_red_blocks_confirmation() -> None:
    """四项绿灯但宽度红灯：仍不确认（防止权重护盘误判）。"""
    result = turn.evaluate(
        _summary(limit_up=80, broken=20, limit_down=15, highest=5),
        {"above_ma20_ratio": 0.10, "universe": 5000},
    )
    assert result["green"] == 4
    assert result["red"] == 1
    assert result["verdict"] == turn.VERDICT_FLUSHING


def test_missing_breadth_is_flagged_not_zero_filled() -> None:
    result = turn.evaluate(_summary(limit_up=80, broken=20, limit_down=15, highest=5))
    assert result["missing"] == 1
    assert result["status"] == "ok"
    breadth = next(item for item in result["conditions"] if item["key"] == "above_ma20")
    assert breadth["state"] is None
    assert breadth["state_label"] == "无数据"
    assert "缺数据 1 项" in result["evidence"]


def test_empty_summary_is_pending() -> None:
    result = turn.evaluate({}, {})
    assert result["status"] == "pending"
    assert result["verdict"] is None
    assert result["score"] is None


def test_thresholds_are_overridable() -> None:
    summary = _summary(limit_up=23, broken=24, limit_down=68, highest=3)
    market = {"above_ma20_ratio": 0.1159, "universe": 5212}
    strict = turn.evaluate(summary, market)
    loose = turn.evaluate(
        summary,
        market,
        thresholds={"limit_down_green": 80, "limit_down_yellow": 90,
                    "seal_rate_green": 0.40, "seal_rate_yellow": 0.30,
                    "above_ma20_green": 0.10, "above_ma20_yellow": 0.05,
                    "updown_ratio_green": 0.3, "updown_ratio_yellow": 0.2},
    )
    assert strict["green"] == 0
    assert loose["green"] == 4
    assert loose["verdict"] == turn.VERDICT_CONFIRMED


def test_ma20_18pct_is_yellow_and_still_confirmable() -> None:
    """2026-11-28 页面口径：MA20 18.1% 是黄灯而非红灯，无红且绿灯够仍可确认。"""
    result = turn.evaluate(
        _summary(limit_up=80, broken=20, limit_down=15, highest=5),
        {"above_ma20_ratio": 0.181, "universe": 5200},
    )
    states = {item["key"]: item["state"] for item in result["conditions"]}
    assert states["above_ma20"] == turn.YELLOW
    assert result["red"] == 0
    assert result["green"] == 4
    assert result["verdict"] == turn.VERDICT_CONFIRMED


def test_baseline_text_matches_real_thresholds() -> None:
    """页面基线文案必须和判定一致，不能把 MA20 30% 写成唯一硬门槛。"""
    text = turn.BASELINE_TEXT
    assert "至少 4 项绿灯" in text
    assert "黄灯不阻塞确认" in text
    assert ">= 30% / >= 18%" in text
    assert "<= 20 / <= 40 家" in text

    overridden = turn.evaluate(
        _summary(limit_up=80, broken=20, limit_down=15, highest=5),
        {"above_ma20_ratio": 0.35, "universe": 5000},
        thresholds={"above_ma20_green": 0.50, "above_ma20_yellow": 0.40},
    )
    assert ">= 50% / >= 40%" in overridden["baseline"]
