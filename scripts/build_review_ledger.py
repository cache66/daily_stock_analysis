#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成复盘验证账本（各来源的近 N 日前向表现 + 情绪分层）。

用法：
    ./.venv-linux/bin/python scripts/build_review_ledger.py
    ./.venv-linux/bin/python scripts/build_review_ledger.py --as-of 2026-11-20 --window 60
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.review_ledger_service import (  # noqa: E402
    DEFAULT_WINDOW,
    build_ledger,
    render_markdown,
)

OUT_DIR = PROJECT_ROOT / "data" / "strategy_review" / "ledger"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="复盘验证账本")
    parser.add_argument("--as-of", required=True, help="截止交易日 YYYY-MM-DD")
    parser.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    parser.add_argument("--out-dir", default=str(OUT_DIR))
    args = parser.parse_args(argv)

    payload = build_ledger(args.as_of, window=args.window)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = args.as_of.replace("-", "")
    json_path = out_dir / f"review_ledger_{stamp}.json"
    md_path = out_dir / f"review_ledger_{stamp}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    cov = payload["coverage"]
    print(
        f"[review-ledger] {args.as_of}: 样本 {cov['samples']} / 已到期 {cov['matured']} / "
        f"来源 {cov['sources']} -> {md_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
