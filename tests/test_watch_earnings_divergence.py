"""watch_earnings_divergence 的离线测试（合成业绩 + 临时 sqlite，不触网）。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.watch_earnings_divergence import (  # noqa: E402
    DEEP,
    DEFAULTS,
    FIXED,
    MID,
    TURNED,
    _report_paths,
    build_turning,
    classify,
    compare_reports,
    find_previous,
    price_metrics,
    recent_quarters,
    render_compare_md,
    render_md,
)


def _quarter_frame(rows):
    """rows: [(code, name, industry, np_yuan, yoy, qoq, roe, cfps, gm)]"""
    return pd.DataFrame(
        rows,
        columns=[
            "股票代码",
            "股票简称",
            "所处行业",
            "净利润-净利润",
            "净利润-同比增长",
            "净利润-季度环比增长",
            "净资产收益率",
            "每股经营现金流量",
            "销售毛利率",
        ],
    )


def _frames():
    # A：三季连升（-10 -> 20 -> 60），质量达标
    # B：先升后降（50 -> 30 -> 20），不满足连升
    # C：连升但现金流为负 → 被过滤
    # D：连升但 ROE 太低 → 被过滤
    q1 = _quarter_frame([
        ("600001", "甲", "半导体", 2e8, -10.0, 0.0, 8.0, 0.5, 30.0),
        ("600002", "乙", "半导体", 2e8, 50.0, 0.0, 8.0, 0.5, 30.0),
        ("600003", "丙", "半导体", 2e8, -10.0, 0.0, 8.0, -0.1, 30.0),
        ("600004", "丁", "半导体", 2e8, -10.0, 0.0, 2.0, 0.5, 30.0),
    ])
    q2 = _quarter_frame([
        ("600001", "甲", "半导体", 2e8, 20.0, 0.0, 8.0, 0.5, 30.0),
        ("600002", "乙", "半导体", 2e8, 30.0, 0.0, 8.0, 0.5, 30.0),
        ("600003", "丙", "半导体", 2e8, 20.0, 0.0, 8.0, -0.1, 30.0),
        ("600004", "丁", "半导体", 2e8, 20.0, 0.0, 2.0, 0.5, 30.0),
    ])
    q3 = _quarter_frame([
        ("600001", "甲", "半导体", 3e8, 60.0, 10.0, 9.0, 0.8, 31.0),
        ("600002", "乙", "半导体", 2e8, 20.0, 0.0, 8.0, 0.5, 30.0),
        ("600003", "丙", "半导体", 2e8, 60.0, 0.0, 8.0, -0.2, 30.0),
        ("600004", "丁", "半导体", 2e8, 60.0, 0.0, 2.0, 0.5, 30.0),
    ])
    return {"20260331": q1, "20260630": q2, "20260930": q3}


def test_recent_quarters_skips_undisclosed() -> None:
    qs = recent_quarters(pd.Timestamp("2026-11-14"), 3)
    assert qs[0] == "20260930"
    assert len(qs) == 3
    assert all(q < "20260930" for q in qs[1:])
    # 8/15 时点，Q3 未披露，最新应为 Q1
    assert recent_quarters(pd.Timestamp("2026-08-15"), 1)[0] == "20260331"


def test_build_turning_keeps_only_true_turnaround() -> None:
    sel = build_turning(_frames(), DEFAULTS, "all")
    codes = set(sel["股票代码"])
    assert "600001" in codes, "三季连升且质量达标应入选"
    assert "600002" not in codes, "先升后降不应入选"
    assert "600003" not in codes, "现金流为负应被剔除"
    assert "600004" not in codes, "ROE 不达标应被剔除"


def test_board_filter() -> None:
    frames = _frames()
    star = build_turning(frames, DEFAULTS, "star")
    assert len(star) == 0  # 合成数据里没有 688


def _make_db(tmp_path: Path, codes) -> Path:
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as conn:
        conn.execute("create table stock_daily (code text, date text, close real)")
        dates = pd.date_range("2025-01-01", periods=300, freq="B").strftime("%Y-%m-%d")
        for i, c in enumerate(codes):
            # 甲：从 10 跌到 4（深度背离，且近期新低）；乙：横盘在 10 附近
            series = [10 * (1 - 0.002 * j) for j in range(300)] if i == 0 else [10.0] * 300
            for d, v in zip(dates, series):
                conn.execute("insert into stock_daily values (?,?,?)", (c, d, v))
        conn.commit()
    return db


def test_price_metrics_and_classify(tmp_path: Path) -> None:
    db = _make_db(tmp_path, ["600001", "600002"])
    pm = price_metrics(db, ["600001", "600002"]).set_index("股票代码")
    assert pm.loc["600001", "距250高%"] < -30, "阴跌股距高应明显为负"
    assert pm.loc["600002", "距250高%"] > -5

    cfg = dict(DEFAULTS)
    r_deep = pd.Series({"距250高%": -50.0, "站上MA20": False, "MA20>MA60": False})
    r_mid = pd.Series({"距250高%": -25.0, "站上MA20": False, "MA20>MA60": False})
    r_fixed = pd.Series({"距250高%": -12.0, "站上MA20": False, "MA20>MA60": False})
    r_turn = pd.Series({"距250高%": -50.0, "站上MA20": True, "MA20>MA60": True})
    assert classify(r_deep, cfg) == DEEP
    assert classify(r_mid, cfg) == MID
    assert classify(r_fixed, cfg) == FIXED, "距高 >-20% 说明背离已修复"
    assert classify(r_turn, cfg) == TURNED, "站上 MA20 且多头排列应优先判为转好"


def test_render_md_lists_levels_and_rules() -> None:
    df = pd.DataFrame(
        [
            {
                "股票代码": "600001",
                "股票简称": "甲",
                "所处行业": "半导体",
                "净利亿": 3.0,
                "Q1": -10.0,
                "Q2": 20.0,
                "Q3": 60.0,
                "ROE": 9.0,
                "现金流": 0.8,
                "距250高%": -50.0,
                "20日新低": True,
                "等级": DEEP,
            }
        ]
    )
    md = render_md(df, "2026-11-14", ("20260331", "20260630", "20260930"), dict(DEFAULTS))
    assert "业绩连升" in md
    assert DEEP in md and MID in md and FIXED in md and TURNED in md
    assert "不是买入信号" in md
    assert "追高" in md


# ---------------------------------------------------------------- 报告命名 / 对比

_REPORT_COLS = [
    "股票代码",
    "股票简称",
    "所处行业",
    "净利亿",
    "Q1",
    "Q2",
    "Q3",
    "ROE",
    "现金流",
    "距250高%",
    "20日新低",
    "等级",
]


def _report_frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=_REPORT_COLS)


def test_report_paths_keep_board_apart(tmp_path: Path) -> None:
    _, all_csv, all_meta = _report_paths(tmp_path, "2026-11-14", "all")
    _, star_csv, _ = _report_paths(tmp_path, "2026-11-14", "star")
    assert all_csv.name == "div_20261114.csv"
    assert all_meta.name == "div_20261114.meta.json"
    assert star_csv.name == "div_20261114_star.csv"
    assert all_csv != star_csv, "科创板报告不能覆盖全市场报告"


def test_find_previous_skips_other_board(tmp_path: Path) -> None:
    for tag, board in (("20261107", "all"), ("20261110", "star"), ("20261114", "all")):
        _report_frame([]).to_csv(_report_paths(tmp_path, tag, board)[1], index=False)
    hit = find_previous(tmp_path, "2026-11-14", "all")
    assert hit is not None
    assert hit[1] == "2026-11-07", "同板块、早于当天的最近一份"
    assert find_previous(tmp_path, "2026-11-01", "all") is None, "没有更早的报告"


def test_compare_reports_level_migration(tmp_path: Path) -> None:
    prev = _report_frame(
        [
            ("600001", "甲", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -50.0, True, DEEP),
            ("600002", "乙", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -30.0, False, MID),
            ("600003", "丙", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -12.0, False, FIXED),
            ("600009", "壬", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -50.0, True, DEEP),
        ]
    )
    cur = _report_frame(
        [
            ("600001", "甲", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -22.0, False, TURNED),
            ("600002", "乙", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -45.0, True, DEEP),
            ("600003", "丙", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -12.0, False, FIXED),
            ("600008", "辛", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -25.0, False, MID),
        ]
    )
    prev_path, _, meta_path = _report_paths(tmp_path, "2026-11-07", "all")
    prev.to_csv(prev_path, index=False)
    cur_meta = {"board": "all", "cfg": dict(DEFAULTS)}
    meta_path.write_text(json.dumps(cur_meta), encoding="utf-8")

    res = compare_reports(cur, prev_path, "2026-11-14", "2026-11-07", cur_meta)
    assert list(res["to_turned"]["股票代码"]) == ["600001"], "🔴 → 🟢 是最关键的升级"
    assert list(res["downgraded"]["股票代码"]) == ["600002"], "🟠 → 🔴 属降级"
    assert list(res["entered"]["股票代码"]) == ["600008"]
    assert list(res["exited"]["股票代码"]) == ["600009"]
    assert len(res["upgraded"]) == 0, "600003 等级未变不应出现在迁移列表"
    assert res["warn"] is None

    md = render_compare_md(res)
    assert "升级到 🟢" in md and "600001" in md
    assert "600003" not in md.split("###")[1], "等级未变的不进迁移表"


def test_compare_reports_warns_on_config_drift(tmp_path: Path) -> None:
    frame = _report_frame(
        [("600001", "甲", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -50.0, True, DEEP)]
    )
    prev_path, _, meta_path = _report_paths(tmp_path, "2026-11-07", "all")
    frame.to_csv(prev_path, index=False)
    old_cfg = dict(DEFAULTS)
    old_cfg["deep_dist"] = 30.0
    meta_path.write_text(json.dumps({"board": "all", "cfg": old_cfg}), encoding="utf-8")

    res = compare_reports(frame, prev_path, "2026-11-14", "2026-11-07", {"board": "all", "cfg": dict(DEFAULTS)})
    assert res["warn"] and "deep_dist" in str(res["warn"])
    assert "⚠️" in render_compare_md(res)


def test_compare_reports_handles_empty_prev(tmp_path: Path) -> None:
    frame = _report_frame(
        [("600001", "甲", "半导体", 3.0, -10.0, 20.0, 60.0, 9.0, 0.8, -50.0, True, DEEP)]
    )
    prev_path, _, _ = _report_paths(tmp_path, "2026-11-07", "all")
    _report_frame([]).to_csv(prev_path, index=False)
    res = compare_reports(frame, prev_path, "2026-11-14", "2026-11-07")
    assert len(res["to_turned"]) == 0
    assert len(res["entered"]) == 1
    assert "（无）" in render_compare_md(res)
