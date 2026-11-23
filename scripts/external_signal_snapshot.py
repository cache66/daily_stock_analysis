# -*- coding: utf-8 -*-
"""B3 外部能力试接：抓一次「千股千评」关注度快照并落缓存（只读展示用）。

用法：

    python scripts/external_signal_snapshot.py
    python scripts/external_signal_snapshot.py --json

约定：

- 一次全市场调用（约 5,200 行 / 10s），按交易日写
  `data/cache/external_comment/comment_<YYYYMMDD>.json`；
- 失败**不会**中断任何主流程：返回 ``status=unavailable`` 并带上原因；
- 产物只作参照，不写研究状态、不影响建案与复核；
- 读层（工作台）只读缓存、不联网，开关 `EXTERNAL_COMMENT_ENABLED` 控制是否展示。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data_provider import external_comment_adapter as adapter  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抓取千股千评关注度快照（外部能力试接）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = adapter.fetch_and_cache()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("status") == "ok":
        print(
            "[external_comment] 交易日={date} 行数={rows} 质量={quality} 耗时={ms}ms".format(
                date=result.get("trade_date"),
                rows=result.get("rows_kept") or result.get("rows_total"),
                quality=result.get("quality"),
                ms=result.get("elapsed_ms"),
            )
        )
        print(f"[external_comment] 缓存 {adapter.cache_path(result.get('trade_date') or '')}")
    else:
        print(
            "[external_comment] 抓取失败（不影响主流程）：{reason}".format(
                reason=result.get("reason")
            )
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
