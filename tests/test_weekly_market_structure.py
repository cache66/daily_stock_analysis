# -*- coding: utf-8 -*-
"""周度市场结构的离线测试（不联网、不写库）。"""

from __future__ import annotations

import pandas as pd
import pytest

from src.services import weekly_market_structure as st
from src.services import weekly_review_charts as charts


def _frame(rows):
    frame = pd.DataFrame(rows)
    frame["amp"] = (frame["high"] - frame["low"]) / frame["close"]
    return frame


def test_limit_pct_by_board_and_st() -> None:
    assert st._limit_pct("600519") == 10.0
    assert st._limit_pct("300750") == 20.0
    assert st._limit_pct("688111") == 20.0
    assert st._limit_pct("830799") == 30.0
    assert st._limit_pct("600519", "ST茅台") == 5.0
    assert st._is_bse("920157") is True
    assert st._is_bse("600519") is False


def test_stock_week_uses_week_end_close() -> None:
    """回归：groupby().last() 依赖行序，必须按日期排序才取到周末收盘。"""
    frame = _frame(
        [
            {"code": "000001", "date": "2026-11-13", "close": 10.0, "pct_chg": 0.0,
             "amount": 100.0, "high": 10.5, "low": 9.5},
            {"code": "000001", "date": "2026-11-19", "close": 8.0, "pct_chg": -20.0,
             "amount": 200.0, "high": 10.0, "low": 8.0},
            {"code": "000001", "date": "2026-11-20", "close": 9.0, "pct_chg": 12.5,
             "amount": 300.0, "high": 9.5, "low": 8.5},
        ]
    )
    # 故意打乱行序，模拟 SQL 未排序
    frame = frame.iloc[[2, 0, 1]].sort_values(["code", "date"]).reset_index(drop=True)
    out = st._stock_week(frame, ["2026-11-19", "2026-11-20"], "2026-11-13")
    assert out.loc["000001", "week_ret"] == pytest.approx(9.0 / 10.0 - 1)
    assert out.loc["000001", "amount"] == pytest.approx(500.0)


def test_stock_week_marks_missing_base_as_nan() -> None:
    frame = _frame(
        [{"code": "000002", "date": "2026-11-20", "close": 9.0, "pct_chg": 1.0,
          "amount": 100.0, "high": 9.2, "low": 8.8}]
    ).sort_values(["code", "date"])
    out = st._stock_week(frame, ["2026-11-20"], "2026-11-13")
    assert pd.isna(out.loc["000002", "week_ret"])


def _sector(**overrides):
    base = dict(industry="半导体", n=100, week_ret=-0.13, prev_week_ret=0.01,
                amount_yi=1000.0, share=15.0, prev_share=13.0, share_delta=2.0,
                up_ratio=0.2, amp=0.08, limit_up=7, limit_down=5)
    base.update(overrides)
    return base


def test_classify_crowded_but_not_rising() -> None:
    tags = st._classify(_sector(), universe_median=-0.12, amp_cut=0.05)
    assert "抱团未涨" in tags
    assert "博弈中" in tags


def test_classify_true_crowding_needs_price_strength() -> None:
    row = _sector(week_ret=0.05, share_delta=0.5, limit_up=6)
    assert "抱团" in st._classify(row, universe_median=-0.02, amp_cut=0.9)


def test_classify_absorbing_without_price_and_fading() -> None:
    absorbing = _sector(industry="证券", week_ret=-0.02, share_delta=0.3, limit_up=0)
    assert st._classify(absorbing, universe_median=-0.05, amp_cut=0.9) == ["吸金未涨"]
    fading = _sector(industry="通信设备", week_ret=-0.16, share_delta=-1.2, limit_up=0)
    assert st._classify(fading, universe_median=-0.05, amp_cut=0.9) == ["失血"]


def test_classify_deserted_requires_low_share_and_flat_price() -> None:
    road = _sector(industry="铁路", week_ret=-0.009, share=0.16, share_delta=0.01,
                   up_ratio=0.4, limit_up=0, limit_down=0, amp=0.01)
    assert "路边" in st._classify(road, universe_median=-0.12, amp_cut=0.9)
    busy = _sector(industry="银行", week_ret=0.012, share=0.5, share_delta=0.01,
                   up_ratio=0.9, limit_up=0, limit_down=0, amp=0.01)
    assert "路边" not in st._classify(busy, universe_median=-0.12, amp_cut=0.9)


def test_summarize_builds_rankings_and_tags() -> None:
    payload = {
        "sectors": [
            _sector(industry="A", week_ret=0.03, share=1.0, tags=["抱团"]),
            _sector(industry="B", week_ret=-0.20, share=5.0, tags=["失血"]),
            _sector(industry="C", week_ret=-0.05, share=9.0, tags=[]),
        ],
        "focus": [_sector(industry="银行", week_ret=0.01, share=2.0)],
    }
    summary = st.summarize(payload)
    assert [row["industry"] for row in summary["leaders"]] == ["A", "C", "B"]
    assert [row["industry"] for row in summary["laggards"]] == ["B", "C", "A"]
    assert summary["by_amount"][0]["industry"] == "C"
    assert summary["tags"]["抱团"][0]["industry"] == "A"
    assert summary["focus"][0]["industry"] == "银行"


def test_render_markdown_handles_empty_and_full_payload() -> None:
    assert "没有可用的结构数据" in st.render_markdown({"week": [], "sectors": []})
    payload = {
        "week": ["2026-11-16", "2026-11-20"],
        "universe": {"stocks": 5000, "median_ret": -12.0, "up_ratio": 0.08,
                     "amount_yi": 70000.0, "prev_amount_yi": 80000.0,
                     "limit_up": 160, "limit_down": 351},
        "baskets": [{"key": "dividend_proxy", "label": "红利代理", "n": 186,
                     "week_ret": -0.0098, "prev_week_ret": -0.0083,
                     "amount_yi": 3000.0, "up_ratio": 0.5}],
        "sectors": [_sector(industry="半导体", tags=["抱团未涨"])],
        "focus": [_sector(industry="半导体", tags=["抱团未涨"])],
        "crowding": {"cr20": 11.2, "hhi": 515.2, "leaders": [
            {"code": "603986", "name": "兆易创新", "industry": "半导体",
             "amount_yi": 120.0, "week_ret": -0.1}]},
    }
    text = st.render_markdown(payload, level=3)
    assert text.startswith("### ")
    assert "红利代理" in text
    assert "抱团未涨" in text
    assert "成交额前 20 只占全市场 11.2%" in text


def test_svg_bars_formats_and_scales() -> None:
    rows = [{"industry": "银行", "week_ret": 0.0125}, {"industry": "半导体", "week_ret": -0.13}]
    svg = charts._svg_bars(rows, label_key="industry", value_key="week_ret")
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "+1.25%" in svg and "-13.00%" in svg
    pp_svg = charts._svg_bars(
        [{"industry": "元件", "share_delta": 1.81}], label_key="industry",
        value_key="share_delta", value_fmt="pp",
    )
    assert "+1.81pp" in pp_svg
    assert charts._svg_bars([], label_key="industry", value_key="week_ret") == ""


def test_render_weekly_html_includes_all_sections() -> None:
    weekly = {
        "week": ["2026-11-16", "2026-11-20"],
        "generated_at": "2026-11-20 22:00",
        "sentiment": [{"date": "2026-11-16", "label": "出清中（左侧）", "score": 0.5,
                       "limit_down": 60, "limit_up": 32, "seal_rate": 0.66}],
        "verdict_counts": {"出清中（左侧）": 5},
        "buckets": [{"bucket": "big_money_low", "count": 61, "per_day": 12.2}],
        "structure": {
            "week": ["2026-11-16", "2026-11-20"],
            "universe": {"stocks": 5218, "median_ret": -12.04, "up_ratio": 0.08,
                         "amount_yi": 70383.4, "prev_amount_yi": 81689.2,
                         "limit_up": 160, "limit_down": 351},
            "baskets": [{"key": "dividend_proxy", "label": "红利代理", "n": 186,
                         "week_ret": -0.0098, "prev_week_ret": -0.0083,
                         "amount_yi": 3000.0, "up_ratio": 0.5}],
            "sectors": [_sector(industry="半导体", tags=["抱团未涨", "博弈中"])],
            "focus": [_sector(industry="半导体", tags=["抱团未涨"])],
            "crowding": {"cr20": 11.2, "hhi": 515.2, "leaders": [
                {"code": "603986", "name": "兆易创新", "industry": "半导体",
                 "amount_yi": 120.0, "week_ret": -0.1}]},
        },
        "ledger": [{"label": "龙虎榜·跌停后有人接", "kind": "前向", "n": 2, "matured": 1,
                    "ret1": {"mean": 0.01}, "ret3": {"mean": 0.05, "win": 1.0}}],
        "ledger_prev": [],
        "movers": {"winners": [{"code": "002148", "date": "2026-11-17",
                                "label": "龙虎榜·有资金玩(位置不高)", "ret3": 0.2}],
                   "losers": [], "count": 1},
        "regulars": [{"code": "000530", "name": "冰山冷热", "days": 5}],
        "pending": [],
        "carry": [{"code": "002086", "name": "东方海洋", "bucket": "flush_rebound",
                   "change_pct": 9.97, "timing": "已启动·今天难"}],
    }
    html = charts.render_weekly_html(weekly)
    for heading in ("① 一周情绪轨迹", "② 板块大单资金", "⑤ 风格与抱团", "⑥ 账本", "⑦ 本周名单", "⑧ 下周观察"):
        assert heading in html
    assert "红利代理" in html
    assert "+1.81pp" not in html  # 单行业 share_delta=2.0 → +2.00pp


def test_render_weekly_html_without_structure() -> None:
    html = charts.render_weekly_html({"week": ["2026-11-16", "2026-11-20"]})
    assert "② 钱的走向" in html
    assert "本周结构数据缺失" in html
