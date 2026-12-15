#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""弱市防守 · 逆势慢牛：本地重算、快照与可选 AI 解释。

用法：
    ./.venv-linux/bin/python scripts/build_defensive_moat.py
    ./.venv-linux/bin/python scripts/build_defensive_moat.py --date 2026-12-11 --print
    ./.venv-linux/bin/python scripts/build_defensive_moat.py --with-ai --codes 600285,002032
    ./.venv-linux/bin/python scripts/build_defensive_moat.py --refresh-snapshot

产物：
    data/cache/workbench/defensive_moat/snapshot_<日期>.json
    data/cache/workbench/defensive_moat/ai_<日期>.json（仅 --with-ai）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.defensive_moat_service import (  # noqa: E402
    _latest_db_date,
    build_section,
    generate_ai_reviews,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="弱市防守 · 逆势慢牛本地重算")
    parser.add_argument("--date", help="交易日 YYYY-MM-DD，默认取 stock_daily 最新交易日")
    parser.add_argument("--refresh-snapshot", action="store_true", help="覆盖同日已有快照")
    parser.add_argument("--with-ai", action="store_true", help="为主榜前 8/新增/转弱/承压票生成 AI 解释（会调用模型）")
    parser.add_argument("--codes", help="只生成这些代码的 AI 解释，逗号分隔")
    parser.add_argument("--force-ai", action="store_true", help="忽略同日事实指纹，强制重新生成")
    parser.add_argument("--print", dest="do_print", action="store_true", help="打印完整载荷")
    parser.add_argument("--dump", help="把完整载荷另存为 JSON")
    args = parser.parse_args()

    as_of = args.date or _latest_db_date()
    if not as_of:
        print("[defensive-moat] 找不到最新交易日；先同步 stock_daily", file=sys.stderr)
        return 1
    section = build_section(as_of, persist=True, refresh_snapshot=args.refresh_snapshot)
    if section.get("status") != "ok":
        print(f"[defensive-moat] {section.get('reason') or section.get('status')}", file=sys.stderr)
        return 1
    if args.with_ai:
        codes = [item.strip() for item in (args.codes or "").split(",") if item.strip()] or None
        section = generate_ai_reviews(as_of, section, codes=codes, force=args.force_ai)

    counts = section.get("counts") or {}
    print(
        f"[defensive-moat] as_of={as_of} market={section.get('market', {}).get('label')} "
        f"candidates={counts.get('candidates')} new={counts.get('new_today')} "
        f"multi={counts.get('multi_dimension')} grade_c={counts.get('grade_c')} "
        f"weakening={counts.get('weakening')} fixed={counts.get('fixed_watch')} "
        f"pending={counts.get('pending')} first_run={section.get('first_run')}"
    )
    print(
        "  funnel: "
        + " → ".join(f"{item['label']} {item['remaining']}" for item in section.get("funnel") or [])
    )
    for index, row in enumerate((section.get("rows") or [])[:8], start=1):
        price = row.get("price") or {}
        financial = row.get("financial") or {}
        print(
            f"  {index}. {row.get('name')} {row.get('code')} [{row.get('grade_label')}] "
            f"{'/'.join(row.get('labels') or [])} "
            f"20日 {price.get('ret20_pct')}% 超额 {price.get('excess20_pp')}pp "
            f"抗跌率 {price.get('win_rate_pct')}% ({price.get('win_days')}/{price.get('down_days')}) "
            f"净利 {financial.get('net_profit_yoy_pct')}% 股息 {financial.get('dividend_yield_pct')}%"
        )
    if args.with_ai:
        ai = section.get("ai") or {}
        print(
            f"  AI: status={ai.get('status')} generated_now={ai.get('generated_now')} "
            f"covered={ai.get('covered')}/{ai.get('eligible')} model={ai.get('model')}"
        )
    if args.dump:
        target = Path(args.dump)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(section, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  dump -> {target}")
    if args.do_print:
        print(json.dumps(section, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
