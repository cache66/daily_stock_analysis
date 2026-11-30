# -*- coding: utf-8 -*-
"""长线披露指纹刷新：只给长线跟踪记「有没有新披露」，不改状态、不重算判定。

对应工作台 ⑦「长线公司有什么新变化」：有效披露日期前进才追加事件；缺失或回退
保留基线。默认只读本地缓存，--refresh-sources 补齐/刷新超过7天的源数据，
覆盖本轮限额内的已有长线，不依赖候选前5。缓存未变化不等于核实没有新公告。

处理范围：``horizon='long'`` 且 ``status in (pending, tracking)`` 的跟踪。
写入：指纹变化时追加一条 ``research_track_events(evidence_fingerprint)``，
``touch=False``（不改 ``last_checked_at``，那是人工复核的语义）。
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.longterm_evidence import SOURCE_MAX_AGE_DAYS, note_fingerprint
from src.services.profile_card_service import build_profile_card
from src.services.research_tracking_service import ResearchTrackingService

ACTIVE_STATUSES = ("pending", "tracking")


def _refresh_sources(codes: List[str], as_of: str | None) -> List[str]:
    """复用已有采集器，刷新所有本轮活跃长线，而不是只刷新候选前5。"""
    import pandas as pd
    from scripts.select_longterm_candidates import write_profile_cache_earnings
    from scripts.watch_earnings_divergence import load_earnings, recent_quarters
    from scripts.fetch_sub_new_holders import fetch_gdhs_detail_codes, fetch_quarterly_float_holders

    quarters = sorted(recent_quarters(pd.Timestamp(as_of or date.today()), count=3))
    errors: List[str] = []
    frames = {}
    for quarter in quarters:
        try:
            frame = load_earnings(quarter, max_age_days=SOURCE_MAX_AGE_DAYS)
        except Exception as exc:  # noqa: BLE001 - 单期失败显式报告，继续其他来源
            errors.append(f"业绩 {quarter} 刷新异常：{type(exc).__name__}: {exc}")
            continue
        if frame is None:
            errors.append(f"业绩 {quarter} 刷新失败，保留旧缓存")
        else:
            frames[quarter] = frame
    if frames:
        for code in codes:
            try:
                written = write_profile_cache_earnings([{"code": code}], frames)
                if not written:
                    errors.append(f"业绩 {code} 无可更新记录")
            except Exception as exc:  # noqa: BLE001 - 单票坏缓存不阻断其它票，不覆盖旧文件
                errors.append(f"业绩 {code} 缓存写入失败：{type(exc).__name__}: {exc}")

    try:
        for quarter in fetch_quarterly_float_holders(quarters=quarters, max_age_days=SOURCE_MAX_AGE_DAYS):
            errors.append(f"机构 {quarter} 刷新失败，保留旧缓存")
    except Exception as exc:  # noqa: BLE001 - 单来源失败不阻断其他证据
        errors.append(f"机构刷新异常：{type(exc).__name__}: {exc}")
    try:
        for code in fetch_gdhs_detail_codes(codes, max_age_days=SOURCE_MAX_AGE_DAYS):
            errors.append(f"户数 {code} 刷新失败，保留旧缓存")
    except Exception as exc:  # noqa: BLE001 - 错误进入批次结果，不静默当成功
        errors.append(f"户数刷新异常：{type(exc).__name__}: {exc}")
    return errors


def refresh(
    *, as_of: str | None = None, limit: int = 50, dry_run: bool = False, refresh_sources: bool = False,
) -> Dict[str, Any]:
    service = ResearchTrackingService()
    rows: List[Dict[str, Any]] = []
    changed = 0
    failed = 0
    seen = 0
    tracks = service.repo.list_tracks(horizon="long", statuses=ACTIVE_STATUSES, limit=limit)
    source_errors = []
    if refresh_sources and not dry_run and tracks:
        source_errors = _refresh_sources(sorted({track.code for track in tracks}), as_of)

    for track in tracks:
        seen += 1
        row: Dict[str, Any] = {
            "code": track.code,
            "hypothesis_key": track.hypothesis_key,
            "track_id": track.track_id,
        }
        try:
            card = build_profile_card(track.code, as_of=as_of)
            sections = card.get("sections") or {}
            if dry_run:
                from src.services.longterm_evidence import evidence_fingerprint

                fingerprint = evidence_fingerprint(sections)
                row.update(
                    {
                        "status": "dry_run",
                        "digest": fingerprint["digest"],
                        "parts": fingerprint["parts"],
                    }
                )
            else:
                result = note_fingerprint(service, track, sections)
                row.update(
                    {
                        "status": "changed" if result["changed"] else "limited" if result["issues"] else "unchanged",
                        "digest": result["fingerprint"]["digest"],
                        "parts": result["fingerprint"]["parts"],
                        "reason": "；".join(result["issues"]),
                    }
                )
                if result["changed"]:
                    changed += 1
        except Exception as exc:  # noqa: BLE001 - 单票失败不拖垮整批
            failed += 1
            row.update({"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:200]})
        rows.append(row)

    return {
        "as_of": as_of,
        "scanned": seen,
        "changed": changed,
        "failed": failed,
        "dry_run": dry_run,
        "source_errors": source_errors,
        "rows": rows,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="刷长线披露指纹（只记变化，不改状态）")
    parser.add_argument("--as-of", default=None, help="截止交易日 YYYY-MM-DD（缺省取库内最新）")
    parser.add_argument("--limit", type=int, default=50, help="最多处理多少条长线跟踪")
    parser.add_argument("--dry-run", action="store_true", help="只算指纹不写库")
    parser.add_argument("--refresh-sources", action="store_true", help="先补齐或刷新超过7天的业绩/机构/户数缓存")
    args = parser.parse_args(argv)

    result = refresh(
        as_of=args.as_of, limit=max(1, args.limit), dry_run=args.dry_run, refresh_sources=args.refresh_sources,
    )
    print(
        f"[longterm_evidence] as_of={result['as_of'] or 'latest'} "
        f"scanned={result['scanned']} changed={result['changed']} failed={result['failed']}"
        + (" (dry-run)" if result["dry_run"] else "")
    )
    for row in result["rows"]:
        extra = " · ".join(value for value in (row.get("digest"), row.get("reason")) if value)
        print(f"  {row['code']} {row['hypothesis_key']} {row['status']} {extra}".rstrip())
    for error in result["source_errors"]:
        print(f"[longterm_evidence] {error}")
    # 单只失败仍继续处理其他票，但给调度器非零状态，避免把未刷新当成功。
    return 1 if result["failed"] or result["source_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
