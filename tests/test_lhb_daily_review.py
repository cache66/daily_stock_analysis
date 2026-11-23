# -*- coding: utf-8 -*-
"""龙虎榜每日复盘的离线测试（不联网）。"""

from __future__ import annotations

import json

import pytest

from scripts import lhb_daily_review as review


def _ctx(**overrides):
    base = {
        "ret5": 0.0,
        "ret20": 0.0,
        "ret60": 0.0,
        "dd120": -0.40,
        "up120": 0.10,
        "limit_down_10": 0,
        "limit_up_10": 0,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------- 席位口径


def test_seat_tag_classifies_known_agencies() -> None:
    assert review._seat_tag("机构专用") == "机构"
    assert review._seat_tag("深股通专用") == "北向"
    assert review._seat_tag("高盛(中国)证券有限责任公司上海浦东新区世纪大道证券营业部") == "外资"
    assert review._seat_tag("东方财富证券股份有限公司拉萨东环路第一证券营业部") == "散户"
    assert review._seat_tag("中信证券股份有限公司杭州凤起路证券营业部") == "游资/营业部"


def test_is_st_detects_variants() -> None:
    assert review._is_st("*ST瑞茂")
    assert review._is_st("ST交昂")
    assert review._is_st("s*st 前锋")
    assert not review._is_st("华东重机")


# ---------------------------------------------------------------- 分档规则


def test_big_money_splits_by_position() -> None:
    common = dict(net_buy=30_000_000, turnover=10.0, retail_share=0.0, big_buy_nr_count=3,
                  big_sell_count=0, min_net_buy=10_000_000, min_big_seats=2)
    assert review.classify_stock(pos=_ctx(dd120=-0.45, ret20=-0.10), **common) == "big_money_low"
    assert review.classify_stock(pos=_ctx(dd120=-0.02, ret20=0.35), **common) == "big_money_high"


def test_weak_net_buy_is_not_big_money() -> None:
    """净买只有几百万时不算「有资金玩」，这正是之前把 23 只都算进来的问题。"""
    bucket = review.classify_stock(
        net_buy=2_550_000, turnover=13.0, retail_share=0.0, big_buy_nr_count=5,
        big_sell_count=0, pos=_ctx(), min_net_buy=10_000_000, min_big_seats=2,
    )
    assert bucket == "small"


def test_flush_rebound_needs_limit_downs_and_buying() -> None:
    pos = _ctx(ret5=-0.30, limit_down_10=3)
    assert review.classify_stock(
        net_buy=50_000_000, turnover=25.0, retail_share=0.1, big_buy_nr_count=2,
        big_sell_count=0, pos=pos, min_net_buy=10_000_000, min_big_seats=2,
    ) == "flush_rebound"
    # 同样位置但净卖 → 不是「有人接」
    assert review.classify_stock(
        net_buy=-50_000_000, turnover=25.0, retail_share=0.1, big_buy_nr_count=0,
        big_sell_count=3, pos=pos, min_net_buy=10_000_000, min_big_seats=2,
    ) == "distribution"


def test_retail_dominant_overrides_big_seats() -> None:
    bucket = review.classify_stock(
        net_buy=20_000_000, turnover=12.0, retail_share=0.55, big_buy_nr_count=2,
        big_sell_count=0, pos=_ctx(), min_net_buy=10_000_000, min_big_seats=2,
    )
    assert bucket == "retail"


def test_avoid_requires_high_position_heavy_turnover_and_retail() -> None:
    pos = _ctx(dd120=-0.27, ret20=0.58)
    assert review.classify_stock(
        net_buy=27_000_000, turnover=34.0, retail_share=0.50, big_buy_nr_count=3,
        big_sell_count=0, pos=pos, min_net_buy=10_000_000, min_big_seats=2,
    ) == "avoid"
    # 同样高位但换手不高 → 不算派发，走资金档
    assert review.classify_stock(
        net_buy=27_000_000, turnover=5.0, retail_share=0.05, big_buy_nr_count=3,
        big_sell_count=0, pos=pos, min_net_buy=10_000_000, min_big_seats=2,
    ) == "big_money_high"


# ---------------------------------------------------------------- 端到端


@pytest.fixture()
def cache_env(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(review, "CACHE_DIR", cache)
    monkeypatch.setattr(review, "OUT_DIR", tmp_path / "out")

    def fake_series(con, codes, lookback=130):
        return {code: [("2026-11-19", 10.0, 0.0)] for code in codes}

    monkeypatch.setattr(review, "load_series", fake_series)
    return cache


def _write_day(cache, day, events, seats):
    stamp = day.replace("-", "")
    (cache / f"events_{stamp}.json").write_text(
        json.dumps({"as_of": day, "events": events}, ensure_ascii=False), encoding="utf-8"
    )
    (cache / f"seats_{stamp}.json").write_text(
        json.dumps({"as_of": day, "seats": seats}, ensure_ascii=False), encoding="utf-8"
    )


def test_build_filters_exchange_st_and_dedupes(cache_env) -> None:
    day = "2026-11-20"
    events = [
        {"date": day, "code": "600519", "name": "贵州茅台", "close": 10.0, "change_pct": 5.0,
         "net_buy": 30_000_000.0, "turnover": 10.0, "reason": "涨幅偏离"},
        {"date": day, "code": "600519", "name": "贵州茅台", "close": 10.0, "change_pct": 5.0,
         "net_buy": 30_000_000.0, "turnover": 10.0, "reason": "换手率"},
        {"date": day, "code": "688199", "name": "久日新材", "close": 10.0, "change_pct": -16.0,
         "net_buy": 1.0, "turnover": 6.0, "reason": "跌幅"},
        {"date": day, "code": "920575", "name": "康乐", "close": 10.0, "change_pct": -20.0,
         "net_buy": 1.0, "turnover": 6.0, "reason": "跌幅"},
        {"date": day, "code": "000826", "name": "*ST启环", "close": 10.0, "change_pct": -9.4,
         "net_buy": 1.0, "turnover": 15.0, "reason": "跌幅"},
    ]
    seats = [
        {"date": day, "code": "600519", "side": "buy", "agency": "中信证券股份有限公司杭州凤起路证券营业部", "buy": 20_000_000},
        {"date": day, "code": "600519", "side": "buy", "agency": "华泰证券股份有限公司总部", "buy": 12_000_000},
        {"date": day, "code": "600519", "side": "sell", "agency": "机构专用", "sell": 2_000_000},
    ]
    _write_day(cache_env, day, events, seats)

    payload = review.build(day)
    assert payload["counts"]["unique"] == 4  # 茅台两条合并成一只
    assert payload["counts"]["kept"] == 1
    assert payload["counts"]["excluded"]["科创/北交/转债"] == 2
    assert payload["counts"]["excluded"]["ST"] == 1
    row = payload["rows"][0]
    assert row["code"] == "600519"
    assert row["seats"]["big_buy_nr_count"] == 2
    assert row["bucket"] in ("big_money_low", "big_money_high")


def test_small_seats_do_not_count_as_big_money(cache_env) -> None:
    day = "2026-11-20"
    events = [
        {"date": day, "code": "000001", "name": "平安银行", "close": 10.0, "change_pct": 10.0,
         "net_buy": 12_000_000.0, "turnover": 12.0, "reason": "涨幅"},
    ]
    seats = [
        {"date": day, "code": "000001", "side": "buy", "agency": "某营业部A", "buy": 5_000_000},
        {"date": day, "code": "000001", "side": "buy", "agency": "某营业部B", "buy": 4_000_000},
    ]
    _write_day(cache_env, day, events, seats)

    payload = review.build(day, min_seat=10_000_000)
    row = payload["rows"][0]
    assert row["seats"]["big_buy_nr_count"] == 0
    assert row["bucket"] == "small"
    assert "看不出资金意图" in row["why"]


def test_render_lists_bucket_titles_and_thresholds(cache_env) -> None:
    day = "2026-11-20"
    _write_day(cache_env, day, [], [])
    payload = review.build(day)
    markdown = review.render(payload)
    assert "龙虎榜复盘" in markdown
    assert "有资金玩 · 位置不高" in markdown
    assert "连续跌停后有人接" in markdown
    assert "席位只认" in markdown


# ---------------------------------------------------------------- 时机 / 席位结构 / 风险


def test_timeline_label_marks_late_entries() -> None:
    # 昨天已在观察档、今天大涨 → 已启动（今天再看就晚了，对应东方海洋这种）
    assert review.timeline_label("flush_rebound", 9.97, {"bucket": "flush_rebound"}) == "已启动·今天难"
    # 昨天已在名单、今天没大涨 → 待确认
    assert review.timeline_label("big_money_low", 1.0, {"bucket": "big_money_low"}) == "昨日已入选·待确认"
    # 首次出现
    assert review.timeline_label("big_money_low", 9.0, None) == "首日出现"
    # 昨天还在撤、今天转买
    assert review.timeline_label("flush_rebound", -3.0, {"bucket": "distribution"}) == "昨日在撤·今日转买"


def test_seat_structure_detects_rotation() -> None:
    assert review.seat_structure(["A", "B"], ["A", "B", "C"]) == "老席位继续"
    assert review.seat_structure(["A", "D"], ["A", "B"]) == "老席位+新资金接替"
    assert review.seat_structure(["X", "Y"], ["A", "B"]) == "全新资金接替"
    assert review.seat_structure(["X"], []) == "无历史席位"


def test_risk_notes_flag_20cm_and_deep_drop_first_board() -> None:
    notes = review.risk_notes("301132", 20.0, _ctx(dd120=-0.32), "big_money_low")
    assert any("20cm" in note for note in notes)
    assert any("深跌后首板" in note for note in notes)
    # 主板涨停不算 20cm 风险
    assert not any("20cm" in note for note in review.risk_notes("600360", 10.0, _ctx(dd120=-0.47), "big_money_low"))
    # 高位涨停单独提示
    assert any("高位涨停" in note for note in review.risk_notes("000530", 10.03, _ctx(dd120=-0.01), "big_money_high"))


def test_position_reports_prior_high_and_its_date() -> None:
    series = [
        ("2026-11-10", 20.0, 5.0),
        ("2026-11-11", 18.0, -10.0),
        ("2026-11-12", 15.0, -16.7),
        ("2026-11-13", 12.0, -20.0),
    ]
    pos = review.position(series, 12.0, "600000", "2026-11-13")
    assert pos["high120"] == 20.0
    assert pos["high120_date"] == "2026-11-10"
    assert pos["dd120"] == pytest.approx(12.0 / 20.0 - 1)
    assert pos["dd60"] == pytest.approx(12.0 / 20.0 - 1)


# ---------------------------------------------------------------- 情绪档 / 常客联动


def test_label_breadth_by_limit_down_count() -> None:
    assert review.label_breadth(91, 0.06) == "退潮"
    assert review.label_breadth(60, 0.2) == "退潮"
    assert review.label_breadth(45, 0.2) == "偏弱"
    assert review.label_breadth(20, 0.3) == "中性"
    assert review.label_breadth(5, 0.3) == "偏暖"
    # 跌停不多但普涨（上涨占比高）也算偏暖
    assert review.label_breadth(20, 0.65) == "偏暖"


def test_build_marks_regulars_and_carries_breadth(cache_env, monkeypatch) -> None:
    day = "2026-11-20"
    events = [
        {"date": day, "code": "000001", "name": "平安银行", "close": 10.0, "change_pct": 10.0,
         "net_buy": 30_000_000.0, "turnover": 12.0, "reason": "涨幅"},
    ]
    seats = [
        {"date": day, "code": "000001", "side": "buy", "agency": "某游资营业部A", "buy": 20_000_000},
        {"date": day, "code": "000001", "side": "buy", "agency": "某游资营业部B", "buy": 15_000_000},
    ]
    _write_day(cache_env, day, events, seats)
    monkeypatch.setattr(review, "regular_counts", lambda day, window=60: {"000001": 27})
    monkeypatch.setattr(
        review, "market_breadth",
        lambda day: {"total": 5000, "limit_down": 91, "limit_up": 30, "adv_ratio": 0.06,
                     "median_pct": -5.11, "label": "退潮"},
    )
    monkeypatch.setattr(review, "turn_signal", lambda day: {})  # 走本地口径回退分支

    payload = review.build(day)
    row = payload["rows"][0]
    assert row["appearances_60d"] == 27
    assert row["is_regular"] is True
    assert payload["breadth"]["label"] == "退潮"

    markdown = review.render(payload)
    # 没有转折信号时退化为本地口径情绪档
    assert "情绪（本地口径）：**退潮**" in markdown
    assert "左侧/退潮阶段" in markdown
    assert "今日观察档 × 常客" in markdown
    assert "上榜(10/60)" in markdown
    assert "0/27" in markdown  # 近10日 0 次 / 近60日 27 次


# ---------------------------------------------------------------- 板块 / 明日清单


def test_sector_hits_groups_by_industry() -> None:
    rows = [
        {"code": "600360", "name": "华微电子", "industry": "半导体"},
        {"code": "301660", "name": "粤芯半导体", "industry": "半导体"},
        {"code": "002086", "name": "东方海洋", "industry": "渔业"},
        {"code": "000001", "name": "平安银行", "industry": ""},
    ]
    hits = review._sector_hits(rows)
    assert hits[0]["industry"] == "半导体"
    assert hits[0]["count"] == 2
    assert hits[1]["industry"] == "渔业"
    assert all(item["industry"] for item in hits)  # 空行业不统计


def test_render_includes_sectors_and_checklist(cache_env) -> None:
    day = "2026-11-20"
    events = [
        {"date": day, "code": "000001", "name": "平安银行", "close": 10.0, "change_pct": -10.0,
         "net_buy": 30_000_000.0, "turnover": 20.0, "reason": "跌幅"},
    ]
    seats = [
        {"date": day, "code": "000001", "side": "buy", "agency": "某游资营业部A", "buy": 20_000_000},
        {"date": day, "code": "000001", "side": "buy", "agency": "某游资营业部B", "buy": 15_000_000},
    ]
    _write_day(cache_env, day, events, seats)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(review, "regular_counts", lambda day, window=60: {})
    monkeypatch.setattr(review, "market_breadth", lambda day: {"limit_down": 10, "limit_up": 30,
                                                               "adv_ratio": 0.5, "median_pct": 0.1,
                                                               "label": "中性"})
    monkeypatch.setattr(review, "turn_signal", lambda day: {"verdict": "confirmed", "label": "确认（右侧）",
                                                            "advice": "可以分批", "score": 1.0,
                                                            "red": [], "green": ["limit_down"]})
    monkeypatch.setattr(review, "review_sectors", lambda day: [{"industry": "半导体", "limit_up": 6,
                                                                "broken": 1, "board_change": -0.82,
                                                                "leader": "满坤科技"}])
    monkeypatch.setattr(review, "industry_of", lambda day, codes: {"000001": "半导体"})
    try:
        payload = review.build(day)
        markdown = review.render(payload)
    finally:
        monkeypatch.undo()

    assert "转折信号：**确认（右侧）**" in markdown
    assert "板块" in markdown and "半导体" in markdown
    assert "明日验证清单" in markdown
    assert "净买转负 / 跌破今日低点" in markdown
