# -*- coding: utf-8 -*-
"""§5.1 / §6.2：步骤回执、依赖拦截、覆盖校验与方法级复核。

边界：
- 回执只记「谁跑的、跑的是哪天、退出码、产物在哪」，不编造行数/覆盖率；
- 依赖未就绪时**不执行**命令（不允许拿旧缓存冒充本轮结果）；
- 方法级没有 `review_due` 就列进 unregistered，不算「0 个到期」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import workbench_step_runner as runner_mod  # noqa: E402
from api.v1.endpoints import workbench as wb  # noqa: E402


@pytest.fixture()
def receipts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "receipts"
    monkeypatch.setattr(runner_mod, "RECEIPTS_DIR", target)
    monkeypatch.setattr(wb, "RECEIPTS_DIR", target)
    return target


def _run(step: str, date: str, command: list[str]) -> int:
    return runner_mod.main(["run", "--step", step, "--date", date, "--", *command])


def test_run_writes_receipt(receipts_dir: Path) -> None:
    code = _run("demo", "2026-11-20", [sys.executable, "-c", "print('hi')"])
    assert code == 0
    path = receipts_dir / "20261120" / "demo.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["status"] == "success"
    assert payload["business_date"] == "2026-11-20"
    assert payload["exit_code"] == 0
    assert payload["source"] == "run_workbench_postprocess"
    assert payload["run_id"]
    # 没登记产物的步骤：显式标记，不猜路径
    assert payload["artifacts_declared"] is False
    assert payload["artifacts"] == []


def test_run_records_failure_exit_code(receipts_dir: Path) -> None:
    code = _run("demo", "2026-11-20", [sys.executable, "-c", "raise SystemExit(4)"])
    assert code == 4
    payload = json.loads((receipts_dir / "20261120" / "demo.json").read_text(encoding="utf-8"))
    assert payload["status"] == "failed"
    assert payload["exit_code"] == 4


def test_artifacts_are_recorded_when_declared(
    receipts_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = tmp_path / "out.json"
    artifact.write_text('{"ok": true}', encoding="utf-8")
    monkeypatch.setattr(runner_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setitem(runner_mod.ARTIFACT_TEMPLATES, "with_artifact", ["out.json"])

    assert _run("with_artifact", "2026-11-20", [sys.executable, "-c", "pass"]) == 0
    payload = json.loads((receipts_dir / "20261120" / "with_artifact.json").read_text(encoding="utf-8"))
    assert payload["artifacts_declared"] is True
    ref = payload["artifacts"][0]
    assert ref["exists"] is True
    assert ref["size"] == artifact.stat().st_size
    assert len(ref["sha256"]) == 64


def test_dependency_blocked_skips_command(
    receipts_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(runner_mod.REQUIRES, "needs_demo", ["demo"])
    day_dir = receipts_dir / "20261120"
    day_dir.mkdir(parents=True)
    (day_dir / "demo.json").write_text(json.dumps({"status": "failed", "exit_code": 1}), encoding="utf-8")

    marker = tmp_path / "should_not_exist"
    code = _run("needs_demo", "2026-11-20", [sys.executable, "-c", f"open({str(marker)!r}, 'w')"])

    assert code == runner_mod.DEPENDENCY_BLOCKED_EXIT == 3
    assert not marker.exists(), "依赖未就绪时不能执行命令"
    payload = json.loads((day_dir / "needs_demo.json").read_text(encoding="utf-8"))
    assert payload["status"] == "dependency_blocked"
    assert payload["blocked_by"] == ["demo"]


def test_dependency_success_allows_run(
    receipts_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一批次内依赖成功才放行。"""
    monkeypatch.setenv("WORKBENCH_BATCH_ID", "batch-1")
    monkeypatch.setitem(runner_mod.REQUIRES, "needs_demo", ["demo"])
    assert _run("demo", "2026-11-20", [sys.executable, "-c", "pass"]) == 0
    assert _run("needs_demo", "2026-11-20", [sys.executable, "-c", "pass"]) == 0


def test_dependency_from_previous_batch_is_blocked(
    receipts_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一天早先批次的成功回执不能放行本轮（旧成功 ≠ 本轮数据就绪）。"""
    monkeypatch.setitem(runner_mod.REQUIRES, "needs_demo", ["demo"])
    monkeypatch.setenv("WORKBENCH_BATCH_ID", "batch-old")
    assert _run("demo", "2026-11-20", [sys.executable, "-c", "pass"]) == 0

    monkeypatch.setenv("WORKBENCH_BATCH_ID", "batch-new")
    code = _run("needs_demo", "2026-11-20", [sys.executable, "-c", "pass"])
    assert code == runner_mod.DEPENDENCY_BLOCKED_EXIT
    payload = json.loads((receipts_dir / "20261120" / "needs_demo.json").read_text(encoding="utf-8"))
    assert payload["requires"]["demo"] == "batch_mismatch"
    assert payload["blocked_by"] == ["demo"]


def test_allow_previous_batch_relaxes_only_batch(
    receipts_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(runner_mod.REQUIRES, "needs_demo", ["demo"])
    monkeypatch.setenv("WORKBENCH_BATCH_ID", "batch-old")
    assert _run("demo", "2026-11-20", [sys.executable, "-c", "pass"]) == 0

    monkeypatch.setenv("WORKBENCH_BATCH_ID", "batch-new")
    code = runner_mod.main(
        [
            "run",
            "--step",
            "needs_demo",
            "--date",
            "2026-11-20",
            "--allow-previous-batch",
            "--",
            sys.executable,
            "-c",
            "pass",
        ]
    )
    assert code == 0


def test_exit_zero_with_missing_artifact_is_failed(
    receipts_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """退出码 0 但登记产物不存在 → 不能记 success（否则下游会消费空产物）。"""
    monkeypatch.setattr(runner_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setitem(runner_mod.ARTIFACT_TEMPLATES, "declared_missing", ["nope.json"])

    # 回执 failed 时包装器必须返回非零（否则上层把验收失败当通过）
    assert _run("declared_missing", "2026-11-20", [sys.executable, "-c", "pass"]) != 0
    payload = json.loads(
        (receipts_dir / "20261120" / "declared_missing.json").read_text(encoding="utf-8")
    )
    assert payload["status"] == "failed"
    assert payload["reason"] == "artifact_missing"
    assert payload["artifact_missing"] == ["nope.json"]
    assert payload["exit_code"] == 0
    # 下游步骤看到 failed 就不会被放行
    summary = wb._receipt_summary("2026-11-20")
    assert [row["step"] for row in summary["failed"]] == ["declared_missing"]


def test_receipt_summary_reports_failed_and_missing(receipts_dir: Path) -> None:
    day_dir = receipts_dir / "20261120"
    day_dir.mkdir(parents=True)
    (day_dir / "cache_sync.json").write_text(
        json.dumps(
            {
                "step": "cache_sync",
                "status": "success",
                "exit_code": 0,
                "artifacts": [{"path": "data/stock_analysis.db", "exists": True}],
            }
        ),
        encoding="utf-8",
    )
    (day_dir / "stats.json").write_text(
        json.dumps(
            {
                "step": "stats",
                "status": "dependency_blocked",
                "exit_code": 3,
                "blocked_by": ["outcomes"],
                "artifacts": [{"path": "data/strategy_review/stats.json", "exists": False}],
            }
        ),
        encoding="utf-8",
    )

    summary = wb._receipt_summary("2026-11-20")
    assert summary["has_receipts"] is True
    assert [row["step"] for row in summary["failed"]] == ["stats"]
    assert summary["failed"][0]["blocked_by"] == ["outcomes"]
    assert summary["failed"][0]["artifacts_missing"] == ["data/strategy_review/stats.json"]
    # 覆盖校验：期望清单里没出现的步骤要报出来
    assert "methods" in summary["missing_steps"]
    assert "cache_sync" not in summary["missing_steps"]


def test_method_reviews_flags_overdue_and_unregistered(monkeypatch: pytest.MonkeyPatch) -> None:
    config = {
        "methods": [
            {"id": "a", "enabled": True, "review_due": "2026-11-10", "owner": "me"},
            {"id": "b", "enabled": True, "review_due": "2026-12-30"},
            {"id": "c", "enabled": True},  # 未登记
            {"id": "d", "enabled": False, "review_due": "2026-01-01"},  # 停用不计
        ]
    }
    monkeypatch.setattr("src.services.shortline.registry.load_config", lambda: config)

    detail = wb._method_reviews("2026-11-20")
    assert detail["total"] == 3
    assert detail["overdue"] == 1
    assert detail["oldest_due"] == "2026-11-10"
    assert detail["unregistered"] == ["c"]


def test_artifact_missing_makes_wrapper_return_non_zero(
    receipts_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回执说 failed，包装器就不能返回 0，否则上层会把验收失败当成通过。"""
    monkeypatch.setattr(runner_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setitem(
        runner_mod.ARTIFACT_TEMPLATES, "missing_artifact", ["data/never_created.json"]
    )

    code = _run("missing_artifact", "2026-11-20", [sys.executable, "-c", "pass"])

    payload = json.loads((receipts_dir / "20261120" / "missing_artifact.json").read_text(encoding="utf-8"))
    assert payload["status"] == "failed"
    assert payload["reason"] == "artifact_missing"
    assert payload["exit_code"] == 0, "子进程退出码原样保留"
    assert code != 0, "包装器必须返回非零"
