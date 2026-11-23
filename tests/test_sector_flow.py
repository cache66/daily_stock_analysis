# -*- coding: utf-8 -*-
"""板块资金流与涨跌归因的离线测试（不联网）。"""

from __future__ import annotations

import pytest

from src.services import sector_flow_service as flow
from src.services import weekly_review_service as weekly
from src.services import weekly_review_charts as charts


def _row(**overrides):
    base = {
        "industry": "银行",
        "net_3d": 10.0,
        "net_5d": 60.0,
        "net_10d": 20.0,
        "net_20d": -10.0,
        "chg_5d": 0.025,
        "chg_15d": 0.02,
        "amount_yi": 450.0,
        "leader": "工商银行",
        "leader_chg": 0.033,
        "up": 23,
        "down": 19,
        "news": [],
    }
    base.update(overrides)
    return base


def test_as_fraction_converts_percent_points() -> None:
    assert flow._as_fraction(2.55) == pytest.approx(0.0255)
    assert flow._as_fraction(None) is None


def test_window_return_uses_sorted_history() -> None:
    history = [
        {"date": "2026-11-10", "close": 100.0, "amount": 1.0},
        {"date": "2026-11-11", "close": 102.0, "amount": 1.0},
        {"date": "2026-11-12", "close": 104.0, "amount": 1.0},
        {"date": "2026-11-13", "close": 106.0, "amount": 1.0},
        {"date": "2026-11-16", "close": 108.0, "amount": 1.0},
        {"date": "2026-11-17", "close": 110.0, "amount": 1.0},
    ]
    assert flow.window_return(history, "2026-11-17", 5) == pytest.approx(110 / 100 - 1)
    assert flow.window_return(history, "2026-11-17", 2) == pytest.approx(110 / 106 - 1)
    assert flow.window_return(history, "2026-11-17", 50) is None


def test_amount_trend_compares_last_five_days() -> None:
    history = [
        {"date": f"2026-11-{day:02d}", "close": 100.0, "amount": 10.0} for day in range(2, 12)
    ]
    history += [{"date": f"2026-11-{day:02d}", "close": 100.0, "amount": 20.0} for day in range(12, 17)]
    trend = flow._amount_trend(history, "2026-11-16")
    assert trend == pytest.approx(100.0 / 50.0 - 1)


def test_classify_covers_four_quadrants() -> None:
    assert "资金推动（钱涨人涨）" in flow.classify(_row())
    assert "钱进价跌（承接/护盘）" in flow.classify(_row(chg_5d=-0.06))
    assert "价涨价走（拉高派发风险）" in flow.classify(_row(net_5d=-20.0, chg_5d=0.03))
    assert "钱走价跌（撤离）" in flow.classify(_row(net_5d=-20.0, chg_5d=-0.05))


def test_classify_marks_persistent_flows() -> None:
    inflow = flow.classify(_row(net_3d=5.0, net_5d=10.0, net_20d=8.0))
    assert "三窗口持续净流入" in inflow
    outflow = flow.classify(_row(net_3d=-5.0, net_5d=-10.0, net_20d=-8.0, chg_5d=-0.05))
    assert "三窗口持续净流出" in outflow


def test_classify_returns_empty_without_data() -> None:
    assert flow.classify({"industry": "x"}) == []


def test_verdict_is_specific_not_vague() -> None:
    assert flow._verdict(_row()) == "钱涨人涨：周内转强，看能否延续"
    persistent = flow._verdict(_row(net_3d=5.0, net_5d=10.0, net_20d=8.0))
    assert persistent == "资金连续买、价格也涨：主线"
    assert flow._verdict(_row(net_5d=-20.0, chg_5d=-0.05)) == "钱走价跌：撤离中"
    assert flow._verdict({"industry": "x"}) == "数据不足"


def test_news_relevance_and_noise_filter() -> None:
    assert flow._is_noise("银行行业11月20日资金流向日报") is True
    assert flow._is_noise("工商银行，重夺A股市值冠军！") is False
    assert flow._is_relevant("工商银行，重夺A股市值冠军！", "银行", "工商银行") is True
    assert flow._is_relevant("银行板块午后走强", "银行", "工商银行") is True
    assert flow._is_relevant("某公司发布半年报", "半导体", "华微电子") is False


def test_rank_builds_four_lists() -> None:
    payload = {
        "sectors": [
            _row(industry="A", net_5d=100.0, chg_5d=0.02),
            _row(industry="B", net_5d=-100.0, chg_5d=-0.20),
            _row(industry="C", net_5d=10.0, chg_5d=-0.05),
        ]
    }
    ranking = flow.rank(payload, top_n=2)
    assert ranking["inflow"][0]["industry"] == "A"
    assert ranking["outflow"][0]["industry"] == "B"
    assert ranking["gainers"][0]["industry"] == "A"
    assert ranking["losers"][0]["industry"] == "B"


def test_flow_markdown_shows_all_windows() -> None:
    payload = {
        "coverage": {"windows": ["3日", "5日", "10日", "20日"], "sectors": 3},
        "sectors": [
            _row(industry="银行", net_5d=61.8, chg_5d=0.011),
            _row(industry="半导体", net_5d=-127.4, chg_5d=-0.1565, leader="华微电子", leader_chg=-0.02),
            _row(industry="白酒", net_5d=10.3, chg_5d=-0.0735, leader="贵州茅台"),
        ],
    }
    text = "\n".join(weekly._flow_markdown(payload))
    for column in ("5日涨跌", "15日涨跌", "3日净额", "5日净额", "10日净额", "20日净额", "结论"):
        assert column in text
    assert "+61.8亿" in text and "-127.4亿" in text


def test_why_markdown_quotes_news_and_admits_missing_news() -> None:
    payload = {
        "sectors": [
            _row(industry="银行", chg_5d=0.011, news=[
                {"title": "工商银行，重夺A股市值冠军！", "time": "2026-11-20 17:59:00"}]),
            _row(industry="半导体", net_5d=-127.4, chg_5d=-0.1565, news=[]),
        ]
    }
    text = "\n".join(weekly._why_markdown(payload, direction="up"))
    assert "工商银行 +3.30%" in text
    assert "重夺A股市值冠军" in text
    assert "不编原因" in text


def test_why_markdown_flags_all_negative_gainers() -> None:
    payload = {"sectors": [_row(industry="A", chg_5d=-0.02), _row(industry="B", chg_5d=-0.05)]}
    text = "\n".join(weekly._why_markdown(payload, direction="up"))
    assert "跌得少" in text


def test_html_contains_flow_and_why_sections() -> None:
    payload = {
        "week": ["2026-11-16", "2026-11-20"],
        "sentiment": [],
        "buckets": [],
        "flow": {
            "coverage": {"windows": ["5日"]},
            "sectors": [
                _row(industry="银行", chg_5d=0.011, net_5d=61.8, news=[
                    {"title": "工商银行，重夺A股市值冠军！", "time": "2026-11-20 17:59:00"}]),
                _row(industry="半导体", chg_5d=-0.1565, net_5d=-127.4, leader="华微电子"),
            ],
        },
        "structure": {},
        "ledger": [],
        "ledger_prev": [],
        "movers": {"winners": [], "losers": [], "count": 0},
        "regulars": [],
        "pending": [],
        "carry": [],
    }
    html = charts.render_weekly_html(payload)
    assert "② 板块大单资金" in html
    assert "③ 这周涨得好的板块" in html
    assert "④ 这周跌得厉害的板块" in html
    assert "重夺A股市值冠军" in html
    assert "61.8" in html or "+62" in html
