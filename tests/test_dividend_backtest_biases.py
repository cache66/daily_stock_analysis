"""吃股息回测的三条已知偏差：接缝修复、退市股组装、基本面覆盖（离线，不触网）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.backtest_dividend_income import (  # noqa: E402
    line_is_clean,
    repair_seam_series,
)
from scripts.dividend_delisted_universe import (  # noqa: E402
    build_stream,
    load_delisted_basic,
)


def _seam_series() -> list:
    """前 5 天 10 元（复权口径 A），第 6 天起整体 +40%（切到口径 B），末段再涨 3.571%。"""
    return [10.0] * 5 + [14.0] * 5 + [14.5] * 3


def test_repair_seam_series_removes_jump_and_keeps_segment_returns() -> None:
    closes = _seam_series()
    fixed, count = repair_seam_series(closes)

    assert count == 1
    assert line_is_clean(fixed), "修复后不应再残留 >30% 跳变"

    original = np.asarray(closes, dtype=float)
    repaired = np.asarray(fixed, dtype=float)
    # 接缝当天被抹平为 0（用容差，避免 14.0/1.4 的浮点误差）
    assert repaired[5] / repaired[4] - 1.0 == pytest.approx(0.0, abs=1e-12)
    # 段内相对收益不变：14.0 -> 14.5 与修复后 10.0 -> 10.3571 都是 +3.571%
    assert round(repaired[10] / repaired[6] - 1.0, 6) == round(14.5 / 14.0 - 1.0, 6)
    # 假跳变被抹掉后，整段累计涨幅应等于段内真实收益（而非保留 +40% 假涨的 +45%）
    assert round(repaired[-1] / repaired[0] - 1.0, 6) == round(14.5 / 14.0 - 1.0, 6)
    assert round(original[-1] / original[0] - 1.0, 6) == 0.45
    assert original.size == repaired.size


def test_repair_seam_series_leaves_clean_series_untouched() -> None:
    closes = [10.0, 10.2, 10.1, 10.5, 10.4]
    fixed, count = repair_seam_series(closes)

    assert count == 0
    assert list(fixed) == closes


def test_repair_seam_series_respects_max_repairs() -> None:
    # 5 处 +50% 跳变，max_repairs=2 只修 2 处，仍不干净
    closes = [10.0]
    for _ in range(5):
        closes.extend([closes[-1] * 1.5] * 2)
    fixed, count = repair_seam_series(closes, max_repairs=2)

    assert count == 2
    assert not line_is_clean(fixed)


def test_line_is_clean_uses_threshold() -> None:
    # 阈值是 |日收益| > 30%：+25% 干净，+35% 脏
    assert line_is_clean([10.0, 12.5])
    assert not line_is_clean([10.0, 13.5])
    # 恰好 30% 在浮点下不可精确表达（13/10-1 = 0.30000000000000004），
    # 与 history_quality.detect_seam_codes 的“> jump”语义保持一致：视为脏。
    assert not line_is_clean([10.0, 13.0])


def test_build_stream_aligns_and_sorts_cash_flows() -> None:
    frame = pd.DataFrame(
        {
            "end_date": ["2021-12-31", "2020-12-31", "2022-12-31"],
            "div_proc": ["实施", "实施", "实施"],
            "cash_div": [0.3, 0.2, 0.4],
            "cash_div_tax": [0.3, 0.2, 0.4],
            "ex_date": ["2022-06-10", "2021-06-10", "2023-06-10"],
        }
    )
    stream = build_stream(frame)

    assert len(stream["cash"]) == 3
    assert list(stream["cash"]) == [0.2, 0.3, 0.4], "必须按除权日升序排列"
    assert list(stream["ex_dates"]) == sorted(stream["ex_dates"])
    assert list(np.round(stream["cum"], 4)) == [0.0, 0.2, 0.5, 0.9]
    assert stream["dividend_df"]["ex_date"].is_monotonic_increasing


def test_build_stream_drops_rows_without_cash_or_ex_date() -> None:
    frame = pd.DataFrame(
        {
            "end_date": ["2021-12-31", "2022-12-31"],
            "div_proc": ["实施", "实施"],
            "cash_div": [0.0, 0.25],
            "cash_div_tax": [0.0, 0.25],
            "ex_date": ["2021-06-10", ""],
        }
    )
    stream = build_stream(frame)
    assert len(stream["cash"]) == 0
    assert list(stream["cum"]) == [0.0]


def test_build_stream_handles_empty_frame() -> None:
    stream = build_stream(pd.DataFrame())
    assert len(stream["cash"]) == 0
    assert stream["dividend_df"].empty
    assert list(stream["cum"]) == [0.0]


def test_load_delisted_basic_builds_ts_code() -> None:
    universe = pd.DataFrame(
        {
            "code": ["603133", "000001", "300750"],
            "name": ["退市碳元", "退市某股", "退市另一只"],
            "ipo_date": ["2017-03-20"] * 3,
            "out_date": ["2024-07-03"] * 3,
        }
    )
    info = load_delisted_basic(universe)

    assert info["603133"]["ts_code"] == "603133.SH"
    assert info["000001"]["ts_code"] == "000001.SZ"
    assert info["300750"]["ts_code"] == "300750.SZ"
    assert info["603133"]["name"] == "退市碳元"


def test_load_delisted_basic_skips_non_numeric_code() -> None:
    universe = pd.DataFrame({"code": ["", "abc"], "name": ["x", "y"]})
    assert load_delisted_basic(universe) == {}
