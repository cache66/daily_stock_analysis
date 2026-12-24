# -*- coding: utf-8 -*-
"""§5.1 依赖回执：把每个夜间后处理步骤包一层，产出可核对的完成回执。

为什么需要：`run_workbench_postprocess.sh` 原本只打印 `step=xx exit=N`，
消费方（首页/报告）无法判断「这份产物是哪天的、跑完没有、内容有没有变」。
本脚本给每步写一份 JSON 回执，字段对齐 §5.1 的最小合同：

| 字段 | 本实现 |
| --- | --- |
| `source / run_id` | `source=run_workbench_postprocess`，每次执行一个 `run_id` |
| `business_date / as_of` | `business_date`=本次复盘日（不是生成时间）；`as_of` 只有登记了产物的步骤才有 |
| `rows / coverage` | 未强行编造：产物只记 `size/mtime/sha256`，行数由各步骤自己的产物负责 |
| `version / artifact_ref` | `artifacts[]` = 具体路径 + 大小 + 修改时间 + 小文件 sha256 |
| `status / finished_at` | `success` / `failed` / `dependency_blocked`，带时区结束时间 |

用法（一般由 `run_workbench_postprocess.sh` 调用）：

    python scripts/workbench_step_runner.py run --step observe_tracks --date 2026-11-20 \
        -- python scripts/observe_research_tracks.py --as-of 2026-11-20

    python scripts/workbench_step_runner.py show --date 2026-11-20 [--json]

退出码 = 被包裹命令的退出码；依赖未就绪时返回 3 且**不执行**命令
（`dependency_blocked`，不偷读旧缓存）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RECEIPTS_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "receipts"
HASH_LIMIT_BYTES = 5 * 1024 * 1024
DEPENDENCY_BLOCKED_EXIT = 3

# 产物登记表：只登记「确定是这个步骤产出、路径稳定」的产物；
# 未登记的步骤 artifacts 记空数组 + artifacts_declared=false，不猜路径。
ARTIFACT_TEMPLATES: Dict[str, List[str]] = {
    "cache_sync": ["data/stock_analysis.db"],
    "methods": ["data/strategy_review/methods/index_{date}.json"],
    "observe_tracks": ["data/strategy_review/observe/{date}/observe.json"],
    "scan_triggers": ["data/cache/triggers/scan_{compact}.json"],
    "confirm_breakout": ["data/cache/triggers/confirm_{compact}.json"],
    "external_comment": ["data/cache/external_comment"],
    "receipts": ["data/cache/workbench/receipts/{compact}"],
    "sector_persistence": ["data/cache/sector_persistence/sector_{compact}.json"],
}

# 依赖声明：被依赖步骤本轮必须 success，否则本步骤记 dependency_blocked 并跳过。
REQUIRES: Dict[str, List[str]] = {
    "stats": ["outcomes"],
    # 观察读 stock_daily：行情同步没成功，观察到的就是旧数据
    "observe_tracks": ["cache_sync"],
    # 触发扫描同样只读 stock_daily，行情没同步就是拿旧数据刷"今日信号"
    "scan_triggers": ["cache_sync"],
    # 次日确认消费的是**前一交易日**扫描快照（不是当天，也不是本轮回执），
    # 所以只依赖当日行情与龙虎榜；前一天快照缺失由脚本自己报 pending。
    "confirm_breakout": ["cache_sync", "lhb"],
}


def _artifact_ref(path: Path) -> Dict[str, Any]:
    if path.is_dir():
        files = sorted((p for p in path.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime)
        if not files:
            return {"path": str(path.relative_to(PROJECT_ROOT)), "exists": True, "kind": "dir", "files": 0}
        newest = files[-1]
        return {
            "path": str(path.relative_to(PROJECT_ROOT)),
            "exists": True,
            "kind": "dir",
            "files": len(files),
            "newest_file": str(newest.relative_to(PROJECT_ROOT)),
            "newest_mtime": datetime.fromtimestamp(newest.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            "newest_size": newest.stat().st_size,
        }
    if not path.is_file():
        return {"path": str(path.relative_to(PROJECT_ROOT)), "exists": False}
    stat = path.stat()
    ref: Dict[str, Any] = {
        "path": str(path.relative_to(PROJECT_ROOT)),
        "exists": True,
        "kind": "file",
        "size": stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
    }
    if stat.st_size <= HASH_LIMIT_BYTES:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        ref["sha256"] = digest.hexdigest()
    else:
        ref["sha256"] = None
        ref["hash_skipped"] = f">{HASH_LIMIT_BYTES} bytes"
    return ref


def _step_artifacts(step: str, business_date: str) -> tuple[List[Dict[str, Any]], bool]:
    templates = ARTIFACT_TEMPLATES.get(step)
    if templates is None:
        return [], False
    compact = business_date.replace("-", "")
    refs = []
    for template in templates:
        raw = template.format(date=business_date, compact=compact)
        refs.append(_artifact_ref(PROJECT_ROOT / raw))
    return refs, True


def receipt_path(step: str, business_date: str) -> Path:
    return RECEIPTS_DIR / business_date.replace("-", "") / f"{step}.json"


def read_receipt(step: str, business_date: str) -> Optional[Dict[str, Any]]:
    path = receipt_path(step, business_date)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _check_requires(
    step: str,
    business_date: str,
    batch_id: str,
    *,
    allow_previous_batch: bool = False,
) -> Dict[str, str]:
    """依赖是否可用：必须是**本轮批次**的 success，否则记 batch_mismatch。

    只看同业务日的 `status` 是不够的——同一天早先跑过一次成功，后来这轮失败了，
    旧回执照样放行。``allow_previous_batch`` 供手工单步执行时放宽（会写进回执）。
    """
    status: Dict[str, str] = {}
    for dependency in REQUIRES.get(step, []):
        receipt = read_receipt(dependency, business_date) or {}
        dep_status = receipt.get("status") or "missing"
        if dep_status != "success":
            status[dependency] = dep_status
            continue
        if not allow_previous_batch and receipt.get("batch_id") != batch_id:
            status[dependency] = "batch_mismatch"
            continue
        status[dependency] = "success"
    return status


def _write_receipt(receipt: Dict[str, Any], step: str, business_date: str) -> None:
    path = receipt_path(step, business_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_run(args: argparse.Namespace) -> int:
    command: Sequence[str] = args.command
    if not command:
        print("[receipt] 缺少要执行的命令（用 -- 分隔）", file=sys.stderr)
        return 2

    business_date = args.date
    batch_id = os.environ.get("WORKBENCH_BATCH_ID") or f"manual-{business_date}-{uuid.uuid4().hex[:6]}"
    requires = _check_requires(
        args.step,
        business_date,
        batch_id,
        allow_previous_batch=bool(getattr(args, "allow_previous_batch", False)),
    )
    blocked = [name for name, status in requires.items() if status != "success"]
    run_id = uuid.uuid4().hex[:12]
    started = datetime.now().astimezone()
    started_monotonic = time.monotonic()

    receipt: Dict[str, Any] = {
        "schema_version": 1,
        "source": "run_workbench_postprocess",
        "run_id": run_id,
        "step": args.step,
        "business_date": business_date,
        "batch_id": batch_id,
        "requires": requires,
        "command": " ".join(command),
        "started_at": started.isoformat(timespec="seconds"),
    }

    if blocked:
        artifacts, declared = _step_artifacts(args.step, business_date)
        receipt.update(
            {
                "status": "dependency_blocked",
                "exit_code": DEPENDENCY_BLOCKED_EXIT,
                "blocked_by": blocked,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "duration_ms": 0,
                "artifacts": artifacts,
                "artifacts_declared": declared,
                "reason": "依赖步骤本轮未成功；不执行本步骤，也不读旧缓存冒充本轮结果",
            }
        )
        _write_receipt(receipt, args.step, business_date)
        print(f"[workbench_postprocess] step={args.step} exit={DEPENDENCY_BLOCKED_EXIT} (dependency_blocked: {','.join(blocked)})")
        return DEPENDENCY_BLOCKED_EXIT

    exit_code = 0
    try:
        completed = subprocess.run(list(command), cwd=str(PROJECT_ROOT))
        exit_code = int(completed.returncode)
    except OSError as exc:  # noqa: BLE001 - 命令本身起不来也要留回执
        exit_code = 127
        print(f"[receipt] 执行失败：{exc}", file=sys.stderr)

    artifacts, declared = _step_artifacts(args.step, business_date)
    missing_artifacts = [ref["path"] for ref in artifacts if not ref.get("exists")]
    if exit_code != 0:
        status = "failed"
        reason = "exit_code"
    elif declared and missing_artifacts:
        # 退出码 0 不等于产物就绪：登记了产物但文件不存在，同样不可消费
        status = "failed"
        reason = "artifact_missing"
    else:
        status = "success"
        reason = None
    receipt.update(
        {
            "status": status,
            "exit_code": exit_code,
            "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_ms": int((time.monotonic() - started_monotonic) * 1000),
            "artifacts": artifacts,
            "artifacts_declared": declared,
            "artifact_missing": missing_artifacts,
            "reason": reason,
        }
    )
    _write_receipt(receipt, args.step, business_date)
    print(f"[workbench_postprocess] step={args.step} exit={exit_code}")
    if status != "success":
        # 回执说失败、返回码却是 0，上层就会把这次验收失败当成通过
        return exit_code or 3
    return exit_code


def cmd_show(args: argparse.Namespace) -> int:
    day_dir = RECEIPTS_DIR / args.date.replace("-", "")
    rows: List[Dict[str, Any]] = []
    if day_dir.is_dir():
        for path in sorted(day_dir.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append(
                {
                    "step": payload.get("step"),
                    "status": payload.get("status"),
                    "batch_id": payload.get("batch_id"),
                    "exit_code": payload.get("exit_code"),
                    "duration_ms": payload.get("duration_ms"),
                    "finished_at": payload.get("finished_at"),
                    "artifacts": [
                        {"path": ref.get("path"), "exists": ref.get("exists")}
                        for ref in payload.get("artifacts") or []
                    ],
                }
            )
    if args.json:
        print(json.dumps({"date": args.date, "receipts": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"[receipt] {args.date} 没有回执（尚未用 workbench_step_runner 执行）")
        return 0
    print(f"[receipt] {args.date} 共 {len(rows)} 步")
    for row in rows:
        missing = [ref["path"] for ref in row["artifacts"] if not ref["exists"]]
        print(
            "  {step:18s} {status:20s} exit={exit_code:>3} {ms:>7}ms  {finished}{missing}".format(
                step=str(row["step"]),
                status=str(row["status"]),
                exit_code=row["exit_code"],
                ms=row["duration_ms"] or 0,
                finished=row["finished_at"] or "",
                missing=f"  缺产物:{missing}" if missing else "",
            )
        )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="夜间后处理步骤回执（§5.1）")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    run = sub.add_parser("run")
    run.add_argument("--step", required=True)
    run.add_argument("--date", required=True)
    run.add_argument(
        "--allow-previous-batch",
        action="store_true",
        help="手工单步执行时放宽依赖批次校验（仍要求依赖本身 success）",
    )
    run.add_argument("command", nargs=argparse.REMAINDER)

    show = sub.add_parser("show")
    show.add_argument("--date", required=True)
    show.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.subcommand == "run":
        # argparse.REMAINDER 会把 `--` 也带进来
        if args.command and args.command[0] == "--":
            args.command = args.command[1:]
        return cmd_run(args)
    return cmd_show(args)


if __name__ == "__main__":
    raise SystemExit(main())
