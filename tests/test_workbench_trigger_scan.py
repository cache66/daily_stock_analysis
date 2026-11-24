# -*- coding: utf-8 -*-
"""首页触发扫描分区（§8.6.3 展示层）：只读快照，不把旧信号当今日信号。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.v1.endpoints import workbench as wb


def _write_scan(root: Path, day: str, **extra) -> None:
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "as_of": day,
        "scanned": 5207,
        "stale": 31,
        "severe_line_pct": -51.8,
        "counts": {"crash_stall": 3, "slide_stall": 2, "stall": 1, "breakout": 1, "breakout_pending": 2},
        "extreme_counts": {"slide_stall": 1},
        "items": {
            "crash_stall": [
                {"code": f"60000{index}", "board": "main", "drop_pct": -40.0 - index}
                for index in range(5)
            ],
            "slide_stall": [{"code": "600101", "board": "main", "drawdown_pct": -48.0}],
            "stall": [{"code": "600100", "board": "main", "range_pct": 4.1}],
        },
        "limitations": ["breakout_pending 必须次日复核"],
        **extra,
    }
    (root / f"scan_{day.replace('-', '')}.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture()
def triggers_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "triggers"
    monkeypatch.setattr(wb, "TRIGGERS_DIR", root)
    return root


def test_pending_when_no_snapshot(triggers_dir: Path) -> None:
    section = wb._trigger_scan("2026-11-20")
    assert section["status"] == "pending"
    assert "scan_triggers" in section["reason"]
    assert section["items"] == {}


def test_reads_same_day_snapshot(triggers_dir: Path) -> None:
    _write_scan(triggers_dir, "2026-11-20")
    section = wb._trigger_scan("2026-11-20", limit=2)

    assert section["status"] == "ok"
    assert section["as_of"] == "2026-11-20"
    assert section["stale"] is False
    assert section["counts"]["crash_stall"] == 3
    assert len(section["items"]["crash_stall"]) == 2, "limit 只裁剪展示，不改 counts"
    assert section["items"]["stall"][0]["code"] == "600100"


def test_falls_back_to_latest_snapshot_but_marks_stale(triggers_dir: Path) -> None:
    _write_scan(triggers_dir, "2026-11-18")
    _write_scan(triggers_dir, "2026-11-20")
    section = wb._trigger_scan("2026-11-23")

    assert section["status"] == "ok"
    assert section["as_of"] == "2026-11-20"
    assert section["stale"] is True, "旧快照必须显式标 stale，不能冒充当日信号"


def test_unreadable_snapshot_is_pending(triggers_dir: Path) -> None:
    triggers_dir.mkdir(parents=True, exist_ok=True)
    (triggers_dir / "scan_20261120.json").write_text("{not json", encoding="utf-8")
    section = wb._trigger_scan("2026-11-20")
    assert section["status"] == "pending"
    assert "不可读" in section["reason"]


def test_step_runner_declares_scan_artifacts() -> None:
    """夜间编排要能证明扫描产物属于本轮：产物模板与依赖必须登记。"""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import workbench_step_runner as runner

    assert runner.REQUIRES["scan_triggers"] == ["cache_sync"]
    assert runner.ARTIFACT_TEMPLATES["scan_triggers"] == ["data/cache/triggers/scan_{compact}.json"]
    assert "scan_triggers" in wb.EXPECTED_STEPS


def test_fallback_never_reads_future_snapshot(triggers_dir: Path) -> None:
    """请求 11-20，只有 11-23 的快照：不能把未来结果带进历史页面。"""
    _write_scan(triggers_dir, "2026-11-23")
    section = wb._trigger_scan("2026-11-20")

    assert section["status"] == "pending", "未来快照不可用，应返回待生成"
    assert section["items"] == {}


def test_fallback_uses_earlier_snapshot_only(triggers_dir: Path) -> None:
    _write_scan(triggers_dir, "2026-11-18")
    _write_scan(triggers_dir, "2026-11-25")
    section = wb._trigger_scan("2026-11-20")

    assert section["status"] == "ok"
    assert section["as_of"] == "2026-11-18"
    assert section["stale"] is True


def test_confirm_depends_on_same_day_inputs_not_same_day_scan() -> None:
    """确认消费前一日扫描快照：不能依赖「当轮」scan_triggers 回执，否则永远被拦。"""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import workbench_step_runner as runner

    assert "scan_triggers" not in runner.REQUIRES["confirm_breakout"]
    assert "lhb" in runner.REQUIRES["confirm_breakout"]
