# -*- coding: utf-8 -*-
"""market_review_service 的离线单测：结构、口径与降级标记。"""

from __future__ import annotations

import pytest

from src.services import market_review_service as review


def test_board_ladder_buckets_and_labels() -> None:
    limit_up = [
        {"code": "000001", "name": "A", "boards": 4},
        {"code": "000002", "name": "B", "boards": 2},
        {"code": "000003", "name": "C", "boards": 2},
        {"code": "000004", "name": "D", "boards": None},
    ]
    ladder = review._board_ladder(limit_up)
    assert [item["boards"] for item in ladder] == [4, 2, 1]
    assert ladder[0]["label"] == "4连板"
    assert ladder[-1]["label"] == "首板"
    assert ladder[1]["count"] == 2


def test_industry_distribution_shares_sum_to_one() -> None:
    items = [{"industry": "银行"}, {"industry": "银行"}, {"industry": ""}]
    rows = review._industry_distribution(items, "industry")
    assert sum(row["count"] for row in rows) == 3
    assert rows[0]["industry"] == "银行"
    assert rows[0]["count"] == 2


def test_match_board_uses_longest_prefix() -> None:
    quotes = {"汽车零部件": {"change_pct": 2.5}, "汽车": {"change_pct": 1.0}}
    matched = review._match_board("汽车零部", quotes)
    assert matched is not None
    assert matched["change_pct"] == 2.5
    assert review._match_board("不存在行业", quotes) is None


def test_build_market_review_falls_back_to_local_approx(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)

    def boom(as_of: str):
        raise RuntimeError("网络不可用")

    monkeypatch.setattr(review, "_fetch_pools", boom)
    monkeypatch.setattr(
        review,
        "_local_approx",
        lambda as_of: {
            "status": "limited",
            "reason": "东方财富涨停池不可用，改用本地日线近似",
            "limit_up": [{"code": "000001", "change_pct": 9.98}],
            "broken": [{"code": "000002", "change_pct": 3.1}],
            "limit_down": [],
        },
    )
    monkeypatch.setattr(review, "_board_quotes", lambda as_of: {})

    payload = review.build_market_review("2026-01-05")

    assert payload["status"] == "limited"
    assert payload["source"] == "local_daily_approx"
    assert payload["summary"]["limit_up"] == 1
    assert payload["summary"]["broken"] == 1
    assert payload["summary"]["seal_amount_total_yi"] is None  # 近似口径不编造封单
    assert payload["summary"]["seal_rate"] == pytest.approx(0.5)
    assert any("日线近似" in item for item in payload["limitations"])
    # 近似口径不落盘：避免把估算当成真实复盘缓存
    assert not list(tmp_path.glob("*.json"))


def test_build_market_review_uses_cache(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)
    calls = {"n": 0}

    def fake_fetch(as_of: str):
        calls["n"] += 1
        return {
            "limit_up": [{"code": "000001", "name": "A", "boards": 1, "seal_amount": 3e8}],
            "broken": [],
            "limit_down": [],
        }

    monkeypatch.setattr(review, "_fetch_pools", fake_fetch)
    monkeypatch.setattr(review, "_board_quotes", lambda as_of: {})

    first = review.build_market_review("2026-01-06")
    second = review.build_market_review("2026-01-06")

    assert calls["n"] == 1
    assert first["summary"]["limit_up"] == second["summary"]["limit_up"] == 1
    assert first["summary"]["seal_amount_total_yi"] == pytest.approx(3.0)
    assert (tmp_path / "review_20260106.json").is_file()

    review.build_market_review("2026-01-06", refresh=True)
    assert calls["n"] == 2


def test_board_quotes_falls_back_to_ths(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)
    review._board_fail_until.clear()
    monkeypatch.setattr(review, "_latest_trade_date", lambda: "2026-11-19")

    def em_boom():
        raise RuntimeError("eastmoney down")

    quotes = {
        "机场航运": {
            "change_pct": 0.72,
            "up": 8,
            "down": 5,
            "leader": "吉祥航空",
            "leader_change": 3.04,
        }
    }
    monkeypatch.setattr(review, "_fetch_board_quotes_em", em_boom)
    monkeypatch.setattr(review, "_fetch_board_quotes_ths", lambda: quotes)

    payload = review._board_quotes("2026-11-19")

    assert payload["source"] == "ths"
    assert payload["quotes"] == quotes
    assert (tmp_path / "board_quotes_20261119.json").is_file()


def test_board_quotes_failure_not_cached_and_cools_down(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)
    review._board_fail_until.clear()
    monkeypatch.setattr(review, "_latest_trade_date", lambda: "2026-11-19")
    calls = {"em": 0, "ths": 0}

    def em_boom():
        calls["em"] += 1
        raise RuntimeError("down")

    def ths_boom():
        calls["ths"] += 1
        raise RuntimeError("down")

    monkeypatch.setattr(review, "_fetch_board_quotes_em", em_boom)
    monkeypatch.setattr(review, "_fetch_board_quotes_ths", ths_boom)

    first = review._board_quotes("2026-11-19")
    second = review._board_quotes("2026-11-19")

    assert first["source"] is None and second["source"] is None
    # 失败不落盘；冷却期内不重复打源
    assert calls == {"em": 1, "ths": 1}
    assert not list(tmp_path.glob("board_quotes_*.json"))


def test_board_quotes_history_not_backfilled(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)
    review._board_fail_until.clear()
    monkeypatch.setattr(review, "_latest_trade_date", lambda: "2026-11-19")

    payload = review._board_quotes("2026-11-01")

    assert payload["source"] is None
    assert payload["quotes"] == {}


def test_match_board_uses_alias_table() -> None:
    quotes = {"机场航运": {"change_pct": 0.72}}
    alias = {"机场航运": ["航空机场"]}

    assert review._match_board("航空机场", quotes, alias) == quotes["机场航运"]
    assert review._match_board("航空机场", quotes, None) is None


def test_cached_review_backfills_board_quotes(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(review, "CACHE_DIR", tmp_path)
    review._board_fail_until.clear()
    monkeypatch.setattr(review, "_latest_trade_date", lambda: "2026-11-19")
    monkeypatch.setattr(
        review,
        "_fetch_pools",
        lambda as_of: {
            "limit_up": [
                {
                    "code": "000001",
                    "name": "A",
                    "boards": 1,
                    "industry": "航空机场",
                }
            ],
            "broken": [],
            "limit_down": [],
        },
    )
    monkeypatch.setattr(
        review,
        "_board_quotes",
        lambda as_of, refresh=False: {"source": None, "quotes": {}, "reason": "down"},
    )

    first = review.build_market_review("2026-11-19")
    assert first["board_source"] is None
    assert first["sectors"][0]["board_change"] is None

    # 缓存命中后板块行情恢复：只补板块，不重抓涨停池
    monkeypatch.setattr(
        review,
        "_board_quotes",
        lambda as_of, refresh=False: {
            "source": "ths",
            "quotes": {"机场航运": {"change_pct": 3.2}},
            "reason": None,
        },
    )
    second = review.build_market_review("2026-11-19")

    assert second["board_source"] == "ths"
    assert second["sectors"][0]["board_change"] == 3.2
