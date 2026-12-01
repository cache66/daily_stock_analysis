# -*- coding: utf-8 -*-
"""个股业务画像：做什么 + 内外销结构（用户 2026-12-01 口径）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from src.services import stock_business_service as biz


def _seg_rows(latest="2026-06-30", older="2025-12-31"):
    return [
        {"report_date": latest, "kind": "按产品分类", "name": "印制线路板", "ratio": 0.46},
        {"report_date": latest, "kind": "按产品分类", "name": "覆铜板", "ratio": 0.23},
        {"report_date": latest, "kind": "按地区分类", "name": "境内收入", "ratio": 0.6},
        {"report_date": latest, "kind": "按地区分类", "name": "境外收入", "ratio": 0.4},
        {"report_date": older, "kind": "按地区分类", "name": "境内收入", "ratio": 0.9},
        {"report_date": older, "kind": "按地区分类", "name": "境外收入", "ratio": 0.1},
    ]


def test_region_mix_uses_latest_report_only():
    mix = biz.region_mix(_seg_rows())

    assert mix["report_date"] == "2026-06-30"
    assert mix["domestic_ratio"] == pytest.approx(0.6)
    assert mix["overseas_ratio"] == pytest.approx(0.4)
    assert [item["kind"] for item in mix["region"]] == ["domestic", "overseas"]


def test_region_mix_recognises_overseas_aliases():
    rows = [
        {"report_date": "2026-06-30", "kind": "按地区分类", "name": "中国大陆", "ratio": 0.02},
        {"report_date": "2026-06-30", "kind": "按地区分类", "name": "其他国家和地区", "ratio": 0.98},
    ]
    mix = biz.region_mix(rows)

    assert mix["domestic_ratio"] == pytest.approx(0.02)
    assert mix["overseas_ratio"] == pytest.approx(0.98)


def test_region_mix_without_region_rows_returns_none():
    rows = [{"report_date": "2026-06-30", "kind": "按产品分类", "name": "光模块", "ratio": 1.0}]
    mix = biz.region_mix(rows)

    assert mix["region"] == []
    assert mix["domestic_ratio"] is None
    assert mix["overseas_ratio"] is None


def test_load_business_reads_cache_without_network(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    cached = {
        "code": "000823",
        "status": "ok",
        "main_business": "印制线路板、覆铜板",
        "overseas_ratio": 0.4008,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    (tmp_path / "000823.json").write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")

    def boom(*args, **kwargs):
        raise AssertionError("不应联网")

    monkeypatch.setattr(biz, "_fetch_main_business", boom)
    monkeypatch.setattr(biz, "_fetch_segments", boom)

    assert biz.load_business("000823")["main_business"] == "印制线路板、覆铜板"


def test_load_business_refreshes_when_cache_expired(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    stale = {
        "code": "000823",
        "status": "ok",
        "main_business": "旧内容",
        "updated_at": (datetime.now() - timedelta(days=biz.CACHE_TTL_DAYS + 5)).isoformat(timespec="seconds"),
    }
    (tmp_path / "000823.json").write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(biz, "_fetch_main_business", lambda code: {"main_business": "印制线路板", "products": []})
    monkeypatch.setattr(
        biz,
        "_fetch_segments",
        lambda code: {"report_date": "2026-06-30", "region": [], "domestic_ratio": 0.6, "overseas_ratio": 0.4, "top_products": []},
    )

    payload = biz.load_business("000823")

    assert payload["main_business"] == "印制线路板"
    assert payload["overseas_ratio"] == 0.4
    assert json.loads((tmp_path / "000823.json").read_text(encoding="utf-8"))["main_business"] == "印制线路板"


def test_load_business_degrades_without_raising(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)

    def boom(code):
        raise RuntimeError("RemoteDisconnected")

    monkeypatch.setattr(biz, "_fetch_main_business", boom)
    monkeypatch.setattr(biz, "_fetch_segments", boom)

    payload = biz.load_business("300502")

    assert payload["status"] == "limited"
    assert "主营介绍" in payload["reason"]
    assert payload["main_business"] == ""


def test_cached_business_never_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    (tmp_path / "000823.json").write_text("{broken", encoding="utf-8")

    assert biz.cached_business("000823") == {}
    assert biz.cached_business("999999") == {}
