# -*- coding: utf-8 -*-
"""股东户数历史（逐票 detail 合并）合同测试。"""

from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

from src.services import profile_card_service as pcs


def _write_csv(path: Path, rows, header) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


QUARTER_HEADER = [
    "代码",
    "名称",
    "最新价",
    "涨跌幅",
    "股东户数-本次",
    "股东户数-上次",
    "股东户数-增减",
    "股东户数-增减比例",
    "区间涨跌幅",
    "股东户数统计截止日-本次",
    "股东户数统计截止日-上次",
    "户均持股市值",
    "户均持股数量",
    "总市值",
    "总股本",
    "公告日期",
]

DETAIL_HEADER = [
    "股东户数统计截止日",
    "区间涨跌幅",
    "股东户数-本次",
    "股东户数-上次",
    "股东户数-增减",
    "股东户数-增减比例",
    "户均持股市值",
    "户均持股数量",
    "总市值",
    "总股本",
    "股本变动",
    "股本变动原因",
    "股东户数公告日期",
    "代码",
    "名称",
    "code",
]


def _detail_row(stat_date: str, holders: int, *, ann_lag_days: int = 10, prev=None):
    stat = date.fromisoformat(stat_date)
    ann = (stat + timedelta(days=ann_lag_days)).isoformat()
    return [
        stat_date,
        0.0,
        holders,
        prev if prev is not None else holders,
        0,
        0.0,
        1_000_000.0,
        1000,
        1e10,
        1e9,
        0,
        "",
        ann,
        "600100",
        "测试股份",
        "600100",
    ]


def _setup(tmp_path, monkeypatch) -> Path:
    gdfx = tmp_path / "gdfx"
    gdfx.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(pcs, "GDFX_DIR", gdfx)
    return gdfx


def test_holders_uses_detail_history_for_percentile(tmp_path, monkeypatch) -> None:
    gdfx = _setup(tmp_path, monkeypatch)
    _write_csv(
        gdfx / "gdhs_20260630.csv",
        [
            [
                "600100",
                "测试股份",
                10,
                1.0,
                80_000,
                84_000,
                -4_000,
                -4.8,
                1.0,
                "2026-06-30",
                "2026-03-31",
                1e6,
                1000,
                1e10,
                1e9,
                "2026-08-10",
            ]
        ],
        QUARTER_HEADER,
    )
    counts = [
        120_000,
        118_000,
        115_000,
        112_000,
        110_000,
        105_000,
        100_000,
        96_000,
        92_000,
        88_000,
        84_000,
        80_000,
    ]
    rows = []
    for index, holders in enumerate(counts):
        year = 2021 + index // 2
        month_day = "03-31" if index % 2 == 0 else "06-30"
        prev = counts[index - 1] if index else holders
        rows.append(_detail_row(f"{year}-{month_day}", holders, prev=prev))
    _write_csv(gdfx / "gdhs_detail_600100.csv", rows, DETAIL_HEADER)

    section = pcs._holders_section("600100", as_of=None)

    assert section["status"] == "ok"
    assert section["source"].startswith("gdhs_detail:")
    assert section["data"]["holders"] == 80_000
    assert section["data"]["holders_percentile"] == 0.0
    assert section["data"]["drop_periods"] >= 1


def test_holders_detail_respects_announce_date(tmp_path, monkeypatch) -> None:
    gdfx = _setup(tmp_path, monkeypatch)
    rows = [
        _detail_row("2026-03-31", 70_000),
        _detail_row("2026-06-30", 60_000),
    ]
    _write_csv(gdfx / "gdhs_detail_600100.csv", rows, DETAIL_HEADER)

    section = pcs._holders_section("600100", as_of="2026-07-01")

    # 2026-06-30 那期公告日 2026-08-10，as_of 时不可知 → 用 2026-03-31 的 70,000
    assert section["data"]["holders"] == 70_000
    assert section["holder_asof"] == "2026-03-31"
