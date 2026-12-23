# -*- coding: utf-8 -*-
"""长线观察池：硬门槛 + 稳定性（老成员未破门槛不因排名换股）。"""
from __future__ import annotations

from src.services import longterm_pool_service as pool


def _metric(code: str = "600000", **overrides):
    base = {
        "code": code,
        "name": f"样本{code}",
        "industry": "综合",
        "bar_count": 300,
        "avg_amount_20d": 200_000_000.0,
        "close": 12.0,
        "ma120": 10.0,
        "positive_month_ratio": 0.6,
        "return_12m_pct": 30.0,
        "max_drawdown_250d_pct": -18.0,
        "slow_climb": True,
        "report_period": "2026-09-30",
        "net_profit": 500_000_000.0,
        "net_profit_yoy": 30.0,
        "revenue_yoy": 15.0,
        "roe": 12.0,
        "net_profit_yoy_prev1": 20.0,
        "net_profit_yoy_prev2": 12.0,
        "holder_period": "2026-09-30",
        "holder_change_pct": -10.0,
        "holders": 10000,
        "prev_holders": 11000,
        "institution_period": "2026-09-30",
        "institution_change_pct": 12.0,
        "institution_holder_count": 4,
    }
    base.update(overrides)
    return base


def _cfg(**overrides):
    cfg = pool.load_config()
    cfg.update(overrides)
    return cfg


def test_evaluate_candidate_requires_all_long_term_gates():
    cfg = _cfg()
    assert pool.evaluate_candidate(_metric(), cfg) == []

    failures = pool.evaluate_candidate(_metric(holder_change_pct=2.0), cfg)
    assert any("股东户数未下降" in item for item in failures)

    failures = pool.evaluate_candidate(_metric(net_profit_yoy_prev2=-5.0), cfg)
    assert any("连续为正" in item for item in failures)

    failures = pool.evaluate_candidate(_metric(close=9.0), cfg)
    assert any("MA120" in item for item in failures)


def test_select_pool_keeps_existing_member_when_still_qualified():
    cfg = _cfg(pool_size=1, industry_cap=1)
    previous = {
        "as_of": "2026-11-30",
        "rows": [{"code": "600000", "name": "老成员", "industry": "综合", "first_selected": "2026-11-30",
                  "last_selected": "2026-11-30", "months_in_pool": 1}],
    }
    metrics = {
        "600000": _metric("600000", net_profit_yoy=12.0),
        "600001": _metric("600001", industry="电子", net_profit_yoy=80.0),  # 分数更高，但池子已满
    }
    result = pool.select_pool(metrics, cfg, previous, "2026-12-18")
    assert [row["code"] for row in result["rows"]] == ["600000"]
    assert result["rows"][0]["status"] == "held"
    assert result["rows"][0]["first_selected"] == "2026-11-30"
    assert result["rows"][0]["months_in_pool"] == 2
    assert "600001" in [item["code"] for item in result["alternatives"]]


def test_select_pool_exits_member_that_breaks_gate_and_fills_slot():
    cfg = _cfg(pool_size=1, industry_cap=1)
    previous = {
        "as_of": "2026-11-30",
        "rows": [{"code": "600000", "name": "老成员", "industry": "综合", "first_selected": "2026-11-30",
                  "last_selected": "2026-11-30", "months_in_pool": 1}],
    }
    metrics = {"600000": _metric("600000", holder_change_pct=5.0), "600001": _metric("600001")}
    result = pool.select_pool(metrics, cfg, previous, "2026-12-18")
    assert [row["code"] for row in result["rows"]] == ["600001"]
    assert result["rows"][0]["status"] == "new"
    assert result["exits"][0]["code"] == "600000"
    assert "股东户数未下降" in result["exits"][0]["reason"]


def test_select_pool_respects_industry_cap():
    cfg = _cfg(pool_size=2, industry_cap=1)
    metrics = {
        "600000": _metric("600000", industry="银行", net_profit_yoy=40.0),
        "600001": _metric("600001", industry="银行", net_profit_yoy=30.0),
        "600002": _metric("600002", industry="电子", net_profit_yoy=20.0),
    }
    result = pool.select_pool(metrics, cfg, None, "2026-12-18")
    assert {row["code"] for row in result["rows"]} == {"600000", "600002"}


def test_longterm_pool_default_size_is_20():
    """2026-12-21 用户口径：展示更多股票，池子从 12 只放宽到 20 只、仍按行业上限 2。"""
    assert pool.DEFAULTS["pool_size"] == 20
    cfg = pool.load_config()
    assert cfg["pool_size"] == 20
    assert cfg["industry_cap"] == 2
    assert "池子20只" in " ".join(pool.rule_texts(cfg))
