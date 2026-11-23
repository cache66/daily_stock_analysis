# -*- coding: utf-8 -*-
"""周总结的离线测试（不联网、不写真实库）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src.services import weekly_review_service as weekly


def _temp_db(tmp_path: Path) -> Path:
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE stock_daily (code TEXT, date TEXT, close REAL)")
    days = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13",
            "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]
    for day in days:
        con.execute("INSERT INTO stock_daily VALUES ('000001', ?, 10.0)", (day,))
    con.commit()
    con.close()
    return db


def test_trade_dates_returns_last_n_in_ascending_order(tmp_path: Path) -> None:
    db = _temp_db(tmp_path)
    assert weekly._trade_dates(db, "2026-11-20", 5) == [
        "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20",
    ]
    assert weekly._trade_dates(db, "2026-11-11", 20)[0] == "2026-11-09"


def test_previous_day_steps_back_one_trading_day(tmp_path: Path) -> None:
    db = _temp_db(tmp_path)
    assert weekly._previous_day(db, "2026-11-16") == "2026-11-13"


def test_ledger_between_splits_by_signal_date() -> None:
    samples = [
        {"source": "lhb_flush_rebound", "signal_date": "2026-11-17", "ret1": 0.02, "ret3": 0.05},
        {"source": "lhb_flush_rebound", "signal_date": "2026-11-18", "ret1": -0.01, "ret3": None},
        {"source": "lhb_flush_rebound", "signal_date": "2026-11-06", "ret1": 0.3, "ret3": 0.4},
    ]
    rows = weekly._ledger_between(samples, {"2026-11-17", "2026-11-18"})
    assert len(rows) == 1
    row = rows[0]
    assert row["label"] == "龙虎榜·跌停后有人接"
    assert row["n"] == 2 and row["matured"] == 1
    assert row["ret3"]["mean"] == pytest.approx(0.05)
    # 未来样本的 T+1 也会被统计，T+3 缺省不计入
    assert row["ret1"]["n"] == 2


def test_ledger_kind_flags_mixed_samples() -> None:
    samples = [
        {"source": "screening__dual_low", "signal_date": "2026-11-17", "ret1": 0.01,
         "ret3": 0.01, "sample_kind": "forward"},
        {"source": "screening__dual_low", "signal_date": "2026-11-17", "ret1": 0.01,
         "ret3": 0.01, "sample_kind": "replay"},
    ]
    assert weekly._ledger_between(samples, {"2026-11-17"})[0]["kind"] == "混合"


def test_movers_dedupes_and_filters_bse_and_star() -> None:
    samples = [
        {"code": "002148", "signal_date": "2026-11-17", "source": "holders", "ret3": 0.2},
        {"code": "002148", "signal_date": "2026-11-17", "source": "lhb_big_money_low", "ret3": 0.2},
        {"code": "920157", "signal_date": "2026-11-17", "source": "holders", "ret3": 0.9},
        {"code": "688629", "signal_date": "2026-11-17", "source": "holders", "ret3": 0.9},
        {"code": "300006", "signal_date": "2026-11-17", "source": "holders", "ret3": -0.3},
        {"code": "300006", "signal_date": "2026-11-17", "source": "holders", "ret3": None},
    ]
    result = weekly._movers(samples, {"2026-11-17"})
    codes = [item["code"] for item in result["winners"]] + [item["code"] for item in result["losers"]]
    assert codes.count("002148") == 1
    assert "920157" not in codes and "688629" not in codes
    assert result["winners"][0]["code"] == "002148"
    assert result["losers"][0]["code"] == "300006"
    assert result["count"] == 2


def test_movers_do_not_overlap_when_samples_are_few() -> None:
    samples = [{"code": "000001", "signal_date": "2026-11-17", "source": "holders", "ret3": 0.05}]
    result = weekly._movers(samples, {"2026-11-17"})
    assert len(result["winners"]) == 1
    assert result["losers"] == []


def test_regular_week_counts_days_and_filters_boards(tmp_path: Path, monkeypatch) -> None:
    cache = tmp_path / "lhb"
    cache.mkdir()
    (cache / "events_20261117.json").write_text(
        json.dumps({"events": [
            {"code": "000530", "name": "冰山冷热"},
            {"code": "920157", "name": "宇特光电"},
            {"code": "600001", "name": "ST测试"},
        ]}, ensure_ascii=False), encoding="utf-8")
    (cache / "events_20261118.json").write_text(
        json.dumps({"events": [{"code": "000530", "name": "冰山冷热"},
                               {"code": "002148", "name": "北纬科技"}]}, ensure_ascii=False),
        encoding="utf-8")
    monkeypatch.setattr(weekly, "LHB_CACHE_DIR", cache)
    rows = weekly._regular_week(["2026-11-17", "2026-11-18"])
    assert rows[0]["code"] == "000530" and rows[0]["days"] == 2
    assert {row["code"] for row in rows} == {"000530", "002148"}


def test_render_markdown_includes_structure_section() -> None:
    """板块结构改成自带行业/风格口径的市场结构模块（不再用 market_review 的东财板块）。"""
    payload = {
        "as_of": "2026-11-20",
        "week": ["2026-11-16", "2026-11-17"],
        "verdict_counts": {},
        "sentiment": [],
        "structure": {
            "week": ["2026-11-16", "2026-11-17"],
            "universe": {"stocks": 5000, "median_ret": -12.0, "up_ratio": 0.08,
                         "amount_yi": 70000.0, "prev_amount_yi": 80000.0,
                         "limit_up": 160, "limit_down": 351},
            "baskets": [{"key": "dividend_proxy", "label": "红利代理", "n": 186,
                         "week_ret": -0.0098, "prev_week_ret": -0.0083,
                         "amount_yi": 3000.0, "up_ratio": 0.5}],
            "sectors": [{"industry": "半导体", "n": 199, "week_ret": -0.1315,
                         "prev_week_ret": 0.0075, "amount_yi": 10635.79, "share": 15.11,
                         "prev_share": 13.3, "share_delta": 1.81, "up_ratio": 0.13,
                         "amp": 0.063, "limit_up": 7, "limit_down": 5,
                         "tags": ["抱团未涨"]}],
            "focus": [],
            "crowding": {},
        },
        "buckets": [],
        "ledger": [],
        "ledger_prev": [],
        "movers": {"winners": [], "losers": [], "count": 0},
        "regulars": [],
        "sectors": [],
        "pending": [],
        "carry": [],
    }
    text = weekly.render_markdown(payload)
    assert "## 五、风格与抱团（个股口径）" in text
    assert "## 二、板块大单资金（周 / 两周 / 一月）" in text
    assert "## 三、这周涨得好的板块，为什么" in text
    assert "## 四、这周跌得厉害的板块，为什么" in text
    assert "红利代理" in text
    assert "半导体" in text and "抱团未涨" in text


def test_render_markdown_notes_missing_structure() -> None:
    payload = {
        "as_of": "2026-11-20",
        "week": ["2026-11-16"],
        "verdict_counts": {},
        "sentiment": [],
        "buckets": [],
        "ledger": [],
        "ledger_prev": [],
        "movers": {"winners": [], "losers": [], "count": 0},
        "regulars": [],
        "pending": [],
        "carry": [],
    }
    assert "本周结构数据缺失" in weekly.render_markdown(payload)


def test_render_markdown_covers_all_sections() -> None:
    payload = {
        "as_of": "2026-11-20",
        "week": ["2026-11-16", "2026-11-17"],
        "verdict_counts": {"出清中（左侧）": 2},
        "sentiment": [
            {"date": "2026-11-16", "label": "出清中（左侧）", "score": 0.5,
             "limit_down": 60, "limit_up": 32, "seal_rate": 0.67},
            {"date": "2026-11-17", "label": "出清中（左侧）", "score": 0.4,
             "limit_down": 67, "limit_up": 37, "seal_rate": None},
        ],
        "buckets": [{"bucket": "big_money_low", "count": 12, "per_day": 6.0}],
        "ledger": [{"label": "龙虎榜·跌停后有人接", "kind": "前向", "n": 2, "matured": 1,
                    "ret1": {"mean": 0.01, "win": 0.5, "n": 2},
                    "ret3": {"mean": 0.05, "win": 1.0, "n": 1}}],
        "ledger_prev": [],
        "movers": {"winners": [{"code": "002148", "date": "2026-11-17",
                                "label": "龙虎榜·有资金玩(位置不高)", "ret3": 0.2}],
                   "losers": [], "count": 1},
        "regulars": [{"code": "000530", "name": "冰山冷热", "days": 2}],
        "sectors": [{"industry": "元件", "limit_up": 7, "broken": 3, "days": 2}],
        "pending": [],
        "carry": [{"code": "002086", "name": "东方海洋", "bucket": "flush_rebound",
                   "change_pct": 9.97, "timing": "已启动·今天难"}],
    }
    text = weekly.render_markdown(payload)
    for heading in ("## 一、", "## 二、", "## 三、", "## 四、", "## 五、", "## 六、", "## 七、"):
        assert heading in text
    assert "出清中（左侧） 2 天" in text
    assert "+5.00%" in text and "+20.00%" in text
    assert "+100%" in text
    assert "本周样本已全部到期。" in text


def test_render_markdown_empty_week() -> None:
    text = weekly.render_markdown({"as_of": "2026-11-20", "week": []})
    assert "本周没有交易日数据" in text
