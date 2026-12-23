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


def test_attach_stock_events_keeps_market_items_and_adds_risk_codes(monkeypatch) -> None:
    from src.services import stock_event_service as events

    feed = {
        "status": "ok",
        "as_of": "2026-11-30",
        "scanned_stocks": 12,
        "counts": {"risk_critical": 1, "order_big": 1},
        "items": [
            {"event_id": "evt-1", "code": "603578", "name": "三星新材", "event_type": "risk_critical"},
            {"event_id": "evt-2", "code": "000810", "name": "创维数字", "event_type": "order_big"},
        ],
        "risk_codes": {"603578": {"code": "603578", "level": "critical", "label": "立案/被抓"}},
        "limitations": ["采集快照范围"],
        "ai": {"status": "idle", "eligible": 2, "covered": 0},
    }
    monkeypatch.setattr(events, "build_events", lambda day: feed)
    section = {"status": "ok", "items": [{"title": "原有市场快讯", "polarity": "中性"}]}

    result = wb._attach_stock_events(section, "2026-11-30")

    assert result["items"] == [{"title": "原有市场快讯", "polarity": "中性"}]
    assert [item["event_id"] for item in result["collected_events"]] == ["evt-1", "evt-2"]
    assert result["collected_scanned"] == 12
    assert result["collected_counts"]["risk_critical"] == 1
    assert result["risk_codes"]["603578"]["label"] == "立案/被抓"
    assert result["event_ai"]["eligible"] == 2


def test_attach_positive_catalysts_marks_rising_clue_rows() -> None:
    catalysts = {"rows": [{"code": "002364", "name": "中恒电气", "unknown_reason": "仅有后续材料"}]}
    news = {
        "collected_events": [
            {
                "event_id": "evt-cat", "code": "002364", "event_type": "catalyst",
                "event_label": "增资/战投", "catalyst_stage": "推进中",
                "title": "中恒电气：宁德时代拟增资控股股东", "analysis": "待验证", "date": "2026-12-15",
            },
            {"event_id": "evt-order", "code": "002364", "event_type": "order_big", "event_label": "重大订单"},
        ]
    }

    wb._attach_positive_catalysts(catalysts, news)

    row = catalysts["rows"][0]
    assert row["positive_catalysts"][0]["event_label"] == "增资/战投"
    assert row["positive_catalysts"][0]["catalyst_stage"] == "推进中"

def test_preheat_stock_event_ai_applies_feed_and_keeps_rules_on_error(monkeypatch) -> None:
    section = {"collected_events": [{"event_id": "evt-1"}]}
    feed = {
        "status": "ok", "as_of": "2026-11-30", "scanned_stocks": 1,
        "counts": {"risk_critical": 1}, "items": [{"event_id": "evt-1", "ai_analysis": "AI"}],
        "risk_codes": {}, "limitations": [], "ai": {"status": "ready", "eligible": 1, "covered": 1},
    }
    monkeypatch.setattr(wb, "_stock_event_ai", lambda day: feed)
    wb._preheat_stock_event_ai(section, "2026-11-30")
    assert section["collected_events"] == feed["items"]
    assert section["event_ai"] == feed["ai"]

    empty = {"collected_events": []}
    called = []
    monkeypatch.setattr(wb, "_stock_event_ai", lambda day: called.append(day))
    wb._preheat_stock_event_ai(empty, "2026-11-30")
    assert called == []

    def boom(day):
        raise RuntimeError("model down")

    section2 = {"collected_events": [{"event_id": "evt-2"}], "event_ai": {"status": "idle"}}
    monkeypatch.setattr(wb, "_stock_event_ai", boom)
    wb._preheat_stock_event_ai(section2, "2026-11-30")
    assert section2["event_ai"] == {"status": "idle"}

def test_news_polarity_aligns_with_stock_event_risk_words() -> None:
    assert wb._news_polarity("10天5板百傲化学：12月22日停牌 12月23日起实施其他风险警示") == "利空"
    assert wb._news_polarity("百傲化学：因涉嫌信息披露违法违规被行政处罚") == "利空"
    assert wb._news_polarity("百傲化学：筹划发行股份购买资产事项停牌") == "中性"
    assert wb._news_polarity("ST某某：撤销其他风险警示 明日起摘帽") == "利好"


def test_merge_market_items_into_events_dedupes_same_code_same_day() -> None:
    section = {
        "items": [
            {
                "title": "百傲化学：12月23日起实施其他风险警示",
                "codes": ["603360"],
                "published_at": "2026-12-21 20:15:00",
                "polarity": "利空",
                "url": "https://example.com/a",
                "source_label": "东财",
                "tier": "个股事件",
            },
            {"title": "别的票消息", "codes": ["600519"], "published_at": "2026-12-21 10:00:00", "polarity": "中性"},
            {"title": "百傲化学 昨天的消息", "codes": ["603360"], "published_at": "2026-12-20 09:00:00", "polarity": "中性"},
        ],
        "matched": 3,
        "event_matched": 2,
        "hot_matched": 1,
        "collected_events": [
            {
                "event_id": "e1",
                "code": "603360",
                "date": "2026-12-21",
                "title": "百傲化学：实施其他风险警示",
                "polarity": "利空",
            },
        ],
    }

    out = wb._merge_market_items_into_events(section, "2026-12-21")

    assert out["merged_into_events"] == 1
    assert [item["title"] for item in out["items"]] == ["别的票消息", "百傲化学 昨天的消息"]
    assert out["matched"] == 2
    assert out["event_matched"] == 1
    assert out["hot_matched"] == 1
    event = out["collected_events"][0]
    assert event["merged_market_count"] == 1
    assert event["market_refs"][0]["title"] == "百傲化学：12月23日起实施其他风险警示"
    assert "重复" in out["merged_note"]

def test_event_refresh_codes_prioritizes_watchlist_then_hot_and_skips_hidden() -> None:
    sections = {
        "todos": [{"code": "002317"}],
        "research_observe": {
            "rows": [{"code": "600519"}, {"code": "301001"}],
            "waiting": [{"code": "600519"}],
        },
        "hot_board": {
            "rows": [{"code": "300750"}, {"code": "688001"}],
            "up_rows": [{"code": "920001"}],
        },
        "market_review": {"limit_up": [{"code": "603360"}, {"code": "002317"}]},
    }

    codes = wb._event_refresh_codes(sections)

    assert codes == ["002317", "600519", "301001", "300750", "603360"]


def test_stock_events_refresh_patches_section_with_refreshed_events(tmp_path, monkeypatch) -> None:
    review_date = "2026-12-21"
    monkeypatch.setattr(wb, "HOME_CACHE_DIR", tmp_path)
    payload = {
        "schema": wb.HOME_CACHE_SCHEMA, "as_of": review_date, "review_as_of": review_date,
        "_cache_key": "key", "sections": {
            "todos": [{"code": "002317"}],
            "stock_news": {"status": "pending", "items": []},
        },
    }
    (tmp_path / "home_20261221.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(wb, "_home_review_date", lambda day: (review_date, None))
    section = {
        "status": "ok", "items": [],
        "collected_events": [{
            "event_id": "evt-license", "code": "002317", "name": "众生药业",
            "event_type": "catalyst", "event_label": "授权/许可", "polarity": "待验证",
            "title": "众生药业：控股子公司与AbbVie就RAY1225项目签署许可协议",
        }],
    }
    monkeypatch.setattr(wb, "_patch_cached_stock_news", lambda day: section)
    called = {}

    def fake_parallel(codes, as_of, **kwargs):
        called.update({"codes": codes, "as_of": as_of, **kwargs})
        return {"requested": len(codes), "refreshed": 1, "skipped": 0, "remaining": 0, "errors": []}

    monkeypatch.setattr(
        "src.services.stock_discovery_service.refresh_stock_news_parallel", fake_parallel
    )

    result = wb.workbench_stock_events_refresh(date_str=review_date)

    assert result["ok"] is True
    assert result["requested"] == 1
    assert result["refreshed"] == 1
    assert called["codes"] == ["002317"]
    assert called["as_of"] == review_date
    assert result["stock_news"]["collected_events"][0]["event_label"] == "授权/许可"


def test_stock_events_refresh_without_codes_reports_reason(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(wb, "HOME_CACHE_DIR", tmp_path)
    monkeypatch.setattr(wb, "_home_review_date", lambda day: ("2026-12-21", None))

    result = wb.workbench_stock_events_refresh(date_str="2026-12-21")

    assert result["ok"] is False
    assert "没有可刷新的" in result["reason"]

