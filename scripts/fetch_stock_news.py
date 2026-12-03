#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按股票抓取东方财富个股新闻，写入 ``data/cache/stock_news/<code>.json``。

用途：市场快讯每天只留 60 条，单票命中率低；个股新闻补一层「公司名/代码直接相关」
的原文，供工作台客户/订单线索做同句核验。缓存滚动保留近 30 天，单票失败保留旧条目。

用法：
    ./.venv-linux/bin/python scripts/fetch_stock_news.py --codes 000716,600410
    ./.venv-linux/bin/python scripts/fetch_stock_news.py --codes 000716 --date 2026-12-02 --force
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取个股新闻并缓存")
    parser.add_argument("--codes", required=True, help="逗号分隔股票代码")
    parser.add_argument("--date", default=date.today().isoformat(), help="缓存截止日 YYYY-MM-DD")
    parser.add_argument("--force", action="store_true", help="忽略当日缓存，强制重抓")
    args = parser.parse_args()

    from src.services.stock_discovery_service import CACHE_ROOT, STOCK_NEWS_DIR, refresh_stock_news

    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    errors = refresh_stock_news(codes, as_of=args.date, force=args.force)
    cache_dir = CACHE_ROOT / STOCK_NEWS_DIR
    for code in codes:
        value = str(code).strip()
        if not (value.isdigit() and len(value) <= 6):
            continue
        path = cache_dir / f"{value.zfill(6)}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            payload = {}
        print(
            f"{value.zfill(6)}: {len(payload.get('items') or [])} 条 "
            f"status={payload.get('status')} fetched_on={payload.get('fetched_on')} -> {path}"
        )
    for error in errors:
        print(f"[warn] {error}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
