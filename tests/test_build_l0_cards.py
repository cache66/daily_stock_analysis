# -*- coding: utf-8 -*-
"""L0 单票卡批量筛选：过滤与打分逻辑的单测（不连真库）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_l0_cards.py"


@pytest.fixture(scope="module")
def l0():
    spec = importlib.util.spec_from_file_location("build_l0_cards", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(code: str, **overrides):
    """一只票的窗口指标：默认是「稳步上涨」的模板。"""
    row = {
        "code": code,
        "bars": 300,
        "px_now": 11.0,
        "close_now": 11.0,
        "close_prev": 10.8,
        "amount_now": 2e8,
        "px_20d": 10.0,
        "close_20d": 10.0,
        "ma_fast": 10.8,
        "ma_mid": 10.5,
        "ma_slow": 10.0,
        "high_range": 11.2,
        "low_range": 7.0,
        "amount_avg5": 1e8,
        "amount_avg20": 1.5e8,
    }
    row.update(overrides)
    return row


def test_filters_drop_bse_st_short_history_and_illiquid(monkeypatch, l0):
    rows = [
        _row("920001"),                 # 北交所
        _row("600001"),                 # ST（名称里带 ST）
        _row("600002", bars=120),       # 历史不足
        _row("600003", amount_avg20=1e6),  # 流动性不足（100 万 < 5000 万）
        _row("600004"),                 # 正常
    ]
    caps = {
        "920001": {"name": "北交样本"},
        "600001": {"name": "ST样本"},
        "600002": {"name": "短历史"},
        "600003": {"name": "低流动性"},
        "600004": {"name": "正常票", "nmc_yi": 50.0, "turnover_pct": 5.0},
    }
    monkeypatch.setattr(l0, "load_rows", lambda as_of: rows)
    monkeypatch.setattr(l0, "load_names_and_caps", lambda: caps)
    monkeypatch.setattr(l0, "load_industries", lambda: {})
    monkeypatch.setattr(l0, "load_l1_inputs", lambda: {})
    monkeypatch.setattr(l0, "latest_trade_date", lambda as_of: "2026-11-27")
    monkeypatch.setattr(l0, "median_ret20", lambda rows: {"ret": -0.05, "sample": len(rows)})

    payload = l0.build(None, top=10, min_score=0, min_amount_wan=5000,
                       include_bse=False, include_st=False)
    stats = payload["stats"]
    assert stats["excluded_bse"] == 1
    assert stats["excluded_st"] == 1
    assert stats["excluded_short_history"] == 1
    assert stats["excluded_low_amount"] == 1
    assert [row["code"] for row in payload["rows"]] == ["600004"]


def test_include_flags_keep_bse_and_st(monkeypatch, l0):
    rows = [_row("920001"), _row("600001")]
    caps = {"920001": {"name": "北交样本"}, "600001": {"name": "ST样本"}}
    monkeypatch.setattr(l0, "load_rows", lambda as_of: rows)
    monkeypatch.setattr(l0, "load_names_and_caps", lambda: caps)
    monkeypatch.setattr(l0, "load_industries", lambda: {})
    monkeypatch.setattr(l0, "load_l1_inputs", lambda: {})
    monkeypatch.setattr(l0, "latest_trade_date", lambda as_of: "2026-11-27")
    monkeypatch.setattr(l0, "median_ret20", lambda rows: {"ret": -0.05, "sample": len(rows)})

    payload = l0.build(None, top=10, min_score=0, min_amount_wan=1,
                       include_bse=True, include_st=True)
    assert len(payload["rows"]) == 2


def test_only_trend_watch_rows_are_kept(monkeypatch, l0):
    rows = [
        _row("600010"),                                  # 超额 > 0 且收盘 > MA20
        _row("600011", px_now=9.0, close_now=9.0),       # 跌破 MA20 → 不入选
        _row("600012", px_20d=12.0, close_20d=12.0),     # 20 日下跌 → 不入选
    ]
    caps = {code: {"name": f"票{code}"} for code in ("600010", "600011", "600012")}
    monkeypatch.setattr(l0, "load_rows", lambda as_of: rows)
    monkeypatch.setattr(l0, "load_names_and_caps", lambda: caps)
    monkeypatch.setattr(l0, "load_industries", lambda: {})
    monkeypatch.setattr(l0, "load_l1_inputs", lambda: {})
    monkeypatch.setattr(l0, "latest_trade_date", lambda as_of: "2026-11-27")
    monkeypatch.setattr(l0, "median_ret20", lambda rows: {"ret": -0.05, "sample": len(rows)})

    payload = l0.build(None, top=10, min_score=0, min_amount_wan=1,
                       include_bse=False, include_st=False)
    codes = [row["code"] for row in payload["rows"]]
    assert codes == ["600010"]
    assert payload["stats"]["watch"] == 1


def test_score_rewards_stronger_excess(l0):
    rows = [
        {"excess20": 0.30, "structure": 1.0, "position": 0.8, "volume_ratio": 2.0},
        {"excess20": -0.05, "structure": 0.25, "position": 0.3, "volume_ratio": 0.9},
    ]
    l0.score(rows)
    assert rows[0]["score"] > rows[1]["score"]
    assert 0 <= rows[1]["score"] <= 100


def test_dividend_in_window_flag(l0):
    base = _row("600020")
    item = l0.metrics(base, bench_ret20=-0.05)
    assert item is not None and item["dividend_in_window"] is False

    split = _row("600021", close_20d=20.0, px_20d=10.0)  # 未复权跌一半、复权不变
    flagged = l0.metrics(split, bench_ret20=-0.05)
    assert flagged is not None and flagged["dividend_in_window"] is True


def test_quarter_streak_counts_contiguous_quarters(l0):
    series = [
        {"report_date": "2026-09-30", "net_profit_yoy": 30.0},
        {"report_date": "2026-06-30", "net_profit_yoy": 20.0},
        {"report_date": "2026-03-31", "net_profit_yoy": 10.0},
        {"report_date": "2025-12-31", "net_profit_yoy": 50.0},
    ]
    streak = l0.quarter_streak(series)
    assert streak["direction"] == "改善"
    assert streak["quarters"] == 2  # Q1→H1→Q3 连续两段改善，再往前一段恶化即停
    assert streak["latest"] == 30.0


def test_quarter_streak_stops_at_gap_and_equal(l0):
    gap = [
        {"report_date": "2026-09-30", "net_profit_yoy": 30.0},
        {"report_date": "2026-03-31", "net_profit_yoy": 10.0},  # 缺 6-30，不跨缺口累计
    ]
    assert l0.quarter_streak(gap)["direction"] == "未知"

    equal = [
        {"report_date": "2026-09-30", "net_profit_yoy": 20.0},
        {"report_date": "2026-06-30", "net_profit_yoy": 20.0},
    ]
    assert l0.quarter_streak(equal)["quarters"] == 0

    single = [{"report_date": "2026-09-30", "net_profit_yoy": 20.0}]
    assert l0.quarter_streak(single)["direction"] == "未知"


def test_industry_stats_needs_three_peers(l0):
    industries = {code: {"industry": name} for code, name in (
        ("600101", "半导体"), ("600102", "半导体"), ("600103", "半导体"),
        ("600104", "渔业"), ("600105", "渔业"),
    )}
    ret20 = {"600101": 0.10, "600102": 0.00, "600103": -0.10,
             "600104": 0.30, "600105": 0.10, "600106": 0.50}
    stats = l0.industry_stats(ret20, industries)
    assert set(stats) == {"半导体"}
    assert stats["半导体"]["peers"] == 3
    assert stats["半导体"]["median_ret20"] == pytest.approx(0.0)


def test_load_quarterly_reports_filters_non_a_share_and_sorts(tmp_path, monkeypatch, l0):
    monkeypatch.setattr(l0, "YJBB_DIR", tmp_path)
    header = "股票代码,营业总收入-同比增长,净利润-同比增长,净资产收益率,销售毛利率,最新公告日期\n"
    (tmp_path / "yjbb_20260630.csv").write_text(
        header + "600519,10.0,20.0,5.5,48.0,2026-08-20\n874717,1.0,2.0,1.0,20.0,2026-08-21\n",
        encoding="utf-8",
    )
    (tmp_path / "yjbb_20260930.csv").write_text(
        header + "600519,12.0,25.0,7.5,49.0,2026-10-25\n",
        encoding="utf-8",
    )

    series = l0.load_quarterly_reports()
    assert list(series) == ["600519"]  # 874717 是新三板，不在 A 股代码段
    assert [item["report_date"] for item in series["600519"]] == ["2026-09-30", "2026-06-30"]
    assert series["600519"][0]["net_profit_yoy"] == 25.0
    assert series["600519"][0]["announce_date"] == "2026-10-25"
    assert l0.quarter_streak(series["600519"])["direction"] == "改善"


def test_build_attaches_industry_and_l1(monkeypatch, l0):
    rows = [_row("600010"), _row("600011")]
    caps = {"600010": {"name": "甲"}, "600011": {"name": "乙"}}
    industries = {"600010": {"industry": "半导体"}, "600011": {"industry": "渔业"}}
    l1_map = {"600010": {"report_date": "2026-09-30", "announce_date": "2026-10-25",
                         "revenue_yoy": 12.0, "net_profit_yoy": 25.0, "roe": 7.5,
                         "gross_margin": 49.0,
                         "profit_streak": {"direction": "改善", "quarters": 2, "latest": 25.0},
                         "source": "yjbb"}}
    monkeypatch.setattr(l0, "load_rows", lambda as_of: rows)
    monkeypatch.setattr(l0, "load_names_and_caps", lambda: caps)
    monkeypatch.setattr(l0, "load_industries", lambda: industries)
    monkeypatch.setattr(l0, "load_l1_inputs", lambda: l1_map)
    monkeypatch.setattr(l0, "latest_trade_date", lambda as_of: "2026-11-27")
    monkeypatch.setattr(l0, "median_ret20", lambda rows: {"ret": -0.05, "sample": len(rows)})

    payload = l0.build(None, top=10, min_score=0, min_amount_wan=1,
                       include_bse=False, include_st=False)
    picked = {row["code"]: row for row in payload["rows"]}
    assert picked["600010"]["industry"] == "半导体"
    # 行业样本只有 2 只（<3），不给行业内超额
    assert picked["600010"]["industry_excess_pct"] is None
    assert picked["600010"]["l1"]["net_profit_yoy"] == 25.0
    assert picked["600011"]["l1"] is None
    assert payload["stats"]["industry_covered"] == 2
    assert payload["stats"]["l1_covered"] == 1

    text = l0.render_markdown(payload)
    assert "L1 财务输入" in text and "+25.0%" in text and "改善 2 季" in text
