"""公司线索合同：真实本地CSV/JSON，时间隔离、覆盖率、来源与不联网的最终组合。"""
import json
from datetime import date

import pandas as pd
import pytest

from src.services import profile_card_service as profile
from src.services import stock_business_service as business
from src.services import stock_discovery_service as discovery

CODE = "000823"
NAME = "样本电子"
DAY = "2026-12-02"


def snapshot(root, folder, prefix, day, **value):
    path = root / folder / f"{prefix}_{day.replace('-', '')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"as_of": day, "status": "ok", **value}, ensure_ascii=False), encoding="utf-8")
    return path


def sections(day=DAY, hot_day=None):
    return {
        "market_review": {"as_of": day, "limit_up": [{"code": CODE, "name": NAME, "industry": "电子元件"}]},
        "hot_board": {"as_of": hot_day or day, "rows": [{"code": CODE, "name": NAME}], "up_rows": [{"code": CODE, "name": NAME}]},
    }


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(discovery, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(business, "CACHE_DIR", tmp_path / "business")
    monkeypatch.setattr(profile, "PROFILE_CACHE_DIR", tmp_path / "profile")
    (tmp_path / "business").mkdir()
    (tmp_path / "profile").mkdir()
    def no_network(*args, **kwargs):
        raise AssertionError("页面组合不能联网")
    monkeypatch.setattr(discovery, "load_business", no_network)
    return tmp_path


def test_shared_briefs_dedupe_daily_appearances_and_show_real_coverage(cache):
    for day in ("2026-11-02", "2026-11-03", "2026-12-01", DAY, "2026-12-03"):
        snapshot(cache, "hot_board", "hot", day, rows=[{"code": CODE}], up_rows=[{"code": CODE}])
    snapshot(cache, "hot_board", "hot", "2026-11-04", status="limited", rows=[{"code": CODE}])
    snapshot(cache, "market_review", "review", DAY, limit_up=[], pool_index={CODE: {"kind": "limit_up"}, "000001": {"kind": "broken"}})
    snapshot(cache, "market_review", "review", "2026-12-01", limit_up=[], pool_index={CODE: {"kind": "broken"}})
    snapshot(cache, "market_review", "review", "2026-11-30", status="limited", limit_up=[{"code": CODE}])
    (cache / "hot_board" / "hot_20261202.failed.json").write_text('{}')
    snapshot(cache, "hot_board", "hot", "2026-11-05").write_text('{bad')
    payload = sections()
    discovery.attach_company_clues(payload)
    brief = payload["market_review"]["limit_up"][0]["company_clues"]
    assert brief is payload["hot_board"]["rows"][0]["company_clues"]
    assert brief is payload["hot_board"]["up_rows"][0]["company_clues"]
    history = brief["recurrence"]
    assert history["hot_dates"] == ["2026-11-03", "2026-12-01", DAY]
    assert history["hot_snapshot_days"] == 3
    assert history["limit_up_dates"] == [DAY]
    assert history["limit_up_snapshot_days"] == 2
    assert brief["industry"] == "电子元件"
    assert brief["earnings"]["status"] == "pending"


def test_reports_and_business_do_not_leak_backwards(cache):
    (cache / "business" / f"{CODE}.json").write_text(json.dumps({
        "main_business": "后来才知道的新产品", "status": "ok", "updated_at": DAY + "T08:00:00",
    }))
    pd.DataFrame([
        {"end_date": "20260630", "ann_date": "20260830", "or_yoy": 10, "netprofit_yoy": 15},
        {"end_date": "20260930", "ann_date": "20261202", "or_yoy": 20, "netprofit_yoy": 25},
    ]).to_csv(cache / "profile" / f"fina_indicator_{CODE}.csv", index=False)
    payload = sections(day="2026-12-01", hot_day=DAY)
    discovery.attach_company_clues(payload)
    older = payload["market_review"]["limit_up"][0]["company_clues"]
    newer = payload["hot_board"]["rows"][0]["company_clues"]
    assert "main_business" not in older["business"]
    assert newer["business"]["main_business"] == "后来才知道的新产品"
    assert older["earnings"]["report_period"] == "2026-06-30"
    assert newer["earnings"]["report_period"] == "2026-09-30"
    assert newer["earnings"]["data"]["profit_yoy"] == 25
    assert "status" not in payload["market_review"]["limit_up"][0]  # 不改策略/榜单判定


@pytest.mark.parametrize("unsafe_url", ["javascript:alert(1)", "http://[bad"])
def test_customer_clues_preserve_negative_wording_source_and_date(cache, unsafe_url):
    def item(title, **kwargs):
        return {"title": title, "summary": "海外收入不能推定具体客户", "published_date": DAY,
                "source_label": "公告快讯", "url": "https://example.org/notice", **kwargs}
    title = f"{NAME}：尚未向某客户供货，网传订单不实"
    snapshot(cache, "market_news", "news", DAY, items=[
        item("整个电子行业订单回暖", summary=NAME + "产品受关注"),
        item(f"{NAME}产品发布", summary="摘要只提订单，不是标题中的公司事实"),
        item(title), item(title, url="https://example.org/other"),
        item(f"{NAME}：合同被取消", url=unsafe_url),
        item(f"{NAME}：股票交易异常波动公告", summary=f"{NAME}表示，公司目前没有任何应予以披露而未披露的合同或协议事项。"),
        item(f"{NAME}：未来订单", published_date="2026-12-03"),
    ])
    payload = sections()
    discovery.attach_company_clues(payload)
    clues = payload["hot_board"]["rows"][0]["company_clues"]["customer_orders"]
    assert [row["title"] for row in clues["items"]] == [title, f"{NAME}：合同被取消"]
    assert clues["items"][0]["date"] == DAY
    assert clues["items"][0]["source"] == "公告快讯"
    assert clues["items"][1]["url"] == ""
    assert "不代表" in clues["reason"]


def test_missing_and_unreadable_cache_are_honest(cache):
    (cache / "business" / f"{CODE}.json").write_text('{bad')
    payload = sections()
    discovery.attach_company_clues(payload)
    brief = payload["hot_board"]["rows"][0]["company_clues"]
    assert brief["business"]["status"] == "pending"
    assert brief["customer_orders"]["status"] == "pending"
    assert "不代表没有" in brief["customer_orders"]["reason"]
    assert brief["recurrence"]["hot_snapshot_days"] == 0


def test_explicit_refresh_reuses_batch_earnings_and_dedupes_codes(cache, monkeypatch):
    from scripts import select_longterm_candidates as selector
    from scripts import watch_earnings_divergence as earnings
    seen_business, seen_quarters, seen_written = [], [], []
    monkeypatch.setattr(discovery, "load_business", lambda code: seen_business.append(code) or {"status": "ok"})
    monkeypatch.setattr(discovery, "refresh_stock_news", lambda codes, as_of: [])
    monkeypatch.setattr(earnings, "recent_quarters", lambda *args, **kwargs: ["20260930", "20260630", "20260331"])
    monkeypatch.setattr(earnings, "load_earnings", lambda q, **kw: seen_quarters.append((q, kw)) or pd.DataFrame())
    monkeypatch.setattr(selector, "write_profile_cache_earnings", lambda rows, frames: seen_written.extend(rows))
    assert discovery.refresh_company_sources(sections(date.today().isoformat())) == []
    assert seen_business == [CODE]
    assert [q for q, _ in seen_quarters] == ["20260930", "20260630", "20260331"]
    assert all(kw["max_age_days"] == 7 for _, kw in seen_quarters)
    assert seen_written == [{"code": CODE}]


def test_historical_refresh_does_not_fetch_today_sources(cache):
    assert "历史复盘" in discovery.refresh_company_sources(sections("2020-01-02"))[0]


def test_latest_view_can_use_business_captured_after_review_date(cache):
    (cache / "business" / f"{CODE}.json").write_text(json.dumps({
        "main_business": "今天采到的新资料", "status": "ok", "updated_at": DAY + "T10:00:00",
    }), encoding="utf-8")
    payload = sections(day="2026-12-01", hot_day=DAY)
    discovery.attach_company_clues(payload, business_as_of=DAY)
    older = payload["market_review"]["limit_up"][0]["company_clues"]
    newer = payload["hot_board"]["rows"][0]["company_clues"]
    assert older["business"]["main_business"] == "今天采到的新资料"
    assert newer["business"]["main_business"] == "今天采到的新资料"


def test_customer_clues_use_stock_news_content_when_title_lacks_terms(cache):
    path = cache / "company_news" / f"{CODE}.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "code": CODE, "status": "ok", "as_of": DAY,
        "items": [{
            "title": f"{CODE}，已回购8亿元",
            "summary": f"{NAME}{CODE}表示，目前在手订单充足，订单交付按计划推进。行业需求回暖。",
            "date": DAY, "source": "证券时报网", "url": "https://example.org/news", "channel": "stock",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    payload = sections()
    discovery.attach_company_clues(payload)
    clues = payload["hot_board"]["rows"][0]["company_clues"]["customer_orders"]
    assert len(clues["items"]) == 1
    assert clues["items"][0]["channel"] == "stock"
    assert "在手订单充足" in clues["items"][0]["snippet"]
    assert clues["items"][0]["url"] == "https://example.org/news"


def test_refresh_stock_news_merges_old_items_and_keeps_cache_on_failure(cache, monkeypatch):
    path = cache / "company_news" / f"{CODE}.json"
    path.parent.mkdir()
    old = {"title": "旧闻", "summary": "", "date": "2026-11-20", "source": "旧来源", "url": "", "channel": "stock"}
    path.write_text(json.dumps({
        "code": CODE, "status": "ok", "fetched_on": "2026-11-20", "items": [old],
    }, ensure_ascii=False), encoding="utf-8")
    frame = pd.DataFrame([{
        "新闻标题": f"{NAME}：在手订单充足",
        "新闻内容": "",
        "发布时间": f"{DAY} 10:00:00",
        "文章来源": "东财",
        "新闻链接": "https://example.org/a",
    }])
    monkeypatch.setattr(discovery, "_fetch_stock_news_frame", lambda code: frame)
    payload = discovery.fetch_stock_news(CODE, as_of=DAY)
    assert payload["status"] == "ok"
    assert payload["items"][0]["title"] == f"{NAME}：在手订单充足"
    assert any(row["title"] == "旧闻" for row in payload["items"])

    def boom(code):
        raise RuntimeError("network")

    monkeypatch.setattr(discovery, "_fetch_stock_news_frame", boom)
    failed = discovery.fetch_stock_news(CODE, as_of=DAY, force=True)
    assert failed["status"] == "failed"
    assert any(row["title"] == "旧闻" for row in failed["items"])


@pytest.mark.parametrize("refresh,historical", [(False, False), (True, False), (True, True)])
def test_final_home_composition_attaches_clues_after_bse_filter(cache, monkeypatch, refresh, historical):
    from api.v1.endpoints import workbench
    from data_provider import catalyst_disclosures
    from src.services import market_event_service

    today = date.today().isoformat()
    day = "2020-01-02" if historical else today
    should_fetch = refresh and not historical
    monkeypatch.setattr(market_event_service, "EVENT_ARCHIVE_DIR", cache / "events")
    monkeypatch.setattr(discovery, "_fetch_stock_news_frame", lambda keyword: pd.DataFrame())
    disclosures = []
    monkeypatch.setattr(catalyst_disclosures, "fetch", lambda kind, **kw: disclosures.append(kind) or [])
    for name in ("_methods_index", "_market_snapshot", "_data_coverage", "_research_observe", "_trigger_scan",
                 "_strategy_picks", "_defensive_moat", "_slow_climb_merged", "_strong_watch", "_focus_pool", "_broken_followup_brief", "_market_news",
                 "_stock_news", "_source_health", "_lhb", "_review_ledger", "_recent_breaks", "_longterm_changes", "_longterm_pool", "_hundred_day_high"):
        monkeypatch.setattr(workbench, name, lambda *args, **kwargs: {})
    monkeypatch.setattr(workbench, "_latest_trade_date", lambda *args: day)
    monkeypatch.setattr(workbench, "_complete_trade_date", lambda day: day)
    monkeypatch.setattr(workbench, "_todos", lambda day: [])
    monkeypatch.setattr(workbench, "_watch_codes", lambda *args: [])
    monkeypatch.setattr(workbench, "_receipt_summary", lambda day: {"has_receipts": True, "missing_steps": [], "failed": []})
    selected = sections(day, hot_day=today)
    selected["hot_board"]["rows"].append({"code": "920001", "name": "北交所样本", "why_src": "ai", "why": "样本"})
    monkeypatch.setattr(workbench, "_market_review", lambda day: selected["market_review"])
    monkeypatch.setattr(workbench, "_hot_board", lambda *args, **kw: selected["hot_board"])
    monkeypatch.setattr(workbench, "HOME_CACHE_DIR", cache / "workbench")
    monkeypatch.setattr(workbench, "_HOME_MEMO", {})
    refreshed = []
    def fake_refresh(value):
        refreshed.extend(row["code"] for row in value["hot_board"]["rows"])
        return ["公司业绩来源暂不可用，保留旧缓存"]
    monkeypatch.setattr(discovery, "refresh_company_sources", fake_refresh)
    actual = workbench._build_home_payload(day, refresh_companies=refresh)
    assert refreshed == ([CODE] if should_fetch else [])
    assert disclosures == (["notice", "contract", "cninfo", "reply"] if should_fetch else [])
    assert actual["sections"]["hot_board"]["reason_total"] == 2
    assert actual["sections"]["hot_board"]["reason_matched"] == 0
    assert "company_clues" in actual["sections"]["market_review"]["limit_up"][0]
    disk = json.loads((cache / "workbench" / f"home_{day.replace('-', '')}.json").read_text())
    assert disk["schema"] == workbench.HOME_CACHE_SCHEMA
    assert disk["sections"]["hot_board"]["rows"][0]["company_clues"]["as_of"] == today
    assert ("公司业绩来源暂不可用，保留旧缓存" in disk["limitations"]) is should_fetch
    if historical:
        assert any("未联网回填" in note for note in disk["limitations"])

def test_refresh_stock_news_parallel_reports_failures_and_dedupes(cache, monkeypatch):
    calls = []

    def fake_fetch(code, *, as_of, force=False):
        calls.append((code, as_of, force))
        if code == "000002":
            return {"status": "failed", "reason": "TimeoutError", "items": []}
        return {"status": "ok", "items": []}

    monkeypatch.setattr(discovery, "fetch_stock_news", fake_fetch)

    result = discovery.refresh_stock_news_parallel(
        ["1", "000002", "000003", "000001"], "2026-12-21", force=True, max_workers=2, budget_seconds=10
    )

    assert result["requested"] == 3
    assert result["refreshed"] == 2
    assert result["remaining"] == 0
    assert len(result["errors"]) == 1 and "000002" in result["errors"][0]
    assert {item[0] for item in calls} == {"000001", "000002", "000003"}
    assert all(item[1] == "2026-12-21" and item[2] is True for item in calls)

