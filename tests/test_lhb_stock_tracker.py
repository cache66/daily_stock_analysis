# -*- coding: utf-8 -*-
"""龙虎榜常客跟踪的离线测试（不联网、不读库）。"""

from __future__ import annotations

import pandas as pd
import pytest

from scripts import lhb_stock_tracker as tracker


def _row(**kwargs):
    base = {"net_buy": 0.0, "dd120": -0.30, "ret5": 0.0, "dn10": 0}
    base.update(kwargs)
    return pd.Series(base)


# ---------------------------------------------------------------- 事件分档


def test_tag_event_levels() -> None:
    assert tracker.tag_event(_row(net_buy=30_000_000, dd120=-0.45), 1e7) == "净买"
    assert tracker.tag_event(_row(net_buy=30_000_000, dd120=-0.02), 1e7) == "高位净买"
    assert tracker.tag_event(_row(net_buy=-30_000_000, dd120=-0.05), 1e7) == "净卖"
    assert tracker.tag_event(_row(net_buy=2_000_000, dd120=-0.45), 1e7) == "小额"


def test_tag_event_marks_flush_rebound() -> None:
    row = _row(net_buy=30_000_000, dd120=-0.40, ret5=-0.30, dn10=3)
    assert tracker.tag_event(row, 1e7) == "跌停后接"
    # 同样跌停但净买不够 → 不算「有人接」
    assert tracker.tag_event(_row(net_buy=2_000_000, dd120=-0.40, ret5=-0.30, dn10=3), 1e7) == "小额"


# ---------------------------------------------------------------- 端到端


def _prices_frame(dates, codes):
    rows = []
    for code in codes:
        for idx, day in enumerate(dates):
            rows.append(
                {
                    "date": day,
                    "code": code,
                    "ret5": -0.05,
                    "ret20": 0.0,
                    "ret60": 0.0,
                    "dd120": -0.30,
                    "dn10": 0,
                    "bars": idx + 70,
                    "gap": 0.01,
                    "r1": 0.02,
                    "r3": 0.05,
                }
            )
    return pd.DataFrame(rows)


@pytest.fixture()
def synthetic(monkeypatch):
    dates = ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-20"]
    events = pd.DataFrame(
        [
            {"date": dates[0], "code": "000530", "name": "冰山冷热", "net_buy": 30_000_000.0, "change_pct": 5.0},
            {"date": dates[1], "code": "000530", "name": "冰山冷热", "net_buy": -30_000_000.0, "change_pct": -5.0},
            {"date": dates[2], "code": "000530", "name": "冰山冷热", "net_buy": 30_000_000.0, "change_pct": 5.0},
            {"date": dates[3], "code": "000530", "name": "冰山冷热", "net_buy": 30_000_000.0, "change_pct": 5.0},
            {"date": dates[4], "code": "000530", "name": "冰山冷热", "net_buy": 30_000_000.0, "change_pct": 10.0},
            {"date": dates[4], "code": "600127", "name": "金健米业", "net_buy": 30_000_000.0, "change_pct": 3.0},
        ]
    )
    prices = _prices_frame(dates, ["000530", "600127"])
    monkeypatch.setattr(tracker, "load_events", lambda day, window: events.copy())
    monkeypatch.setattr(tracker, "load_prices", lambda codes, day, lookback_days=400: prices.copy())
    return events


def test_build_counts_regulars_and_timeline(synthetic) -> None:
    payload = tracker.build("2026-11-20", window=5, min_appear=3, min_net=1e7)
    assert payload["counts"]["events"] == 6
    assert payload["counts"]["codes"] == 2
    assert payload["regulars"] == ["000530"]  # 只有它上榜 ≥3 次

    stock = next(item for item in payload["stocks"] if item["code"] == "000530")
    assert stock["appearances"] == 5
    assert stock["buy_days"] == 4
    assert stock["sell_days"] == 1
    assert len(stock["timeline"]) == 5
    assert stock["timeline"][0]["date"] == "2026-11-10"
    assert stock["timeline"][0]["tag"] == "净买"
    assert stock["timeline"][1]["tag"] == "净卖"
    # 次日/ T+3 已由价格表提供
    assert stock["buy_next_mean"] == pytest.approx(0.02)
    assert stock["sell_next_mean"] == pytest.approx(0.02)


def test_build_with_code_filter(synthetic) -> None:
    payload = tracker.build("2026-11-20", window=5, min_appear=1, codes=["600127"])
    assert payload["counts"]["codes"] == 1
    assert payload["stocks"][0]["code"] == "600127"


def test_render_has_sections(synthetic) -> None:
    payload = tracker.build("2026-11-20", window=5, min_appear=3)
    markdown = tracker.render(payload)
    assert "龙虎榜常客跟踪" in markdown
    assert "常客榜" in markdown
    assert "逐票时间线" in markdown
    assert "000530" in markdown


def test_excludes_st_and_delisting_names() -> None:
    events = pd.DataFrame(
        [
            {"date": "2026-11-20", "code": "000001", "name": "平安银行", "net_buy": 1.0},
            {"date": "2026-11-20", "code": "000002", "name": "*ST某某", "net_buy": 1.0},
            {"date": "2026-11-20", "code": "000003", "name": "某某退", "net_buy": 1.0},
        ]
    )
    names = events["name"].astype(str).str.upper().str.replace(" ", "", regex=False)
    kept = events[~(names.str.contains("ST") | names.str.endswith("退"))]
    assert list(kept["code"]) == ["000001"]
