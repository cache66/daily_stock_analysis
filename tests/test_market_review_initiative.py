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


def test_pool_index_survives_display_truncation_and_disk_reload(tmp_path, monkeypatch):
    day = '2026-12-11'
    monkeypatch.setattr(review, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(review, 'average_amount', lambda *a, **kw: {})
    pools = {
        'limit_up': [{'code': str(600000+i), 'float_mv': 1e8, 'name': f'股票{i}'} for i in range(57)],
        'broken': [{'code': str(300000+i)} for i in range(42)], 'limit_down': [],
    }
    monkeypatch.setattr(review, '_fetch_pools', lambda day: pools)
    monkeypatch.setattr(review, '_board_quotes', lambda day: {'quotes': {}})
    fresh = review.build_market_review(day)
    cached = review.build_market_review(day)
    assert len(cached['limit_up']) == len(cached['broken']) == 40
    assert len(cached['pool_index']) == 99
    assert cached['pool_index'] == fresh['pool_index']
    assert cached['pool_index']['600056']['name'] == '股票56'
    assert cached['pool_index']['300041']['kind'] == 'broken'
    only_broken = review._annotate_limit_up({'broken': pools['broken']}, day)
    assert len(only_broken['pool_index']) == 42


def test_home_cache_only_has_no_network_path(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('unexpected network')
    monkeypatch.setattr(review, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(review, '_local_approx', lambda day: {'broken': [{'code': '600001'}]})
    monkeypatch.setattr(review, '_fetch_pools', forbidden)
    monkeypatch.setattr(review, '_refresh_cached_board', forbidden)
    monkeypatch.setattr(review, '_board_quotes', forbidden)
    result = review.build_market_review('2026-12-11', cache_only=True)
    assert result['source'] == 'local_daily_approx' and not list(tmp_path.iterdir())
    review._save_cache('2026-12-11', result)
    assert review.build_market_review('2026-12-11', cache_only=True)['pool_index']['600001']['kind'] == 'broken'
