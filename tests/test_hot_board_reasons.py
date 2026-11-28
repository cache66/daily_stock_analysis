# -*- coding: utf-8 -*-
"""热榜「逐只为什么热」：证据拼装、LLM 输出解析与兜底（离线）。"""

from __future__ import annotations

from src.services import hot_board_service as hbs


def _row(code: str, name: str, change: float, keywords=None) -> dict:
    return {
        "code": code,
        "name": name,
        "change_pct": change,
        "keywords": keywords or [],
    }


def test_parse_reasons_handles_fence_and_noise():
    text = '```json\n[{"code": "600839", "why": "涨停；军民融合/信创"}]\n```'
    assert hbs.parse_reasons(text) == {"600839": "涨停；军民融合/信创"}
    # 前后有寒暄也能抠出来
    assert hbs.parse_reasons('好的：\n[{"code":"SZ000158","why":"信创"}]') == {"000158": "信创"}
    assert hbs.parse_reasons("不是 JSON") == {}
    assert hbs.parse_reasons("") == {}


def test_collect_evidence_builds_reason_from_facts(monkeypatch):
    # 复盘快照里没有这些票 → 用榜单涨幅反推涨停
    monkeypatch.setattr(hbs, "_load_review_snapshot", lambda as_of: {})
    monkeypatch.setattr(hbs, "_load_news_items", lambda as_of: [{"title": "四川长虹中标军工订单"}])
    monkeypatch.setattr(
        hbs,
        "_load_lhb_events",
        lambda as_of: {"600410": {"net_buy": 68870161.0, "reason": "连续三日涨幅偏离值20%"}},
    )
    monkeypatch.setattr(
        hbs,
        "_load_ret5",
        lambda as_of, codes: {"600839": {"ret5": 25.3, "ret20": 40.0}, "600410": {"ret5": 20.7, "ret20": 50.0}},
    )

    rows = [
        _row("600839", "四川长虹", 9.95, [{"concept": "军民融合", "heat": 280}, {"concept": "信创", "heat": 151}]),
        _row("600410", "华胜天成", 10.0, [{"concept": "算力概念", "heat": 4567}]),
    ]
    hbs.collect_evidence(rows, as_of="2026-11-28")

    why_839 = rows[0]["why_fallback"]
    assert "涨停" in why_839
    assert "军民融合" in why_839, "概念标签就是「为什么热」，必须出现在原因里"
    assert "近 5 日" in why_839
    assert "中标军工订单" in why_839
    assert rows[0]["evidence"]["limit_up"].startswith("涨停")

    why_410 = rows[1]["why_fallback"]
    assert "龙虎榜净买" in why_410
    assert rows[1]["evidence"]["lhb_reason"] == "连续三日涨幅偏离值20%"


def test_collect_evidence_uses_review_snapshot_when_available(monkeypatch):
    monkeypatch.setattr(
        hbs,
        "_load_review_snapshot",
        lambda as_of: {"limit_up": [{"code": "600839", "first_seal": "09:35:27", "boards": 2}]},
    )
    monkeypatch.setattr(hbs, "_load_news_items", lambda as_of: [])
    monkeypatch.setattr(hbs, "_load_lhb_events", lambda as_of: {})
    monkeypatch.setattr(hbs, "_load_ret5", lambda as_of, codes: {})

    rows = [_row("600839", "四川长虹", 0.0)]
    hbs.collect_evidence(rows, as_of="2026-11-27")
    assert "首封 09:35" in rows[0]["why_fallback"]
    assert "2 连板" in rows[0]["why_fallback"]


def test_attach_reasons_falls_back_to_evidence():
    payload = {
        "rows": [{**_row("600839", "四川长虹", 9.95), "why_fallback": "今日涨停 +9.95%；概念 军民融合(280)"}],
        "up_rows": [],
    }
    # LLM 没有输出 → 用证据原文，并标 why_src=evidence
    out = hbs.attach_reasons(payload, {})
    assert out["rows"][0]["why"] == "今日涨停 +9.95%；概念 军民融合(280)"
    assert out["rows"][0]["why_src"] == "evidence"
    assert out["reason_status"] == "missing"

    # LLM 有输出 → 用 AI 句
    out = hbs.attach_reasons(payload, {"600839": "涨停；军民融合"})
    assert out["rows"][0]["why"] == "涨停；军民融合"
    assert out["rows"][0]["why_src"] == "ai"
    assert out["reason_status"] == "ok"


def test_generate_reasons_batches(monkeypatch):
    rows = [_row(f"60{i:04d}", f"票{i}", 10.0) for i in range(20)]
    calls = []

    def fake_writer(prompt: str) -> str:
        calls.append(prompt)
        # 只取「证据」段里的代码（提示词模板里也有一个示例 code，不能算进去）
        evidence = prompt.split("证据：", 1)[-1]
        import re

        codes = re.findall(r'"code": "(\d{6})"', evidence)
        return "[" + ",".join(f'{{"code":"{c}","why":"w{c}"}}' for c in codes) + "]"

    reasons = hbs.generate_reasons(rows, batch=8, generate=fake_writer)
    assert len(calls) == 3, "20 只按 8 切块应为 3 次调用"
    assert len(reasons) == 20
    assert reasons["600000"] == "w600000"


# ---------------------------------------------------------------- 政策/外部催化


def test_collect_catalysts_classifies_and_orders(monkeypatch):
    import scripts.fetch_market_news as fmn

    items = [
        {"published_at": "2026-11-28 07:00:00", "title": "月内10余家上市公司披露算力订单"},
        {"published_at": "2026-11-28 06:00:00", "title": "国常会：加大对信创产业支持力度"},
        {"published_at": "2026-11-27 07:00:00", "title": "美国拟进一步收紧AI芯片出口管制"},
        {"published_at": "2026-11-28 08:00:00", "title": "某地猪肉价格连续三周下跌"},
    ]
    monkeypatch.setattr(hbs, "_flash_items", lambda date_str: items if date_str >= "2026-11-27" else [])
    monkeypatch.setattr(fmn, "load_news", lambda date_str, fallback_latest=False: None)
    monkeypatch.setattr(fmn, "load_global_items", lambda as_of, **kw: [])

    rows = hbs.collect_catalysts("2026-11-28", days=3)
    titles = [row["title"] for row in rows]
    assert "某地猪肉价格连续三周下跌" not in titles, "与主线无关的新闻不该进证据"
    kinds = {row["title"]: row["kind"] for row in rows}
    assert kinds["国常会：加大对信创产业支持力度"] == "政策"
    assert kinds["美国拟进一步收紧AI芯片出口管制"] == "外部"
    assert kinds["月内10余家上市公司披露算力订单"] == "产业"
    # 政策/外部排在产业之前
    assert titles.index("国常会：加大对信创产业支持力度") < titles.index("月内10余家上市公司披露算力订单")


def test_attach_macro_marks_missing_and_keeps_evidence():
    payload = {"rows": [], "as_of": "2026-11-28"}
    out = hbs.attach_macro(payload, "", [{"date": "2026-11-28", "title": "x", "kind": "政策"}])
    assert out["macro_note"] is None
    assert out["macro_status"] == "missing"
    assert out["macro_evidence_total"] == 1

    out = hbs.attach_macro(payload, "- 政策：国常会…", [])
    assert out["macro_status"] == "ok"
    assert out["macro_note"].startswith("- 政策")


def test_generate_macro_without_evidence_returns_empty(monkeypatch):
    monkeypatch.setattr(hbs, "collect_catalysts", lambda as_of, **kw: [])
    called = []
    text, catalysts, src = hbs.generate_macro({"as_of": "2026-11-28"}, generate=lambda p: called.append(p) or "x")
    assert text == ""
    assert catalysts == []
    assert src == "missing"
    assert called == [], "没有证据时不应该调用 LLM（避免编政策）"


def test_generate_macro_falls_back_when_llm_empty(monkeypatch):
    catalysts = [
        {"date": "2026-11-27", "title": "工信部：加快6G建设", "kind": "政策"},
        {"date": "2026-11-28", "title": "月内10余家公司披露算力订单", "kind": "产业"},
    ]
    monkeypatch.setattr(hbs, "collect_catalysts", lambda as_of, **kw: catalysts)
    text, evidence, src = hbs.generate_macro(
        {"as_of": "2026-11-28", "hot_concepts": [{"concept": "算力", "count": 6}]},
        generate=lambda prompt: "   ",
    )
    assert text, "LLM 返回空时必须走确定性兜底，不能空白"
    assert "主线" in text and "工信部" in text and "外部" in text
    assert src == "evidence"
    assert evidence == catalysts


def test_generate_macro_uses_writer(monkeypatch):
    catalysts = [{"date": "2026-11-27", "title": "国常会首提国家队", "kind": "政策"}]
    monkeypatch.setattr(hbs, "collect_catalysts", lambda as_of, **kw: catalysts)
    text, evidence, src = hbs.generate_macro(
        {"as_of": "2026-11-28", "hot_concepts": [{"concept": "算力", "count": 6}]},
        generate=lambda prompt: "- 主线：算力；催化：国常会",
    )
    assert text.startswith("- 主线")
    assert src == "ai"
    assert evidence == catalysts


def test_global_stream_covers_export_control(monkeypatch):
    """出口管制/制裁类常常只出现在全球直播里，而且不带「A股」字样。"""
    import scripts.fetch_market_news as fmn

    monkeypatch.setattr(hbs, "_flash_items", lambda date_str: [])
    monkeypatch.setattr(fmn, "load_news", lambda date_str, fallback_latest=False: None)
    monkeypatch.setattr(
        fmn,
        "load_global_items",
        lambda as_of, **kw: [
            {
                "source": "sina",
                "title": "美国商务部拟进一步限制对华AI芯片出口",
                "summary": "美国商务部拟进一步限制对华AI芯片出口，涉及算力卡与HBM",
                "published_at": "2026-11-28 09:00:00",
            },
            {"source": "sina", "title": "乐乐茶全线降价超30%", "summary": "消费新闻", "published_at": "2026-11-28 09:10:00"},
        ],
    )
    rows = hbs.collect_catalysts("2026-11-28", days=2, concepts=["算力"])
    assert len(rows) == 1, "与主线无关的消费新闻不该进证据"
    assert rows[0]["kind"] == "外部"
    assert rows[0]["relevant"] is True, "命中主线概念（算力）的排最前"
    assert rows[0]["source"] == "sina"


def test_load_global_items_caches(tmp_path, monkeypatch):
    import scripts.fetch_market_news as fmn

    monkeypatch.setattr(fmn, "CACHE_DIR", tmp_path)
    calls = []

    def fake_raw(limit):
        calls.append(limit)
        return [{"title": "t1", "summary": "s1", "published_at": "2026-11-28 09:00:00"}]

    monkeypatch.setattr(fmn, "_fetch_sina_raw", fake_raw)
    first = fmn.load_global_items("2026-11-28")
    second = fmn.load_global_items("2026-11-28")
    assert first == second
    assert len(calls) == 1, "90 分钟内应该命中文件缓存，不重复抓取"
    # 缓存过期 → 重抓
    assert fmn.load_global_items("2026-11-28", max_age_minutes=0)
    assert len(calls) == 2
