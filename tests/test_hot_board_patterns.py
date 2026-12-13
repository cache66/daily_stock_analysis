# -*- coding: utf-8 -*-
"""热榜图形筛选：底部涨起来 → 小幅回调 → 今天继续涨（用户 2026-12-13 口径）。"""

from __future__ import annotations

from src.services import hot_board_service as hbs


def _bars(*, pullback=None, last_close=14.5):
    bars = []
    for index in range(20):
        bars.append({"date": f"2026-11-{index + 1:02d}", "high": 10.2, "low": 9.8, "close": 10.0, "volume": 100})
    for close in (11.0, 12.0, 13.0, 14.0, 13.8):
        bars.append({"date": "", "high": close + 0.2, "low": close - 0.2, "close": close, "volume": 200})
    for close in (pullback or (13.2, 12.8, 12.5)):
        bars.append({"date": "", "high": close + 0.1, "low": close - 0.1, "close": close, "volume": 80})
    bars.append({"date": "", "high": last_close + 0.1, "low": last_close - 0.2, "close": last_close, "volume": 300})
    return bars


def test_base_pullback_matches_small_pullback_and_resume():
    pattern = hbs._base_pullback_pattern(_bars(), change_pct=10.0)
    assert pattern is not None
    assert pattern["key"] == "base_pullback"
    assert pattern["label"] == "底部回踩再涨"
    assert pattern["base_low"] == 9.8
    assert pattern["swing_high"] == 14.2
    assert pattern["pullback_low"] == 12.4
    assert pattern["pullback_days"] == 4
    assert pattern["base_gain_pct"] > 20
    assert pattern["resume"] is True


def test_base_pullback_rejects_deep_pullback():
    assert hbs._base_pullback_pattern(_bars(pullback=(11.5, 10.8, 10.5)), change_pct=10.0) is None


def test_base_pullback_rejects_no_resume():
    assert hbs._base_pullback_pattern(_bars(last_close=13.0), change_pct=-2.0) is None


def test_annotate_hot_patterns_requires_concepts(monkeypatch):
    bars = _bars()
    monkeypatch.setattr(hbs, "_load_recent_bars", lambda as_of, codes, days=70: {"600797": bars})
    row = {"code": "600797", "name": "浙大网新", "change_pct": 10.0, "keywords": [], "concept_boards": []}
    hbs.annotate_hot_patterns([row], quote_date="2026-12-11")
    assert "pattern" not in row

    row["keywords"] = [{"concept": "算力概念", "heat": 382}]
    row["concept_boards"] = ["DeepSeek概念", "华为鲲鹏"]
    hbs.annotate_hot_patterns([row], quote_date="2026-12-11")
    assert row["pattern"]["key"] == "base_pullback"
    assert row["pattern"]["concept_count"] == 3
    assert row["pattern"]["score"] > 0
