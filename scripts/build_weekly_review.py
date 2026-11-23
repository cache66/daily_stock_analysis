#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成周总结：Markdown（编辑器里读）+ HTML（图形化，一眼看方向）。

用法：
    ./.venv-linux/bin/python scripts/build_weekly_review.py --as-of 2026-11-20
    ./.venv-linux/bin/python scripts/build_weekly_review.py --as-of 2026-11-20 --days 5 --no-fetch
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.weekly_review_charts import render_weekly_html  # noqa: E402
from src.services.weekly_review_service import build_weekly, render_markdown  # noqa: E402

OUT_DIR = PROJECT_ROOT / "data" / "strategy_review" / "weekly"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="周总结（含市场结构可视化）")
    parser.add_argument("--as-of", required=True, help="截止交易日 YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=5, help="窗口交易日数，默认 5（一周）")
    parser.add_argument("--out-dir", default=str(OUT_DIR))
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="不联网拉 daily_basic 快照（只用缓存；没有缓存则红利/大小盘篮子缺失）",
    )
    args = parser.parse_args(argv)

    payload = build_weekly(args.as_of, days=args.days, allow_fetch=not args.no_fetch)
    payload["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = args.as_of.replace("-", "")
    json_path = out_dir / f"weekly_{stamp}.json"
    md_path = out_dir / f"weekly_{stamp}.md"
    html_path = out_dir / f"weekly_{stamp}.html"

    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    html_path.write_text(render_weekly_html(payload), encoding="utf-8")

    week = payload.get("week") or []
    span = f"{week[0]}~{week[-1]}" if week else "无数据"
    structure = payload.get("structure") or {}
    universe = structure.get("universe") or {}
    print(
        f"[weekly] {args.as_of}: {span} / 账本 {len(payload.get('ledger') or [])} 档"
        f" / 行业 {len(structure.get('sectors') or [])} 个"
        f" / 中位 {universe.get('median_ret')}%"
        f" -> {md_path.name}, {html_path.name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
