#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""预生成工作台首页缓存（`data/cache/workbench/home_<date>.json`）。

夜间链路跑一次，之后浏览器打开 `/workbench` 冷启动也是毫秒级：
接口只读磁盘缓存；过期或手动重算交由后台组合，不在请求中联网补资料。

用法：
    ./.venv-linux/bin/python scripts/build_workbench_home.py
    ./.venv-linux/bin/python scripts/build_workbench_home.py --date 2026-11-10 --print
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="预生成工作台首页缓存")
    parser.add_argument("--date", help="交易日 YYYY-MM-DD，默认取 stock_daily 最新交易日")
    parser.add_argument("--print", dest="do_print", action="store_true", help="打印摘要")
    parser.add_argument("--refresh-companies", action="store_true", help="补公司资料、候选新闻及披露证据；历史日只读缓存")
    parser.add_argument("--ai-shortlist", action="store_true", help="为当日复盘选择催化证据并生成 AI 初筛，相同输入复用")
    parser.add_argument("--dump", help="把完整载荷（含 company_clues）另存为指定 JSON，便于下载/核对")
    args = parser.parse_args()

    # 这里必须走同步的 _build_home_payload：_build_home 现在「只读缓存」，
    # 没缓存时只排后台线程并回 pending，脚本进程退出会把线程一起带走。
    from api.v1.endpoints.workbench import _build_home_payload

    payload = _build_home_payload(args.date, refresh_companies=args.refresh_companies, ai_shortlist=args.ai_shortlist)
    coverage = payload["sections"]["stock_catalysts"]["coverage"]
    print(f"[workbench-home] catalysts={coverage['with_primary']}/{coverage['total']} "
          f"AI={coverage['ai_matched']}/{coverage['ai_total']} gaps={len(coverage['errors'])}")
    shortlist = payload["sections"]["review_shortlist"]
    print(f"[workbench-home] shortlist={shortlist['mode']} rows={len(shortlist['rows'])}/{shortlist['candidate_count']}")
    if args.dump:
        target = Path(args.dump)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[workbench-home] dump -> {target}")
    summary = {
        "as_of": payload.get("as_of"),
        "review_as_of": payload.get("review_as_of"),
        "market": (payload.get("market") or {}).get("evidence"),
        "review": (payload.get("sections") or {}).get("market_review", {}).get("summary"),
        "broken": (payload.get("sections") or {}).get("broken_followup_brief", {}).get("summary"),
        "methods": len(((payload.get("sections") or {}).get("shortline") or [])),
    }
    if args.do_print:
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:2000])
    print(f"[workbench-home] as_of={summary['as_of']} review={summary['review_as_of']}")
    print(f"  复盘: {summary['review']}")
    print(f"  炸板跟踪摘要（独立页面预热见 scripts/build_broken_followup.py）: {summary['broken']}")
    print(f"  方法数: {summary['methods']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
