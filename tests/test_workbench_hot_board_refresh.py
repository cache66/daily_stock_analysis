# -*- coding: utf-8 -*-
"""热榜读写日期、首页缓存与失败契约；SQLite / 快照全部隔离，不联网。"""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient as ApiClient
from sqlalchemy import create_engine, text

from api.v1.endpoints import workbench as wb
from src.services import hot_board_service as hot
from src.services import stock_discovery_service as discovery
from src.storage import DatabaseManager

TODAY = "2026-12-02"
PREVIOUS = "2026-12-01"
HISTORY = "2026-11-30"


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 12, 2)


@pytest.fixture
def context(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'daily.db'}")
    with engine.begin() as connection:
        connection.execute(text("create table stock_daily (date text)"))
        connection.execute(text("insert into stock_daily values (:day)"), [
            {"day": day} for day in (HISTORY, PREVIOUS, TODAY)
        ])
    # 保留真实 _latest_trade_date 查询及 _fallback_review_date 文件判定。
    monkeypatch.setattr(DatabaseManager, "get_instance", lambda: SimpleNamespace(session_scope=engine.begin))
    monkeypatch.setattr(wb, "date", FixedDate)
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(wb, "HOME_CACHE_DIR", tmp_path / "home")
    monkeypatch.setattr(wb, "RECEIPTS_DIR", tmp_path / "receipts")
    monkeypatch.setattr(wb, "_HOME_MEMO", {})
    monkeypatch.setattr(wb, "_HOME_REBUILD_AT", {})
    (wb.RECEIPTS_DIR / PREVIOUS.replace("-", "")).mkdir(parents=True)
    monkeypatch.setattr(hot, "CACHE_DIR", tmp_path / "hot")
    monkeypatch.setattr(discovery, "CACHE_ROOT", tmp_path)
    for name in (
        "_methods_index", "_market_snapshot", "_data_coverage", "_research_observe", "_trigger_scan",
        "_strategy_picks", "_defensive_moat", "_slow_climb_merged", "_strong_watch", "_focus_pool", "_broken_followup_brief", "_market_news",
        "_stock_news", "_source_health", "_lhb", "_review_ledger", "_recent_breaks", "_longterm_changes", "_longterm_pool", "_hundred_day_high",
    ):
        monkeypatch.setattr(wb, name, lambda *args, **kwargs: {})
    monkeypatch.setattr(wb, "_complete_trade_date", lambda day: day)
    monkeypatch.setattr(wb, "_todos", lambda day: [])
    monkeypatch.setattr(wb, "_watch_codes", lambda *args: [])
    monkeypatch.setattr(wb, "_receipt_summary", lambda day: {
        "has_receipts": True, "missing_steps": [], "failed": [],
    })
    monkeypatch.setattr(wb, "_market_review", lambda day: {"as_of": day, "limit_up": []})
    monkeypatch.setattr(discovery, "attach_company_clues", lambda sections, **kwargs: None)
    build = Mock(side_effect=lambda day, **kwargs: {
        "schema": hot.SCHEMA, "status": "ok", "as_of": day, "quote_date": PREVIOUS,
        "rows": [{"code": "600001", "name": "刷新后榜单"}], "up_rows": [], "failures": [],
    })
    monkeypatch.setattr(hot, "build_hot_board", build)
    # 同步执行后台工作以确定性验证 pending → 缓存；仍走真实路由 / 组合 / 磁盘读写。
    class InlineThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(wb, "threading", SimpleNamespace(Thread=InlineThread))
    app = FastAPI()
    app.include_router(wb.router, prefix="/workbench")
    try:
        with ApiClient(app) as client:
            yield SimpleNamespace(client=client, build=build, engine=engine)
    finally:
        engine.dispose()


def _home(context, query=""):
    response = context.client.get(f"/workbench/home{query}")
    assert response.status_code == 200
    return response.json()


def _refresh(context, query=""):
    response = context.client.post(f"/workbench/hot-board/refresh?with_ai=false{query}")
    assert response.status_code == 200
    return response.json()


def test_latest_trade_url_with_lagging_bars_reads_and_writes_today(context):
    with context.engine.begin() as connection:
        connection.execute(text("delete from stock_daily where date = :day"), {"day": TODAY})
    result = _refresh(context, f"&date={PREVIOUS}")
    assert result["ok"] is True
    assert result["as_of"] == TODAY
    assert context.build.call_args.kwargs["top"] == hot.DEFAULT_TOP == 15
    assert hot.load_hot_board(TODAY)["as_of"] == TODAY
    assert hot.load_hot_board(PREVIOUS) is None
    _home(context, f"?date={PREVIOUS}")
    page = _home(context, f"?date={PREVIOUS}")
    assert not page.get("pending")
    assert page["sections"]["hot_board"]["as_of"] == TODAY


def test_history_refresh_does_not_fetch_write_or_invalidate(context):
    hot.save_hot_board(HISTORY, {"schema": hot.SCHEMA, "as_of": HISTORY, "rows": [{"code": "600002"}]})
    wb._build_home_payload(HISTORY)
    home_before = wb._home_disk_path(HISTORY).read_bytes()
    hot_before = hot._cache_path(HISTORY).read_bytes()
    result = _refresh(context, f"&date={HISTORY}")
    assert result["ok"] is False
    assert "历史快照" in result["reason"]
    context.build.assert_not_called()
    assert wb._home_disk_path(HISTORY).read_bytes() == home_before
    assert hot._cache_path(HISTORY).read_bytes() == hot_before
    assert not hot._cache_path(TODAY).exists()


def test_default_fallback_refresh_then_poll_reads_today_from_disk(context):
    result = _refresh(context)
    assert result["as_of"] == TODAY
    # 首次响应 pending，但重建按同一回退日期落缓存，后续轮询不能永远 pending。
    assert _home(context)["pending"] is True
    wb._HOME_MEMO.clear()
    page = _home(context)
    assert not page.get("pending")
    assert page["cached"] is True
    assert page["review_as_of"] == PREVIOUS
    assert page["sections"]["hot_board"]["as_of"] == TODAY
    assert page["sections"]["hot_board"]["rows"][0]["name"] == "刷新后榜单"
    assert any("默认按最近一个有产物" in note for note in page["limitations"])


@pytest.mark.parametrize("first,second", [(None, PREVIOUS), (PREVIOUS, None)])
def test_latest_fallback_and_selected_history_do_not_share_wrong_disk_cache(context, first, second):
    for day in (PREVIOUS, TODAY):
        hot.save_hot_board(day, {"schema": hot.SCHEMA, "as_of": day, "quote_date": day, "rows": [{"code": "600001"}]})
    wb._build_home_payload(first)
    wb._HOME_MEMO.clear()
    query = f"?date={second}" if second else ""
    first_page = _home(context, query)
    # 另一视图的同日磁盘缓存只作 stale 顶住首屏，不当作新鲜结果；后台会按当前视图重算
    assert first_page.get("stale") is True
    assert first_page.get("rebuilding") is True
    wb._HOME_MEMO.clear()
    page = _home(context, query)
    assert not page.get("pending")
    assert not page.get("stale")
    assert page["sections"]["hot_board"]["as_of"] == (second or TODAY)
    assert any("默认按最近一个有产物" in note for note in page["limitations"]) is (second is None)


def test_cache_does_not_keep_yesterdays_hot_anchor_after_midnight(context, monkeypatch):
    _refresh(context)
    wb._build_home_payload(None)

    class NextDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 3)

    monkeypatch.setattr(wb, "date", NextDate)
    # 行情日期不变，热榜的自然日锚点已变：不能把昨天的缓存当新鲜结果，但可以先 stale 展示
    page = _home(context)
    assert page.get("stale") is True
    assert page.get("rebuilding") is True
    page = _home(context)
    assert not page.get("pending")
    assert not page.get("stale")
    assert page["sections"]["hot_board"]["stale"] is True


@pytest.mark.parametrize("failures", [[], ["人气榜: upstream timeout", "飙升榜: connection closed"]])
def test_empty_refresh_explains_failure_and_preserves_good_snapshot(context, failures):
    hot.save_hot_board(TODAY, {"schema": hot.SCHEMA, "as_of": TODAY, "rows": [{"code": "600002", "name": "保留的榜单"}]})
    before = hot._cache_path(TODAY).read_bytes()
    context.build.side_effect = lambda day, **kwargs: {
        "as_of": day, "rows": [], "up_rows": [], "failures": failures,
    }
    result = _refresh(context)
    assert result["ok"] is False
    assert result["reason"] == ("；".join(failures) or "上游未返回热榜数据，请稍后重试")
    assert result["failures"] == failures
    assert hot._cache_path(TODAY).read_bytes() == before
    assert hot.failed_cache_path(TODAY).is_file()


def test_only_rising_board_is_still_a_success(context):
    context.build.side_effect = lambda day, **kwargs: {
        "as_of": day, "rows": [], "up_rows": [{"code": "600001"}], "failures": ["人气榜超时"],
    }
    result = _refresh(context)
    assert result["ok"] is True
    assert result["up_picked"] == 1
    assert "reason" not in result


def test_latest_hot_anchor_cannot_trigger_network_for_previous_review(context, monkeypatch):
    _refresh(context)
    refresh = Mock()
    monkeypatch.setattr(discovery, 'refresh_company_sources', refresh)
    result = wb._build_home_payload(None, refresh_companies=True)
    assert result['sections']['hot_board']['as_of'] == TODAY
    assert result['sections']['stock_catalysts']['as_of'] == PREVIOUS
    assert result['sections']['stock_catalysts']['rows'] == []
    refresh.assert_not_called()


def test_home_reads_shortlist_without_generating_and_reuses_after_hot_refresh(context, monkeypatch):
    from src.services import review_shortlist_service as shortlist

    generate = Mock(return_value='[2]')
    monkeypatch.setattr(shortlist, '_generate', generate)
    monkeypatch.setattr(wb, '_focus_pool', lambda day: {
        'status': 'ok', 'as_of': day, 'rows': [
            {'code': '920111', 'reasons': ['北交所']},
            {'code': '000001', 'reasons': ['聚焦']},
        ],
    })
    monkeypatch.setattr(wb, '_strategy_picks', lambda day: {
        'status': 'ok', 'as_of': day, 'rows': [{'code': '000002', 'strategies': ['新高']}],
    })
    # 先访问显式交易日，刷新后走「最新」入口，避免同一入口一分钟内重复排队的限流。
    assert _home(context, f'?date={PREVIOUS}')['pending']
    assert _home(context, f'?date={PREVIOUS}')['sections']['review_shortlist']['mode'] == 'rules'
    generate.assert_not_called()
    preheat = Mock()
    monkeypatch.setattr(wb, '_preheat_stock_event_ai', preheat)
    selected = wb._build_home_payload(PREVIOUS, ai_shortlist=True)['sections']['review_shortlist']
    assert selected['mode'] == 'ai' and selected['candidate_count'] == 2
    preheat.assert_called_once()
    assert selected['rows'][0]['code'] == '000002'
    assert _refresh(context)['ok']
    assert _home(context)['pending']
    assert _home(context)['sections']['review_shortlist'] == selected
    generate.assert_called_once()

def test_client_home_payload_hides_low_price_stocks_except_hot_board(monkeypatch):
    payload = {
        "schema": wb.HOME_CACHE_SCHEMA,
        "as_of": "2026-12-23",
        "sections": {
            "hot_board": {"rows": [{"code": "600567", "name": "山鹰国际"}]},
            "trigger_scan": {
                "counts": {"sharp_drop": 3, "stall": 5},
                "items": {
                    "sharp_drop": [
                        {"code": "600567"}, {"code": "600001"}, {"code": "002146"},
                    ],
                    "stall": [{"code": "300370"}],
                    "wave_up": [{"code": "600567"}],
                },
            },
            "focus_pool": {"rows": [{"code": "600567"}, {"code": "600001"}]},
            "slow_climb": {
                "counts": {
                    "total": 2, "slow_climb": 2, "moat": 1, "both": 1,
                    "qualified": 1, "grade_a": 1,
                },
                "rows": [
                    {
                        "code": "600567", "is_slow_climb": True, "is_moat": True,
                        "grade": "A", "business": {"qualified": True},
                    },
                    {
                        "code": "600001", "is_slow_climb": True, "is_moat": False,
                        "grade": "D", "business": {"qualified": False},
                    },
                ],
            },
            "stock_news": {
                "items": [
                    {"title": "单票低价", "codes": ["600606"]},
                    {"title": "混合", "codes": ["600606", "600001"]},
                ],
                "collected_events": [
                    {"code": "600567", "title": "低价事件"},
                    {"code": "600001", "title": "正常事件"},
                ],
            },
        },
        "limitations": [],
    }
    monkeypatch.setattr(wb, "_low_price_codes", lambda as_of: {"600567", "002146", "300370", "600606"})

    slim = wb._client_home_payload(payload)

    assert slim["sections"]["hot_board"]["rows"] == [{"code": "600567", "name": "山鹰国际"}]
    trigger = slim["sections"]["trigger_scan"]
    assert [row["code"] for row in trigger["items"]["sharp_drop"]] == ["600001"]
    assert trigger["items"]["stall"] == []
    assert "wave_up" not in trigger["items"]
    assert trigger["counts"] == {"sharp_drop": 1, "stall": 4}
    assert [row["code"] for row in slim["sections"]["focus_pool"]["rows"]] == ["600001"]
    slow = slim["sections"]["slow_climb"]
    assert [row["code"] for row in slow["rows"]] == ["600001"]
    assert slow["counts"] == {
        "total": 1, "slow_climb": 1, "moat": 0, "both": 0,
        "qualified": 0, "grade_a": 0, "grade_b": 0, "grade_c": 0, "grade_d": 1,
    }
    assert [item["title"] for item in slim["sections"]["stock_news"]["items"]] == ["混合"]
    assert [row["code"] for row in slim["sections"]["stock_news"]["collected_events"]] == ["600001"]
    assert any("低于 2 元" in line for line in slim["limitations"])
    # 原载荷不被修改：磁盘缓存/导出仍保留完整数据
    assert len(payload["sections"]["trigger_scan"]["items"]["sharp_drop"]) == 3
    assert payload["sections"]["focus_pool"]["rows"][0]["code"] == "600567"
    assert payload["limitations"] == []


def test_client_home_payload_drops_hidden_sections_and_unused_trigger_groups():
    payload = {
        "schema": wb.HOME_CACHE_SCHEMA,
        "as_of": PREVIOUS,
        "sections": {
            "defensive_moat": {"rows": [{"code": "600001"}]},
            "strategy_picks": {"rows": [{"code": "600002"}]},
            "lhb": {"today": [{"code": "600003"}]},
            "news": {"items": [{"title": "旧快讯"}]},
            "research_observe": {"status": "ok"},
            "todos": [{"code": "600004"}],
            "focus_pool": {"rows": [{"code": "600005"}]},
            "trigger_scan": {
                "counts": {"sharp_drop": 1, "slow_climb": 2, "wave_up": 3},
                "items": {
                    "sharp_drop": [{"code": "600006"}],
                    "slow_climb": [{"code": "600007"}],
                    "wave_up": [{"code": "600008"}],
                    "wave_pullback": [{"code": "600009"}],
                },
            },
        },
        "limitations": [],
    }
    slim = wb._client_home_payload(payload)
    for key in ("defensive_moat", "strategy_picks", "lhb", "news"):
        assert key not in slim["sections"]
    assert slim["sections"]["research_observe"] == {"status": "ok"}
    assert slim["sections"]["todos"] == [{"code": "600004"}]
    assert slim["sections"]["focus_pool"] == {"rows": [{"code": "600005"}]}
    trigger = slim["sections"]["trigger_scan"]
    assert trigger["counts"] == payload["sections"]["trigger_scan"]["counts"]
    assert set(trigger["items"]) == {"sharp_drop"}
    # 原载荷不被修改：磁盘缓存和导出脚本仍可读完整数据
    assert "defensive_moat" in payload["sections"]
    assert "slow_climb" in payload["sections"]["trigger_scan"]["items"]
