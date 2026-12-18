# -*- coding: utf-8 -*-
"""个股采集事件：立案/被抓硬风险、订单/大单规则分析与 AI 缓存。"""
from __future__ import annotations

import json

from src.services import stock_event_service as events


def _write_stock_news(root, day_compact: str, code: str, items: list[dict]) -> None:
    folder = root / day_compact
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{code}.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


def test_classify_event_hard_rules():
    critical = events.classify_event("603578，被证监会立案调查！")
    assert critical["event_type"] == "risk_critical"
    assert critical["polarity"] == "超级利空"
    assert critical["risk_level"] == "critical"
    assert "超级利空" in critical["analysis"]

    order = events.classify_event("神州数码：子公司联合中标3.84亿元南方电网项目")
    assert order["event_type"] == "order_big"
    assert order["order_amount_yi"] == 3.84
    assert order["polarity"] == "待验证"
    assert "低毛利" in order["analysis"]

    small = events.classify_event("某公司：签订 2000 万元供货合同")
    assert small["event_type"] == "order"
    assert small["order_amount_yi"] == 0.2
    assert "不能判断对业绩有实质提升" in small["analysis"]

    cancel = events.classify_event("解除8.9亿元算力合同！")
    assert cancel["event_type"] == "order_cancel"
    assert cancel["polarity"] == "利空"

    noise = events.classify_event("主力动向：12月15日特大单净流出10.72亿元")
    assert noise["event_type"] == "other"
    assert noise["analysis"] == ""

    catalyst = events.classify_event(
        "中恒电气：宁德时代拟增资控股股东，需完成反垄断审查，推进中尚存不确定性",
        "公司控股股东与宁德时代签署增资协议，目前有序推进中。",
    )
    assert catalyst["event_type"] == "catalyst"
    assert catalyst["event_label"] == "增资/战投"
    assert catalyst["catalyst_stage"] == "推进中"
    assert catalyst["polarity"] == "待验证"
    assert "控股股东" in catalyst["analysis"]
    assert "待验证" in catalyst["analysis"]

    rumor = events.classify_event("华映科技：回应借壳上市传闻")
    assert rumor["event_type"] == "other"
    digest = events.classify_event("上证早知道｜某公司拟10亿元收购资产；另一公司获订单")
    assert digest["event_type"] == "other"


def test_build_events_filters_noise_matches_stock_and_collects_risk_codes(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    names = {
        "603578": "三星新材", "000810": "创维数字", "688498": "源杰科技",
        "000566": "海南海药", "600001": "无关样本",
    }
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: names.get(str(code), ""))

    _write_stock_news(stock_root, "20261218", "603578", [
        {"code": "603578", "title": "603578，被证监会立案调查！", "time": "2026-12-18 18:00:00", "source": "证券时报"},
        {"code": "603578", "title": "三星新材603578龙虎榜数据(12-18)", "time": "2026-12-18 17:00:00", "source": "东财"},
    ])
    _write_stock_news(stock_root, "20261216", "000810", [
        {"code": "000810", "title": "创维数字：子公司签订2.04亿元产业园代建合同", "time": "2026-12-16 17:32:00", "source": "财联社"},
    ])
    _write_stock_news(stock_root, "20261218", "688498", [
        {"code": "688498", "title": "688498：获17.8亿元订单", "time": "2026-12-18 09:00:00", "source": "媒体"},
    ])
    _write_stock_news(stock_root, "20261218", "600001", [
        {"code": "600001", "title": "海南海药：披露3起合同纠纷诉讼", "time": "2026-12-18 10:00:00", "source": "媒体"},
    ])
    company_root.mkdir()
    (company_root / "000566.json").write_text(json.dumps({
        "code": "000566",
        "items": [
            {"title": "海南海药披露3起合同纠纷诉讼，涉案金额合计约8482万元", "time": "2026-12-15 16:00:00", "source": "媒体"},
            {"title": "主力动向：12月15日特大单净流出10.72亿元", "time": "2026-12-15 17:00:00", "source": "媒体"},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    feed = events.build_events("2026-12-18")

    assert feed["status"] == "ok"
    by_code = {item["code"]: item for item in feed["items"]}
    assert set(by_code) == {"603578", "000810", "000566"}
    assert by_code["603578"]["event_type"] == "risk_critical"
    assert by_code["603578"]["event_label"] == "立案/被抓"
    assert by_code["000810"]["event_type"] == "order_big"
    assert by_code["000810"]["order_amount_yi"] == 2.04
    assert by_code["000566"]["event_type"] == "risk"
    assert "688498" not in by_code
    assert feed["risk_codes"]["603578"]["level"] == "critical"
    assert feed["counts"] == {"risk_critical": 1, "order_big": 1, "risk": 1}


def test_generate_ai_keeps_hard_rule_and_reuses_cache(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: {"603578": "三星新材", "000810": "创维数字"}.get(str(code), ""))
    _write_stock_news(stock_root, "20261218", "603578", [
        {"code": "603578", "title": "603578，被证监会立案调查！", "time": "2026-12-18 18:00:00"},
    ])
    _write_stock_news(stock_root, "20261216", "000810", [
        {"code": "000810", "title": "创维数字：子公司签订2.04亿元产业园代建合同", "time": "2026-12-16 17:32:00"},
    ])
    calls = []

    def fake_generate(prompt):
        calls.append(prompt)
        feed = events.build_events("2026-12-18")
        rows = []
        for item in feed["items"]:
            rows.append({
                "event_id": item["event_id"],
                "risk_level": "low" if item["event_type"] == "risk_critical" else "none",
                "analysis": "模型补充：跟踪后续公告。" if item["event_type"] == "risk_critical" else "模型补充：核对毛利率和营收占比。",
            })
        return json.dumps(rows, ensure_ascii=False), "fake-model"

    result = events.generate_ai_analyses("2026-12-18", generate=fake_generate)
    assert result["ai"]["status"] == "ready"
    assert len(calls) == 1
    critical = next(item for item in result["items"] if item["code"] == "603578")
    assert critical["ai_analysis"].startswith("硬规则：立案/被抓属于超级利空")
    order = next(item for item in result["items"] if item["code"] == "000810")
    assert "核对毛利率" in order["ai_analysis"]

    cached = events.generate_ai_analyses("2026-12-18", generate=fake_generate)
    assert len(calls) == 1
    assert cached["ai"]["status"] == "ready"


def test_annotate_risk_flags_is_recursive_and_keeps_risk_codes_untouched():
    risks = {"603578": {"code": "603578", "name": "三星新材", "level": "critical", "label": "立案/被抓", "title": "被立案"}}
    sections = {
        "rows": [{"code": "603578", "name": "三星新材"}, {"code": "000001", "name": "平安银行"}],
        "nested": {"limit_up": [{"code": "603578"}], "risk_codes": risks},
    }
    result = events.annotate_risk_flags(sections, risks)
    assert result["rows"][0]["risk_flag"]["label"] == "立案/被抓"
    assert "risk_flag" not in result["rows"][1]
    assert result["nested"]["limit_up"][0]["risk_flag"]["level"] == "critical"
    assert "risk_flag" not in result["nested"]["risk_codes"]["603578"]
