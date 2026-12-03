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


def test_region_mix_treats_provincial_split_as_domestic():
    rows = [
        {"report_date": "2026-06-30", "kind": "按地区分类", "name": "广西区外", "ratio": 0.9447},
        {"report_date": "2026-06-30", "kind": "按地区分类", "name": "广西区内", "ratio": 0.0553},
        {"report_date": "2026-06-30", "kind": "按地区分类", "name": "其他", "ratio": 0.0},
    ]
    mix = biz.region_mix(rows)

    assert mix["domestic_ratio"] == pytest.approx(1.0)
    assert mix["overseas_ratio"] == pytest.approx(0.0)
    assert [item["kind"] for item in mix["region"]] == ["domestic", "domestic", None]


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


def test_cached_business_recalculates_provincial_split_from_old_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    cached = {
        "status": "ok",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "domestic_ratio": 0.0,
        "overseas_ratio": 0.0,
        "region": [
            {"name": "广西区外", "ratio": 0.9447, "kind": None},
            {"name": "广西区内", "ratio": 0.0553, "kind": None},
        ],
    }
    (tmp_path / "000716.json").write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")

    payload = biz.cached_business("000716")

    assert payload["domestic_ratio"] == pytest.approx(1.0)
    assert payload["overseas_ratio"] == pytest.approx(0.0)


def test_cached_business_never_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    (tmp_path / "000823.json").write_text("{broken", encoding="utf-8")

    assert biz.cached_business("000823") == {}
    assert biz.cached_business("999999") == {}


def test_failed_refresh_preserves_good_cache_and_waits_before_retry(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    captured = (datetime.now() - timedelta(days=40)).isoformat(timespec="seconds")
    (tmp_path / "000823.json").write_text(json.dumps({
        "status": "ok", "main_business": "已有主营", "updated_at": captured,
    }))
    calls = []
    monkeypatch.setattr(biz, "_fetch_main_business", lambda code: calls.append(code) or {})
    monkeypatch.setattr(biz, "_fetch_segments", lambda code: {})
    stale = biz.load_business("000823")
    assert stale["status"] == "stale"
    assert stale["main_business"] == "已有主营"
    assert stale["updated_at"] == captured
    assert "刷新失败" in stale["reason"]
    assert biz.load_business("000823") == stale
    assert calls == ["000823"]


def test_products_have_their_own_report_date_without_region_rows(monkeypatch):
    import akshare as ak
    import pandas as pd
    monkeypatch.setattr(ak, "stock_zygc_em", lambda **kwargs: pd.DataFrame([
        {"报告日期": "2026-06-30", "分类类型": "按产品分类", "主营构成": "覆铜板", "收入比例": 0.6},
    ]))
    value = biz._fetch_segments("000823")
    assert value["top_products"] == [{"name": "覆铜板", "ratio": 0.6}]
    assert value["product_report_date"] == "2026-06-30"
    assert value["overseas_ratio"] is None


def test_partial_source_failure_keeps_each_sources_data_and_capture_date(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    captured = (datetime.now() - timedelta(days=40)).isoformat(timespec="seconds")
    (tmp_path / "000823.json").write_text(json.dumps({
        "status": "ok", "main_business": "已有主营", "updated_at": captured,
        "top_products": [{"name": "旧产品", "ratio": 0.5}],
    }))
    monkeypatch.setattr(biz, "_fetch_main_business", lambda code: {})
    monkeypatch.setattr(biz, "_fetch_segments", lambda code: {"top_products": [{"name": "新产品", "ratio": 0.7}]})
    value = biz.load_business("000823")
    assert value["main_business"] == "已有主营"
    assert value["main_updated_at"] == captured
    assert value["segments_updated_at"] != captured
    assert value["top_products"] == [{"name": "新产品", "ratio": 0.7}]
    assert value["status"] == "stale"


def test_first_partial_failure_retries_after_one_day_not_thirty(monkeypatch, tmp_path):
    monkeypatch.setattr(biz, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(biz, "_fetch_main_business", lambda code: {"main_business": "已取得主营"})
    calls = []

    def fail_segments(code):
        calls.append(code)
        raise RuntimeError("产品构成来源暂不可用")

    monkeypatch.setattr(biz, "_fetch_segments", fail_segments)
    partial = biz.load_business("000823")
    assert partial["main_business"] == "已取得主营"
    assert partial["status"] == "limited"
    assert "产品构成来源暂不可用" in partial["reason"]
    assert biz.load_business("000823") == partial
    assert len(calls) == 1
    partial["updated_at"] = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
    (tmp_path / "000823.json").write_text(json.dumps(partial))
    biz.load_business("000823")
    assert len(calls) == 2
