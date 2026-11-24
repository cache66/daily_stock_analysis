# -*- coding: utf-8 -*-
"""快讯有用性打标：回购/增持/人事/会晤是噪音，政策/行业/经营才是要看的东西。"""

from __future__ import annotations

from src.services.news_quality import classify, rank, summarize


def test_repurchase_and_increase_are_noise() -> None:
    for title in (
        "燕东微：董事长提议回购5000万至8000万元股份",
        "锦浪科技：拟2500万元至5000万元回购股份",
        "亚太科技：控股股东一致行动人周津伊增持635.19万股，权益变动触及1%整数倍",
        "国联民生：控股股东国联集团累计增持0.17%股份",
        "某公司：董事辞职",
    ):
        assert classify(title)["category"] == "noise", title


def test_political_meeting_is_noise() -> None:
    assert classify("李强同澳大利亚总理阿尔巴尼斯举行第十一轮中澳总理年度会晤")["category"] == "noise"


def test_policy_beats_noise_keywords() -> None:
    """政策口径里提到回购仍然值得看，不能被噪音词吃掉。"""
    result = classify("证监会：进一步规范上市公司回购与减持行为")
    assert result["category"] == "policy"
    assert result["why"] == "证监会"


def test_industry_and_company_and_market() -> None:
    assert classify("工信部：加快推进算力基础设施规划")["category"] == "policy"
    assert classify("碳酸锂价格再度上涨，产业链供需收紧")["category"] == "industry"
    assert classify("某公司中标12亿元储能项目订单")["category"] == "company"
    assert classify("北向资金今日净流入58亿元")["category"] == "market"


def test_rank_drops_noise_and_orders_by_category() -> None:
    items = [
        {"title": "某公司：董事长提议回购股份", "published_at": "2026-11-20 09:00"},
        {"title": "某公司中标10亿元订单", "published_at": "2026-11-20 10:00"},
        {"title": "发改委发布新型储能规划", "published_at": "2026-11-20 11:00"},
        {"title": "行业库存降至低位，涨价预期升温", "published_at": "2026-11-20 12:00"},
    ]
    ranked = rank(items)

    assert len(ranked) == 3, "回购类默认丢弃"
    assert [row["category"] for row in ranked] == ["policy", "industry", "company"]


def test_rank_keeps_input_order_inside_category() -> None:
    items = [
        {"title": "发改委：推进重大项目", "published_at": "2026-11-20 09:00"},
        {"title": "工信部：发布算力规划", "published_at": "2026-11-20 10:00"},
    ]
    ranked = rank(items)
    assert [row["title"] for row in ranked] == ["发改委：推进重大项目", "工信部：发布算力规划"]


def test_central_bank_open_market_operation_is_market_not_noise() -> None:
    """央行逆回购是资金面动作，不能因为含「回购」两个字被当成公司回购丢掉。"""
    assert classify("央行开展2875亿元7天期逆回购操作")["category"] == "market"


def test_summarize_counts_including_noise() -> None:
    items = [
        {"title": "某公司回购股份"},
        {"title": "某公司回购股份（另一条）"},
        {"title": "发改委发布规划"},
    ]
    counts = summarize(items)
    assert counts["noise"] == 2
    assert counts["policy"] == 1


def test_stock_codes_are_extracted() -> None:
    tags = classify("燕东微(688172.SH)：中标5亿元订单")
    assert "688172" in tags["stocks"]
