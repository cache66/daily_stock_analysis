# -*- coding: utf-8 -*-
"""龙虎榜情形分类回测的离线测试（只验证计算口径，不联网）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from scripts import backtest_lhb_patterns as bt


def _prices(rows):
    """rows: [(date, code, open, close, pct_chg)] → 与 add_features 同格式。"""
    frame = pd.DataFrame(rows, columns=["date", "code", "open", "close", "pct_chg"])
    frame["date"] = frame["date"].astype(str)
    frame["code"] = frame["code"].astype(str)
    return frame.sort_values(["code", "date"]).reset_index(drop=True)


def test_add_features_forward_returns_use_next_open_as_entry() -> None:
    rows = [
        ("2026-11-16", "000001", 10.0, 10.0, 0.0),
        ("2026-11-17", "000001", 9.5, 10.5, 5.0),   # 上榜日：T
        ("2026-11-18", "000001", 11.0, 11.55, 10.0),  # T+1
        ("2026-11-19", "000001", 11.6, 12.0, 3.9),
        ("2026-11-20", "000001", 12.1, 12.6, 5.0),
    ]
    frame = bt.add_features(_prices(rows))
    event = frame[frame["date"] == "2026-11-17"].iloc[0]
    # T+1 开盘进场：11.0 / 10.5 - 1
    assert event["gap"] == 11.0 / 10.5 - 1
    assert event["r1"] == 11.55 / 11.0 - 1
    assert event["r3"] == 12.6 / 11.0 - 1
    # 不可交易参考：T 收盘持到 T+1 收盘
    assert event["h1"] == 11.55 / 10.5 - 1


def test_add_features_turns_infinite_returns_into_nan() -> None:
    rows = [
        ("2026-11-17", "000002", 10.0, 10.0, 0.0),
        ("2026-11-18", "000002", 0.0, 9.0, -10.0),  # 异常开盘价：T+1 开盘为 0
        ("2026-11-19", "000002", 9.5, 9.6, 6.7),
    ]
    frame = bt.add_features(_prices(rows))
    returns = frame[["gap", "r1", "r3", "r5", "h1", "h3", "h5"]]
    assert not np.isinf(returns.to_numpy(dtype=float)).any()
    # 上榜日的 next_open 为 0（异常价）→ 该笔日内收益应为缺失，而不是 inf
    assert pd.isna(frame.loc[frame["date"] == "2026-11-17", "r1"].iloc[0])
    # 最后一天没有下一交易日 → gap 缺失
    assert pd.isna(frame.loc[frame["date"] == "2026-11-19", "gap"].iloc[0])


def test_market_regime_terciles_and_absolute_bins() -> None:
    rows = []
    for idx, day in enumerate(["2026-11-02", "2026-11-03", "2026-11-04"]):
        limit_down = [0, 30, 120][idx]
        for pos in range(limit_down):
            rows.append((day, f"{100000 + pos:06d}", 10.0, 10.0, -10.0))
        for pos in range(200 - limit_down):
            rows.append((day, f"{200000 + pos:06d}", 10.0, 10.2, 2.0))
    frame = bt.add_features(_prices(rows))
    regime = bt.market_regime(frame)
    assert regime.loc["2026-11-02", "ld"] == 0
    assert regime.loc["2026-11-04", "ld"] == 120
    labels = list(regime.loc[["2026-11-02", "2026-11-03", "2026-11-04"], "ld_bucket"])
    assert labels == ["跌停少", "跌停中", "跌停多"]
    assert regime.loc["2026-11-04", "ld_abs"] == ">100"


def test_summarize_reports_trim_mean_and_daily_equal_weight() -> None:
    rows = []
    for day in ("2026-11-02", "2026-11-03"):
        for pos in range(20):
            rows.append(
                {"date": day, "code": f"{pos:06d}", "pattern": "p3_oversold_rebound",
                 "r3": 0.01, "r5": 0.01, "r1": 0.01, "gap": 0.0,
                 "excess_r3": 0.0, "excess_r5": 0.0}
            )
    rows.append(
        {"date": "2026-11-03", "code": "999999", "pattern": "p3_oversold_rebound",
         "r3": 3.0, "r5": 3.0, "r1": 3.0, "gap": 0.0, "excess_r3": 3.0, "excess_r5": 3.0}
    )
    stats = bt.summarize(pd.DataFrame(rows), "pattern")
    entry = stats[0]
    assert entry["n"] == 41
    # 去掉最高的 5%（那条 +300%）后应回到 +1%
    assert entry["trim_mean"] == 0.01 or abs(entry["trim_mean"] - 0.01) < 1e-9
    assert entry["daily_mean"] is not None


def test_classify_events_requires_enough_history(tmp_path) -> None:
    # 只有 3 根日线 → bars < MIN_BARS，应被丢弃
    rows = [
        ("2026-11-17", "000003", 10.0, 10.0, 0.0),
        ("2026-11-18", "000003", 10.0, 9.0, -10.0),
        ("2026-11-19", "000003", 9.0, 8.1, -10.0),
    ]
    prices = bt.add_features(_prices(rows))
    events = pd.DataFrame(
        [{"date": "2026-11-19", "code": "000003", "close": 8.1, "change_pct": -10.0, "net_buy": 1.0}]
    )
    assert bt.classify_events(events, prices).empty
