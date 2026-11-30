# -*- coding: utf-8 -*-
"""热榜快照：抓取失败不能把当天已有快照清空，也不能让卡片假装「今天没热点」。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.services import hot_board_service as hb


def _good(as_of: str = "2026-11-30") -> dict:
    return {
        "schema": hb.SCHEMA,
        "as_of": as_of,
        "status": "ok",
        "rows": [{"code": "002242", "name": "九阳股份", "rank": 1}],
        "up_rows": [{"code": "600000", "name": "浦发银行", "up_rank": 3}],
    }


def _empty(as_of: str = "2026-11-30") -> dict:
    return {
        "schema": hb.SCHEMA,
        "as_of": as_of,
        "status": "limited",
        "rows": [],
        "up_rows": [],
        "failures": ["人气榜: ConnectionError: RemoteDisconnected"],
    }


@pytest.fixture()
def cache_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(hb, "CACHE_DIR", tmp_path)
    return tmp_path


def test_is_empty_payload_detects_missing_lists() -> None:
    assert hb.is_empty_payload(_empty()) is True
    assert hb.is_empty_payload(_good()) is False
    assert hb.is_empty_payload(None) is True


def test_empty_attempt_does_not_overwrite_good_snapshot(cache_dir: Path) -> None:
    path = hb.save_hot_board("2026-11-30", _good())
    again = hb.save_hot_board("2026-11-30", _empty())

    assert again == path
    kept = json.loads(path.read_text(encoding="utf-8"))
    assert kept["status"] == "ok"
    assert len(kept["rows"]) == 1
    # 失败仍要留证据，否则排查时看不到「这轮为什么没数据」
    failed = cache_dir / "hot_20261130.failed.json"
    assert failed.is_file()
    assert "ConnectionError" in failed.read_text(encoding="utf-8")


def test_empty_snapshot_is_skipped_when_reading(cache_dir: Path) -> None:
    hb.save_hot_board("2026-11-29", _good("2026-11-29"))
    hb.save_hot_board("2026-11-30", _empty())

    payload = hb.latest_hot_board("2026-11-30")

    # 当天是空快照 → 退到上一份有数据的，而不是返回空
    assert payload is not None
    assert payload["as_of"] == "2026-11-29"
    assert payload["status"] == "ok"


def test_latest_returns_none_when_only_empty_exists(cache_dir: Path) -> None:
    hb.save_hot_board("2026-11-30", _empty())

    assert hb.latest_hot_board("2026-11-30") is None
