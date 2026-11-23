# -*- coding: utf-8 -*-
"""龙虎榜情形分类（观察层）的离线测试。"""

from __future__ import annotations

import json
import sqlite3

import pytest

from scripts import lhb_patterns as pat


def _ctx(**overrides):
    base = {
        "ret5": 0.0,
        "ret20": 0.0,
        "ret60": 0.0,
        "dd120": -0.30,
        "up120": 0.10,
        "limit_up_10": 0,
        "limit_down_10": 0,
        "bars": 60,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------- 席位口径


def test_limit_pct_by_board() -> None:
    assert pat._limit_pct("300706") == pytest.approx(19.5)
    assert pat._limit_pct("301132") == pytest.approx(19.5)
    assert pat._limit_pct("688679") == pytest.approx(19.5)
    assert pat._limit_pct("000530") == pytest.approx(9.5)


def test_retail_and_institution_detection() -> None:
    assert pat._is_retail("东方财富证券股份有限公司拉萨东环路第一证券营业部")
    assert pat._is_retail("东方财富证券股份有限公司山南香曲东路证券营业部")
    assert not pat._is_retail("中信证券股份有限公司杭州凤起路证券营业部")
    assert pat._is_institution("机构专用")
    assert not pat._is_institution("华鑫证券有限责任公司上海金山证券营业部")


def test_seat_profile_retail_share_and_mega() -> None:
    rows = [
        {"side": "buy", "agency": "东方财富证券股份有限公司拉萨金融城南环路证券营业部", "buy": 60.0},
        {"side": "buy", "agency": "中信证券股份有限公司杭州凤起路证券营业部", "buy": 40.0},
        {"side": "sell", "agency": "东方财富证券股份有限公司拉萨团结路第一证券营业部", "buy": 999.0},
    ]
    profile = pat.seat_profile(rows, {"中信证券股份有限公司杭州凤起路证券营业部": 30})
    assert profile["retail_share"] == pytest.approx(0.6)
    assert profile["has_mega_seat"] is True
    assert profile["seat_count"] == 2
    assert profile["top_agency"].startswith("东方财富")


# ---------------------------------------------------------------- 情形判定


def test_classify_capitulation_buy_vs_sell() -> None:
    """同样的跌停里，净买和净卖要分到不同桶。"""
    ctx = _ctx(ret5=-0.30, limit_down_10=3)
    assert pat.classify("002086", 3.41, -0.0858, ctx, 80_110_000.0) == "p1_capitulation_buy"
    assert pat.classify("002343", 7.38, -0.10, ctx, -148_700_000.0) == "p1b_capitulation_sell"


def test_classify_oversold_rebound_wins_when_today_up() -> None:
    ctx = _ctx(ret5=-0.22, limit_down_10=2)
    assert pat.classify("002086", 3.75, 0.0997, ctx, 314_000_000.0) == "p3_oversold_rebound"


def test_classify_trend_repeat_vs_hugging_up() -> None:
    # 冰山冷热：高位但涨停跌停都有 → 来回做
    trend = _ctx(ret20=0.19, ret60=1.51, dd120=-0.01, up120=1.49, limit_up_10=1, limit_down_10=1)
    assert pat.classify("000530", 11.17, 0.1003, trend, 298_000_000.0) == "p2_trend_repeat"
    # 北纬科技：连板、没有跌停 → 抱团向上
    hug = _ctx(ret20=0.57, ret60=0.60, dd120=-0.05, up120=0.72, limit_up_10=5, limit_down_10=0)
    assert pat.classify("002148", 9.3, 0.0817, hug, 187_500_000.0) == "p4_hugging_up"


def test_classify_low_no_gain() -> None:
    # 阿石创：60 日跌 22%、距 120 日低点只有 +18%、窗口内没有涨停
    low = _ctx(ret5=0.05, ret20=0.08, ret60=-0.226, dd120=-0.565, up120=0.181, limit_up_10=0)
    assert pat.classify("300706", 40.81, -0.1723, low, 11_220_000.0) == "p5_low_no_gain"


def test_classify_falls_back_to_other() -> None:
    assert pat.classify("600000", 10.0, 0.02, _ctx(), 1_000_000.0) == "p6_other"


# ---------------------------------------------------------------- 位置指标


def test_build_context_appends_event_day_and_computes_drawdown() -> None:
    series = [("2026-11-16", 10.0, 0.0), ("2026-11-17", 8.0, -20.0), ("2026-11-18", 9.0, 12.5)]
    ctx = pat.build_context(series, close=9.0, pct=0.125, code="300706")
    assert ctx["bars"] == 3  # 事件日已在序列里，不重复追加
    assert ctx["dd120"] == pytest.approx(9.0 / 10.0 - 1)
    assert ctx["ret5"] is None

    ctx2 = pat.build_context(series, close=6.0, pct=-33.3, code="300706")
    assert ctx2["bars"] == 4
    assert ctx2["dd120"] == pytest.approx(-0.4)


# ---------------------------------------------------------------- 端到端（合成数据）


@pytest.fixture()
def synthetic_env(tmp_path, monkeypatch):
    db = tmp_path / "stock.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE stock_daily (date TEXT, code TEXT, close REAL, pct_chg REAL)")
    days = [f"2026-11-{d:02d}" for d in range(2, 21)]
    for code, start in (("002086", 6.0), ("002148", 6.0)):
        price = start
        for idx, day in enumerate(days):
            price *= 1.01
            con.execute("INSERT INTO stock_daily VALUES (?,?,?,?)", (day, code, price, 1.0))
    con.commit()
    con.close()

    monkeypatch.setattr(pat, "DB_PATH", db)
    monkeypatch.setattr(pat, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(pat, "OUT_DIR", tmp_path / "out")
    (tmp_path / "cache").mkdir()
    return tmp_path


def test_build_dedupes_multi_reason_events(synthetic_env, monkeypatch) -> None:
    day = "2026-11-19"
    events = [
        {"date": day, "code": "002086", "name": "东方海洋", "close": 3.41, "change_pct": -8.58, "net_buy": 5.0},
        {"date": day, "code": "002086", "name": "东方海洋", "close": 3.41, "change_pct": -8.58, "net_buy": 80_110_000.0},
    ]
    seats = [
        {"date": day, "code": "002086", "side": "buy", "agency": "东方财富证券股份有限公司拉萨金融城南环路证券营业部", "buy": 10.0},
    ]
    (synthetic_env / "cache" / "events_20261119.json").write_text(
        json.dumps({"as_of": day, "events": events}), encoding="utf-8"
    )
    (synthetic_env / "cache" / "seats_20261119.json").write_text(
        json.dumps({"as_of": day, "seats": seats}), encoding="utf-8"
    )

    payload = pat.build(day, window=5, watch=["002086"])
    assert payload["counts"]["events"] == 1  # 同一票多个上榜原因只算一条
    assert len(payload["today"]) == 1
    assert payload["today"][0]["net_buy"] == pytest.approx(80_110_000.0)  # 保留净买额最大的那条
    assert payload["today"][0]["seats"]["retail_share"] == pytest.approx(1.0)
    assert payload["watch"][0]["items"]


def test_build_without_cache_returns_empty_payload(synthetic_env) -> None:
    payload = pat.build("2026-11-19", window=5, watch=[])
    assert payload["counts"]["events"] == 0
    assert payload["today"] == []
    markdown = pat.render_markdown(payload)
    assert "龙虎榜情形分类" in markdown
    assert "限制" in markdown
