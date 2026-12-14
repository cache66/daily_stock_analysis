#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成今日热榜快照（东财人气榜 + 飙升榜 + 热度关键词）。

用法：
    ./.venv-linux/bin/python scripts/build_hot_board.py --as-of 2026-11-27
    ./.venv-linux/bin/python scripts/build_hot_board.py --as-of 2026-11-27 --top 20 --no-keywords

产物：``data/cache/hot_board/hot_<YYYYMMDD>.json``（同日重跑覆盖）。
夜间 ``run_workbench_postprocess.sh`` 的 ``hot_board`` 步骤会自动调用。
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.hot_board_service import (  # noqa: E402
    DEFAULT_TOP,
    KEYWORD_TOP,
    attach_macro,
    attach_reasons,
    attach_summary,
    build_ai_prompt,
    build_hot_board,
    collect_evidence,
    generate_macro,
    generate_reasons,
    save_hot_board,
)


def _summarize(payload) -> str:
    """用配置好的 LLM 归纳「今天热榜主线 / 值得盯 / 风险」；失败返回空串，不编内容。"""
    try:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer()
        text = analyzer.generate_text(build_ai_prompt(payload), max_tokens=2000, temperature=0.3)
        return str(text or "").strip()
    except Exception as exc:  # noqa: BLE001 - AI 失败仍保留数据快照
        print(f"[hot-board] AI 归纳失败：{type(exc).__name__}: {str(exc)[:120]}")
        return ""


def _explain_rows(payload) -> dict:
    """逐只「为什么热」：先攒本地证据，再让 LLM 压成一句话（失败退回证据原文）。"""
    rows = list(payload.get("rows") or []) + list(payload.get("up_rows") or [])
    if not rows:
        return {}
    try:
        collect_evidence(
            rows,
            as_of=str(payload.get("as_of") or ""),
            quote_date=str(payload.get("quote_date") or payload.get("as_of") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - 证据缺失不阻断快照
        print(f"[hot-board] 证据收集失败：{type(exc).__name__}: {str(exc)[:120]}")
        return {}
    try:
        return generate_reasons(rows)
    except Exception as exc:  # noqa: BLE001
        print(f"[hot-board] 逐只原因 AI 失败（退回证据原文）：{type(exc).__name__}: {str(exc)[:120]}")
        return {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成今日热榜快照")
    parser.add_argument("--as-of", default=date.today().isoformat(), help="交易日 YYYY-MM-DD")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="人气榜取前 N（默认 15）")
    parser.add_argument("--keyword-top", type=int, default=KEYWORD_TOP, help="每只票取几个热度关键词")
    parser.add_argument("--no-keywords", action="store_true", help="不抓热度关键词（离线/调试）")
    parser.add_argument(
        "--no-business",
        action="store_true",
        help="不抓个股业务画像（做什么 / 内外销；离线/调试用，已缓存的仍会带上）",
    )
    parser.add_argument("--refresh-news", action="store_true", help="收盘后在热度归纳前更新两榜个股新闻")
    parser.add_argument("--no-ai", action="store_true", help="不调 LLM 归纳（只出数据快照）")
    parser.add_argument(
        "--if-older-than",
        type=int,
        default=0,
        metavar="分钟",
        help="只在现有快照超过 N 分钟时才重建（盘中定时刷新用；0=总是重建）",
    )
    parser.add_argument(
        "--retry-after-failure",
        type=int,
        default=10,
        metavar="分钟",
        help="上一轮整组抓空（写出 hot_<日期>.failed.json）时，隔多少分钟补抓一次（0=不补抓）",
    )
    args = parser.parse_args(argv)

    if args.if_older_than > 0:
        from datetime import datetime as _dt

        from src.services.hot_board_service import last_failed_attempt, load_hot_board

        existing = load_hot_board(args.as_of)
        if existing:
            generated = existing.get("generated_at") or ""
            try:
                age_minutes = (_dt.now() - _dt.fromisoformat(generated)).total_seconds() / 60
            except (TypeError, ValueError):
                age_minutes = None
            skip = age_minutes is not None and age_minutes < args.if_older_than
            if skip and args.retry_after_failure > 0:
                # 盘子里的常见情形：整点那轮被限流打空，快照还是上一份。
                # 这时不该干等下一个整点（50 分钟），隔 10 分钟补一次即可。
                failed_at = last_failed_attempt(args.as_of)
                if failed_at is not None:
                    failed_age = (_dt.now() - failed_at).total_seconds() / 60
                    good_at = None
                    try:
                        good_at = _dt.fromisoformat(generated)
                    except (TypeError, ValueError):
                        good_at = None
                    newer_than_good = good_at is None or failed_at > good_at
                    if newer_than_good and failed_age >= args.retry_after_failure:
                        skip = False
                        print(
                            f"[hot-board] 上一轮 {failed_at.isoformat(timespec='seconds')} 抓空，"
                            f"已过 {failed_age:.0f} 分钟 → 补抓一次"
                        )
            if skip:
                print(
                    f"[hot-board] {args.as_of} 快照 {generated} 距今 {age_minutes:.0f} 分钟 "
                    f"< {args.if_older_than}，跳过"
                )
                return 0

    payload = build_hot_board(
        args.as_of,
        top=max(1, args.top),
        keyword_top=max(1, args.keyword_top),
        fetch_keywords=not args.no_keywords,
        fetch_business=not args.no_business,
    )
    has_rows = bool(payload.get("rows") or payload.get("up_rows"))
    if not args.no_ai and has_rows:
        # 只在显式生成当日榜单时补新闻，历史热度与行情日不能混用。
        if args.refresh_news and args.as_of == date.today().isoformat():
            from src.services.stock_discovery_service import refresh_stock_news

            codes = [r["code"] for key in ("rows", "up_rows") for r in payload.get(key) or [] if r.get("code")]
            payload.setdefault("warnings", []).extend(refresh_stock_news(codes, args.as_of, force=True))
        payload = attach_summary(payload, _summarize(payload))
        payload = attach_reasons(payload, _explain_rows(payload))
        macro_note, catalysts, macro_src = generate_macro(payload)
        payload = attach_macro(payload, macro_note, catalysts, src=macro_src)
    path = save_hot_board(args.as_of, payload)
    cov = payload.get("coverage") or {}
    print(
        f"[hot-board] {args.as_of} quote_date={payload.get('quote_date')} "
        f"status={payload['status']} "
        f"picked={cov.get('picked')} rank={cov.get('rank_rows')} up={cov.get('up_rows')} "
        f"failures={payload.get('failures')} -> {path}"
    )
    for row in (payload.get("rows") or [])[:10]:
        keywords = ", ".join(f"{k['concept']}({k['heat']})" for k in row.get("keywords") or [])
        print(f"  #{row.get('rank') or '-':<4} {row['code']} {row['name']} {row.get('change_pct')}% {keywords}")
        if row.get("why"):
            print(f"       → {row['why']}")
    if payload.get("hot_concepts"):
        print(f"  concepts: {payload['hot_concepts'][:5]}")
    if payload.get("ai_summary"):
        print("  --- AI 归纳 ---")
        for line in str(payload["ai_summary"]).splitlines():
            print(f"  {line}")
    return 0 if has_rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
