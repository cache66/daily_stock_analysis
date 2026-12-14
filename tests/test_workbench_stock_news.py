# -*- coding: utf-8 -*-
"""首页「个股快讯」：只留和我在看的票相关的条目（用户口径 2026-11-24）。"""

from __future__ import annotations

import json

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


def test_news_polarity_denial_is_bearish() -> None:
    """「无在手订单/不涉及/澄清」里的利好词不能算利好（2026-12-09 神州信息）。"""
    assert wb._news_polarity(
        "神州信息：抗量子密码、后量子密码等领域无在手订单及技术储备"
    ) == "利空"
    assert wb._news_polarity(
        "9天5板神州信息：没有“抗量子密码”“后量子密码”等领域的在手订单、技术储备、人才储备"
    ) == "利空"
    assert wb._news_polarity("XX：公司不涉及机器人业务") == "利空"
    assert wb._news_polarity("XX：澄清与某公司合作传闻不实") == "利空"


def test_stock_news_requires_watchlist() -> None:
    section = wb._stock_news("2026-11-24", [])
    assert section["status"] == "no_watchlist"
    assert section["items"] == []


def test_refresh_patches_cached_stock_news_without_rebuilding_home(tmp_path, monkeypatch) -> None:
    review_date = "2026-11-30"
    monkeypatch.setattr(wb, "HOME_CACHE_DIR", tmp_path)
    monkeypatch.setattr(wb, "_HOME_MEMO", {"key": ({"as_of": review_date}, 0.0)})
    monkeypatch.setattr(wb, "_stock_news_section", lambda day, sections: {
        "status": "ok", "items": [{"title": "刷新后的快讯"}],
    })
    path = tmp_path / "home_20261130.json"
    payload = {
        "schema": wb.HOME_CACHE_SCHEMA, "as_of": review_date, "review_as_of": review_date,
        "_cache_key": "key", "sections": {
            "market_review": {"status": "ok", "as_of": review_date},
            "stock_news": {"status": "pending", "items": []},
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")

    section = wb._patch_cached_stock_news(review_date)

    assert section == {"status": "ok", "items": [{"title": "刷新后的快讯"}]}
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["sections"]["market_review"] == {"status": "ok", "as_of": review_date}
    assert saved["sections"]["stock_news"] == section
    assert wb._HOME_MEMO == {}
    assert wb._patch_cached_stock_news("2026-12-01") is None
