# -*- coding: utf-8 -*-
"""弱市防守 · 逆势慢牛：合成数据覆盖硬资格、分级、防守指标与历史状态。"""
from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta

from src.services import defensive_moat_service as moat


def _report(**overrides):
    base = moat.ReportSnapshot(
        code="600000",
        name="测试股份",
        industry="银行",
        period="20260930",
        period_label="2026Q3",
        ann_date="2026-10-30",
        net_profit=10e8,
        net_profit_yoy_pct=8.0,
        revenue_yoy_pct=5.0,
        roe_pct=12.0,
        roe_caliber="2026Q3 累计",
        lag_periods=0,
        cums={},
    )
    return replace(base, **overrides)


def _metrics(**overrides):
    base = {
        "excess20_pp": 3.0,
        "vol60_pct": 20.0,
        "max_dd60_pct": -5.0,
        "win_rate_pct": 65.0,
        "win_days": 22,
        "down_days": 34,
        "amount20_yi": 2.0,
        "up_days20": 13,
        "max_up_streak20": 5,
        "structure_ok": True,
        "ret20_pct": 8.0,
        "ret5_pct": 1.0,
        "dist_ma20_pct": 1.0,
        "avg_down_day_ret_pct": -0.5,
        "avg_excess_down_pp": 0.8,
        "big_down_win_rate_pct": 70.0,
        "worst_index_days": [],
    }
    base.update(overrides)
    return base


def _row(code: str, *, business_ok=True, defense_ok=True, trend=True, mild=True):
    return {
        "code": code,
        "name": code,
        "is_main": False,
        "status": "",
        "streak": 0,
        "grace_days": 0,
        "grade": "A",
        "labels": [],
        "dimension_count": 3,
        "multi_dimension": True,
        "business": {"qualified": business_ok, "reasons": [] if business_ok else ["最新报告期净利润为负"]},
        "defense": {"qualified": defense_ok, "reasons": [] if defense_ok else ["下跌日抗跌率 45%，低于 60%"]},
        "trend_label": trend,
        "price": {
            "excess20_pp": 1.0 if mild else -5.0,
            "win_rate_pct": 70.0 if mild else 40.0,
            "vol60_pct": 30.0 if mild else 45.0,
            "max_dd60_pct": -8.0 if mild else -20.0,
            "ret5_pct": 0.0 if mild else -10.0,
            "dist_ma20_pct": 0.0 if mild else -10.0,
        },
        "reason": "",
    }


def test_compute_price_metrics_down_day_win_rate() -> None:
    dates = [f"2026-08-{index:02d}" for index in range(1, 32)]
    dates += [f"2026-09-{index:02d}" for index in range(1, 31)]
    dates = dates[:61]
    bench, stock = [100.0], [10.0]
    for index in range(60):
        bench_ret = -0.01 if index % 3 == 0 else 0.01
        stock_ret = bench_ret + 0.002
        if index == 30:
            stock_ret = bench_ret - 0.01
        bench.append(bench[-1] * (1 + bench_ret))
        stock.append(stock[-1] * (1 + stock_ret))
    metrics = moat.compute_price_metrics(dates, stock, [1e8] * 61, bench)
    assert metrics is not None
    assert metrics["down_days"] == 20
    assert metrics["win_days"] == 19
    assert metrics["win_rate_pct"] == 95.0
    # 最后一个交易日收益：bench +1% / stock +1.2%（见上面 index=59 的生成逻辑）
    assert metrics["day_chg_pct"] == 1.2
    assert metrics["vol60_pct"] is not None and metrics["vol60_pct"] > 0
    assert metrics["max_dd60_pct"] < 0
    assert metrics["structure_ok"] is True


def test_compute_price_metrics_yang_streak_uses_open_close() -> None:
    dates = [f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}" for index in range(61)]
    closes = [10.0] * 61
    amounts = [1e8] * 61
    bench = [100.0] * 61
    yang = [False] * 56 + [True] * 5
    metrics = moat.compute_price_metrics(dates, closes, amounts, bench, yang)
    assert metrics is not None
    # 收盘价完全走平：按涨跌算连涨为 0，按阳线算为 5。
    assert metrics["max_up_streak20"] == 0
    assert metrics["max_yang_streak20"] == 5

    fallback = moat.compute_price_metrics(dates, closes, amounts, bench)
    assert fallback is not None
    assert fallback["max_yang_streak20"] == fallback["max_up_streak20"]


def test_compute_price_metrics_rejects_incomplete_window() -> None:
    assert moat.compute_price_metrics(["2026-12-11"] * 60, [1.0] * 60, [1.0] * 60, [1.0] * 60) is None
    assert moat.compute_price_metrics(["2026-12-11"] * 61, [1.0] * 60, [1.0] * 61, [1.0] * 61) is None


def test_evaluate_business_grades_and_reasons() -> None:
    params = moat.DefensiveMoatParams()
    growth = moat.evaluate_business(_report(), 3.0, 2.0, params)
    assert growth["qualified"] is True
    assert growth["grade"] == "A"

    weak_profit = moat.evaluate_business(_report(net_profit_yoy_pct=-6.0), 3.0, 2.0, params)
    assert weak_profit["qualified"] is True
    assert weak_profit["grade"] == "C"

    missing_yoy = moat.evaluate_business(_report(net_profit_yoy_pct=None), 3.0, 2.0, params)
    assert missing_yoy["qualified"] is True
    assert missing_yoy["grade"] == "B?"
    assert "数据不足" in missing_yoy["grade_label"]

    loss = moat.evaluate_business(_report(net_profit=-1.0), 3.0, 2.0, params)
    assert loss["qualified"] is False
    assert loss["grade"] == "D"
    assert any("净利润为负" in reason for reason in loss["reasons"])

    stale = moat.evaluate_business(_report(lag_periods=3), 3.0, 2.0, params)
    assert stale["qualified"] is False
    assert any("落后 3 个报告期" in reason for reason in stale["reasons"])

    low_roe = moat.evaluate_business(_report(roe_pct=3.0), 3.0, 2.0, params)
    assert low_roe["qualified"] is False
    assert any("ROE 3.00%" in reason for reason in low_roe["reasons"])

    no_growth = moat.evaluate_business(
        _report(revenue_yoy_pct=-1.0, net_profit_yoy_pct=-2.0), 2.0, 2.0, params
    )
    assert no_growth["qualified"] is False
    assert any("股息率不足 4%" in reason for reason in no_growth["reasons"])

    dividend_only = moat.evaluate_business(
        _report(revenue_yoy_pct=-1.0, net_profit_yoy_pct=-2.0), 5.0, 2.0, params
    )
    assert dividend_only["qualified"] is True
    assert dividend_only["grade"] == "C"

    illiquid = moat.evaluate_business(_report(), 3.0, 0.5, params)
    assert illiquid["qualified"] is False
    assert any("20 日均成交额" in reason for reason in illiquid["reasons"])


def test_evaluate_defense_thresholds() -> None:
    params = moat.DefensiveMoatParams()
    ok = moat.evaluate_defense(_metrics(), params)
    assert ok["qualified"] is True
    assert ok["checks"] == {
        "excess20": True,
        "vol60": True,
        "drawdown60": True,
        "win_rate": True,
        "liquidity": True,
    }

    high_vol = moat.evaluate_defense(_metrics(vol60_pct=36.0), params)
    assert high_vol["qualified"] is False
    assert any("年化波动率" in reason for reason in high_vol["reasons"])

    deep_drawdown = moat.evaluate_defense(_metrics(max_dd60_pct=-13.0), params)
    assert deep_drawdown["qualified"] is False
    assert any("最大回撤" in reason for reason in deep_drawdown["reasons"])

    low_win = moat.evaluate_defense(_metrics(win_rate_pct=59.0, win_days=20), params)
    assert low_win["qualified"] is False
    assert any("下跌日抗跌率" in reason for reason in low_win["reasons"])


def test_classify_labels_requires_hard_business_for_high_dividend() -> None:
    params = moat.DefensiveMoatParams()
    business = moat.evaluate_business(_report(), 5.0, 2.0, params)
    defense = moat.evaluate_defense(_metrics(), params)
    labels = moat.classify_labels(business, defense, _metrics(), 5.0)
    assert labels["labels"] == ["低波业绩", "高股息", "连涨", "上涨结构", "相对抗跌"]
    assert labels["dimension_count"] == 3
    assert labels["trend_label"] is True
    assert len(labels["labels"]) >= 4

    loss_business = moat.evaluate_business(_report(net_profit=-1.0), 5.0, 2.0, params)
    loss_labels = moat.classify_labels(loss_business, defense, _metrics(), 5.0)
    assert "高股息" not in loss_labels["labels"]


def test_apply_history_first_run_and_transitions() -> None:
    first_rows = [_row("A"), _row("B")]
    main, exits, first_run = moat._apply_history(first_rows, previous=None, max_grace_days=2)
    assert first_run is True
    assert [row["code"] for row in main] == ["A", "B"]
    assert {row["status"] for row in main} == {"首次运行"}
    assert exits == []

    previous = {
        "as_of": "2026-12-10",
        "rows": [
            {"code": "A", "is_main": True, "status": "持续入选", "streak": 3, "grace_days": 0},
            {"code": "C", "is_main": True, "status": "持续入选", "streak": 2, "grace_days": 0},
            {"code": "D", "is_main": True, "status": "持续入选", "streak": 4, "grace_days": 0},
            {"code": "E", "is_main": True, "status": "持续入选", "streak": 1, "grace_days": 0},
        ],
    }
    rows = [_row("A"), _row("B"), _row("C", business_ok=False), _row("D", defense_ok=False), _row("E", defense_ok=False, mild=False)]
    main, exits, first_run = moat._apply_history(rows, previous=previous, max_grace_days=2)
    by_code = {row["code"]: row for row in main}
    assert first_run is False
    assert by_code["A"]["status"] == "持续入选"
    assert by_code["A"]["streak"] == 4
    assert by_code["B"]["status"] == "今日新增"
    assert by_code["D"]["status"] == "延续观察"
    assert by_code["D"]["grace_days"] == 1
    assert {row["code"]: row["status"] for row in exits} == {"C": "资格失效", "E": "趋势转弱"}


def test_ttm_net_profit_from_cumulative_quarters() -> None:
    cums = {
        "20250930": 30.0,
        "20251231": 40.0,
        "20260331": 5.0,
        "20260630": 12.0,
        "20260930": 21.0,
    }
    # Q4 2025 = 40-30=10, Q1=5, Q2=12-5=7, Q3=21-12=9 → 31
    assert moat._ttm_net_profit(cums, (2026, 3)) == 31.0
    assert moat._ttm_net_profit({"20260930": 21.0}, (2026, 3)) is None


def _write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def test_load_reports_respects_announcement_date_and_ttm(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(moat, "YJBB_DIR", tmp_path)
    header = ["股票代码", "股票简称", "营业总收入-同比增长", "净利润-净利润", "净利润-同比增长", "净资产收益率", "所处行业", "最新公告日期"]
    periods = {
        "20250930": ("2025-10-30", 30.0),
        "20251231": ("2026-03-30", 40.0),
        "20260331": ("2026-04-25", 5.0),
        "20260630": ("2026-08-27", 12.0),
        "20260930": ("2026-10-30", 21.0),
    }
    for period, (ann_date, cumulative) in periods.items():
        _write_csv(
            tmp_path / f"yjbb_{period}.csv",
            header,
            [{
                "股票代码": "600000",
                "股票简称": "测试股份",
                "营业总收入-同比增长": "5.0",
                "净利润-净利润": str(cumulative * 1e8),
                "净利润-同比增长": "8.0",
                "净资产收益率": "12.0",
                "所处行业": "银行",
                "最新公告日期": ann_date,
            }],
        )
    universe = {"600000": {"name": "测试股份", "industry": "银行"}}
    snapshot = moat.load_reports("2026-12-11", universe)["600000"]
    assert snapshot.period_label == "2026Q3"
    assert "滚动 12 个月" in snapshot.roe_caliber
    # 2026-10-01 时 Q3 还没公告，只能看到 Q2
    earlier = moat.load_reports("2026-10-01", universe)["600000"]
    assert earlier.period_label == "2026Q2"
    # 2026-11-15 时 Q3 已公告，可以看 Q3
    assert moat.load_reports("2026-11-15", universe)["600000"].period_label == "2026Q3"
    # 只有 Q1 时落后当前要求的 Q3 两个报告期
    only_q1 = tmp_path / "only"
    only_q1.mkdir()
    (only_q1 / "yjbb_20260331.csv").write_bytes((tmp_path / "yjbb_20260331.csv").read_bytes())
    monkeypatch.setattr(moat, "YJBB_DIR", only_q1)
    lagging = moat.load_reports("2026-12-11", universe)["600000"]
    assert lagging.period_label == "2026Q1"
    assert lagging.lag_periods == 2


def test_load_dividends_calibers(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(moat, "FHPS_DIR", tmp_path)
    header = ["代码", "方案进度", "现金分红-现金分红比例", "除权除息日"]
    _write_csv(
        tmp_path / "fhps_20251231.csv",
        header,
        [{"代码": "600000", "方案进度": "实施分配", "现金分红-现金分红比例": "9.0", "除权除息日": "2026-06-05"}],
    )
    _write_csv(
        tmp_path / "fhps_20250930.csv",
        header,
        [{"代码": "600000", "方案进度": "实施分配", "现金分红-现金分红比例": "4.8", "除权除息日": "2025-12-17"}],
    )
    snapshot = moat.load_dividends("2026-12-11")["600000"]
    assert snapshot.status == "ok"
    assert snapshot.period_label == "2025 财年"
    assert snapshot.annual_cash_per_share == 0.9
    assert round(snapshot.fiscal_year_cash_per_share or 0, 4) == 1.38
    assert round(snapshot.ttm_cash_per_share or 0, 4) == 1.38

    monkeypatch.setattr(moat, "FHPS_DIR", tmp_path / "empty")
    (tmp_path / "empty").mkdir()
    assert moat.load_dividends("2026-12-11") == {}


def test_snapshot_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(moat, "SNAPSHOT_DIR", tmp_path)
    section = {
        "as_of": "2026-12-11",
        "computed_at": "2026-12-11T20:00:00",
        "market": {"label": "偏弱"},
        "funnel": [{"key": "base", "label": "基础", "remaining": 10}],
        "counts": {"candidates": 1},
        "rows": [
            {
                "code": "600000",
                "name": "测试股份",
                "is_main": True,
                "status": "首次运行",
                "streak": 0,
                "grace_days": 0,
                "grade": "A",
                "labels": ["低波业绩"],
                "price": {"win_rate_pct": 80.0, "excess20_pp": 5.0, "max_dd60_pct": -4.0, "vol60_pct": 20.0},
            }
        ],
        "watch_rows": [],
        "pending_rows": [],
    }
    moat._write_snapshot(section, refresh=True)
    loaded = moat._load_previous_snapshot("2026-12-12")
    assert loaded is not None
    assert loaded["as_of"] == "2026-12-11"
    assert loaded["rows"][0]["code"] == "600000"
    assert moat._load_previous_snapshot("2026-12-11") is None


def test_load_spark_bars_uses_adjusted_ohlc(tmp_path) -> None:
    db_path = tmp_path / "adjusted.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "create table stock_daily (code text, date text, open real, high real, low real, "
            "close real, close_adj real, high_adj real, low_adj real)"
        )
        conn.execute(
            "insert into stock_daily values (?,?,?,?,?,?,?,?,?)",
            ("301190", "2026-11-17", 27.9, 28.19, 27.0, 27.2, 26.91, 27.8894, 26.7121),
        )
    bars = moat.load_spark_bars(["301190"], ["2026-11-17", "2026-11-17"], db_path)
    assert [round(value, 2) for value in bars["301190"][-1]] == [27.6, 27.89, 26.71, 26.91]


def test_build_section_marks_stale_benchmark_but_keeps_latest_spark(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "stock.db"
    end = date(2026, 12, 11)
    days = []
    cursor = end
    while len(days) < 61:
        days.append(cursor.isoformat())
        cursor -= timedelta(days=1)
    days.reverse()
    rows = []
    bench_close = 100.0
    stock_close = 10.0
    for index, day in enumerate(days):
        if index > 0:
            bench_ret = -0.005 if index % 2 == 0 else 0.005
            bench_close *= 1 + bench_ret
            stock_close *= 1 + (0.003 if bench_ret < 0 else 0.002)
        rows.append(("000300", day, bench_close, bench_close * 1.005, bench_close * 0.995, bench_close, None, 1e12, 0.1))
        rows.append(("600000", day, stock_close * 0.999, stock_close * 1.005, stock_close * 0.995, stock_close, None, 2e8, 0.1))
    rows.append(("600000", "2026-12-14", 11.11, 11.22, 11.0, 11.15, None, 2e8, 5.0))
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "create table stock_daily (code text, date text, open real, high real, low real, "
            "close real, close_adj real, amount real, pct_chg real)"
        )
        conn.executemany("insert into stock_daily values (?,?,?,?,?,?,?,?,?)", rows)

    monkeypatch.setattr(moat, "load_universe", lambda: {"600000": {"name": "测试股份", "industry": "银行"}})
    monkeypatch.setattr(moat, "load_reports", lambda as_of, universe: {"600000": _report()})
    monkeypatch.setattr(moat, "load_dividends", lambda as_of: {})
    monkeypatch.setattr(moat, "_fixed_watch", lambda: {})
    monkeypatch.setattr(moat, "SNAPSHOT_DIR", tmp_path / "snapshots")

    section = moat.build_section("2026-12-14", db_path=db_path)
    assert section["status"] == "ok"
    assert section["stale"] is True
    assert any("沪深 300 日线只到 2026-12-11" in item for item in section["limitations"])
    row = next(item for item in section["rows"] if item["code"] == "600000")
    assert row["spark_bars"][-1] == [11.11, 11.22, 11.0, 11.15]


def test_workbench_section_failure_is_isolated(monkeypatch) -> None:
    from api.v1.endpoints import workbench

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(moat, "build_section", boom)
    section = workbench._defensive_moat("2026-12-11", persist=False)
    assert section["status"] == "error"
    assert "弱市防守计算失败" in section["reason"]
    assert section["rows"] == []


def test_generate_ai_reviews_reuses_same_day_cache(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(moat, "SNAPSHOT_DIR", tmp_path)
    row = {
        "code": "600000",
        "name": "测试股份",
        "industry": "银行",
        "is_main": True,
        "status": "今日新增",
        "grade": "C",
        "grade_label": "业绩承压",
        "labels": ["低波业绩", "相对抗跌"],
        "financial": {
            "report_period": "2026Q3",
            "report_ann_date": "2026-10-30",
            "revenue_yoy_pct": 3.0,
            "net_profit_yoy_pct": -6.0,
            "roe_pct": 12.0,
            "roe_caliber": "2026Q3 累计",
            "dividend_yield_pct": 2.5,
            "dividend_annual_yield_pct": 2.5,
            "dividend_ttm_yield_pct": 2.5,
            "dividend_status": "ok",
        },
        "price": {
            "ret20_pct": 9.0,
            "excess20_pp": 10.0,
            "win_rate_pct": 88.0,
            "down_days": 34,
            "max_dd60_pct": -4.0,
            "vol60_pct": 20.0,
        },
        "structure": {"ok": True},
    }
    section = {"status": "ok", "as_of": "2026-12-11", "rows": [row], "watch_rows": [], "pending_rows": []}
    calls = []

    def fake_generate(prompt):
        calls.append(prompt)
        return "有数据支持的上涨逻辑；利润下滑原因待验证。", "fake-model"

    result = moat.generate_ai_reviews("2026-12-11", section, generate=fake_generate)
    assert result["ai"]["status"] == "ready"
    assert result["ai"]["generated_now"] == 1
    assert result["rows"][0]["ai_text"].startswith("有数据支持")
    assert len(calls) == 1

    def should_not_call(prompt):
        raise AssertionError("same-day cache should be reused")

    reused = moat.generate_ai_reviews("2026-12-11", section, generate=should_not_call)
    assert reused["ai"]["covered"] >= 0
    assert reused["rows"][0]["ai_text"].startswith("有数据支持")

    row["financial"]["net_profit_yoy_pct"] = -9.0
    changed = moat.generate_ai_reviews("2026-12-11", section, generate=fake_generate)
    assert changed["ai"]["generated_now"] == 1
    assert len(calls) == 2
    cache = json.loads((tmp_path / "ai_20261211.json").read_text(encoding="utf-8"))
    assert cache["items"]["600000"]["model"] == "fake-model"
