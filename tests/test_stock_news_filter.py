# -*- coding: utf-8 -*-
"""个股快讯价值分级：边角行业新闻必须被隐藏（离线测试，不联网）。"""

from __future__ import annotations

import json
from pathlib import Path

from api.v1.endpoints import workbench as wb


def _write_news(tmp_path: Path, monkeypatch, as_of: str, items: list) -> None:
    monkeypatch.setattr("scripts.fetch_market_news.CACHE_DIR", tmp_path)
    payload = {"as_of": as_of, "items": items, "total": len(items), "sources": {}}
    (tmp_path / f"news_{as_of.replace('-', '')}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _names(monkeypatch, mapping: dict) -> None:
    """替换名称索引，避免依赖真实 akshare 快照。"""
    import src.services.stock_name_index as index

    monkeypatch.setattr(index, "name_of", lambda code: mapping.get(str(code), ""))


def _item(title: str, source: str = "eastmoney") -> dict:
    return {
        "title": title,
        "summary": title,
        "url": "http://example.invalid/x",
        "source": source,
        "source_label": source,
        "published_at": "2026-11-28 10:00:00",
    }


def test_market_news_cache_writes_to_patched_dir(tmp_path, monkeypatch):
    """save_news 的创建目录/写入/读取/回退必须共用同一个 CACHE_DIR。"""
    from scripts import fetch_market_news as fetch

    monkeypatch.setattr(fetch, "CACHE_DIR", tmp_path)
    path = fetch.save_news("2026-11-19", {"as_of": "2026-11-19", "items": [], "total": 0})

    assert path.parent == tmp_path
    assert path.is_file()
    assert fetch.load_news("2026-11-19", fallback_latest=True)["as_of"] == "2026-11-19"


def test_edge_news_is_hidden(tmp_path, monkeypatch):
    """金饰克价 / ETF 净流入 这类边角新闻不能出现在展示列表里。"""
    _write_news(
        tmp_path,
        monkeypatch,
        "2026-11-28",
        [
            _item("老凤祥门店金饰克价涨到1092元 金饰价一夜涨22元"),
            _item("同花顺数据显示，昨日ETF资金整体净流入229.89亿元", source="ths"),
            _item("太平洋：上海航交所本周海岬型船运价快速上涨"),
        ],
    )
    _names(monkeypatch, {"600612": "老凤祥", "300033": "同花顺", "601099": "太平洋"})
    payload = wb._stock_news("2026-11-28", ["600612", "300033", "601099"], hot_codes=["300033"])

    titles = [row["title"] for row in payload["items"]]
    assert titles == []
    assert payload["hidden_count"] == 3
    reasons = {row["title"]: row["tier"] for row in payload["hidden"]}
    assert reasons["老凤祥门店金饰克价涨到1092元 金饰价一夜涨22元"] == "行业盘面"
    assert reasons["同花顺数据显示，昨日ETF资金整体净流入229.89亿元"] == "行业盘面"


def test_stock_event_is_shown(tmp_path, monkeypatch):
    """终止合并 / 回购 / 中标 这类个股事件必须展示，并按多空分类。"""
    _write_news(
        tmp_path,
        monkeypatch,
        "2026-11-28",
        [
            _item("600095、601519，突然终止合并"),
            _item("思特威：实控人提议回购5亿至10亿元股份用于注销"),
        ],
    )
    _names(monkeypatch, {"600095": "湘财股份", "688213": "思特威"})
    payload = wb._stock_news("2026-11-28", ["600095", "688213"])

    assert len(payload["items"]) == 2
    assert payload["event_matched"] == 2
    by_code = {row["codes"][0]: row for row in payload["items"]}
    assert by_code["600095"]["tier"] == "个股事件"
    assert by_code["600095"]["polarity"] == "利空"
    assert by_code["688213"]["polarity"] == "利好"


def test_hot_stock_without_event_word_is_shown(tmp_path, monkeypatch):
    """没有事件词，但票在今日热榜/涨停里 → 算「热度票」，仍展示。"""
    _write_news(tmp_path, monkeypatch, "2026-11-28", [_item("华胜天成获多家机构调研关注")])
    _names(monkeypatch, {"600410": "华胜天成"})
    payload = wb._stock_news("2026-11-28", ["600410"], hot_codes=["600410"])

    # 「机构调研」是盘面词，优先于热度，避免调研稿冒充个股事件
    assert payload["items"] == []
    assert payload["hidden"][0]["tier"] == "行业盘面"

    _write_news(tmp_path, monkeypatch, "2026-11-28", [_item("华胜天成封上涨停板，算力概念领涨")])
    payload = wb._stock_news("2026-11-28", ["600410"], hot_codes=["600410"])
    assert payload["items"][0]["tier"] == "热度票"


def test_media_name_only_mention_is_hidden(tmp_path, monkeypatch):
    """同花顺既是票也是快讯来源：标题里出现不等于它有事发生。"""
    _write_news(tmp_path, monkeypatch, "2026-11-28", [_item("同花顺：两市成交额放大至1.2万亿", source="ths")])
    _names(monkeypatch, {"300033": "同花顺"})
    payload = wb._stock_news("2026-11-28", ["300033"], hot_codes=["300033"])
    assert payload["items"] == []
    assert payload["hidden"][0]["tier"] in ("行业盘面", "泛提及")


def test_fallback_to_latest_news_file(tmp_path, monkeypatch):
    """复盘日是上一交易日时，仍要读到最近一份快讯（否则手动刷新看不到新消息）。"""
    _write_news(tmp_path, monkeypatch, "2026-11-28", [_item("某公司：签署重大合同")])
    _names(monkeypatch, {"600000": "某公司"})
    payload = wb._stock_news("2026-11-27", ["600000"])
    assert payload["news_as_of"] == "2026-11-28"
    assert len(payload["items"]) == 1
