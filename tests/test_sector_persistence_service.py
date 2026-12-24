# -*- coding: utf-8 -*-
"""Tests for multi-day sector persistence tracking (offline fake caches)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.services import sector_persistence_service as sps


def _dates(count: int) -> list[date]:
    end = date(2026, 1, 26)
    return [end - timedelta(days=count - 1 - i) for i in range(count)]


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def fake_caches(tmp_path):
    review_dir = tmp_path / "market_review"
    flow_dir = tmp_path / "ths_industry_flow"
    hot_dir = tmp_path / "hot_board"
    watch_path = tmp_path / "sector_watchlist.json"
    catalyst_path = tmp_path / "catalysts.json"
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    all_days = _dates(40)
    trade_days = all_days[-20:]
    stamps = [d.strftime("%Y%m%d") for d in trade_days]
    iso = [d.isoformat() for d in trade_days]

    # 异源日期：应被剔除
    _write(
        review_dir / f"board_quotes_{(trade_days[0] - timedelta(days=1)).strftime('%Y%m%d')}.json",
        {"source": "eastmoney", "quotes": {"自动化设备": {"change_pct": 9.0}}},
    )

    for idx, stamp in enumerate(stamps):
        quotes = {
            "自动化设备": {
                "change_pct": 2.0,
                "up": 80,
                "down": 20,
                "leader": "绿的谐波",
                "leader_change": 12.0,
            },
            "软件开发": {
                "change_pct": 1.5 if idx < 10 else -1.0,
                "up": 70,
                "down": 30,
                "leader": "样本软件",
                "leader_change": 5.0 if idx < 10 else -2.0,
            },
            "光伏设备": {
                "change_pct": -1.0,
                "up": 20,
                "down": 80,
                "leader": "样本光伏",
                "leader_change": -1.0,
            },
            "银行": {
                "change_pct": 0.0,
                "up": 50,
                "down": 50,
                "leader": "样本银行",
                "leader_change": 0.0,
            },
        }
        _write(
            review_dir / f"board_quotes_{stamp}.json",
            {"source": "ths", "quotes": quotes},
        )

        software_strong = idx < 10 or idx in (10, 11)
        sector_counts = {
            "自动化设": {"limit_up": 3, "broken": 1},
            "软件开": {"limit_up": 2 if software_strong else 0, "broken": 0},
        }
        limit_up = [
            {"code": "300001", "name": "机器甲", "boards": 2, "industry": "自动化设", "limit_stat": "2/2"},
            {"code": "300002", "name": "机器乙", "boards": 1, "industry": "自动化设", "limit_stat": "1/1"},
        ]
        if software_strong:
            limit_up.append(
                {"code": "002001", "name": "软件甲", "boards": 1, "industry": "软件开", "limit_stat": "1/1"}
            )
        _write(
            review_dir / f"review_{stamp}.json",
            {"limit_up": limit_up, "broken": [], "sector_counts": sector_counts},
        )

        flows = [
            {"industry": "自动化设备", "net_yi": 5.0, "amount_yi": 400.0},
            {"industry": "软件开发", "net_yi": 2.0 if software_strong else -2.0, "amount_yi": 300.0},
            {"industry": "光伏设备", "net_yi": -2.0, "amount_yi": 200.0},
        ]
        _write(flow_dir / stamp / "summary.json", flows)

        hot_concepts = []
        if idx >= 10:
            hot_concepts.append({"concept": "机器人概念", "count": 10})
        else:
            hot_concepts.append({"concept": "机器人概念", "count": 1})
        if idx >= 15:
            hot_concepts.append({"concept": "网络安全", "count": 6})
        if idx >= 8:
            hot_concepts.append({"concept": "华为概念", "count": 4})
        hot_concepts.append({"concept": "光伏概念", "count": 1})
        hot_rows = []
        if idx >= 10:
            hot_rows.append(
                {
                    "code": "300001",
                    "name": "机器甲",
                    "change_pct": 12.0,
                    "rank": 1,
                    "concept_boards": ["机器人概念"],
                }
            )
            hot_rows.append(
                {
                    "code": "300002",
                    "name": "机器乙",
                    "change_pct": 8.0,
                    "rank": 2,
                    "concept_boards": ["机器人概念"],
                }
            )
            hot_rows.append(
                {
                    "code": "300003",
                    "name": "弱股甲",
                    "change_pct": -9.5,
                    "rank": 5,
                    "concept_boards": ["机器人概念"],
                }
            )
            hot_rows.append(
                {
                    "code": "000999",
                    "name": "ST样本",
                    "change_pct": 2.0,
                    "rank": 6,
                    "concept_boards": ["机器人概念"],
                }
            )
            hot_rows.append(
                {
                    "code": "300004",
                    "name": "回撤甲",
                    "change_pct": -4.0,
                    "rank": 9,
                    "concept_boards": ["机器人概念"],
                }
            )
        if idx >= 15:
            hot_rows.append(
                {
                    "code": "300010",
                    "name": "网安甲",
                    "change_pct": 10.0,
                    "rank": 3,
                    "concept_boards": ["网络安全"],
                }
            )
        _write(
            hot_dir / f"hot_{stamp}.json",
            {"hot_concepts": hot_concepts, "rows": hot_rows, "up_rows": []},
        )

    # 行业指数日线：自动化设备一路新高，其他走弱
    for board, rising in (("自动化设备", True), ("软件开发", False), ("光伏设备", False), ("银行", False)):
        history = []
        for i, d in enumerate(all_days):
            close = 100.0 + i * 2.0 if rising else 200.0 - i * 1.0
            history.append({"date": d.isoformat(), "close": close, "amount": 1000.0})
        _write(flow_dir / stamps[-1] / f"index_{board}.json", history)

    _write(
        watch_path,
        {
            "watch_sectors": [
                {
                    "key": "robot",
                    "label": "机器人",
                    "keywords": ["机器人", "减速器"],
                    "industries": ["自动化设备"],
                },
                {"key": "cyber", "label": "网络安全", "keywords": ["网络安全"], "industries": []},
                {"key": "huawei", "label": "华为概念", "keywords": ["华为"], "industries": []},
            ]
        },
    )
    _write(
        catalyst_path,
        {"items": [{"label": "机器人量产链", "keywords": ["机器人", "减速器"]}]},
    )

    import sqlite3

    db_path = tmp_path / "stock_analysis.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE stock_daily (code TEXT, date TEXT, open REAL, high REAL, low REAL, "
        "close REAL, close_adj REAL, high_adj REAL, low_adj REAL, pct_chg REAL)"
    )
    price_series = {
        "300001": (10.0, 15.0, 3.0),
        "300002": (10.0, 12.0, 2.0),
        "300010": (10.0, 13.0, 2.5),
        "300003": (20.0, 10.0, -9.5),
        "000999": (10.0, 20.0, 2.0),
    }
    all_iso = [d.isoformat() for d in all_days]

    def _insert(code: str, day_text: str, price: float, change: float) -> None:
        conn.execute(
            "INSERT INTO stock_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                day_text,
                price - 0.05,
                price + 0.2,
                price - 0.2,
                price,
                price,
                price + 0.2,
                price - 0.2,
                change,
            ),
        )

    for code, (start, end, last_change) in price_series.items():
        for i, day_text in enumerate(all_iso):
            price = start + (end - start) * i / max(1, len(all_iso) - 1)
            change = last_change if i == len(all_iso) - 1 else 0.0
            _insert(code, day_text, price, change)

    # 300004：近 5 日为正但近 3 日跌超 3%，即使本地业绩强也应被过滤
    closes_300004 = [10.0] * (len(all_iso) - 6) + [8.0, 8.5, 13.0, 12.8, 12.4, 12.0]
    for i, day_text in enumerate(all_iso):
        _insert(
            "300004",
            day_text,
            closes_300004[i],
            -4.0 if i == len(all_iso) - 1 else 0.0,
        )
    conn.commit()
    conn.close()

    def _write_fina(code: str, row: str) -> None:
        (profile_dir / f"fina_indicator_{code}.csv").write_text(
            "ts_code,ann_date,end_date,or_yoy,netprofit_yoy,roe,grossprofit_margin\n"
            + row
            + "\n",
            encoding="utf-8",
        )

    _write_fina("300001", "300001.SZ,20251030,20250930,45.0,80.0,12.0,30.0")
    _write_fina("300004", "300004.SZ,20251030,20250930,60.0,90.0,15.0,35.0")

    return {
        "as_of": iso[-1],
        "market_review_dir": review_dir,
        "industry_flow_dir": flow_dir,
        "hot_board_dir": hot_dir,
        "watchlist_path": watch_path,
        "catalyst_path": catalyst_path,
        "db_path": db_path,
        "profile_dir": profile_dir,
    }


def test_industry_and_concept_persistence(fake_caches):
    payload = sps.build_sector_persistence(fake_caches["as_of"], **{
        k: fake_caches[k]
        for k in (
            "market_review_dir",
            "industry_flow_dir",
            "hot_board_dir",
            "watchlist_path",
            "catalyst_path",
            "db_path",
            "profile_dir",
        )
    })

    assert payload["status"] == "ok"
    assert payload["window_days"] == [3, 5, 10, 20]
    assert payload["coverage"]["industry_days"] == 20
    assert payload["coverage"]["concept_days"] == 20
    assert payload["coverage"]["industry_dates"][-1] == fake_caches["as_of"]
    assert any("异源交易日" in item for item in payload["limitations"])

    industries = {row["name"]: row for row in payload["industries"]}
    auto = industries["自动化设备"]
    assert auto["status"] == "持续强"
    assert auto["watch_labels"] == ["机器人"]
    assert auto["windows"]["10"]["strong_days"] == 10
    assert auto["windows"]["20"]["strong_days"] == 20
    assert auto["windows"]["10"]["limit_up_total"] == 30
    assert auto["windows"]["10"]["inflow_days"] == 10
    assert auto["windows"]["10"]["new_high_days"] == 10
    assert len(auto["trajectory"]) == 10
    assert auto["trajectory"][-1]["is_strong"] is True
    assert auto["limit_up_stocks"][0]["name"] == "机器甲"
    assert auto["persistence_score"] > 80

    software = industries["软件开发"]
    assert software["status"] == "调整中"
    assert software["windows"]["20"]["strong_days"] == 12
    assert software["windows"]["10"]["strong_days"] == 2

    solar = industries["光伏设备"]
    assert solar["status"] == "退潮"
    assert solar["windows"]["10"]["strong_days"] == 0
    assert solar["persistence_score"] < auto["persistence_score"]

    concepts = {row["name"]: row for row in payload["concepts"]}
    robot = concepts["机器人概念"]
    assert robot["status"] == "持续活跃"
    assert robot["watch_labels"] == ["机器人"]
    assert robot["windows"]["10"]["strong_days"] == 10
    assert robot["windows"]["20"]["appear_days"] == 20
    assert robot["latest"]["heat"] == 10
    assert robot["stocks"][0]["code"] == "300001"
    assert robot["stocks"][0]["days"] == 10
    assert robot["stocks"][0]["ret5"] is not None and robot["stocks"][0]["ret5"] > 0
    assert robot["stocks"][0]["ret3"] is not None
    assert robot["stocks"][0]["elastic"] is True
    assert robot["stocks"][0]["earnings"]["tag"] == "业绩强"
    assert "业绩强" in robot["stocks"][0]["tags"]
    robot_codes = [item["code"] for item in robot["stocks"]]
    assert "300003" not in robot_codes  # 近 5/10 日走弱被过滤
    assert "000999" not in robot_codes  # ST 被过滤
    assert "300004" not in robot_codes  # 近 3 日转弱，即使业绩强也被过滤
    assert robot["stock_count"] == 2
    assert "机器人量产链" in robot["catalysts"]
    assert robot["persistence_score"] > 80

    cyber = concepts["网络安全"]
    assert cyber["status"] == "持续活跃"
    assert cyber["windows"]["10"]["strong_days"] == 5

    huawei = concepts["华为概念"]
    assert huawei["status"] == "间歇活跃"
    assert huawei["windows"]["10"]["active_days"] == 10

    solar_concept = concepts["光伏概念"]
    assert solar_concept["status"] == "观察"
    assert solar_concept["windows"]["10"]["strong_days"] == 0

    watch = {item["key"]: item for item in payload["watch_sectors"]}
    assert watch["robot"]["industries"][0]["name"] == "自动化设备"
    assert watch["robot"]["concepts"][0]["name"] == "机器人概念"
    assert watch["cyber"]["concepts"][0]["name"] == "网络安全"


def test_save_load_and_latest_fallback(fake_caches, tmp_path):
    cache_dir = tmp_path / "sector_cache"
    payload = sps.build_sector_persistence(fake_caches["as_of"], **{
        k: fake_caches[k]
        for k in (
            "market_review_dir",
            "industry_flow_dir",
            "hot_board_dir",
            "watchlist_path",
            "catalyst_path",
            "db_path",
            "profile_dir",
        )
    })
    path = sps.save_sector_persistence(fake_caches["as_of"], payload, cache_dir=cache_dir)
    assert path.is_file()
    loaded = sps.load_sector_persistence(fake_caches["as_of"], cache_dir=cache_dir)
    assert loaded is not None and loaded["as_of"] == fake_caches["as_of"]
    assert sps.load_sector_persistence("2099-01-01", cache_dir=cache_dir) is None

    stale = sps.latest_sector_persistence("2099-01-01", cache_dir=cache_dir)
    assert stale is not None
    assert stale["stale"] is True
    assert stale["as_of"] == fake_caches["as_of"]
    # 历史日期不能读到未来快照
    assert sps.latest_sector_persistence("2020-01-01", cache_dir=cache_dir) is None


def test_sector_detail_concept_and_industry_with_kline(fake_caches, tmp_path):
    cache_dir = tmp_path / "sector_cache"
    payload = sps.build_sector_persistence(
        fake_caches["as_of"],
        **{
            k: fake_caches[k]
            for k in (
                "market_review_dir",
                "industry_flow_dir",
                "hot_board_dir",
                "watchlist_path",
                "catalyst_path",
                "db_path",
                "profile_dir",
            )
        },
    )
    sps.save_sector_persistence(fake_caches["as_of"], payload, cache_dir=cache_dir)
    common = {
        "market_review_dir": fake_caches["market_review_dir"],
        "hot_board_dir": fake_caches["hot_board_dir"],
        "profile_dir": fake_caches["profile_dir"],
        "db_path": fake_caches["db_path"],
        "cache_dir": cache_dir,
    }

    concept = sps.build_sector_detail(
        "concept", "机器人概念", fake_caches["as_of"], **common
    )
    assert concept["status"] == "ok"
    assert concept["kind"] == "concept"
    assert concept["name"] == "机器人概念"
    assert concept["candidate_count"] == 5
    assert concept["stock_count"] == 2
    codes = [item["code"] for item in concept["stocks"]]
    assert codes[0] == "300001"
    assert "300003" not in codes  # 走弱
    assert "000999" not in codes  # ST
    assert "300011" not in codes
    assert "300004" not in codes  # 近 3 日转弱
    top = concept["stocks"][0]
    assert len(top["kline"]) == 30
    assert all(len(bar) == 4 for bar in top["kline"])
    assert top["tags"] and "业绩强" in top["tags"]
    assert top["earnings"]["report_date"] == "2025-09-30"

    industry = sps.build_sector_detail(
        "industry", "自动化设备", fake_caches["as_of"], **common
    )
    assert industry["status"] == "ok"
    assert industry["kind"] == "industry"
    assert industry["stock_count"] == 2
    assert {item["code"] for item in industry["stocks"]} == {"300001", "300002"}
    assert len(industry["stocks"][0]["kline"]) == 30
    assert industry["stocks"][0]["limit_up_days"] == 20

    missing = sps.build_sector_detail(
        "concept", "不存在概念", fake_caches["as_of"], **common
    )
    assert missing["status"] == "not_found"
    assert missing["stocks"] == []

    try:
        sps.build_sector_detail("sector", "机器人概念", fake_caches["as_of"], **common)
    except ValueError as exc:
        assert "kind" in str(exc)
    else:
        raise AssertionError("invalid kind should raise ValueError")


def test_empty_caches_return_empty_payload(tmp_path):
    payload = sps.build_sector_persistence(
        "2026-12-24",
        market_review_dir=tmp_path / "none",
        industry_flow_dir=tmp_path / "none2",
        hot_board_dir=tmp_path / "none3",
        watchlist_path=tmp_path / "none4",
        catalyst_path=tmp_path / "none5",
    )
    assert payload["status"] == "empty"
    assert payload["industries"] == []
    assert payload["concepts"] == []
    assert any("缺少行业板块行情缓存" in item for item in payload["limitations"])


def test_workbench_section_wrapper_reads_latest_snapshot(fake_caches, tmp_path, monkeypatch):
    from api.v1.endpoints import workbench as wb

    monkeypatch.setattr(sps, "CACHE_DIR", tmp_path / "empty")
    pending = wb._sector_persistence("2026-12-24")
    assert pending["status"] == "pending"
    assert pending["industries"] == []

    payload = sps.build_sector_persistence(fake_caches["as_of"], **{
        k: fake_caches[k]
        for k in (
            "market_review_dir",
            "industry_flow_dir",
            "hot_board_dir",
            "watchlist_path",
            "catalyst_path",
            "db_path",
            "profile_dir",
        )
    })
    cache_dir = tmp_path / "cache"
    sps.save_sector_persistence(fake_caches["as_of"], payload, cache_dir=cache_dir)
    monkeypatch.setattr(sps, "CACHE_DIR", cache_dir)

    got = wb._sector_persistence(fake_caches["as_of"])
    assert got["status"] == "ok"
    assert got["as_of"] == fake_caches["as_of"]
    assert got["stale"] is False
    assert got["industries"][0]["name"] == "自动化设备"

    stale = wb._sector_persistence("2099-01-01")
    assert stale["status"] == "ok"
    assert stale["stale"] is True
