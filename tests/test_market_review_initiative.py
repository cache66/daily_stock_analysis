# -*- coding: utf-8 -*-
"""涨停榜「主动性」排序：封板时间 / 5 日量比 / 成交额占流通市值 / 首板（用户口径 2026-11-24）。"""

from __future__ import annotations

from src.services import market_review_service as review


def test_seal_elapsed_minutes_counts_trading_minutes() -> None:
    assert review.seal_elapsed_minutes("09:25:00") == 0, "集合竞价一字板最早"
    assert review.seal_elapsed_minutes("09:30:00") == 0
    assert review.seal_elapsed_minutes("09:33:01") == 3
    assert review.seal_elapsed_minutes("11:30:00") == 120
    assert review.seal_elapsed_minutes("13:00:00") == 120, "午后开盘接着上午收盘计"
    assert review.seal_elapsed_minutes("14:30:00") == 210
    assert review.seal_elapsed_minutes(None) is None
    assert review.seal_elapsed_minutes("--") is None


def test_initiative_prefers_first_board_early_seal_and_volume() -> None:
    hot = review.initiative_of(
        {
            "code": "600001",
            "boards": 1,
            "first_seal": "09:31:00",
            "amount": 8e8,
            "float_mv": 4e9,
        },
        avg_amount=2e8,
    )
    late_board = review.initiative_of(
        {
            "code": "600002",
            "boards": 5,
            "first_seal": "14:40:00",
            "amount": 1.5e8,
            "float_mv": 4e9,
        },
        avg_amount=2e8,
    )
    assert hot["first_board"] is True and hot["missing"] == []
    assert hot["amount_ratio"] == 4.0
    assert hot["amount_to_float"] == 0.2
    assert hot["score"] > late_board["score"]
    assert late_board["first_board"] is False


def test_initiative_marks_missing_factor_instead_of_zeroing_it() -> None:
    unknown_cap = review.initiative_of(
        {"code": "600003", "boards": 2, "first_seal": "09:40:00", "amount": 6e8},
        avg_amount=3e8,
    )
    assert "float_turnover" in unknown_cap["missing"]
    assert unknown_cap["score"] is not None, "缺流通市值只去掉这一项，不能整行判 0"

    no_data = review.initiative_of({"code": "600004"}, avg_amount=None)
    assert no_data["score"] is None
    assert any("数据不足" in reason for reason in no_data["reasons"])


def test_annotate_sorts_by_initiative_and_uses_market_cap_snapshot(monkeypatch) -> None:
    monkeypatch.setattr(review, "average_amount", lambda codes, day, window=20: {code: 2e8 for code in codes})
    monkeypatch.setattr(
        "src.services.market_cap.load",
        lambda as_of, **kwargs: ({"600002": {"nmc_yi": 30.0}}, as_of),
    )
    payload = {
        "limit_up": [
            {"code": "600001", "boards": 4, "first_seal": "14:30:00", "amount": 1.2e8, "float_mv": 5e9},
            {"code": "600002", "boards": 1, "first_seal": "09:30:05", "amount": 4e8},
        ]
    }
    result = review._annotate_limit_up(payload, "2026-11-24")
    assert [row["code"] for row in result["limit_up"]] == ["600002", "600001"]
    assert result["limit_up"][0]["float_mv"] == 30.0 * 1e8
    assert result["limit_up_sort"] == "initiative"
    assert result["float_mv_source"]
