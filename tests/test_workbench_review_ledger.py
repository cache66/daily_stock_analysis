# -*- coding: utf-8 -*-
"""复盘账本读取边界：历史页绝不读取之后生成的账本（2026-12-07 用户评审 P0）。

规则与 ``_trigger_scan`` 一致：只取「不晚于复盘日」的最近快照，
没有就明确 pending，不能把后来才知道的结果当成当天依据。
"""

from __future__ import annotations

import json

from api.v1.endpoints import workbench as wb


def _write_ledger(root, day: str) -> None:
    ledger_dir = root / "data" / "strategy_review" / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    body = {
        "as_of": day,
        "window": 20,
        "coverage": {},
        "rows": [],
        "replay_rows": [],
    }
    (ledger_dir / f"review_ledger_{day.replace('-', '')}.json").write_text(
        json.dumps(body, ensure_ascii=False), encoding="utf-8"
    )


def test_review_ledger_never_reads_future(tmp_path, monkeypatch) -> None:
    """只有 12-04 账本时，看 11-19 必须是 pending，而不是显示 12-04 的数字。"""
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_ledger(tmp_path, "2026-12-04")
    out = wb._review_ledger("2026-11-19")
    assert out["status"] == "pending"
    assert out["as_of"] is None
    assert "2026-11-19" in out["reason"]


def test_review_ledger_uses_latest_snapshot_not_after_review_date(tmp_path, monkeypatch) -> None:
    """有更早的账本时允许回退，但必须标 stale 并给出实际截止日。"""
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_ledger(tmp_path, "2026-11-18")
    _write_ledger(tmp_path, "2026-12-04")
    out = wb._review_ledger("2026-11-19")
    assert out["status"] == "ok"
    assert out["stale"] is True
    assert out["as_of"] == "2026-11-18"
    assert out["generated_from"] == "review_ledger_20261118.json"


def test_review_ledger_exact_day_is_not_stale(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    _write_ledger(tmp_path, "2026-11-19")
    out = wb._review_ledger("2026-11-19")
    assert out["status"] == "ok"
    assert out["stale"] is False


def test_review_ledger_hides_lhb_replay_rows(tmp_path, monkeypatch) -> None:
    """2026-12-18 用户口径：账本只保留百日新高前向，龙虎榜回溯不再下发。"""
    monkeypatch.setattr(wb, "PROJECT_ROOT", tmp_path)
    ledger_dir = tmp_path / "data" / "strategy_review" / "ledger"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    body = {
        "as_of": "2026-12-18",
        "window": 20,
        "coverage": {},
        "rows": [
            {
                "source": "hundred_day_high",
                "label": "百日新高",
                "n": 60,
                "matured": 40,
                "ret3": {"mean": 1.2, "win": 0.55},
                "details": [{"code": "600000", "name": "浦发银行"}],
            },
        ],
        "replay_rows": [
            {
                "source": "lhb_distribution",
                "label": "龙虎榜·大资金在撤",
                "n": 338,
                "matured": 300,
                "ret3": {"mean": -0.5},
                "details": [{"code": "000001", "name": "平安银行"}],
            },
        ],
    }
    (ledger_dir / "review_ledger_20261218.json").write_text(
        json.dumps(body, ensure_ascii=False), encoding="utf-8"
    )
    out = wb._review_ledger("2026-12-18")
    assert [row["label"] for row in out["forward"]] == ["百日新高"]
    assert out["replay"] == []
