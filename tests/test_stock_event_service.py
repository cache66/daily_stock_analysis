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

    resolved = events.classify_event("卓翼科技子公司288万元被冻结资金已解除")
    assert resolved["event_type"] == "risk_resolved"
    assert resolved["event_label"] == "风险解除"
    assert resolved["polarity"] == "利好"
    assert resolved["order_amount_yi"] is None
    hold = events.classify_event("002531，实控人解除留置！股价飙涨")
    assert hold["event_type"] == "risk_resolved" and hold["polarity"] == "利好"
    denied = events.classify_event("某公司澄清：网传被立案调查不实")
    assert denied["event_type"] == "risk_resolved"
    assert denied["event_label"] == "风险澄清" and denied["polarity"] == "中性"


def test_build_events_filters_noise_matches_stock_and_collects_risk_codes(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    names = {
        "603578": "三星新材", "000810": "创维数字", "688498": "源杰科技",
        "000566": "海南海药", "600001": "无关样本", "600002": "ST测试",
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
    _write_stock_news(stock_root, "20261218", "600002", [
        {"code": "600002", "title": "ST测试：被证监会立案调查", "time": "2026-12-18 11:00:00", "source": "媒体"},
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
    assert "600002" not in by_code
    assert "600002" not in feed["risk_codes"]
    assert feed["risk_codes"]["603578"]["level"] == "critical"
    assert feed["counts"] == {"risk_critical": 1, "order_big": 1, "risk": 1}


def test_risk_codes_cover_half_year_sorted_newest_first_and_skip_st(tmp_path, monkeypatch):
    from datetime import date, timedelta

    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    names = {"600101": "旧案样本", "600102": "新案样本", "600103": "*ST样本", "600104": "次新样本"}
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: names.get(str(code), ""))
    old_day = (date(2026, 12, 18) - timedelta(days=150)).isoformat()
    _write_stock_news(stock_root, old_day.replace("-", ""), "600101", [
        {"code": "600101", "title": "600101：被证监会立案调查", "time": f"{old_day} 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261217", "600102", [
        {"code": "600102", "title": "600102：被证监会立案调查", "time": "2026-12-17 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261216", "600104", [
        {"code": "600104", "title": "600104：被证监会立案调查", "time": "2026-12-16 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261218", "600103", [
        {"code": "600103", "title": "*ST样本：被证监会立案调查", "time": "2026-12-18 10:00:00"},
    ])

    feed = events.build_events("2026-12-18")

    assert events.RISK_DAYS == 180
    assert list(feed["risk_codes"]) == ["600102", "600104", "600101"]
    assert "600103" not in feed["risk_codes"]
    assert [item["code"] for item in feed["items"]] == ["600102", "600104"]
    assert all(item["code"] != "600103" for item in feed["items"])


def test_build_events_clears_resolved_risk_and_merges_duplicate_events(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    monkeypatch.setattr(events, "OVERRIDES_PATH", tmp_path / "stock_event_overrides.json")
    import src.services.stock_name_index as index

    names = {"002531": "天顺风能", "002674": "兴业科技", "002369": "卓翼科技"}
    monkeypatch.setattr(index, "name_of", lambda code: names.get(str(code), ""))
    _write_stock_news(stock_root, "20261205", "002531", [
        {"code": "002531", "title": "002531，突发！董事长被立案调查并留置", "time": "2026-12-05 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261208", "002531", [
        {"code": "002531", "title": "002531，实控人解除留置！股价飙涨", "time": "2026-12-08 10:00:00"},
        {"code": "002531", "title": "天顺风能：子公司签署4.7亿元海工订单", "time": "2026-12-08 11:00:00"},
    ])
    _write_stock_news(stock_root, "20261214", "002674", [
        {"code": "002674", "title": "昔日7连板，今拟被罚930万元！收购公告“误导性”陈述，兴业科技收《行政处罚事先告知书》", "time": "2026-12-14 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261215", "002674", [
        {"code": "002674", "title": "兴业科技：跨界“追光”信披具误导性 公司及董事长、董秘拟被罚总计930万元", "time": "2026-12-15 10:00:00"},
    ])
    _write_stock_news(stock_root, "20261215", "002369", [
        {"code": "002369", "title": "卓翼科技子公司288万元被冻结资金已解除", "time": "2026-12-15 10:00:00"},
    ])

    feed = events.build_events("2026-12-18")
    by_code = {}
    for item in feed["items"]:
        by_code.setdefault(item["code"], []).append(item)

    assert "002531" not in feed["risk_codes"]
    assert {item["event_type"] for item in by_code["002531"]} == {"risk_resolved", "order_big"}
    assert "002369" in by_code and by_code["002369"][0]["event_type"] == "risk_resolved"
    assert by_code["002369"][0]["polarity"] == "利好"
    risks_002674 = [item for item in by_code["002674"] if item["event_type"] == "risk"]
    assert len(risks_002674) == 1
    assert risks_002674[0]["date"] == "2026-12-15"
    assert risks_002674[0]["merged_count"] == 2


def test_build_events_honors_ignore_overrides(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    override_path = tmp_path / "stock_event_overrides.json"
    override_path.write_text(json.dumps({
        "ignore": [{"code": "002369", "title_contains": "冻结资金已解除"}],
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    monkeypatch.setattr(events, "OVERRIDES_PATH", override_path)
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: "卓翼科技" if str(code) == "002369" else "")
    _write_stock_news(stock_root, "20261215", "002369", [
        {"code": "002369", "title": "卓翼科技子公司288万元被冻结资金已解除", "time": "2026-12-15 10:00:00"},
    ])
    feed = events.build_events("2026-12-18")
    assert all(item["code"] != "002369" for item in feed["items"])


def test_generate_ai_keeps_hard_rule_and_reuses_cache(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: {"603578": "三星新材", "002364": "中恒电气"}.get(str(code), ""))
    _write_stock_news(stock_root, "20261218", "603578", [
        {"code": "603578", "title": "603578，被证监会立案调查！", "time": "2026-12-18 18:00:00"},
    ])
    _write_stock_news(stock_root, "20261216", "000810", [
        {"code": "000810", "title": "创维数字：子公司签订2.04亿元产业园代建合同", "time": "2026-12-16 17:32:00"},
    ])
    _write_stock_news(stock_root, "20261215", "002364", [
        {"code": "002364", "title": "中恒电气：宁德时代拟增资控股股东，需完成反垄断审查，推进中尚存不确定性", "time": "2026-12-15 20:00:00"},
    ])
    calls = []

    def fake_generate(prompt):
        calls.append(prompt)
        payload = json.loads(prompt.split("数据：", 1)[1])
        rows = []
        for item in payload:
            if item["event_type"] == "risk_critical":
                rows.append({"event_id": item["event_id"], "risk_level": "low", "analysis": "模型补充：跟踪后续公告。"})
            else:
                rows.append({"event_id": item["event_id"], "risk_level": "none", "analysis": "模型补充：核对是否落到上市公司。"})
        return json.dumps(rows, ensure_ascii=False), "fake-model"

    result = events.generate_ai_analyses("2026-12-18", generate=fake_generate)
    assert result["ai"]["status"] == "ready"
    assert result["ai"]["eligible"] == 2
    assert result["ai"]["covered"] == 2
    assert len(calls) == 1
    prompt_items = json.loads(calls[0].split("数据：", 1)[1])
    assert {item["event_type"] for item in prompt_items} == {"risk_critical", "catalyst"}
    assert not any(item["code"] == "000810" for item in prompt_items)
    critical = next(item for item in result["items"] if item["code"] == "603578")
    assert critical["ai_analysis"].startswith("硬规则：立案/被抓属于超级利空")
    catalyst = next(item for item in result["items"] if item["code"] == "002364")
    assert "核对是否落到上市公司" in catalyst["ai_analysis"]
    order = next(item for item in result["items"] if item["code"] == "000810")
    assert order["ai_analysis"] is None and "重大订单" in order["analysis"]

    cached = events.generate_ai_analyses("2026-12-18", generate=fake_generate)
    assert len(calls) == 1
    assert cached["ai"]["status"] == "ready"
    assert cached["ai"]["covered"] == 2


def test_ai_targets_cover_critical_and_latest_limited_catalysts(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: "")
    for idx in range(10):
        code = f"6000{idx:02d}"
        day = f"2026-12-{8 + idx:02d}"
        _write_stock_news(stock_root, day.replace("-", ""), code, [
            {"code": code, "title": f"{code}：拟收购某公司股权", "time": f"{day} 10:00:00"},
        ])
    _write_stock_news(stock_root, "20261218", "603578", [
        {"code": "603578", "title": "603578，被证监会立案调查！", "time": "2026-12-18 18:00:00"},
    ])

    feed = events.build_events("2026-12-18")
    assert feed["counts"]["catalyst"] == 10
    targets = events._ai_target_items(feed["items"])
    catalyst_targets = [item for item in targets if item["event_type"] == "catalyst"]
    assert len(targets) == 1 + events.AI_CATALYST_LIMIT == 9
    assert feed["ai"]["eligible"] == 9
    assert {item["date"] for item in catalyst_targets} == {f"2026-12-{day:02d}" for day in range(10, 18)}
    assert any(item["event_type"] == "risk_critical" for item in targets)

    calls = []

    def fake_generate(prompt):
        payload = json.loads(prompt.split("数据：", 1)[1])
        calls.append(payload)
        return json.dumps(
            [{"event_id": item["event_id"], "analysis": "AI 说明"} for item in payload],
            ensure_ascii=False,
        ), "fake-model"

    result = events.generate_ai_analyses("2026-12-18", generate=fake_generate)
    assert len(calls) == 2
    assert result["ai"]["eligible"] == 9 and result["ai"]["covered"] == 9
    analyzed = {item["code"] for item in result["items"] if item.get("ai_analysis")}
    assert analyzed == {item["code"] for item in targets}


def test_ai_skips_when_only_orders_and_regular_risks(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: "")
    _write_stock_news(stock_root, "20261218", "000810", [
        {"code": "000810", "title": "000810：子公司签订2.04亿元产业园代建合同", "time": "2026-12-18 17:32:00"},
    ])
    _write_stock_news(stock_root, "20261218", "600001", [
        {"code": "600001", "title": "600001：披露合同纠纷诉讼", "time": "2026-12-18 10:00:00"},
    ])

    def fail_generate(prompt):
        raise AssertionError("should not call model")

    result = events.generate_ai_analyses("2026-12-18", generate=fail_generate)
    assert result["ai"]["status"] == "idle"
    assert result["ai"]["eligible"] == 0
    assert all(not item.get("ai_analysis") for item in result["items"])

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

def test_classify_event_treats_other_risk_warning_as_risk() -> None:
    result = events.classify_event("10天5板百傲化学：12月22日停牌 12月23日起实施其他风险警示")
    assert result["event_type"] in {"risk", "risk_critical"}
    assert result["polarity"] == "利空"
    assert result["event_label"]
    assert result["analysis"]

def test_classify_event_recognizes_license_deal_catalysts() -> None:
    titles = (
        "众生药业：控股子公司与AbbVie就RAY1225项目签署许可协议",
        "众生药业：控股子公司授予AbbVie多肽类GLP-1/GIP双受体激动剂在除大中华区外的全球范围内独家开发、生产及商业化销售权利",
        "众生药业子公司众生睿创与AbbVie Inc.签署许可协议",
    )
    for title in titles:
        result = events.classify_event(title)
        assert result["event_type"] == "catalyst"
        assert result["event_label"] == "授权/许可"
        assert result["polarity"] == "待验证"
        assert result["catalyst_stage"] == "已签署"
    cancelled = events.classify_event("众生药业：终止与某公司许可协议")
    assert cancelled["event_type"] == "catalyst_cancel"
    assert cancelled["polarity"] == "利空"


def test_build_events_includes_license_deal_from_company_news(tmp_path, monkeypatch):
    company_root = tmp_path / "company_news"
    company_root.mkdir()
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", tmp_path / "stock_news")
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", tmp_path / "ai")
    monkeypatch.setattr(events, "OVERRIDES_PATH", tmp_path / "overrides.json")
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: {"002317": "众生药业"}.get(str(code), ""))
    (company_root / "002317.json").write_text(json.dumps({
        "code": "002317", "status": "ok", "fetched_on": "2026-12-21",
        "items": [
            {
                "title": "众生药业：控股子公司与AbbVie就RAY1225项目签署许可协议",
                "date": "2026-12-21", "published_at": "2026-12-21 20:53:00",
                "source": "证券时报网", "url": "",
            },
            {
                "title": "众生药业：控股子公司授予AbbVie多肽类GLP-1/GIP双受体激动剂在除大中华区外的全球范围内独家开发、生产及商业化销售权利",
                "date": "2026-12-21", "published_at": "2026-12-21 20:42:27",
                "source": "财联社", "url": "",
            },
        ],
    }, ensure_ascii=False), encoding="utf-8")

    feed = events.build_events("2026-12-21")

    rows = [item for item in feed["items"] if item["code"] == "002317"]
    assert rows
    assert rows[0]["event_type"] == "catalyst"
    assert rows[0]["event_label"] == "授权/许可"
    assert rows[0]["catalyst_stage"] == "已签署"


def test_build_events_merges_repeated_catalysts_and_risks_across_days(tmp_path, monkeypatch):
    stock_root = tmp_path / "stock_news"
    company_root = tmp_path / "company_news"
    ai_root = tmp_path / "ai"
    monkeypatch.setattr(events, "STOCK_NEWS_DIR", stock_root)
    monkeypatch.setattr(events, "COMPANY_NEWS_DIR", company_root)
    monkeypatch.setattr(events, "AI_CACHE_DIR", ai_root)
    monkeypatch.setattr(events, "OVERRIDES_PATH", tmp_path / "overrides.json")
    import src.services.stock_name_index as index

    names = {"002005": "德豪润达", "002317": "众生药业", "603668": "天马科技"}
    monkeypatch.setattr(index, "name_of", lambda code: names.get(str(code), ""))
    company_root.mkdir()
    (company_root / "002005.json").write_text(json.dumps({
        "code": "002005", "items": [
            {
                "title": "德豪润达：拟收购临港元企51%股权 新增算力服务业务",
                "date": "2026-12-22", "published_at": "2026-12-22 17:49:00",
            },
            {
                "title": "强势涨停！德豪润达拟跨界收购临港元企51%股权，标的算力业务依赖商汤科技",
                "date": "2026-12-23", "published_at": "2026-12-23 13:12:03",
            },
        ],
    }, ensure_ascii=False), encoding="utf-8")
    (company_root / "002317.json").write_text(json.dumps({
        "code": "002317", "items": [
            {
                "title": "众生药业：控股子公司授予AbbVie多肽类GLP-1/GIP双受体激动剂在除大中华区外的全球范围内独家开发、生产及商业化销售权利",
                "date": "2026-12-21", "published_at": "2026-12-21 20:42:27",
            },
            {
                "title": "众生药业控股子公司将RAY1225海外权益授权AbbVie，获1.5亿美元首付款",
                "date": "2026-12-22", "published_at": "2026-12-22 11:26:00",
            },
        ],
    }, ensure_ascii=False), encoding="utf-8")
    _write_stock_news(stock_root, "20261218", "603668", [
        {
            "code": "603668",
            "title": "天马科技：新增诉讼、仲裁涉案约1.71亿元、逾期借款及票据本金约3.53亿元",
            "time": "2026-12-18 19:53:00",
        },
    ])
    _write_stock_news(stock_root, "20261223", "603668", [
        {
            "code": "603668",
            "title": "天马科技实控人全部持股又遭轮候冻结",
            "time": "2026-12-23 19:39:00",
        },
    ])

    feed = events.build_events("2026-12-23")
    by_code = {}
    for item in feed["items"]:
        by_code.setdefault(item["code"], []).append(item)

    cats_002005 = [item for item in by_code["002005"] if item["event_type"] == "catalyst"]
    assert len(cats_002005) == 1
    assert cats_002005[0]["date"] == "2026-12-23"
    assert cats_002005[0]["merged_count"] == 2
    assert cats_002005[0]["merged_dates"] == ["2026-12-22", "2026-12-23"]

    cats_002317 = [item for item in by_code["002317"] if item["event_type"] == "catalyst"]
    assert len(cats_002317) == 1
    assert cats_002317[0]["date"] == "2026-12-22"
    assert cats_002317[0]["merged_count"] == 2
    assert cats_002317[0]["merged_dates"] == ["2026-12-21", "2026-12-22"]
    assert cats_002317[0]["catalyst_stage"] == "已签署"
    assert "（已签署）" in cats_002317[0]["analysis"]
    assert cats_002317[0]["confidence"] == "medium"

    risks_603668 = [item for item in by_code["603668"] if item["event_type"] == "risk"]
    assert len(risks_603668) == 1
    assert risks_603668[0]["date"] == "2026-12-23"
    assert risks_603668[0]["merged_count"] == 2
    assert risks_603668[0]["merged_dates"] == ["2026-12-18", "2026-12-23"]

