# -*- coding: utf-8 -*-
"""当日百日新高：读当日 kline_signal_snapshot，不拿历史验证样本冒充。"""
from __future__ import annotations

import json
import sqlite3

from api.v1.endpoints import workbench as wb


def _seed_db(root, day: str = "2026-12-18") -> None:
    db = root / "data" / "stock_analysis.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "create table kline_signal_snapshot ("
            "id integer primary key, signal_type text, signal_date text, code text, name text, "
            "criteria_payload text, metrics_payload text, cause_payload text, history_payload text, "
            "created_at text, updated_at text)"
        )
        conn.execute(
            "create table stock_daily (code text, date text, close real, pct_chg real)"
        )
        rows = [
            ("hundred_day_high", day, "603051", "鹿山新材",
             json.dumps({"breakout_quality_score": 10, "chart_pattern_summary": "健康慢涨型",
                         "close": 32.17, "latest_high": 35.57, "window_high": 35.57,
                         "new_high_window": 80, "total_market_cap": 3908664188.0,
                         "breakout_volume_ratio": 1.73, "distance_to_new_high_pct": 9.56}),
             json.dumps({"industry": "餐饮业", "theme_label": "锂电",
                         "reason_summary": "鹿山新材 创出 80 日新高"}),
             json.dumps({"previous_hit_count": 7, "latest_previous_hit_date": "2026-12-17"})),
            ("hundred_day_high", day, "301398", "星源卓镁",
             json.dumps({"breakout_quality_score": 14, "chart_pattern_summary": "横盘突破型",
                         "close": 46.2, "window_high": 49.0, "new_high_window": 80}),
             json.dumps({"industry": "汽车零部", "reason_summary": "星源卓镁 创出 80 日新高"}),
             json.dumps({"previous_hit_count": 3, "latest_previous_hit_date": "2026-11-30"})),
            # 科创板不应出现在每日复盘
            ("hundred_day_high", day, "688001", "科创样本",
             json.dumps({"breakout_quality_score": 99}), "{}", "{}"),
            # 历史日样本不应混入当天
            ("hundred_day_high", "2026-12-02", "603051", "鹿山新材",
             json.dumps({"breakout_quality_score": 99}), "{}", "{}"),
        ]
        for idx, (signal_type, signal_date, code, name, metrics, cause, history) in enumerate(rows):
            conn.execute(
                "insert into kline_signal_snapshot (id, signal_type, signal_date, code, name, criteria_payload, "
                "metrics_payload, cause_payload, history_payload, created_at, updated_at) "
                "values (?, ?, ?, ?, ?, '{}', ?, ?, ?, '2026-12-18 19:00:00', '2026-12-18 19:00:00')",
                (idx + 1, signal_type, signal_date, code, name, metrics, cause, history),
            )
        conn.execute("insert into stock_daily (code, date, close, pct_chg) values ('603051', ?, 32.17, 3.5)", (day,))
        conn.execute("insert into stock_daily (code, date, close, pct_chg) values ('301398', ?, 46.2, 4.2)", (day,))


def test_hundred_day_high_reads_today_and_excludes_historical_and_star(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _seed_db(tmp_path)
    result = wb._hundred_day_high("2026-12-18")
    assert result["status"] == "ok"
    assert [row["code"] for row in result["rows"]] == ["301398", "603051"]
    assert result["rows"][0]["day_pct"] == 4.2
    assert result["rows"][1]["previous_hit_count"] == 7
    assert result["window"] == 80


def test_hundred_day_high_missing_day_is_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _seed_db(tmp_path)
    result = wb._hundred_day_high("2026-12-17")
    assert result["status"] == "pending"
    assert result["rows"] == []
