# -*- coding: utf-8 -*-
"""数据源健康探针与工作台区块的离线测试。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts import probe_akshare_health as sh


def _specs(ok_fn, boom_fn, slow_fn=None):
    specs = [
        {"key": "zt", "name": "涨停", "channel": "x", "tier": "core", "quick": True, "fn": ok_fn},
        {"key": "board", "name": "板块", "channel": "x", "tier": "core", "quick": True, "fn": boom_fn},
        {"key": "hist", "name": "日线", "channel": "x", "tier": "core", "quick": True, "fn": ok_fn},
        {"key": "slow", "name": "慢接口", "channel": "x", "tier": "slow", "quick": False, "fn": ok_fn},
    ]
    if slow_fn is not None:
        specs[1]["fn"] = slow_fn
    return specs


def test_run_probes_marks_status_and_capability_groups(monkeypatch) -> None:
    def ok(date_stamp):
        return [1, 2, 3]

    def boom(date_stamp):
        raise RuntimeError("down")

    monkeypatch.setattr(sh, "PROBES", _specs(ok, boom))
    monkeypatch.setattr(
        sh,
        "CORE_GROUPS",
        [
            {"key": "zt_pool", "name": "涨停池", "any_of": ["zt"]},
            {"key": "board", "name": "板块", "any_of": ["board"]},
            {"key": "history", "name": "个股日线", "any_of": ["hist"]},
        ],
    )
    monkeypatch.setattr(sh, "_call_with_timeout", lambda fn, *args, timeout: fn(*args))

    payload = sh.run_probes("2026-11-19")

    assert payload["status"] == "degraded"
    assert payload["summary"]["core_down"] == ["board"]
    assert [item["status"] for item in payload["probes"]] == ["ok", "failed", "ok"]
    assert payload["summary"]["ok"] == 2


def test_timeout_is_recorded_separately(monkeypatch) -> None:
    def ok(date_stamp):
        return [1]

    def slow(date_stamp):
        raise TimeoutError("probe.akshare 调用超过 12s")

    monkeypatch.setattr(sh, "PROBES", _specs(ok, ok, slow_fn=slow))
    monkeypatch.setattr(sh, "CORE_GROUPS", [{"key": "board", "name": "板块", "any_of": ["board"]}])
    monkeypatch.setattr(sh, "_call_with_timeout", lambda fn, *args, timeout: fn(*args))

    payload = sh.run_probes("2026-11-19")

    board = next(item for item in payload["probes"] if item["key"] == "board")
    assert board["status"] == "timeout"
    assert payload["status"] == "degraded"


def test_full_mode_includes_slow_probes(monkeypatch) -> None:
    def ok(date_stamp):
        return [1]

    monkeypatch.setattr(sh, "PROBES", _specs(ok, ok))
    monkeypatch.setattr(sh, "CORE_GROUPS", [{"key": "zt_pool", "name": "涨停池", "any_of": ["zt"]}])
    monkeypatch.setattr(sh, "_call_with_timeout", lambda fn, *args, timeout: fn(*args))

    quick = sh.run_probes("2026-11-19")
    full = sh.run_probes("2026-11-19", full=True)

    assert len(quick["probes"]) == 3
    assert len(full["probes"]) == 4


def test_save_and_load_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sh, "CACHE_DIR", tmp_path)
    payload = {"as_of": "2026-11-19", "status": "ok", "summary": {}, "probes": []}

    path = sh.save_health("2026-11-19", payload)

    assert path.is_file()
    loaded = sh.load_health("2026-11-19")
    assert loaded == payload
    assert sh.load_health("2026-11-18") is None


def test_workbench_source_health_section(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench

    monkeypatch.setattr(sh, "CACHE_DIR", tmp_path)
    sh.save_health(
        "2026-11-19",
        {
            "as_of": "2026-11-19",
            "generated_at": "2026-11-19T20:30:00",
            "status": "degraded",
            "summary": {
                "total": 3,
                "ok": 2,
                "failed": ["board_em"],
                "degraded": ["board_em"],
                "core_down": ["holders"],
                "core_groups": [
                    {"key": "board", "name": "板块行情", "ok": True, "available": ["board_ths"]}
                ],
            },
            "probes": [{"key": "board_em", "status": "failed"}],
        },
    )

    section = workbench._source_health("2026-11-19")

    assert section["status"] == "degraded"
    assert section["ok"] == 2
    assert section["degraded"] == ["board_em"]
    assert section["core_down"] == ["holders"]
    assert section["core_groups"][0]["available"] == ["board_ths"]


def test_workbench_source_health_pending(tmp_path, monkeypatch) -> None:
    from api.v1.endpoints import workbench

    monkeypatch.setattr(sh, "CACHE_DIR", tmp_path)

    section = workbench._source_health("2026-11-19")

    assert section["status"] == "pending"
    assert section["probes"] == []
