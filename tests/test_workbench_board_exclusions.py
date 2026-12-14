# -*- coding: utf-8 -*-
"""每日复盘：北交所和科创板在载荷各层都被剔除（2026-12-13 用户口径）。"""
from __future__ import annotations

from api.v1.endpoints import workbench as wb
from src.services import market_review_service as mr


def test_workbench_recursive_filter_drops_bse_and_star() -> None:
    payload = {
        "sections": {
            "hot_board": {
                "rows": [{"code": "600000", "name": "保留"}, {"code": "688001", "name": "科创"}],
                "up_rows": [{"code": "830001", "name": "北交"}],
            },
            "lhb": {"seat_view": [{"stocks": [{"code": "689001"}, {"code": "000001"}]}]},
        }
    }
    cleaned = wb._drop_hidden_board_stocks(payload)
    assert [row["code"] for row in cleaned["sections"]["hot_board"]["rows"]] == ["600000"]
    assert cleaned["sections"]["hot_board"]["up_rows"] == []
    assert cleaned["sections"]["lhb"]["seat_view"][0]["stocks"] == [{"code": "000001"}]


def test_market_review_drops_bse_and_star_before_counts() -> None:
    rows = [{"code": "600000"}, {"code": "688001"}, {"code": "689001"}, {"code": "830001"}]
    assert mr._drop_excluded(rows) == [{"code": "600000"}]
    assert mr._is_star("688981") is True
    assert mr._is_star("689009") is True
    assert mr._is_star("600519") is False
