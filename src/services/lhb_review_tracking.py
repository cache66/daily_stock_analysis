# -*- coding: utf-8 -*-
"""把每日复盘的观察名单写进研究跟踪，供统一的结果回填与账本统计。

设计要点：
- **不新建表**：复用 ``research_tracks`` + ``evaluate_track_outcomes`` 的 T+1/T+3/T+5 测量；
- ``hypothesis_key`` 用 ``signal:lhb_<bucket>:<date>`` 形式，``replay_stats_service.signal_of``
  可直接识别成 ``lhb_<bucket>`` 这一「信号」，因此复用现有回放/前向统计，不再写第二套聚合；
- ``branch=measurement_only``：价格窗口测完不自动结束研究。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List

logger = logging.getLogger(__name__)

# 只有这些档位值得跟踪：观察档（要看命中率）+ 不看档（当对照组）
TRACKED_BUCKETS = {
    "flush_rebound": ("lhb_flush_rebound", "龙虎榜·跌停后有人接"),
    "big_money_low": ("lhb_big_money_low", "龙虎榜·有资金玩(位置不高)"),
    "big_money_high": ("lhb_big_money_high", "龙虎榜·有资金玩(高位)"),
    "distribution": ("lhb_distribution", "龙虎榜·大资金在撤"),
    "avoid": ("lhb_avoid", "龙虎榜·高位放量散户买"),
}

REVIEW_HORIZON_DAYS = 7


def hypothesis_key_for(bucket: str, as_of: str) -> str:
    signal, _ = TRACKED_BUCKETS[bucket]
    return f"signal:{signal}:{as_of}"


def record_review(rows: Iterable[Dict[str, Any]], *, as_of: str) -> Dict[str, int]:
    """把一个交易日的复盘名单写成跟踪；返回 {bucket: 新建条数}。"""
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    review_at = datetime.combine(
        date.fromisoformat(as_of) + timedelta(days=REVIEW_HORIZON_DAYS), datetime.min.time()
    )
    created: Dict[str, int] = {}
    for row in rows:
        bucket = str(row.get("bucket") or "")
        if bucket not in TRACKED_BUCKETS:
            continue
        signal, label = TRACKED_BUCKETS[bucket]
        position = row.get("position") or {}
        seats = row.get("seats") or {}
        try:
            track, was_created = service.create_or_get(
                market="cn",
                code=str(row["code"]),
                hypothesis_key=hypothesis_key_for(bucket, as_of),
                title=f"{row['code']} {row.get('name') or ''} {label}".strip(),
                business_layer="review",
                horizon="short",
                branch="measurement_only",
                # capital_role 只允许 guard/attack/watch/shared：在撤与不看档记 guard 当对照组
                capital_role="watch" if bucket in ("flush_rebound", "big_money_low", "big_money_high") else "guard",
                hypothesis=f"{label}：当日龙虎榜净买 {round((row.get('net_buy') or 0) / 1e4)} 万",
                invalidation="次日不能止跌收红 / 净买转负即视为反例",
                next_review_at=review_at,
                source_type=f"lhb_review:{bucket}",
                source_ref=f"{bucket}:{as_of}:{row['code']}",
                source_version="lhb-daily-v1",
                quality="complete" if row.get("change_pct") is not None else "partial",
                limitation="；".join(row.get("risks") or []),
                payload={
                    "as_of": as_of,
                    "bucket": bucket,
                    "bucket_label": label,
                    "net_buy": row.get("net_buy"),
                    "net_ratio": row.get("net_ratio"),
                    "turnover": row.get("turnover"),
                    "change_pct": row.get("change_pct"),
                    "dd120": position.get("dd120"),
                    "high120_date": position.get("high120_date"),
                    "ret5": position.get("ret5"),
                    "limit_down_10": position.get("limit_down_10"),
                    "timing": row.get("timing"),
                    "seat_structure": row.get("seat_structure"),
                    "appearances_60d": row.get("appearances_60d"),
                    "retail_share": seats.get("retail_share"),
                    "risks": row.get("risks"),
                },
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不应影响当日复盘
            logger.warning("record review track failed code=%s bucket=%s err=%s", row.get("code"), bucket, exc)
            continue
        if was_created:
            created[bucket] = created.get(bucket, 0) + 1
        # 结果回填只处理 tracking 状态（pending 会被跳过），与 runner 保持一致
        if str(getattr(track, "status", "")) == "pending":
            try:
                service.change_status(
                    track.track_id, "tracking", reason=f"{label} 复盘入选", expected_revision=track.revision
                )
            except Exception as exc:  # noqa: BLE001 - 状态推进失败不影响记录
                logger.warning("promote review track failed code=%s err=%s", row.get("code"), exc)
    return created


def tracked_code_count(rows: Iterable[Dict[str, Any]]) -> int:
    return sum(1 for row in rows if str(row.get("bucket") or "") in TRACKED_BUCKETS)


def bucket_signal_map() -> Dict[str, str]:
    """{signal: bucket}，供账本反查中文名。"""
    return {signal: bucket for bucket, (signal, _) in TRACKED_BUCKETS.items()}


def bucket_labels() -> Dict[str, str]:
    return {signal: label for signal, label in TRACKED_BUCKETS.values()}
