# -*- coding: utf-8 -*-
"""前复权回填：以最新价为锚、按 pct_chg 回推，除权日不能出现假跌。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backfill_adj_close as adj  # noqa: E402


def _rows(pairs, source: str = "tushare_raw_full"):
    """pairs: [(date, close, high, pct_chg)]"""
    return [(day, close, high, pct, source) for day, close, high, pct in pairs]


def test_no_dividend_keeps_raw_prices() -> None:
    rows = _rows(
        [
            ("2026-01-05", 10.0, 10.2, None),
            ("2026-01-06", 11.0, 11.2, 10.0),
            ("2026-01-07", 12.1, 12.3, 10.0),
        ]
    )
    out = adj._factor_series(rows)
    assert [round(item["close_adj"], 2) for item in out] == [10.0, 11.0, 12.1]
    assert all(abs(item["factor"] - 1.0) < 1e-9 for item in out)


def test_dividend_day_has_no_fake_drop() -> None:
    """除权日：原始价 10 → 9（-10%），但交易所 pct_chg=0，复权后应连续。"""
    rows = _rows(
        [
            ("2026-07-01", 10.0, 10.1, None),
            ("2026-07-02", 9.0, 9.1, 0.0),
            ("2026-07-03", 9.09, 9.2, 1.0),
        ]
    )
    out = adj._factor_series(rows)
    closes = [round(item["close_adj"], 2) for item in out]

    assert closes[1] == pytest.approx(9.0)
    assert closes[0] == pytest.approx(9.0), "除权前的价格要按 9.0 折算，不能留 10.0"
    assert closes[2] == pytest.approx(9.09)
    # 因子 = 复权价 / 原始价，除权前被缩放到 0.9
    assert out[0]["factor"] == pytest.approx(0.9, abs=1e-6)
    assert out[0]["high_adj"] == pytest.approx(9.09, abs=0.01)


def test_source_switch_without_pct_does_not_carry_level_jump() -> None:
    """跨数据源且缺 pct_chg：两个来源复权基准不同，不能把层级差当成收益。"""
    rows = [
        ("2026-01-05", 5.0, 5.0, None, "baostock_qfq_rebuild"),
        ("2026-01-06", 8.0, 8.0, None, "akshare_qfq_rebuild"),
        ("2026-01-07", 8.08, 8.1, 1.0, "akshare_qfq_rebuild"),
    ]
    out = adj._factor_series(rows)
    closes = [round(item["close_adj"], 2) for item in out]
    # 缺口按「0 收益」处理：跨源那天不算涨跌，前一日 = 8.08 / 1.01，而不是 5.0
    assert closes[1] == pytest.approx(8.0)
    assert closes[0] == pytest.approx(8.0, abs=0.02)


def test_empty_input() -> None:
    assert adj._factor_series([]) == []
