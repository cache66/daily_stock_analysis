# -*- coding: utf-8 -*-
"""当日快讯采集与工作台新闻区块的离线测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import fetch_market_news as fmn


def _item(source: str, title: str, published_at: str) -> dict:
    return {
        "source": source,
        "source_label": source.upper(),
        "title": title,
        "summary": title,
        "url": "",
        "published_at": published_at,
        "published_date": published_at[:10],
    }


def test_build_news_dedupes_sorts_and_limits(monkeypatch) -> None:
    def src_a(limit: int):
        return [
            _item("a", "同一标题", "2026-11-19 09:00:00"),
            _item("a", "另一条", "2026-11-19 08:00:00"),
        ]

    def src_b(limit: int):
        return [
            _item("b", "同一标题", "2026-11-19 09:00:00"),
            _item("b", "最新一条", "2026-11-19 10:00:00"),
        ]

    monkeypatch.setitem(fmn.SOURCES, "a", ("A源", src_a))
    monkeypatch.setitem(fmn.SOURCES, "b", ("B源", src_b))

    payload = fmn.build_news("2026-11-19", sources=["a", "b"], total=2)

    assert payload["status"] == "ok"
    assert payload["total"] == 2
    # 去重后按发布时间倒序
    assert [item["title"] for item in payload["items"]] == ["最新一条", "同一标题"]
    assert payload["sources"] == {"a": 2, "b": 2}


def test_build_news_isolates_source_failure(monkeypatch) -> None:
    def boom(limit: int):
        raise RuntimeError("down")

    monkeypatch.setitem(fmn.SOURCES, "bad", ("坏源", boom))
    monkeypatch.setitem(
        fmn.SOURCES, "good", ("好源", lambda limit: [_item("good", "可用", "2026-11-19 09:00:00")])
    )

    payload = fmn.build_news("2026-11-19", sources=["bad", "good"])

    assert payload["status"] == "ok"
    assert payload["total"] == 1
    assert payload["failures"]
    assert "坏源" in payload["failures"][0]


def test_build_news_empty_marks_limited(monkeypatch) -> None:
    monkeypatch.setitem(fmn.SOURCES, "empty", ("空源", lambda limit: []))

    payload = fmn.build_news("2026-11-19", sources=["empty"])

    assert payload["status"] == "limited"
    assert payload["items"] == []


def test_save_and_load_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(fmn, "CACHE_DIR", tmp_path)
    payload = fmn.build_news(
        "2026-11-19",
        sources=[],
    )
    path = fmn.save_news("2026-11-19", {**payload, "items": [_item("x", "标题", "2026-11-19 09:00:00")]})

    assert path.is_file()
    loaded = fmn.load_news("2026-11-19")
    assert loaded is not None
    assert loaded["items"][0]["title"] == "标题"
    assert fmn.load_news("2026-11-18") is None


def test_workbench_news_section_reads_cache(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench

    monkeypatch.setattr(fmn, "CACHE_DIR", tmp_path)
    fmn.save_news(
        "2026-11-19",
        {
            "as_of": "2026-11-19",
            "generated_at": "2026-11-19T21:30:00",
            "status": "ok",
            "sources": {"eastmoney": 3},
            "failures": [],
            "total": 1,
            "items": [_item("eastmoney", "标题", "2026-11-19 09:00:00")],
        },
    )

    section = workbench._market_news("2026-11-19")

    assert section["status"] == "ok"
    assert len(section["items"]) == 1


def test_workbench_news_section_pending_when_missing(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench

    monkeypatch.setattr(fmn, "CACHE_DIR", tmp_path)
    section = workbench._market_news("2026-11-19")

    assert section["status"] == "pending"
    assert section["items"] == []


def test_news_relevance_ranks_cn_first(monkeypatch) -> None:
    def mixed(limit: int):
        return [
            _item("mix", "美联储维持利率不变", "2026-11-19 10:00:00"),
            _item("mix", "深市回购金额超200亿元", "2026-11-19 09:00:00"),
            _item("mix", "某明星演唱会门票售罄", "2026-11-19 11:00:00"),
        ]

    monkeypatch.setitem(fmn.SOURCES, "mix", ("混合源", mixed))

    payload = fmn.build_news("2026-11-19", sources=["mix"])

    assert [item["relevance"] for item in payload["items"]] == [
        "cn_market",
        "global_macro",
        "other",
    ]
    # 同档保持时间倒序：A 股相关排第一，即使它不是最新
    assert payload["items"][0]["title"] == "深市回购金额超200亿元"


def test_news_cn_only_drops_non_cn(monkeypatch) -> None:
    def mixed(limit: int):
        return [
            _item("mix", "美联储维持利率不变", "2026-11-19 10:00:00"),
            _item("mix", "沪指收涨 1.2%", "2026-11-19 09:00:00"),
            _item("mix", "某明星演唱会门票售罄", "2026-11-19 11:00:00"),
        ]

    monkeypatch.setitem(fmn.SOURCES, "mix", ("混合源", mixed))

    payload = fmn.build_news("2026-11-19", sources=["mix"], cn_only=True)

    assert payload["total"] == 1
    assert payload["items"][0]["relevance"] == "cn_market"


def test_news_empty_sources_means_none_requested(monkeypatch) -> None:
    monkeypatch.setitem(fmn.SOURCES, "only", ("唯一源", lambda limit: []))

    payload = fmn.build_news("2026-11-19", sources=[])

    assert payload["sources"] == {}
    assert payload["status"] == "limited"
