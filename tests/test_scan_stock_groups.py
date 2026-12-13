# -*- coding: utf-8 -*-
"""股票分组扫描脚本：配置与筛选掩码的轻量回归。"""

from __future__ import annotations

from argparse import Namespace

import pandas as pd

from scripts import scan_stock_groups as scan


def _args(screen: str) -> Namespace:
    return Namespace(
        screen=screen,
        min_roe=5.0,
        min_amount_yi=2.0,
        max_vol=25.0,
        max_dd=8.0,
        min_amp=2.5,
        min_dy=4.0,
        min_up20=12,
        min_streak=4,
        min_r20=8.0,
        include_financial=False,
    )


def _base_row(**overrides) -> dict:
    row = {
        "code": "600000",
        "name": "示例股份",
        "industry": "测试行业",
        "np": 1e9,
        "roe": 12.0,
        "eps": 1.0,
        "data_quality": "ok",
        "amount_yi": 3.0,
        "vol": 20.0,
        "dd": -5.0,
        "np_yoy": 10.0,
        "rev_yoy": 5.0,
        "since_cycle": 2.0,
        "amp": 3.0,
        "dy": 4.5,
        "up20": 13,
        "max_streak": 5,
        "r20": 9.0,
    }
    row.update(overrides)
    return row


def test_watchlist_codes_are_valid_and_unique() -> None:
    payload = scan.load_watchlist(scan.DEFAULT_WATCHLIST)
    groups = payload["groups"]
    assert {"steady_low_vol", "high_dividend", "steady_upstreak", "bank_leaders", "bank_laggards"} <= set(groups)
    for name, group in groups.items():
        codes = [str(stock["code"]) for stock in group["stocks"]]
        assert len(codes) == len(set(codes)), f"{name} 有重复代码"
        assert all(scan._valid_a_share(code) for code in codes), f"{name} 有非 A 股代码"


def test_screen_masks_keep_only_matching_profiles() -> None:
    frame = pd.DataFrame(
        [
            _base_row(),
            _base_row(code="600001", np=-1, dy=5.0),
            _base_row(code="600002", data_quality="local_data_suspect"),
            _base_row(code="600003", up20=8, max_streak=2),
        ]
    )
    assert scan._screen_mask(frame, _args("steady")).sum() == 2
    assert scan._screen_mask(frame, _args("dividend")).sum() == 2
    assert scan._screen_mask(frame, _args("upstreak")).sum() == 1


def test_md_table_handles_suspect_and_missing_values() -> None:
    table = scan._md_table(
        [
            {
                "code": "601398",
                "name": "工商银行",
                "industry": "银行Ⅱ",
                "close": 9.05,
                "r20": None,
                "up20": None,
                "max_streak": None,
                "data_quality": "local_data_suspect",
            }
        ]
    )
    assert "工商银行" in table
    assert "本地行情疑似异常" in table
    assert "—/20" in table
