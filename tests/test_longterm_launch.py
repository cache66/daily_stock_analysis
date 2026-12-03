# -*- coding: utf-8 -*-
"""长线启动痕迹：没有启动的业绩改善票不能进 ⑦。"""

from __future__ import annotations

from typing import List

from src.services.longterm_launch import assess_launch


def _series(returns: List[float], start: float = 10.0, base_bars: int = 120) -> List[float]:
    closes = [start] * base_bars
    value = start
    for pct in returns:
        value *= 1.0 + pct / 100.0
        closes.append(round(value, 4))
    return closes


def test_slow_flat_stock_with_weak_bounce_is_not_launched() -> None:
    """广汇能源型：长期横盘，最近几根小阳线但 10 日只涨 2%。"""
    returns = [-0.5, -0.3, -0.2, -0.8, 0.0, 1.0, 0.8, -0.1, 0.5, 0.5]
    result = assess_launch(
        _series(returns, start=6.5),
        [1e8] * 130,
        "2026-12-02",
        "2026-12-02",
    )

    assert result["state"] == "none"
    assert result["has_launch"] is False
    assert result["long_flat"] is True
    assert "业绩好不等于会涨" in result["reason"]


def test_deep_pullback_with_recent_impulse_is_extended() -> None:
    """生益科技型：深度回撤后近 10 日放量长阳/涨停，允许观察但标已加速。"""
    closes = [100.0 - index * (40.0 / 119) for index in range(120)]
    for pct in [-1.0, -3.0, 4.0, 1.0, -5.0, 6.0, 10.0, 10.0, -1.0, 5.0]:
        closes.append(round(closes[-1] * (1.0 + pct / 100.0), 4))
    result = assess_launch(closes, [1e8] * 130, "2026-12-02", "2026-12-02")

    assert result["state"] == "extended"
    assert result["has_launch"] is True
    assert result["ret5_pct"] >= 30
    assert "等回踩" in result["reason"]


def test_small_bullish_crawl_counts_as_launch() -> None:
    """独立小阳线：10 日 8 天上涨、累计约 6%、没有单日长阳。"""
    returns = [1.0, 0.9, -0.2, 0.8, 0.7, -0.2, 0.9, 0.8, 0.6, 0.7]
    result = assess_launch(
        _series(returns, start=10.0),
        [1e8] * 130,
        "2026-12-02",
        "2026-12-02",
    )

    assert result["state"] == "launch"
    assert result["has_launch"] is True
    assert result["up_days10"] == 8
    assert result["max_gain10_pct"] < 6
    assert result["ma20_slope5_pct"] > 0


def test_insufficient_and_stale_data_stay_unknown() -> None:
    short = assess_launch([10.0] * 10, [1e8] * 10, "2026-12-02", "2026-12-02")
    assert short["state"] == "unknown"
    assert short["data_status"] == "insufficient"

    stale = assess_launch(
        _series([0.5] * 10),
        [1e8] * 130,
        "2026-11-01",
        "2026-12-02",
    )
    assert stale["state"] == "unknown"
    assert stale["data_status"] == "stale"


def test_config_override_can_tighten_launch_threshold() -> None:
    returns = [1.0, 0.9, -0.2, 0.8, 0.7, -0.2, 0.9, 0.8, 0.6, 0.7]
    result = assess_launch(
        _series(returns, start=10.0),
        [1e8] * 130,
        "2026-12-02",
        "2026-12-02",
        cfg={"ret10_min": 99.0, "ret10_steady_min": 99.0, "up_days10_min": 11},
    )

    assert result["state"] == "none"
