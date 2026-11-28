# -*- coding: utf-8 -*-
"""首页「个股快讯」：只留和我在看的票相关的条目（用户口径 2026-11-24）。"""

from __future__ import annotations

from api.v1.endpoints import workbench as wb


def test_watch_codes_dedupes_todos_observe_and_scan() -> None:
    todos = [{"code": "600519"}, {"code": "000001"}]
    observe = {"rows": [{"code": "000001"}], "waiting": [{"code": "300750"}]}
    scan = {"items": {"crash_stall": [{"code": "600519"}, {"code": "301313"}]}}
    codes = wb._watch_codes(todos, observe, scan)
    assert codes == ["600519", "000001", "300750", "301313"], "重复代码只留一次，顺序按待办→观察→扫描"
    assert wb._watch_codes([], {}, {}) == []


def test_news_polarity_flags_single_side_only() -> None:
    assert wb._news_polarity("XX：中标 3.2 亿元订单") == "利好"
    assert wb._news_polarity("XX：因涉嫌违规被立案调查") == "利空"
    assert wb._news_polarity("XX：签订合同后终止合作") == "多空混杂"
    assert wb._news_polarity("A股上市银行市净率持续改善") == "中性"


def test_stock_news_requires_watchlist() -> None:
    section = wb._stock_news("2026-11-24", [])
    assert section["status"] == "no_watchlist"
    assert section["items"] == []
