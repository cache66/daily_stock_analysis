# -*- coding: utf-8 -*-
"""每日触发扫描（§8.6.3）：口径正确性。

重点守用户口径：
1. 超跌是「10 日级」：短线急涨后急跌并止跌（先涨 ≥30%、峰后 ≤-25% 且 ≤10 日）；
   不是「40/60 日一路跌多少」那种一年到头都有一千多只的口径；
2. 长期跌太多的（40 日 ≤-45%）只在「跌不动」时才列，且必须小盘 + 高换手（机构股弹不动）；
3. 横盘 ≥10 天且近期不再创新低；
4. 走强要量比+涨幅，且分质量层（大票/有业绩 vs 其余）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scan_triggers as st  # noqa: E402


def _bars(closes, *, lows=None, opens=None, highs=None, volumes=None, amounts=None, pct=None, start_day=1):
    lows = lows if lows is not None else list(closes)
    opens = opens if opens is not None else list(closes)
    highs = highs if highs is not None else list(closes)
    volumes = volumes if volumes is not None else [1000.0] * len(closes)
    amounts = amounts if amounts is not None else [1e8] * len(closes)
    pct = pct if pct is not None else [None] * len(closes)
    return [
        {
            "date": f"2026-01-{start_day + index:02d}",
            "open": opens[index],
            "close": close,
            "low": lows[index],
            "high": highs[index],
            "volume": volumes[index],
            "amount": amounts[index],
            "pct_chg": pct[index],
            "volume_ratio": None,
        }
        for index, close in enumerate(closes)
    ]


@pytest.fixture(scope="module")
def config():
    return st.load_config()


def test_classify_board_and_index_codes(config) -> None:
    assert st.classify_board("600519", config) == "main"
    assert st.classify_board("000001", config) == "main"
    assert st.classify_board("300750", config) == "chinext"
    assert st.classify_board("688981", config) == "star"
    assert st.classify_board("830799", config) == "bse"
    assert st.classify_board("900901", config) is None, "B 股不在映射里，不参与"


def test_drawdown_beats_fixed_window_when_decline_persists(config) -> None:
    """用户口径：5 日 -30% 之后第 6 天继续跌，回撤应更深，不能被固定窗口漏掉。"""
    closes = [100.0]
    for _ in range(20):
        closes.append(round(closes[-1] * 0.98, 4))  # 每天 -2%，连跌 20 天
    drawdown, days = st.peak_drawdown(closes, 60)
    fixed_five_day = (closes[-1] / closes[-6] - 1) * 100

    assert drawdown == pytest.approx(-33.24, abs=0.1)
    assert fixed_five_day == pytest.approx(-9.61, abs=0.1)
    assert drawdown < fixed_five_day, "回撤口径必须覆盖更长的下跌"
    assert days == 20


def test_drawdown_ignores_short_history() -> None:
    assert st.peak_drawdown([10.0, 9.0, 8.0], 60) == (None, None)


def test_stall_requires_ten_days_and_no_new_low(config) -> None:
    flat = [10.0, 10.2, 9.9, 10.1, 10.0, 10.05, 10.1, 9.95, 10.0, 10.02, 10.01]
    lows = [9.95, 9.98, 9.85, 9.9, 9.95, 10.0, 10.0, 9.9, 9.95, 9.98, 9.99]
    hit = st.detect_stall(flat, lows, config["stall"])
    assert hit is not None
    assert hit["stall_days"] == 10
    assert hit["range_pct"] <= 5.0

    # 区间太大 → 不算横盘（振幅 11.6%）
    wide = [9.5, 10.4, 9.6, 10.5, 9.7, 10.45, 9.8, 10.5, 9.9, 10.4, 10.38]
    assert st.detect_stall(wide, wide, config["stall"]) is None

    # 最近 3 天还在创新低 → 不算跌不动
    breaking = [10.0, 10.2, 9.9, 10.1, 10.0, 10.05, 10.1, 9.95, 10.0, 9.9, 9.75]
    assert st.detect_stall(breaking, breaking, config["stall"]) is None


def test_breakout_needs_volume_ratio_and_change(config) -> None:
    cfg = config["breakout"]
    bars = _bars([10.0, 10.0, 10.0, 10.0, 10.0, 10.5], volumes=[1000, 1000, 1000, 1000, 1000, 2000])
    bars[-2]["date"], bars[-1]["date"] = "2026-12-04", "2026-12-07"  # 周五 → 周一
    hit = st.detect_breakout(bars, cfg)
    assert hit is not None
    assert hit["volume_ratio"] == pytest.approx(2.0)
    assert hit["chg_pct"] == pytest.approx(5.0)
    assert hit["move"] == {"start_date": "2026-12-04", "end_date": "2026-12-07",
                           "trading_days": 1, "change_pct": 5.0, "pct_per_day": 5.0}

    weak = _bars([10.0, 10.0, 10.0, 10.0, 10.0, 10.5], volumes=[1000, 1000, 1000, 1000, 1000, 1100])
    assert st.detect_breakout(weak, cfg) is None, "量比不够不算走强"

    low_chg = _bars([10.0, 10.0, 10.0, 10.0, 10.0, 10.1], volumes=[1000] * 5 + [3000])
    assert st.detect_breakout(low_chg, cfg) is None, "涨幅不够不算走强"


def test_quality_gate_large_cap_or_earnings(config) -> None:
    # 20 日均额 ≥ 5 亿 → 大票
    assert st.quality_tier([6.0e8] * 20, config, has_earnings_event=False) == "strong"
    # 小票且无业绩事件 → 必须次日确认
    assert st.quality_tier([1.0e8] * 20, config, has_earnings_event=False) == "weak"
    # 小票但有业绩事件 → 算强
    assert st.quality_tier([1.0e8] * 20, config, has_earnings_event=True) == "strong"


LEMEI_CLOSES = [
    7.75, 9.30, 8.12, 7.82, 8.85, 8.27, 9.92, 10.48, 9.93, 10.35, 9.13, 9.53,
    10.24, 9.76, 11.16, 11.37, 11.88, 11.83, 11.34, 10.85, 9.47, 7.97, 7.33, 7.28,
]
LEMEI_OPENS = [
    9.20, 8.14, 8.77, 7.38, 7.63, 8.88, 8.50, 10.34, 10.45, 9.73, 10.10, 9.21,
    10.04, 9.68, 10.01, 11.40, 11.00, 11.80, 11.98, 11.65, 10.80, 9.25, 7.72, 7.19,
]


def test_crash_stall_matches_lemei_pattern(config) -> None:
    """用户点名的莱美药业：起涨 +52% → 6 日跌 -38% → 收阳止跌（小跌）。"""
    bars = _bars(LEMEI_CLOSES, opens=LEMEI_OPENS, amounts=[2.2e9] * len(LEMEI_CLOSES))
    hit = st.detect_crash_stall(bars, config["crash_stall"], nmc_yi=92.3)

    assert hit is not None
    assert hit["run_up_pct"] == pytest.approx(51.9, abs=1.0)
    assert hit["drop_pct"] == pytest.approx(-38.3, abs=0.5)
    assert hit["move"] == {"start_date": bars[16]["date"], "end_date": bars[-2]["date"],
                           "trading_days": 6, "change_pct": hit["drop_pct"], "pct_per_day": -6.38}
    assert hit["drop_days"] == 6
    assert hit["stall_pct"] == pytest.approx(-0.68, abs=0.1)
    # 用户口径（2026-12-09）：条目要说清从哪个高点、几个交易日跌了多少
    assert hit["peak_date"] and hit["trough_date"]
    reason = st.build_reason({**hit, "trigger": "crash_stall", "code": "600200"})
    assert "从高点" in reason and "个交易日" in reason and "起涨" in reason


def test_crash_stall_rejects_big_cap_and_unstable_tail(config) -> None:
    bars = _bars(LEMEI_CLOSES, opens=LEMEI_OPENS, amounts=[2.2e9] * len(LEMEI_CLOSES))
    assert st.detect_crash_stall(bars, config["crash_stall"], nmc_yi=800.0) is None, "大票弹不动"

    # 最后一根还在跌 -6% → 不是止跌
    dropping = _bars(
        LEMEI_CLOSES[:-1] + [round(LEMEI_CLOSES[-2] * 0.94, 2)],
        opens=LEMEI_OPENS,
        amounts=[2.2e9] * len(LEMEI_CLOSES),
    )
    assert st.detect_crash_stall(dropping, config["crash_stall"], nmc_yi=92.3) is None


TIANXIAXIU_CLOSES = [
    4.63, 4.83, 4.85, 4.68, 4.74, 4.63, 4.17, 4.59, 4.68, 4.78, 4.99, 4.92, 4.83, 5.17, 5.46,
    5.02, 4.90, 4.70, 4.34, 4.21, 3.98, 3.74, 3.90, 3.93, 3.80, 3.78, 4.00, 4.19, 4.02, 4.12,
]
TIANXIAXIU_PCT = [
    -6.28, 4.32, 0.41, -3.51, 1.28, -2.32, -9.94, 10.07, 1.96, 2.14, 4.39, -1.40, -1.83,
    7.04, 5.61, -8.06, -2.39, -4.08, -7.66, -3.00, -5.46, -6.03, 4.28, 0.77, -3.31, -0.53,
    5.82, 4.75, -4.06, 2.49,
]


def test_crash_stall_rejects_slow_30pct_rise(config) -> None:
    """用户口径（2026-12-02）：天下秀这种慢涨 30% 不是「急涨」，不能算 crash_stall。"""
    bars = _bars(TIANXIAXIU_CLOSES, pct=TIANXIAXIU_PCT, amounts=[2.0e9] * len(TIANXIAXIU_CLOSES))
    assert st.detect_crash_stall(bars, config["crash_stall"], nmc_yi=74.5, board="main") is None

    # 同一根 K 线里给两根连续涨停（起涨段），才配得上「快速拉升」。
    fast = _bars(TIANXIAXIU_CLOSES, pct=TIANXIAXIU_PCT, amounts=[2.0e9] * len(TIANXIAXIU_CLOSES))
    for index in (7, 8):
        fast[index]["pct_chg"] = 10.0
    assert st.detect_crash_stall(fast, config["crash_stall"], nmc_yi=74.5, board="main") is not None


def test_sharp_drop_2d20_qualifies(config) -> None:
    """2 天跌 20% 就进榜；显示第 2 天跌破 20% 和跌速。"""
    closes = [10.0] * 7 + [10.0, 10.8, 10.0, 8.64]
    hit = st.detect_sharp_drop(_bars(closes), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert hit["peak_close"] == 10.8
    assert hit["peak_age_days"] == 2
    assert hit["drop_pct"] == pytest.approx(-20.0, abs=0.1)
    assert hit["days_to_20"] == 2
    assert hit["breach_drop_pct"] == pytest.approx(-20.0, abs=0.1)
    assert hit["crash_speed_pct_per_day"] == pytest.approx(10.0, abs=0.1)
    assert hit["today_pct"] == pytest.approx(-13.6, abs=0.1)
    assert "days_to_25" not in hit, "不再保留多档阶梯"
    assert hit["drop_1d_pct"] == pytest.approx(-7.41, abs=0.1)
    assert hit["drop_2d_pct"] == pytest.approx(-20.0, abs=0.1)
    reason = st.build_reason({**hit, "trigger": "sharp_drop", "close": 8.64, "code": "600200"})
    assert "第 2 天跌破 20%" in reason and "跌速 10.0%/天" in reason
    assert "平均日跌幅 10.00%/日" in reason and "今日 -13.6%" in reason
    assert "1日 -7.41%" in reason and "2日 -20.0%" in reason


def test_sharp_drop_3d25_qualifies_and_fast_rise(config) -> None:
    """3 天跌 25%：第 2 天就已跌破 20%，按跌速和保护性展示仍进榜。"""
    closes = [8.0] * 7 + [8.0, 12.0, 10.8, 9.6, 9.0]
    hit = st.detect_sharp_drop(_bars(closes), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert hit["peak_close"] == 12.0
    assert hit["peak_age_days"] == 3
    assert hit["drop_pct"] == pytest.approx(-25.0, abs=0.1)
    assert hit["move"] == {"start_date": "2026-01-09", "end_date": "2026-01-11",
                           "trading_days": 2, "change_pct": -20.0, "pct_per_day": -10.0}
    assert hit["days_to_20"] == 2
    assert hit["breach_drop_pct"] == pytest.approx(-20.0, abs=0.1)
    assert hit["run_up_pct"] == pytest.approx(50.0, abs=0.1)
    assert hit["fast_rise"] is True
    reason = st.build_reason({**hit, "trigger": "sharp_drop", "close": 9.0, "code": "002579"})
    assert "第 2 天跌破 20%" in reason
    assert "起涨 +50.0%（快速拉升）" in reason


def test_sharp_drop_excludes_star_board(config) -> None:
    """用户口径（2026-12-10）：先不展示科创板（688/689）。"""
    closes = [10.0] * 7 + [10.0, 10.8, 10.0, 8.64]
    bars = _bars(closes)
    assert st.detect_sharp_drop(bars, config["sharp_drop"], nmc_yi=50.0, board="star") is None
    assert st.detect_sharp_drop(bars, config["sharp_drop"], nmc_yi=50.0, board="main") is not None


def test_sharp_drop_current_drop_must_be_at_least_10(config) -> None:
    """先跌 25% 又反弹到只比高点低 5%：当前不超跌，不进榜。"""
    closes = [10.0, 12.0, 10.8, 9.6, 9.0, 11.4]
    assert st.detect_sharp_drop(_bars(closes), config["sharp_drop"]) is None


def test_sharp_drop_slow_decline_is_not_listed(config) -> None:
    """慢慢阴跌：总共跌 26.7%，但 5 天内只跌 16.7% → 不算急跌，交给长期下跌榜。"""
    closes = [10.0, 10.5] + [12.0, 11.6, 11.2, 10.8, 10.4, 10.0, 9.6, 9.2, 8.8]
    assert st.detect_sharp_drop(_bars(closes), config["sharp_drop"]) is None

    # 同样跌幅放到 2 天内完成 → 进榜
    fast = [10.0] * 7 + [10.0, 12.0, 10.0, 9.6]
    hit = st.detect_sharp_drop(_bars(fast), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert hit["days_to_20"] == 2
    assert hit["drop_pct"] == pytest.approx(-20.0, abs=0.1)
    assert hit["crash_speed_pct_per_day"] == pytest.approx(10.0, abs=0.1)


def test_sharp_drop_supports_short_history(config) -> None:
    """上市不足 10 根 K 线也要按实际窗口算。"""
    closes = [8.0, 10.0, 12.0, 10.8, 9.6, 9.0]
    hit = st.detect_sharp_drop(_bars(closes), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert hit["lookback_days"] == 6
    assert hit["peak_close"] == 12.0
    assert hit["peak_age_days"] == 3
    assert hit["drop_pct"] == pytest.approx(-25.0, abs=0.1)
    assert hit["days_to_20"] == 2


def test_sharp_drop_same_peak_uses_most_recent_occurrence(config) -> None:
    """同一最高价出现多次时取最近一次，避免把中间反弹也算进跌幅天数。"""
    closes = [10.0, 12.0, 10.0, 12.0, 9.0, 9.0]
    hit = st.detect_sharp_drop(
        _bars(closes),
        {**config["sharp_drop"], "lookback_days": 5},
        nmc_yi=50.0,
    )
    assert hit is not None
    assert hit["peak_close"] == 12.0
    assert hit["peak_age_days"] == 2
    assert hit["drop_pct"] == pytest.approx(-25.0, abs=0.1)
    assert hit["days_to_20"] == 1
    assert hit["crash_speed_pct_per_day"] == pytest.approx(25.0, abs=0.1)


def test_sharp_drop_uses_most_recent_qualifying_peak(config) -> None:
    """3 天跌破 25% 就从 3 天前的局部高点算，不被 10 日内更早的更高点拉长。"""
    closes = [10.0, 12.0, 10.0, 9.0, 12.0, 11.0, 10.0, 8.8]
    hit = st.detect_sharp_drop(_bars(closes), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert hit["peak_close"] == 12.0
    assert hit["peak_age_days"] == 3
    assert hit["drop_pct"] == pytest.approx(-26.67, abs=0.1)
    assert hit["days_to_20"] == 3
    assert hit["breach_drop_pct"] == pytest.approx(-26.67, abs=0.1)
    assert hit["crash_speed_pct_per_day"] == pytest.approx(8.89, abs=0.05)


def test_sharp_drop_marks_failed_rebound(config) -> None:
    """反弹 ≥6% 后次一交易日收跌，标记反弹失败，但不改变入榜/排序。"""
    closes = [92.0, 95.0, 100.0, 90.0, 84.0, 80.0, 86.0, 83.0, 81.0]
    hit = st.detect_sharp_drop(_bars(closes), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert "failed_rebound" in hit["rebound_flags"]
    assert hit["failed_rebound_pct"] == pytest.approx(7.5, abs=0.1)
    assert hit["failed_rebound_next_day_pct"] == pytest.approx(-3.49, abs=0.1)
    assert "反弹失败" in (hit["rebound_note"] or "")
    assert hit["spark_bars"] and hit["spark_bars"][-1][3] == pytest.approx(81.0)
    for open_, high, low, close in hit["spark_bars"]:
        assert high >= max(open_, close) and low <= min(open_, close)


def test_sharp_drop_marks_small_yang_repair(config) -> None:
    """连续 3 根小阳线标记为修复过程，不推断已经反转。"""
    closes = [95.0, 100.0, 90.0, 80.0, 80.5, 81.2, 82.0, 81.0]
    opens = [95.0, 100.0, 90.0, 80.0, 80.0, 80.4, 81.0, 82.0]
    hit = st.detect_sharp_drop(_bars(closes, opens=opens), config["sharp_drop"], nmc_yi=50.0)
    assert hit is not None
    assert "small_yang_repair" in hit["rebound_flags"]
    assert hit["small_yang_days"] == 3
    assert hit["small_yang_pct"] == pytest.approx(2.5, abs=0.1)
    assert "小阳修复" in (hit["rebound_note"] or "")
    assert "反弹失败" not in (hit["rebound_note"] or "")


def test_sharp_drop_sort_prefers_current_daily_drop_and_penalizes_today_rebound() -> None:
    """按当前自高点平均日跌幅排序；今日反弹排到仍下跌的后面；同日均再看当前跌幅。"""
    changhong = {
        "code": "000521", "drop_pct": -25.57, "peak_age_days": 3,
        "today_pct": -10.02, "breach_drop_pct": -25.57,
        "fast_rise": False, "run_up_pct": 26.0,
    }
    jinke = {
        "code": "000656", "drop_pct": -35.71, "peak_age_days": 7,
        "today_pct": -10.0, "breach_drop_pct": -20.41,
        "fast_rise": False, "run_up_pct": 30.0,
    }
    kalait = {
        "code": "301391", "drop_pct": -14.24, "peak_age_days": 3,
        "today_pct": 19.99, "breach_drop_pct": -28.53,
        "fast_rise": True, "run_up_pct": 50.0,
    }
    assert st.sharp_drop_sort_key(changhong) < st.sharp_drop_sort_key(jinke)
    assert st.sharp_drop_sort_key(jinke) < st.sharp_drop_sort_key(kalait)

    # -32%/4 天与 -24%/3 天都是 8%/日：当前累计跌幅更深优先
    same_avg_deeper = {**changhong, "code": "600003", "drop_pct": -32.0, "peak_age_days": 4}
    same_avg_shallower = {**changhong, "code": "600004", "drop_pct": -24.0, "peak_age_days": 3}
    assert st.sharp_drop_sort_key(same_avg_deeper) < st.sharp_drop_sort_key(same_avg_shallower)

    # 今日反弹的即使历史跌得急，也排在今日仍下跌的后面
    rebound = {**changhong, "code": "600005", "drop_pct": -30.0, "peak_age_days": 2, "today_pct": 5.0}
    still_falling = {**jinke, "code": "600006", "drop_pct": -20.0, "peak_age_days": 5, "today_pct": -1.0}
    assert st.sharp_drop_sort_key(still_falling) < st.sharp_drop_sort_key(rebound)

    deeper_breach = {**changhong, "code": "600007", "breach_drop_pct": -28.0}
    shallower_breach = {**changhong, "code": "600008", "breach_drop_pct": -24.0}
    assert st.sharp_drop_sort_key(deeper_breach) < st.sharp_drop_sort_key(shallower_breach)

    fast_rise = {**changhong, "code": "600009", "fast_rise": True}
    normal_rise = {**changhong, "code": "600010", "fast_rise": False}
    assert st.sharp_drop_sort_key(fast_rise) < st.sharp_drop_sort_key(normal_rise)


def _quick_pullback_bars(*, pullback=(12.6, 12.2, 12.0), last_close=12.8):
    closes = [10.0] * 20 + [10.8, 11.6, 12.4, 13.0, 13.2] + list(pullback) + [last_close]
    highs = [10.2] * 20 + [value + 0.2 for value in (10.8, 11.6, 12.4, 13.0, 13.2)] + [value + 0.1 for value in pullback] + [last_close + 0.1]
    lows = [9.8] * 20 + [value - 0.2 for value in (10.8, 11.6, 12.4, 13.0, 13.2)] + [value - 0.1 for value in pullback] + [last_close - 0.2]
    amounts = [100.0] * 20 + [200.0] * 5 + [80.0] * len(pullback) + [250.0]
    return _bars(closes, highs=highs, lows=lows, amounts=amounts)


def test_quick_pullback_matches_short_shallow_pullback(config) -> None:
    """突然涨 15%+ → 只回调 2~3 天、幅度不大 → 今天再涨。"""
    bars = _quick_pullback_bars()
    hit = st.detect_quick_pullback(bars, config["quick_pullback"])
    assert hit is not None
    assert hit["swing_high"] == pytest.approx(13.4, abs=0.1)
    assert hit["rally_gain_pct"] == pytest.approx(36.7, abs=1.0)
    assert hit["pullback_days"] == 3
    assert hit["pullback_pct"] == pytest.approx(-11.2, abs=0.5)
    assert hit["resume_pct"] == pytest.approx(6.67, abs=0.2)
    assert hit["volume_shrink"] == pytest.approx(0.4, abs=0.05)
    reason = st.build_reason({**hit, "trigger": "quick_pullback", "code": "600797"})
    assert "回调 3 日" in reason and "今 +6.67% 再涨" in reason
    assert "回踩缩量" in reason


def test_quick_pullback_rejects_deep_pullback_or_no_resume(config) -> None:
    deep = _quick_pullback_bars(pullback=(11.6, 11.2, 11.0))
    assert st.detect_quick_pullback(deep, config["quick_pullback"]) is None
    flat = _quick_pullback_bars(last_close=12.0)
    assert st.detect_quick_pullback(flat, config["quick_pullback"]) is None


def test_quick_pullback_rejects_long_pullback(config) -> None:
    long_pullback = _quick_pullback_bars(pullback=(12.8, 12.6, 12.4, 12.2, 11.9))
    assert st.detect_quick_pullback(long_pullback, config["quick_pullback"]) is None


def test_slide_stall_needs_small_cap_and_stall(config) -> None:
    """长期跌太多：40 日 -47%、20 日阴跌、最后一根小阳止跌，且盘子小。"""
    closes = [round(100.0 * (0.98 ** day), 3) for day in range(50)]
    closes = closes[:-1] + [round(closes[-2] * 1.012, 3)]  # 最后一天小涨 1.2%
    bars = _bars(closes, amounts=[1.5e8] * len(closes))

    hit = st.detect_slide_stall(bars, config["slide_stall"], nmc_yi=30.0)
    assert hit is not None
    assert hit["drawdown_pct"] <= -45.0
    assert hit["move"]["start_date"] == bars[-40]["date"]
    assert hit["move"]["end_date"] == bars[-1]["date"]
    assert hit["move"]["change_pct"] == hit["drawdown_pct"]
    assert hit["move"]["trading_days"] == 39
    assert hit["up_days20"] <= 9
    assert hit["peak_close"] is not None and hit["peak_age_days"] >= 0
    reason = st.build_reason({**hit, "trigger": "slide_stall", "close": bars[-1]["close"], "code": "600200"})
    assert "40 日高点" in reason and "个交易日前" in reason

    assert st.detect_slide_stall(bars, config["slide_stall"], nmc_yi=500.0) is None, "大票不列"


def _crash_bars(limit_down_tail: int = 0):
    """复用莱美形态，可选把最后 N 根改成一字跌停（事件型下跌）。"""
    closes = list(LEMEI_CLOSES)
    opens = list(LEMEI_OPENS)
    base = closes[-1]
    for index in range(limit_down_tail):
        pos = -1 - index
        closes[pos] = round(base * (0.9 ** (limit_down_tail - index)), 2)
        opens[pos] = closes[pos]
    highs = [max(c, o) for c, o in zip(closes, opens)]
    lows = [min(c, o) for c, o in zip(closes, opens)]
    return _bars(closes, opens=opens, highs=highs, lows=lows, amounts=[2.2e9] * len(closes))


def test_flow_dip_needs_lhb_money(config) -> None:
    cfg = config["flow_dip"]
    bars = _crash_bars()
    buy = {"net_wan": 8000.0, "inst_wan": 3000.0, "days": 3, "last_date": "20261120"}
    assert st.detect_flow_dip(bars, cfg, 92.3, buy) is not None, "深跌 + 龙虎榜净买 就是资金逆势接"

    # 谷底后反弹一天：分母和跌幅都必须停在谷底，不能混用今天距峰值的天数。
    bars[-1]["close"] = 7.6
    hit = st.detect_flow_dip(bars, cfg, 92.3, buy)
    assert hit["peak_age_days"] == 7 and hit["drop_days"] == 6
    assert hit["move"]["end_date"] == bars[-2]["date"]
    assert hit["move"]["pct_per_day"] == -6.38

    outflow = {"net_wan": -20000.0, "inst_wan": 0.0, "days": 3, "last_date": "20261120"}
    assert st.detect_flow_dip(bars, cfg, 92.3, outflow) is None, "榜净大幅流出 = 资金在跑"

    inst_only = {"net_wan": -20000.0, "inst_wan": 5000.0, "days": 3, "last_date": "20261120"}
    assert st.detect_flow_dip(bars, cfg, 92.3, inst_only) is None, "净流出过大时不因机构席位放行"

    assert st.detect_flow_dip(bars, cfg, 92.3, None) is None, "没有龙虎榜就不判断"
    assert st.detect_flow_dip(bars, cfg, 900.0, buy) is None, "大票不列"


def test_event_guard_blocks_limit_down_cluster(config) -> None:
    cfg = config["flow_dip"]
    assert st.detect_event_risk(_crash_bars(limit_down_tail=0), cfg) is None
    assert st.detect_event_risk(_crash_bars(limit_down_tail=1), cfg) is not None, "一字跌停 = 事件型"
    assert st.detect_event_risk(_crash_bars(limit_down_tail=2), cfg) is not None

    # 事件型下跌时，即便形态和资金都符合，也不出任何「止跌/资金」类超跌信号；
    # 纯展示的 sharp_drop 急跌榜仍会列出（2026-12-10 口径：只按阶梯跌幅展示）
    risk = st.detect_event_risk(_crash_bars(limit_down_tail=2), cfg)
    buy = {"net_wan": 8000.0, "inst_wan": 3000.0, "days": 3, "last_date": "20261120"}
    steep = _bars([8.0] * 7 + [8.0, 12.0, 10.8, 9.6, 9.0])
    hits = st.evaluate("300006", steep, config, cap=92.3, flow=buy, event_risk=risk)
    triggers = [item["trigger"] for item in hits]
    assert "flow_dip" not in triggers and "crash_stall" not in triggers and "slide_stall" not in triggers
    assert "sharp_drop" in triggers


def test_load_lhb_flow_dedupes_and_reads_inst_seats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = tmp_path / "lhb"
    day.mkdir()
    events = {
        "as_of": "2026-11-20",
        "events": [
            {"code": "300006", "net_buy": "50000000"},
            {"code": "300006", "net_buy": "50000000"},   # 上多个理由重复出现
            {"code": "300006", "net_buy": "-1000000"},
        ],
    }
    (day / "events_20261120.json").write_text(json.dumps(events), encoding="utf-8")
    seats = {
        "seats": [
            {"code": "300006", "side": "buy", "agency": "机构专用", "net": 20000000},
            {"code": "300006", "side": "sell", "agency": "机构专用", "net": 9000000},
            {"code": "300006", "side": "buy", "agency": "某某营业部", "net": 9000000},
        ]
    }
    (day / "seats_20261120.json").write_text(json.dumps(seats), encoding="utf-8")
    monkeypatch.setattr(st, "LHB_DIR", day)

    flow = st.load_lhb_flow("2026-11-20", 5)
    assert flow["300006"]["net_wan"] == pytest.approx(5000.0, abs=0.01), "重复理由只算一次"
    assert flow["300006"]["inst_wan"] == pytest.approx(2000.0, abs=0.01), "只累计买方机构专用"
    assert flow["300006"]["days"] == 1


def test_evaluate_skips_super_oversold_without_market_cap(config) -> None:
    bars = _bars(LEMEI_CLOSES, opens=LEMEI_OPENS, amounts=[2.2e9] * len(LEMEI_CLOSES))
    hits = st.evaluate("300006", bars, config, cap=92.3, cap_available=True)
    assert "crash_stall" in [item["trigger"] for item in hits]
    assert all(item.get("spark_bars") for item in hits), "每个触发都要带每日 K 线"

    # 没有市值快照：crash/slide 不猜；纯展示的急跌榜不依赖市值，照常列出
    steep = _bars([8.0] * 7 + [8.0, 12.0, 10.8, 9.6, 9.0], amounts=[2.2e9] * 12)
    no_cap = st.evaluate("300006", steep, config, cap_available=False)
    triggers = [item["trigger"] for item in no_cap]
    assert "crash_stall" not in triggers and "slide_stall" not in triggers
    assert "sharp_drop" in triggers


def test_evaluate_skips_index_and_unknown_board(config) -> None:
    closes = [100.0] * 30 + [60.0]
    assert st.evaluate("000300", _bars(closes), config) == [], "沪深300 是指数，不是标的"
    assert st.evaluate("900901", _bars(closes), config) == [], "B 股不参与"


def test_breakout_split_by_quality(config) -> None:
    closes = [10.0] * 20 + [10.6]
    volumes = [1000.0] * 20 + [3000.0]
    weak_amt = [1.0e8] * 21
    strong_amt = [8.0e8] * 21

    weak = st.evaluate("600519", _bars(closes, volumes=volumes, amounts=weak_amt), config)
    assert [item["trigger"] for item in weak] == ["breakout_pending"]
    assert weak[0]["quality"] == "weak"

    strong = st.evaluate("600519", _bars(closes, volumes=volumes, amounts=strong_amt), config)
    assert [item["trigger"] for item in strong] == ["breakout"]
    assert strong[0]["quality"] == "strong"


@pytest.mark.parametrize("trigger", ["flow_dip", "slide_stall"])
def test_decline_groups_rank_speed_before_secondary_evidence(trigger) -> None:
    fast = {"trigger": trigger, "code": "601000", "move": {"change_pct": -20, "pct_per_day": -10}}
    slow = {**fast, "code": "600000", "move": {"change_pct": -30, "pct_per_day": -6},
            "bounce_state": "二波启动", "severity": "extreme", "cross": "flow+oversold", "lhb_inst_wan": 9000}
    assert st.decline_sort_key(fast) < st.decline_sort_key(slow)
    assert st.decline_sort_key(fast) < st.decline_sort_key({**fast, "code": "601001"})


def test_crash_stall_ranks_deeper_drop_before_speed_and_keeps_invalid_last() -> None:
    deep_slow = {
        "trigger": "crash_stall", "code": "600000", "drop_pct": -32.76,
        "move": {"change_pct": -32.76, "pct_per_day": -5.46}, "bounce_state": "未反弹",
    }
    shallow_fast = {
        "trigger": "crash_stall", "code": "601000", "drop_pct": -26.98,
        "move": {"change_pct": -26.98, "pct_per_day": -6.74}, "bounce_state": "未反弹",
    }
    assert st.decline_sort_key(deep_slow) < st.decline_sort_key(shallow_fast)

    same_drop_faster = {
        **shallow_fast, "code": "601001", "drop_pct": -32.76,
        "move": {"change_pct": -32.76, "pct_per_day": -6.74},
    }
    assert st.decline_sort_key(same_drop_faster) < st.decline_sort_key(deep_slow)
    assert st.decline_sort_key(deep_slow) < st.decline_sort_key({**deep_slow, "bounce_state": "失效"})


def test_stall_reports_net_change_and_range_separately(config, monkeypatch) -> None:
    bars = _bars([10] * 16 + [10, 9.9, 10.1, 10, 10, 10, 10, 10, 10, 10])
    monkeypatch.setattr(st, "_stock_name", lambda code: "示例股份")
    hit = next(i for i in st.evaluate("600200", bars, config, cap=50) if i["trigger"] == "stall")
    assert hit["range_pct"] == 2.02 and hit["stall_days"] == 10
    assert hit["move"] == {"start_date": bars[-10]["date"], "end_date": bars[-1]["date"],
                           "trading_days": 9, "change_pct": 0.0, "pct_per_day": 0.0}


def test_load_bars_uses_adjusted_open_for_qfq_ohlc(tmp_path) -> None:
    import sqlite3

    db_path = tmp_path / "adjusted.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "create table stock_daily (code text, date text, open real, high real, low real, "
        "close real, close_adj real, high_adj real, low_adj real, "
        "volume real, amount real, pct_chg real, volume_ratio real)"
    )
    conn.execute(
        "insert into stock_daily values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "301190", "2026-11-17", 27.9, 28.19, 27.0, 27.2,
            26.91, 27.8894, 26.7121, 1000, 1e8, 0.1, 1.0,
        ),
    )
    conn.commit()
    bars = st.load_bars(conn, "2026-11-17", 5)
    conn.close()

    bar = bars["301190"][0]
    assert bar["open"] == pytest.approx(27.6026, abs=1e-3)
    assert bar["close"] == pytest.approx(26.91)
    assert st._spark_bars([bar])[-1] == [27.6, 27.89, 26.71, 26.91]


def test_severe_line_is_percentile_of_market(config) -> None:
    bars_by_code = {
        f"60000{index}": _bars([100.0] * 5 + [100.0 * (1 - 0.01 * (index + 1))])
        for index in range(10)
    }
    line = st._severe_line(bars_by_code, 60, config)
    assert line is not None
    assert -100.0 < line < 0.0
    # 5% 分位 = 最深的那一档
    assert line == pytest.approx(-10.0, abs=0.5)


def test_backfill_writes_snapshots_with_origin(tmp_path: Path, monkeypatch) -> None:
    """历史回补：逐交易日落快照并标 origin=backfill，读层按日期精确取不受影响。"""
    import json
    import sqlite3

    db_path = tmp_path / "market.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "create table stock_daily (code text, date text, open real, high real, low real, "
        "close real, volume real, amount real, pct_chg real, volume_ratio real)"
    )
    rows = []
    for index, day in enumerate(("2026-11-18", "2026-11-19", "2026-11-20")):
        close = 100.0 - index * 5
        rows.append(("600001", day, close, close, close, close, 1000, 1e8, -5.0, 1.0))
    conn.executemany("insert into stock_daily values (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()

    out_dir = tmp_path / "triggers"
    report = st.backfill(
        "2026-11-20",
        days=3,
        db_path=db_path,
        config=st.load_config(),
        limit_per_trigger=10,
        out_dir=out_dir,
        with_events=False,
    )

    assert report["days"] == 3
    assert report["start"] == "2026-11-18" and report["end"] == "2026-11-20"
    assert len(report["written"]) == 3
    payload = json.loads((out_dir / "scan_20261120.json").read_text(encoding="utf-8"))
    assert payload["origin"] == "backfill"
    assert payload["as_of"] == "2026-11-20"
    # 每日都在跌 → 超跌命中；因为只有 3 根 K 线，peak_drawdown 要求 >=5 根，不会误报
    assert report["summary"][-1]["as_of"] == "2026-11-20"

    # 单日试跑指定目录，也不能覆盖默认目录内已有的快照。
    monkeypatch.setattr(st, "OUTPUT_DIR", out_dir)
    single = tmp_path / "single"
    assert st.main(["--as-of", "2026-11-20", "--db", str(db_path), "--no-events",
                    "--write", "--out-dir", str(single)]) == 0
    assert json.loads((single / "scan_20261120.json").read_text())["origin"] == "live"
    assert json.loads((out_dir / "scan_20261120.json").read_text()) == payload


def _wave_bars(
    *,
    pattern=None,
    base_days=45,
    base_close=10.0,
    base_amount=1e8,
    wave_amount=2e8,
    break_day=None,
    break_pct=-20.0,
):
    """构造「横盘 → 20 日多次涨停」的日线，用于涨停波段判定。"""
    pattern = pattern or [10, 2, -2, 10, 1, -1, 1, 10, 1, -1, 1, 0.5, -1, 1, 0.5, 10, 0.5, 0.5, 0.5, 0.5]
    closes = [base_close] * base_days
    for index, change in enumerate(pattern):
        if break_day is not None and index == break_day:
            change = break_pct
        closes.append(round(closes[-1] * (1 + change / 100.0), 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    amounts = [base_amount] * base_days + [wave_amount] * len(pattern)
    bars = _bars(closes, amounts=amounts, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    return bars


def test_wave_up_matches_repeated_limit_up_with_shallow_pullbacks(config) -> None:
    """用户口径的图形：20 日内多次涨停 + 放量 + 贴着新高 + 涨停后回调浅。"""
    bars = _wave_bars()
    hit = st.detect_wave_up("600001", "main", bars, config["wave_up"])

    assert hit is not None
    assert hit["limit_up_days"] == 4
    assert hit["recent_limit_up"] >= 1, "最近 5 日必须还在涨停"
    assert hit["chg20_pct"] >= 35
    assert hit["volume_expand"] >= 1.3
    assert hit["close_to_high_pct"] >= 93
    assert hit["worst_pullback_pct"] is not None and hit["worst_pullback_pct"] >= -15
    assert hit["stage"] == "mid"


def test_wave_up_rejects_limit_up_then_breakdown(config) -> None:
    """有一次涨停后直接破位（-20%）就不是「回调浅、再创新高」的图形。"""
    bars = _wave_bars(break_day=4, break_pct=-20.0)
    assert st.detect_wave_up("600002", "main", bars, config["wave_up"]) is None


def test_wave_up_requires_recent_limit_up(config) -> None:
    """涨停都发生在窗口前半段、最近 5 日已经不动了 -> 不是当下的同型票。"""
    pattern = [10, 2, -2, 10, 1, -1, 1, 10, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5]
    bars = _wave_bars(pattern=pattern)
    assert st.detect_wave_up("600003", "main", bars, config["wave_up"]) is None


def test_wave_up_excludes_template_codes(config) -> None:
    """模板票（九阳/冰山）是参照物，不列入候选。"""
    bars = _wave_bars()
    template = config["wave_up"]["template_codes"][0]
    assert st.detect_wave_up(template, "main", bars, config["wave_up"]) is None


def test_wave_up_stage_reflects_distance_travelled(config) -> None:
    bars = _wave_bars()
    early_cfg = dict(config["wave_up"], limit_up_min=2, stage_early_chg20_pct=100.0,
                     stage_early_limit_up_max=4, stage_extended_chg20_pct=500.0)
    assert st.detect_wave_up("600004", "main", bars, early_cfg)["stage"] == "early"
    extended_cfg = dict(config["wave_up"], stage_extended_chg20_pct=10.0)
    assert st.detect_wave_up("600004", "main", bars, extended_cfg)["stage"] == "extended"


def test_shape_correlation_and_template_average() -> None:
    same = [0.01, -0.02, 0.03, 0.005]
    assert st.shape_correlation(same, same) == pytest.approx(1.0)
    assert st.shape_correlation(same, [-value for value in same]) == pytest.approx(-1.0)
    assert st.shape_correlation([0.01] * 4, [0.01] * 4) is None, "无波动不算相似"
    assert st.shape_correlation([0.01, 0.02], [0.01]) is None

    template = st.template_returns(
        {
            "600001": _bars([10.0, 11.0, 12.0]),
            "600002": _bars([10.0, 10.5, 11.0]),
            "600003": _bars([10.0]),  # 历史不足，跳过
        },
        ["600001", "600002", "600003"],
        window=2,
    )
    assert template is not None and len(template) == 2
    assert template[0] == pytest.approx((0.1 + 0.05) / 2)


def _pullback_bars(
    *,
    pullback_pct=-5.0,
    pullback_days=4,
    pullback_amount=0.4,
    wave_amount=2e8,
):
    """横盘 → 4 次涨停（峰值）→ 回踩若干天，成交额按 peak 比例缩放。"""
    wave = [10, 2, -2, 10, 1, -1, 1, 10, 1, -1, 1, 0.5, -1, 1, 0.5, 10, 0.5, 0.5, 0.5, 0.5]
    closes = [10.0] * 45
    for change in wave:
        closes.append(round(closes[-1] * (1 + change / 100.0), 4))
    peak = closes[-1]
    target = peak * (1 + pullback_pct / 100.0)
    for index in range(pullback_days):
        closes.append(round(peak + (target - peak) * (index + 1) / pullback_days, 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    amounts = [1e8] * 45 + [wave_amount] * len(wave) + [wave_amount * pullback_amount] * pullback_days
    bars = _bars(closes, amounts=amounts, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    return bars


def test_wave_pullback_matches_shallow_shrinking_pullback(config) -> None:
    """用户口径：回踩要浅、要缩量、守住 MA10，才算还能看。"""
    bars = _pullback_bars(pullback_pct=-2.0, pullback_amount=0.4)
    hit = st.detect_wave_pullback(bars, "main", config["wave_pullback"])

    assert hit is not None
    assert hit["pullback_pct"] == pytest.approx(-2.0, abs=0.1)
    assert hit["volume_shrink"] <= 0.8
    assert hit["peak_age_days"] == 4
    assert hit["limit_up_days"] == 4
    assert hit["invalid_price"] == pytest.approx(hit["peak_price"] * 0.92, abs=0.02)
    assert hit["wave_gain_pct"] >= 35


def test_wave_pullback_rejects_too_deep_pullback(config) -> None:
    """回踩太深就作废（用户原话：不然就完了）；8%~12% 那一档回放最差，已收紧到 -8%。"""
    assert st.detect_wave_pullback(_pullback_bars(pullback_pct=-9.0), "main", config["wave_pullback"]) is None
    assert st.detect_wave_pullback(_pullback_bars(pullback_pct=-15.0), "main", config["wave_pullback"]) is None


def test_wave_pullback_rejects_pullback_on_volume(config) -> None:
    """回踩不缩量 = 出货，不是健康回踩。"""
    bars = _pullback_bars(pullback_pct=-5.0, pullback_amount=1.2)
    assert st.detect_wave_pullback(bars, "main", config["wave_pullback"]) is None


def test_wave_pullback_rejects_break_below_ma10(config) -> None:
    bars = _pullback_bars(pullback_pct=-7.5, pullback_amount=0.4)
    closes = [bar["close"] for bar in bars]
    assert closes[-1] < sum(closes[-10:]) / 10.0, "构造前提：收盘已跌破 MA10"
    assert st.detect_wave_pullback(bars, "main", config["wave_pullback"]) is None


def test_wave_pullback_expires_when_peak_too_old(config) -> None:
    """峰值过去太久就不再看：回踩观察有时效。"""
    bars = _pullback_bars(pullback_pct=-5.0, pullback_days=4)
    # 再横 8 天：峰值距今 12 天，超过默认 10 天
    closes = [bar["close"] for bar in bars]
    extra = [closes[-1]] * 8
    pct = [None] + [
        round((extra[index] / (closes[-1] if index == 0 else extra[index - 1]) - 1) * 100.0, 4)
        for index in range(len(extra))
    ]
    tail = _bars(closes + extra, amounts=[1e8] * (len(closes) + len(extra)), pct=[None] * len(closes) + pct[1:])
    for bar in tail:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    assert st.detect_wave_pullback(tail, "main", config["wave_pullback"]) is None


def test_wave_signals_carry_sparkline_closes(config) -> None:
    """列表里的迷你 K 线：取最近 30 个收盘价，缺值不补。"""
    wave = st.detect_wave_up("600001", "main", _wave_bars(), config["wave_up"])
    assert wave is not None and len(wave["spark"]) == st.SPARK_POINTS
    assert all(isinstance(value, float) for value in wave["spark"])

    pullback = st.detect_wave_pullback(_pullback_bars(pullback_pct=-2.0), "main", config["wave_pullback"])
    assert pullback is not None and len(pullback["spark"]) == st.SPARK_POINTS


def _climb_bars(
    *,
    base_days=45,
    step=1.2,
    climb_days=20,
    pullback_pct=0.0,
    pullback_days=2,
    recover_days=2,
):
    """横盘 → 小涨 → （可选）浅回撤并快速收回，用于「小涨连绵」判定。"""
    closes = [10.0] * base_days
    for _ in range(climb_days):
        closes.append(round(closes[-1] * (1 + step / 100.0), 4))
    if pullback_pct:
        peak = closes[-1]
        target = peak * (1 - pullback_pct / 100.0)
        for index in range(pullback_days):
            closes.append(round(peak + (target - peak) * (index + 1) / pullback_days, 4))
        for index in range(recover_days):
            closes.append(round(target + (peak * 1.01 - target) * (index + 1) / recover_days, 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    bars = _bars(closes, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    return bars


def test_slow_climb_matches_steady_small_rises(config) -> None:
    bars = _climb_bars(pullback_pct=6.0, recover_days=2)
    hit = st.detect_slow_climb(bars, config["slow_climb"], cap=100.0)

    assert hit is not None
    assert hit["grade"] == "A"
    assert hit["phase"] == "climbing"
    assert hit["move"]["start_date"] == bars[-21]["date"]
    assert hit["move"]["end_date"] == bars[-1]["date"]
    assert hit["move"]["trading_days"] == 20
    assert hit["move"]["change_pct"] == round((bars[-1]["close"] / bars[-21]["close"] - 1) * 100, 2)
    assert hit["up_day_ratio"] >= 0.55
    assert hit["median_abs_ret"] <= 2.5
    assert hit["max_pullback_pct"] == pytest.approx(-6.0, abs=0.3)
    assert hit["recovery_days"] <= 5
    assert len(hit["spark"]) == st.SPARK_POINTS


def test_slow_climb_grade_b_allows_bigger_but_fast_recovery(config) -> None:
    """冰山那种「回调大一点」：-18% 但在 5 个交易日内收回，记 B 档。"""
    bars = _climb_bars(pullback_pct=18.0, pullback_days=3, recover_days=4)
    hit = st.detect_slow_climb(bars, config["slow_climb"], cap=60.0)
    assert hit is not None and hit["grade"] == "B"


def test_slow_climb_rejects_too_deep_or_slow_recovery(config) -> None:
    assert st.detect_slow_climb(
        _climb_bars(pullback_pct=26.0, pullback_days=3, recover_days=3), config["slow_climb"], cap=60.0
    ) is None, "回撤超过 22% 作废"
    assert st.detect_slow_climb(
        _climb_bars(pullback_pct=6.0, recover_days=8), config["slow_climb"], cap=60.0
    ) is None, "收回超过 5 个交易日作废"


def test_slow_climb_enforces_float_cap_band(config) -> None:
    bars = _climb_bars()
    assert st.detect_slow_climb(bars, config["slow_climb"], cap=30.0) is None, "小于 40 亿不列"
    assert st.detect_slow_climb(bars, config["slow_climb"], cap=400.0) is None, "大于 300 亿不列"
    assert st.detect_slow_climb(bars, config["slow_climb"], cap=None) is None, "没有市值不猜"


def test_slow_climb_rejects_big_daily_swings(config) -> None:
    """名字叫小涨：单日波动太大就不是这种运作模式。"""
    closes = [10.0] * 45
    for index in range(20):
        closes.append(round(closes[-1] * (1.06 if index % 2 == 0 else 0.95), 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    bars = _bars(closes, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    assert st.detect_slow_climb(bars, config["slow_climb"], cap=100.0) is None


HOT_SEAT = "国泰海通证券股份有限公司南京太平南路证券营业部"
RETAIL_SEAT = "东方财富证券股份有限公司拉萨金融城南环路证券营业部"


def _write_lhb_day(root: Path, day: str, net_buy: float, seats: list) -> None:
    events = {"as_of": day, "events": [{"code": "000521", "net_buy": net_buy}]}
    (root / f"events_{day}.json").write_text(json.dumps(events), encoding="utf-8")
    (root / f"seats_{day}.json").write_text(json.dumps({"seats": seats}), encoding="utf-8")


def test_load_lhb_flow_tracks_repeated_hot_seat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """龙虎榜「资金来回接力」= 同一游资营业部多日出现在买方，机构/港资/东财席位分开算。"""
    lhb_dir = tmp_path / "lhb"
    lhb_dir.mkdir()
    for day, net in (("20261118", 1e8), ("20261119", 5e7), ("20261120", 3e7)):
        _write_lhb_day(
            lhb_dir,
            day,
            net,
            [
                {"code": "000521", "side": "buy", "agency": HOT_SEAT, "net": net},
                {"code": "000521", "side": "buy", "agency": RETAIL_SEAT, "net": 1e7},
                {"code": "000521", "side": "buy", "agency": "深股通专用", "net": 2e7},
                {"code": "000521", "side": "buy", "agency": "机构专用", "net": 1e7},
                {"code": "000521", "side": "sell", "agency": HOT_SEAT, "net": -9e8},
            ],
        )
    monkeypatch.setattr(st, "LHB_DIR", lhb_dir)

    flow = st.load_lhb_flow("2026-11-20", 20)["000521"]
    assert flow["seat"] == HOT_SEAT
    assert flow["seat_days"] == 3, "同一营业部 3 天出现在买方"
    assert flow["seat_net_wan"] == pytest.approx(18000.0, abs=0.01), "卖方记录不参与接力合计"
    assert flow["north_wan"] == pytest.approx(6000.0, abs=0.01)
    assert flow["inst_wan"] == pytest.approx(3000.0, abs=0.01)
    assert flow["retail_days"] == 3, "东财（拉萨系）单独记天数，不算接力"
    assert flow["days"] == 3


def test_load_lhb_flow_ignores_hot_seats_that_only_sold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lhb_dir = tmp_path / "lhb"
    lhb_dir.mkdir()
    for day in ("20261119", "20261120"):
        _write_lhb_day(
            lhb_dir,
            day,
            -2e7,
            [
                {"code": "000521", "side": "buy", "agency": HOT_SEAT, "net": -5e7},
                {"code": "000521", "side": "buy", "agency": "开源证券股份有限公司西安西大街证券营业部", "net": 2e7},
            ],
        )
    monkeypatch.setattr(st, "LHB_DIR", lhb_dir)

    flow = st.load_lhb_flow("2026-11-20", 20)["000521"]
    assert flow["seat"] == "开源证券股份有限公司西安西大街证券营业部", "只买过一次且净买为正的才排进来"
    assert flow["seat_days"] == 2


def test_seat_helpers_classify_and_shorten() -> None:
    assert st._seat_kind("机构专用") == "inst"
    assert st._seat_kind("沪股通专用") == "north"
    assert st._seat_kind(RETAIL_SEAT) == "retail"
    assert st._seat_kind(HOT_SEAT) == "hot"
    assert st._seat_kind("") == ""
    assert st._short_seat(HOT_SEAT) == "国泰海通证券南京太平南路"
    assert st._short_seat(None) is None


def test_slow_climb_carries_lhb_relay_fields(config) -> None:
    bars = _climb_bars()
    flow = {
        "days": 6,
        "net_wan": 8000.0,
        "inst_wan": 3000.0,
        "north_wan": 1200.0,
        "seat": "国信证券股份有限公司浙江互联网分公司",
        "seat_days": 5,
        "seat_net_wan": 2600.0,
        "retail_days": 2,
    }
    hit = st.detect_slow_climb(bars, config["slow_climb"], cap=100.0, lhb=flow)

    assert hit is not None
    assert hit["lhb_seat_short"] == "国信证券浙江互联网分公司"
    assert hit["lhb_seat_days"] == 5
    assert hit["lhb_north_wan"] == pytest.approx(1200.0)
    assert hit["lhb_retail_days"] == 2


def test_slow_climb_sort_prefers_relay_over_bigger_gain() -> None:
    relay = {"code": "000521", "grade": "A", "lhb_seat_days": 4, "lhb_net_wan": 5000.0, "chg20_pct": 12.0}
    no_relay = {"code": "000158", "grade": "A", "lhb_seat_days": 1, "lhb_net_wan": 16000.0, "chg20_pct": 29.0}
    sold = {"code": "002584", "grade": "A", "lhb_seat_days": 0, "lhb_net_wan": -32000.0, "chg20_pct": 21.0}

    ordered = sorted([no_relay, sold, relay], key=lambda item: st.slow_climb_sort_key(item, 3))
    assert [item["code"] for item in ordered] == ["000521", "000158", "002584"]


def test_stall_liquidity_gate_drops_finance_and_big_caps(config, monkeypatch) -> None:
    """用户口径：横盘里「证券、中国建筑这样」的是垃圾——大金融/大盘央企横着不动没弹性。"""
    cfg = config["stall"]
    amounts = [6e8] * 20  # 20 日均额 6 亿

    assert st.stall_liquidity_gate(cfg, "华泰证券", 1200.0, amounts) is None, "证券直接剔除"
    assert st.stall_liquidity_gate(cfg, "兴业银行", 300.0, amounts) is None, "银行直接剔除"
    assert st.stall_liquidity_gate(cfg, "中国建筑", 1900.0, amounts) is None, "流通 1900 亿不列"
    assert st.stall_liquidity_gate(cfg, "某某股份", 100.0, amounts) is None, "100 亿及以上不列"

    ok = st.stall_liquidity_gate(cfg, "招商南油", 80.0, amounts)
    assert ok is not None
    assert ok["nmc_yi"] == pytest.approx(80.0)
    assert ok["turn20_pct"] == pytest.approx(6e8 / (80.0 * 1e8) * 100, abs=0.01)
    assert ok["chips_stable"] is False

    monkeypatch.setattr(
        st,
        "_INDUSTRY_CACHE",
        {"601668": "建筑工程", "600123": "煤炭开采", "000716": "食品"},
    )
    assert st.stall_liquidity_gate(cfg, "中国建筑", 80.0, amounts, code="601668") is None
    assert st.stall_liquidity_gate(cfg, "某某煤业", 80.0, amounts, code="600123") is None
    kept = st.stall_liquidity_gate(cfg, "黑芝麻", 80.0, amounts, code="000716")
    assert kept is not None
    assert kept["industry"] == "食品"


def test_stall_liquidity_gate_keeps_low_turnover_but_marks_chips_stable(config) -> None:
    """用户口径：换手低不等于坏——筹码稳定，有人玩的时候一拉就起来，所以只标不卡。"""
    cfg = config["stall"]
    thin = [2.0e7] * 20  # 20 日均额 2000 万，流通 80 亿 → 换手 0.25%
    ok = st.stall_liquidity_gate(cfg, "某某股份", 80.0, thin)
    assert ok is not None, "低换手不再硬过滤"
    assert ok["chips_stable"] is True
    assert ok["turn20_pct"] == pytest.approx(0.25, abs=0.01)

    # 需要时可以自己开下限（turn20_pct_min > 0）
    strict = dict(cfg, turn20_pct_min=1.0)
    assert st.stall_liquidity_gate(strict, "某某股份", 80.0, thin) is None
    # 没有市值快照时只做关键词剔除，保持历史回填可用
    assert st.stall_liquidity_gate(cfg, "某某股份", None, thin, cap_available=False) is not None


def _steady_climb(total_pct: float, days: int = 20, spike_days: int = 0) -> list:
    """稳步上涨；spike_days 给前几天放大涨幅，用来在「单日波动小」的前提下把累计涨幅做高。"""
    spike = (1 + total_pct / 100.0) ** (1.0 / days) - 1.0
    if spike_days:
        rest = days - spike_days
        spike = 0.09
        residual = (1 + total_pct / 100.0) / ((1 + spike) ** spike_days)
        small = residual ** (1.0 / rest) - 1.0
    else:
        small = spike
    closes = [10.0] * 45
    for index in range(days):
        step = spike if index < spike_days else small
        closes.append(round(closes[-1] * (1 + step), 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    bars = _bars(closes, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    return bars


def test_slow_climb_has_no_upper_gain_cap(config) -> None:
    """用户口径：涨多了也照样列，用 stage 标阶段，取舍由用户判断。"""
    hit = st.detect_slow_climb(
        _steady_climb(76.0, spike_days=4), config["slow_climb"], cap=100.0
    )

    assert hit is not None, "20 日 +70% 以上的上涨也要列出来（旧口径 40% 上限会漏掉）"
    assert hit["chg20_pct"] >= 70.0
    assert hit["stage"] == "extended"


def test_slow_climb_stage_buckets(config) -> None:
    early = st.detect_slow_climb(_steady_climb(10.0), config["slow_climb"], cap=100.0)
    mid = st.detect_slow_climb(_steady_climb(25.0), config["slow_climb"], cap=100.0)

    assert early is not None and early["stage"] == "early"
    assert mid is not None and mid["stage"] == "mid"


def test_slow_climb_still_rejects_volatile_runs(config) -> None:
    """不设涨幅上限 ≠ 放弃「小涨」：波动大的加速段依然不算。"""
    closes = [10.0] * 45
    for index in range(20):
        closes.append(round(closes[-1] * (1.05 if index % 2 == 0 else 0.96), 4))
    pct = [None] + [
        round((closes[index] / closes[index - 1] - 1) * 100.0, 4) for index in range(1, len(closes))
    ]
    bars = _bars(closes, pct=pct)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    assert st.detect_slow_climb(bars, config["slow_climb"], cap=100.0) is None


# ---------------------------------------------------------------- 在榜历史（2026-11-30）


def _write_scan(directory: Path, day: str, items: dict) -> None:
    payload = {"as_of": day, "items": items}
    (directory / f"scan_{day.replace('-', '')}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_load_trigger_history_reads_previous_snapshots(tmp_path) -> None:
    _write_scan(tmp_path, "2026-11-24", {"stall": [{"code": "600001"}]})
    _write_scan(tmp_path, "2026-11-25", {"stall": [{"code": "600001"}, {"code": "600002"}]})
    _write_scan(tmp_path, "2026-11-26", {"stall": [{"code": "600001"}]})
    # 当天快照必须排除，否则「在榜天数」会把今天算两次
    _write_scan(tmp_path, "2026-11-27", {"stall": [{"code": "600001"}]})

    history = st.load_trigger_history("2026-11-27", out_dir=tmp_path)

    assert history["days"] == ["2026-11-24", "2026-11-25", "2026-11-26"]
    assert history["triggers"]["stall"]["600001"] == {"2026-11-24", "2026-11-25", "2026-11-26"}
    assert history["triggers"]["stall"]["600002"] == {"2026-11-25"}


def test_streak_days_counts_backwards_and_stops_at_gap() -> None:
    days = ["2026-11-24", "2026-11-25", "2026-11-26"]

    assert st._streak_days(days, {"2026-11-24", "2026-11-25", "2026-11-26"}) == 4
    # 11-25 缺席就断，不能把 11-24 也接上
    assert st._streak_days(days, {"2026-11-24", "2026-11-26"}) == 2
    assert st._streak_days(days, set()) == 1


def _signal_bars(after_closes, *, signal_close=10.0, signal_low=9.5, start_day=20):
    bars = [{"date": f"2026-11-{start_day:02d}", "close": signal_close, "low": signal_low, "open": signal_close}]
    for index, close in enumerate(after_closes, start=1):
        bars.append(
            {
                "date": f"2026-11-{start_day + index:02d}",
                "close": close,
                "low": min(close, signal_low + 0.1),
                "open": close,
            }
        )
    return bars


def test_bounce_metrics_marks_second_leg_after_pullback() -> None:
    # 反弹到 12.3（+23%）、回踩到 11.2（-9%）、再涨回 12.0 → 二波启动
    bars = _signal_bars([10.5, 12.3, 11.2, 12.0])

    metrics = st._bounce_metrics(bars, "2026-11-20")

    assert metrics["bounce_state"] == "二波启动"
    assert metrics["max_bounce_pct"] == 23.0
    assert metrics["ret_since_signal_pct"] == 20.0


def test_bounce_metrics_marks_expired_when_signal_low_broken() -> None:
    bars = _signal_bars([10.2, 9.0])
    bars[-1]["low"] = 9.0  # 跌破信号日低点 9.5

    metrics = st._bounce_metrics(bars, "2026-11-20")

    assert metrics["bounce_state"] == "失效"


def test_bounce_metrics_distinguishes_bouncing_and_not() -> None:
    assert st._bounce_metrics(_signal_bars([10.0, 10.3]), "2026-11-20")["bounce_state"] == "反弹中"
    assert st._bounce_metrics(_signal_bars([9.9, 9.8]), "2026-11-20")["bounce_state"] == "未反弹"
    # 信号日就是当天：没有后续行情，不给状态
    assert st._bounce_metrics(_signal_bars([]), "2026-11-21") == {}


def test_apply_trigger_history_fills_stall_and_crash_fields() -> None:
    buckets = {
        "stall": [{"code": "600001"}],
        "crash_stall": [{"code": "600002"}, {"code": "600009"}],
    }
    history = {
        "days": ["2026-11-24", "2026-11-25", "2026-11-26"],
        "triggers": {
            "stall": {"600001": {"2026-11-24", "2026-11-25", "2026-11-26"}},
            "crash_stall": {"600002": {"2026-11-24"}},
        },
    }
    bars_by_code = {"600002": _signal_bars([11.0, 11.3], start_day=24)}

    st._apply_trigger_history(
        buckets, as_of="2026-11-27", history=history, bars_by_code=bars_by_code
    )

    stall = buckets["stall"][0]
    assert stall["on_list_days"] == 3
    assert stall["streak_days"] == 4  # 含当天
    crash = buckets["crash_stall"][0]
    assert crash["first_seen"] == "2026-11-24"
    assert crash["appear_times"] == 1
    assert crash["age_days"] == 2
    assert "bounce_state" in crash
    # 首次出现就是今天：没有历史，默认「未反弹」
    fresh = buckets["crash_stall"][1]
    assert fresh["bounce_state"] == "未反弹"
    assert fresh["age_days"] == 1
