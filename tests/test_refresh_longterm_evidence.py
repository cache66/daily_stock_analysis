# -*- coding: utf-8 -*-
"""长线源数据刷新：只替换第三方端点，真实读写隔离 CSV，不触碰生产缓存。"""
from __future__ import annotations

import os
import time

import pandas as pd
import pytest

from scripts import refresh_longterm_evidence as refresh_script
from scripts import watch_earnings_divergence as earnings
from scripts import fetch_sub_new_holders as holders
from src.services import profile_card_service as profile


@pytest.fixture()
def source_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(earnings, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(earnings, "CACHE_DIR", tmp_path / "earnings")
    monkeypatch.setattr(profile, "PROFILE_CACHE_DIR", tmp_path / "profile")
    monkeypatch.setattr(holders, "OUT", tmp_path / "holders")
    monkeypatch.setattr(earnings.time, "sleep", lambda _: None)
    earnings.CACHE_DIR.mkdir()
    holders.OUT.mkdir()
    return tmp_path


@pytest.mark.parametrize("age,force,offline,fetch", [
    (0, False, False, False), (8, False, False, True),
    (0, True, False, True), (8, False, True, False),
])
def test_earnings_cache_ttl_and_force(source_cache, monkeypatch, age, force, offline, fetch):
    path = earnings._cache_path("20260930")
    pd.DataFrame([{"股票代码": "600001", "value": 1}]).to_csv(path, index=False)
    stamp = time.time() - age * 86400
    os.utime(path, (stamp, stamp))
    calls = []

    def endpoint(*, date):
        calls.append(date)
        return pd.DataFrame([{"股票代码": "600001", "value": 2}])

    monkeypatch.setattr("akshare.stock_yjbb_em", endpoint)
    result = earnings.load_earnings("20260930", refresh=force, no_network=offline, max_age_days=7)
    assert calls == (["20260930"] if fetch else [])
    assert result.iloc[0]["value"] == (2 if fetch else 1)


@pytest.mark.parametrize("response", ["timeout", "empty"])
def test_earnings_failure_retains_old_cache(source_cache, monkeypatch, response):
    path = earnings._cache_path("20260930")
    path.write_text("股票代码,value\n600001,1\n", encoding="utf-8")
    original = path.read_bytes()

    def unavailable(**_):
        if response == "empty":
            return pd.DataFrame(columns=["股票代码"])
        raise TimeoutError("source offline")

    monkeypatch.setattr("akshare.stock_yjbb_em", unavailable)
    assert earnings.load_earnings("20260930", refresh=True, max_age_days=7) is None
    assert path.read_bytes() == original


def test_refresh_updates_existing_code_without_candidate_screen(source_cache, monkeypatch):
    # 这只票不满足候选筛选阈值，但它已在长线池，财务缓存仍必须更新。
    code = "600999"
    earnings_calls, institution_calls, holder_calls = [], [], []

    def earnings_endpoint(*, date):
        earnings_calls.append(date)
        return pd.DataFrame([{"股票代码": code, "净利润-同比增长": -10,
                              "最新公告日期": "2026-10-28"}])

    def institution_endpoint(*, date):
        institution_calls.append(date)
        return pd.DataFrame([{"股票代码": code, "报告期": date}])

    def holder_endpoint(*, symbol):
        holder_calls.append(symbol)
        return pd.DataFrame([{"股东户数统计截止日": "2026-09-30", "股东户数-本次": 5000}])

    monkeypatch.setattr("akshare.stock_yjbb_em", earnings_endpoint)
    monkeypatch.setattr(holders.ak, "stock_gdfx_free_holding_analyse_em", institution_endpoint)
    monkeypatch.setattr(holders.ak, "stock_zh_a_gdhs_detail_em", holder_endpoint)
    assert refresh_script._refresh_sources([code], "2026-11-30") == []
    assert earnings_calls == institution_calls == ["20260331", "20260630", "20260930"]
    assert holder_calls == [code]
    card = profile._earnings_section(code, as_of="2026-11-30")
    assert card["report_period"] == "2026-09-30"
    assert card["data"]["profit_yoy"] == -10
    # 再运行复用7天内的缓存；不是每天重抓或重新筛候选。
    assert refresh_script._refresh_sources([code], "2026-11-30") == []
    assert len(earnings_calls) == len(institution_calls) == 3
    assert holder_calls == [code]


def test_refresh_reports_source_failures_and_preserves_old_files(source_cache, monkeypatch):
    quarter = "20260930"
    for path in [holders.OUT / f"free_analyse_{quarter}.csv", holders._detail_path("600999")]:
        path.write_text("old,data\n1,2\n", encoding="utf-8")
        old_stamp = time.time() - 8 * 86400
        os.utime(path, (old_stamp, old_stamp))
    originals = {path: path.read_bytes() for path in holders.OUT.glob("*.csv")}
    monkeypatch.setattr(earnings, "load_earnings", lambda *a, **kw: None)
    monkeypatch.setattr(holders, "fetch_with_retry", lambda *a, **kw: None)
    errors = refresh_script._refresh_sources(["600999"], "2026-11-30")
    assert any("业绩" in item and "失败" in item for item in errors)
    assert any("机构" in item and "失败" in item for item in errors)
    assert any("户数" in item and "失败" in item for item in errors)
    for path, content in originals.items():
        assert path.read_bytes() == content


def test_fetch_gdhs_detail_skips_b_shares(source_cache, monkeypatch):
    """B 股无东财户数明细：跳过而不是记失败（900937 会让整步 exit 1）。"""
    calls = []
    monkeypatch.setattr(holders, "fetch_with_retry", lambda label, fn, **kw: calls.append(label))
    failed = holders.fetch_gdhs_detail_codes(["900937", "200002"], max_age_days=0)
    assert failed == []
    assert calls == []


def test_refresh_cli_reports_failed_sources(monkeypatch):
    monkeypatch.setattr(refresh_script, "refresh", lambda **kw: {
        "as_of": None, "scanned": 1, "changed": 0, "failed": 0, "dry_run": False,
        "rows": [], "source_errors": ["业绩刷新失败"],
    })
    assert refresh_script.main(["--refresh-sources"]) == 1


def test_one_unreadable_profile_cache_is_not_overwritten_or_blocking_others(source_cache, monkeypatch):
    profile.PROFILE_CACHE_DIR.mkdir()
    broken = profile.PROFILE_CACHE_DIR / "fina_indicator_600998.csv"
    broken.write_text('ts_code,ann_date,end_date\n"600998,20261028,20260930\n', encoding="utf-8")
    original = broken.read_bytes()
    frame = pd.DataFrame([
        {"股票代码": code, "净利润-同比增长": -10, "最新公告日期": "2026-10-28"}
        for code in ["600998", "600999"]
    ])
    monkeypatch.setattr(earnings, "load_earnings", lambda *a, **kw: frame)
    monkeypatch.setattr(holders, "fetch_quarterly_float_holders", lambda **kw: [])
    monkeypatch.setattr(holders, "fetch_gdhs_detail_codes", lambda *a, **kw: [])
    errors = refresh_script._refresh_sources(["600998", "600999"], "2026-11-30")
    assert any("600998" in error and "写入失败" in error for error in errors)
    assert broken.read_bytes() == original
    assert profile._earnings_section("600999", as_of="2026-11-30")["report_period"] == "2026-09-30"
