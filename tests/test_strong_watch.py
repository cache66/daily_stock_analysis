# -*- coding: utf-8 -*-
"""⑧ 强势票（近 5 日涨幅榜）离线测试：不联网，用临时 sqlite 造日线。"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from src.services import strong_watch_service as sws


def _make_db(tmp_path: Path, specs: dict) -> Path:
    """specs: code -> (每日涨幅列表, 当日成交额)。

    生成等长的连续交易日日线，收盘价按涨幅累乘（基准 10 元）。
    """
    db = tmp_path / "market.db"
    conn = sqlite3.connect(db)
    conn.execute(
        """
        create table stock_daily (
            code text, date text, open real, high real, low real, close real,
            volume real, amount real, pct_chg real, volume_ratio real
        )
        """
    )
    # 2026-12-21 用户口径：迷你日 K 显示近 30 个交易日，夹具需 >=30 根
    days = [(date(2026, 11, 27) - timedelta(days=offset)).isoformat() for offset in range(34, -1, -1)]
    for code, (pcts, amount) in specs.items():
        if len(pcts) < len(days):
            pcts = [pcts[0]] * (len(days) - len(pcts)) + list(pcts)
        close = 10.0
        for day, pct in zip(days, pcts):
            close = close * (1 + pct / 100.0)
            conn.execute(
                "insert into stock_daily values (?,?,?,?,?,?,?,?,?,?)",
                (code, day, close, close * 1.01, close * 0.99, close, 1e6, amount, pct, 1.2),
            )
    conn.commit()
    conn.close()
    return db


def _flat(pct: float, days: int = 27) -> list:
    return [pct] * days


def test_build_strong_watch_filters_and_sorts(tmp_path, monkeypatch):
    # 名字索引：让 ST 过滤可测（不联网）
    monkeypatch.setattr(
        sws,
        "_load_names",
        lambda: {
            "000001": "平安银行", "000002": "ST 某某", "830001": "北交所票",
            "688001": "科创板票", "000003": "小票",
        },
    )
    db = _make_db(
        tmp_path,
        {
            # 前 22 天几乎不动，最后 5 天每天 +3% → 近 5 日约 +16%
            "000001": (_flat(0.2, 22) + [3, 3, 3, 3, 3], 5e8),
            "000002": ([3] * 27, 5e8),
            "830001": ([5] * 27, 5e8),
            "688001": ([5] * 27, 5e8),
            "000003": ([4] * 27, 1e7),  # 成交额太小
        },
    )
    payload = sws.build_strong_watch("2026-11-27", db_path=db)
    codes = [row["code"] for row in payload["rows"]]
    assert "000002" not in codes, "ST 必须被剔除"
    assert "830001" not in codes, "北交所必须被剔除"
    assert "688001" not in codes, "科创板必须被剔除"
    assert "000003" not in codes, "成交额地板必须生效"
    assert len(payload["rows"][0]["spark_bars"]) == sws.SPARK_BARS_POINTS
    for open_, high, low, close in payload["rows"][0]["spark_bars"]:
        assert high >= max(open_, close) and low <= min(open_, close)
    assert payload["status"] == "ok"
    assert payload["coverage"]["scanned"] == 1


def test_leader_split(tmp_path, monkeypatch):
    monkeypatch.setattr(sws, "_load_names", lambda: {"000001": "刚突破", "000004": "已涨疯"})
    db = _make_db(
        tmp_path,
        {
            # 20 日只涨 6%，近 5 日才动 → 观察名单
            "000001": (_flat(0.2, 22) + [4, 4, 4, 4, 4], 5e8),
            # 20 日涨 60%+ → 领涨参照
            "000004": ([3] * 27, 5e8),
        },
    )
    payload = sws.build_strong_watch("2026-11-27", db_path=db)
    watch = [row["code"] for row in payload["rows"]]
    leaders = [row["code"] for row in payload["leader_rows"]]
    assert "000004" in leaders
    assert "000004" not in watch
    assert payload["coverage"]["leader_picked"] == len(leaders)


def test_hot_and_review_tags(tmp_path, monkeypatch):
    monkeypatch.setattr(sws, "_load_names", lambda: {"000001": "甲"})
    db = _make_db(tmp_path, {"000001": (_flat(0.2, 22) + [4, 4, 4, 4, 4], 5e8)})
    hot_board = {
        "rows": [{"code": "000001", "rank": 3, "hot_value": 100, "keywords": [{"word": "算力", "value": 88}]}],
        "up_rows": [],
    }
    review = {"limit_up": [{"code": "000001"}], "broken": []}
    payload = sws.build_strong_watch("2026-11-27", db_path=db, hot_board=hot_board, review=review)
    row = payload["rows"][0]
    assert row["hot_board"] == "人气榜"
    assert row["hot_rank"] == 3
    assert row["hot_keyword"] == "算力"
    assert row["tag"] == "涨停"


def test_cache_roundtrip_and_stale_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(sws, "CACHE_DIR", tmp_path / "strong")
    payload = {"schema": sws.SCHEMA, "as_of": "2026-11-26", "status": "ok", "rows": [], "leader_rows": []}
    sws.save_strong_watch("2026-11-26", payload)
    assert sws.load_strong_watch("2026-11-26") is not None
    # 当天没有 → 退到最近一份并标 stale
    fallback = sws.latest_strong_watch("2026-11-27")
    assert fallback is not None
    assert fallback["stale"] is True


def test_spark_bars_scale_open_with_adjusted_close(tmp_path):
    db = tmp_path / "adjusted.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "create table stock_daily (code text, date text, open real, high real, low real, "
        "close real, close_adj real, high_adj real, low_adj real)"
    )
    conn.execute(
        "insert into stock_daily values (?,?,?,?,?,?,?,?,?)",
        ("301190", "2026-11-17", 27.9, 28.19, 27.0, 27.2, 26.91, 27.8894, 26.7121),
    )
    conn.commit()
    conn.close()

    bars = sws._load_spark_bars(["301190"], "2026-11-17", db)
    assert bars["301190"][-1] == [27.6, 27.89, 26.71, 26.91]


def test_missing_db_returns_error(tmp_path):
    payload = sws.build_strong_watch("2026-11-27", db_path=tmp_path / "nope.db")
    assert payload["status"] == "error"
    assert payload["rows"] == []
    assert "行情库" in (payload.get("reason") or "")
