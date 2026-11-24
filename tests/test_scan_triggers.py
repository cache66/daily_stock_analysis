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
    hit = st.detect_breakout(bars, cfg)
    assert hit is not None
    assert hit["volume_ratio"] == pytest.approx(2.0)
    assert hit["chg_pct"] == pytest.approx(5.0)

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
    assert hit["drop_days"] == 6
    assert hit["stall_pct"] == pytest.approx(-0.68, abs=0.1)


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


def test_slide_stall_needs_small_cap_and_stall(config) -> None:
    """长期跌太多：40 日 -47%、20 日阴跌、最后一根小阳止跌，且盘子小。"""
    closes = [round(100.0 * (0.98 ** day), 3) for day in range(50)]
    closes = closes[:-1] + [round(closes[-2] * 1.012, 3)]  # 最后一天小涨 1.2%
    bars = _bars(closes, amounts=[1.5e8] * len(closes))

    hit = st.detect_slide_stall(bars, config["slide_stall"], nmc_yi=30.0)
    assert hit is not None
    assert hit["drawdown_pct"] <= -45.0
    assert hit["up_days20"] <= 9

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

    # 事件型下跌时，即便形态和资金都符合，也不出任何超跌信号
    bars = _crash_bars(limit_down_tail=2)
    risk = st.detect_event_risk(bars, cfg)
    buy = {"net_wan": 8000.0, "inst_wan": 3000.0, "days": 3, "last_date": "20261120"}
    hits = st.evaluate("300006", bars, config, cap=92.3, flow=buy, event_risk=risk)
    assert hits == []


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

    no_cap = st.evaluate("300006", bars, config, cap_available=False)
    assert [item["trigger"] for item in no_cap] == [], "没有市值快照就不猜，宁可不报"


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


def test_backfill_writes_snapshots_with_origin(tmp_path: Path) -> None:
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
