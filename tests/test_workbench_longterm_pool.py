# -*- coding: utf-8 -*-
"""首页 ⑦ 长线观察：只读不晚于 as_of 的月度长线池快照。"""
from __future__ import annotations

import json

from api.v1.endpoints import workbench as wb


def _write_snapshot(root, day: str) -> None:
    directory = root / "data" / "cache" / "workbench" / "longterm_pool"
    directory.mkdir(parents=True, exist_ok=True)
    body = {
        "status": "ok",
        "schema": 1,
        "rule_version": "longterm-pool-v1",
        "as_of": day,
        "next_review_month": "2027-01",
        "pool_size": 12,
        "qualified_count": 20,
        "rows": [{"code": "002648", "name": "卫星化学", "industry": "化工原料", "score": 75.6, "rank": 1}],
        "exits": [],
        "alternatives": [],
    }
    (directory / f"longterm_pool_{day.replace('-', '')}.json").write_text(
        json.dumps(body, ensure_ascii=False), encoding="utf-8"
    )


def test_longterm_pool_reads_snapshot_not_future(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_snapshot(tmp_path, "2026-12-18")
    result = wb._longterm_pool("2026-12-18")
    assert result["status"] == "ok"
    assert [row["code"] for row in result["rows"]] == ["002648"]
    assert result["needs_review"] is False
    earlier = wb._longterm_pool("2026-12-17")
    assert earlier["status"] == "pending"
    assert earlier["rows"] == []


def test_longterm_pool_marks_monthly_review_needed_after_new_month(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_snapshot(tmp_path, "2026-12-18")
    result = wb._longterm_pool("2027-01-05")
    assert result["status"] == "ok"
    assert result["needs_review"] is True
