# -*- coding: utf-8 -*-
"""研究跟踪服务（A2-a）。

职责：按稳定身份创建/复用 track、追加证据事件、状态流转、乐观并发冲突处理。
不做的事情：不重算资格、不写 DecisionSignal、不调模型、不建第二套建议池。

合同（见 docs/个人策略文档/个人投研工作台重构方案.md §3 / §7）：
1. 身份 = ``market + code + hypothesis_key``；重复创建返回既有记录，不产生重复样本。
2. 事件只追加；错误通过新增事件纠正，不覆盖历史。
3. 所有变更都带 ``expected_revision``，冲突抛 ``TrackRevisionConflict``。
4. 同股可以并存长期/短期/反弹多条 track，互不覆盖、不合成总分。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.repositories.research_tracking_repo import ResearchTrackingRepository
from src.storage import ResearchTrack, to_utc_naive_datetime, utc_naive_now

# quiescent：长期没复核被自动降频（仍算未结束，只是周查），不自动关闭
TRACK_STATUSES = ("pending", "tracking", "quiescent", "invalid", "closed")
REVIEW_DECISIONS = ("continue", "extend", "close", "quiescent")
CAPITAL_ROLES = ("guard", "attack", "watch", "shared")
BUSINESS_LAYERS = ("hotspot", "review", "longterm")
HORIZONS = ("short", "long")


def _days_later(moment: datetime, days: int) -> datetime:
    return moment + timedelta(days=days)


class TrackRevisionConflict(RuntimeError):
    """乐观并发冲突：调用方持有的是旧 revision，需重新读取后再改。"""


class ResearchTrackingService:
    """研究假设的创建、证据追加与状态流转。"""

    def __init__(self, repo: Optional[ResearchTrackingRepository] = None):
        self.repo = repo or ResearchTrackingRepository()

    # ------------------------------------------------------------------ 创建
    def create_or_get(
        self,
        *,
        market: str,
        code: str,
        hypothesis_key: str,
        title: str = "",
        business_layer: str = "review",
        horizon: str = "short",
        branch: str = "",
        capital_role: str = "watch",
        hypothesis: str = "",
        invalidation: str = "",
        next_review_at: Optional[datetime] = None,
        source_type: str = "",
        source_ref: str = "",
        source_version: str = "",
        available_at: Optional[datetime] = None,
        observed_at: Optional[datetime] = None,
        quality: str = "",
        limitation: str = "",
        payload: Optional[Dict[str, Any]] = None,
        event_ref: str = "",
    ) -> Tuple[ResearchTrack, bool]:
        """按稳定身份幂等创建；返回 (track, created)。"""
        if not code or not hypothesis_key:
            raise ValueError("code 与 hypothesis_key 必须非空")
        if business_layer not in BUSINESS_LAYERS:
            raise ValueError(f"business_layer 必须是 {BUSINESS_LAYERS}")
        if horizon not in HORIZONS:
            raise ValueError(f"horizon 必须是 {HORIZONS}")
        if capital_role not in CAPITAL_ROLES:
            raise ValueError(f"capital_role 必须是 {CAPITAL_ROLES}")

        existing = self.repo.get_by_identity(market, code, hypothesis_key)
        if existing is not None:
            return existing, False

        fields: Dict[str, Any] = {
            "track_id": str(uuid.uuid4()),
            "market": market,
            "code": code,
            "hypothesis_key": hypothesis_key,
            "title": title or f"{code} {hypothesis_key}",
            "business_layer": business_layer,
            "horizon": horizon,
            "branch": branch,
            "capital_role": capital_role,
            "hypothesis": hypothesis,
            "invalidation": invalidation,
            "status": "pending",
            "revision": 1,
            "next_review_at": next_review_at,
        }
        if event_ref:
            fields["event_ref"] = event_ref
        event = {
            "event_type": "created",
            "source_type": source_type or None,
            "source_ref": source_ref or None,
            "source_version": source_version or None,
            "available_at": to_utc_naive_datetime(available_at) if available_at else None,
            "observed_at": to_utc_naive_datetime(observed_at) if observed_at else utc_naive_now(),
            "quality": quality or None,
            "limitation": limitation or None,
            "summary": "首次登记",
            "payload_json": self.repo.event_payload(
                {**(payload or {}), "hypothesis": hypothesis, "invalidation": invalidation,
                 **(({"event_ref": event_ref}) if event_ref else {})}
            ),
        }
        try:
            return self.repo.create_track(fields, event=event), True
        except Exception:
            # 并发首次导入：唯一约束冲突时回读既有记录，避免两个 track
            again = self.repo.get_by_identity(market, code, hypothesis_key)
            if again is not None:
                return again, False
            raise

    # ------------------------------------------------------------------ 证据
    def append_evidence(
        self,
        track_id: str,
        *,
        source_type: str,
        source_ref: str,
        summary: str = "",
        source_version: str = "",
        available_at: Optional[datetime] = None,
        observed_at: Optional[datetime] = None,
        quality: str = "",
        limitation: str = "",
        payload: Optional[Dict[str, Any]] = None,
        expected_revision: Optional[int] = None,
        touch: bool = True,
        close_reason: str = "",
    ) -> ResearchTrack:
        track = self._require(track_id)
        fields: Dict[str, Any] = {"last_checked_at": observed_at or datetime.now()} if touch else {}
        if close_reason:
            fields.update(status="closed", closed_reason=close_reason[:200], next_review_at=None)
        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision if expected_revision is not None else track.revision,
            event={
                "event_type": "evidence",
                "source_type": source_type or None,
                "source_ref": source_ref or None,
                "source_version": source_version or None,
                "available_at": to_utc_naive_datetime(available_at) if available_at else None,
                "observed_at": to_utc_naive_datetime(observed_at) if observed_at else utc_naive_now(),
                "quality": quality or None,
                "limitation": limitation or None,
                "summary": summary or None,
                "payload_json": self.repo.event_payload(payload),
            },
            events=[{
                "event_type": "closed", "observed_at": to_utc_naive_datetime(observed_at) if observed_at else utc_naive_now(),
                "summary": close_reason,
                "payload_json": self.repo.event_payload({"status": "closed", "reason": close_reason}),
            }] if close_reason else None,
        )
        if not ok:
            raise TrackRevisionConflict(f"track {track_id} 已被更新，请重新读取后再写")
        return self._require(track_id)

    # ------------------------------------------------------------------ 状态
    def change_status(
        self,
        track_id: str,
        status: str,
        *,
        reason: str = "",
        next_review_at: Optional[datetime] = None,
        expected_revision: Optional[int] = None,
    ) -> ResearchTrack:
        if status not in TRACK_STATUSES:
            raise ValueError(f"status 必须是 {TRACK_STATUSES}")
        if status in {"invalid", "closed"} and not reason:
            raise ValueError("置为 invalid/closed 必须给出原因")

        track = self._require(track_id)
        fields: Dict[str, Any] = {"status": status}
        if next_review_at is not None:
            fields["next_review_at"] = next_review_at
        if status in {"invalid", "closed"}:
            fields["closed_reason"] = reason[:200]
            fields["next_review_at"] = None

        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision if expected_revision is not None else track.revision,
            event={
                "event_type": status,
                "observed_at": utc_naive_now(),
                "summary": reason or None,
                "payload_json": self.repo.event_payload({"status": status, "reason": reason}),
            },
        )
        if not ok:
            raise TrackRevisionConflict(f"track {track_id} 已被更新，请重新读取后再写")
        return self._require(track_id)

    # -------------------------------------------------------------- 复核与逾期
    def record_review(
        self,
        track_id: str,
        *,
        decision: str,
        note: str = "",
        next_review_at: Optional[datetime] = None,
        expected_revision: Optional[int] = None,
    ) -> ResearchTrack:
        """人工复核：只记录决定与下次复核时间，不重算判定。

        ``decision``：``continue``（继续跟）/ ``extend``（延长观察）/
        ``close``（人工结束，必须给原因）/ ``quiescent``（主动降频）。
        """
        if decision not in REVIEW_DECISIONS:
            raise ValueError(f"decision 必须是 {REVIEW_DECISIONS}")
        if decision == "close" and not note:
            raise ValueError("关闭研究案必须给出原因")

        track = self._require(track_id)
        fields: Dict[str, Any] = {"last_checked_at": utc_naive_now()}
        if decision == "close":
            fields.update(status="closed", closed_reason=note[:200], next_review_at=None)
        elif decision == "quiescent":
            fields["status"] = "quiescent"
            if next_review_at is not None:
                fields["next_review_at"] = next_review_at
        else:
            if track.status == "quiescent":
                fields["status"] = "tracking"
            if next_review_at is not None:
                fields["next_review_at"] = next_review_at

        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision if expected_revision is not None else track.revision,
            event={
                "event_type": "review",
                "source_type": "manual",
                "source_ref": decision,
                "observed_at": utc_naive_now(),
                "summary": f"{decision}：{note}" if note else decision,
                "payload_json": self.repo.event_payload(
                    {
                        "decision": decision,
                        "note": note,
                        "next_review_at": next_review_at.isoformat() if next_review_at else None,
                    }
                ),
            },
        )
        if not ok:
            raise TrackRevisionConflict(f"track {track_id} 已被更新，请重新读取后再写")
        return self._require(track_id)

    def mark_overdue(
        self,
        track_id: str,
        *,
        as_of: datetime,
        threshold: int = 3,
        expected_revision: Optional[int] = None,
    ) -> Tuple[ResearchTrack, int, bool]:
        """记一次逾期（调用方保证同一天只调一次）；达到阈值自动降 quiescent。

        返回 ``(track, 累计逾期次数, 是否本次降级)``。
        """
        track = self._require(track_id)
        overdue = [e for e in self.repo.list_events(track.id, limit=500) if e.event_type == "overdue"]
        count = len(overdue) + 1
        due = track.next_review_at
        overdue_days = (as_of.date() - due.date()).days if due else None

        fields: Dict[str, Any] = {}
        demoted = False
        if count >= threshold and track.status == "tracking":
            fields.update(
                status="quiescent",
                next_review_at=_days_later(as_of, 7),
            )
            demoted = True

        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision if expected_revision is not None else track.revision,
            event={
                "event_type": "overdue",
                "source_type": "review_sweep",
                "source_ref": as_of.date().isoformat(),
                "observed_at": utc_naive_now(),
                "summary": (
                    f"第 {count} 次逾期（逾期 {overdue_days} 天）"
                    + ("，已降为 quiescent" if demoted else "")
                ),
                "payload_json": self.repo.event_payload(
                    {
                        "as_of": as_of.date().isoformat(),
                        "overdue_days": overdue_days,
                        "count": count,
                        "demoted": demoted,
                    }
                ),
            },
        )
        if not ok:
            raise TrackRevisionConflict(f"track {track_id} 已被更新，请重新读取后再写")
        return self._require(track_id), count, demoted

    # ------------------------------------------------------------------ 查询
    def list_open(self, limit: int = 100) -> List[ResearchTrack]:
        return [t for t in self.repo.list_tracks(limit=limit) if t.status in {"pending", "tracking"}]

    def due_for_review(self, as_of: Optional[datetime] = None, limit: int = 100) -> List[ResearchTrack]:
        return self.repo.due_for_review(as_of=as_of, limit=limit)

    def history(self, track_id: str) -> List[Dict[str, Any]]:
        track = self._require(track_id)
        return [
            {
                "event_type": row.event_type,
                "source_ref": row.source_ref,
                "source_version": row.source_version,
                "available_at": row.available_at,
                "observed_at": row.observed_at,
                "quality": row.quality,
                "limitation": row.limitation,
                "summary": row.summary,
                "created_at": row.created_at,
            }
            for row in self.repo.list_events(track.id)
        ]

    # ------------------------------------------------------------------ 内部
    def _require(self, track_id: str) -> ResearchTrack:
        track = self.repo.get_by_track_id(track_id)
        if track is None:
            raise LookupError(f"track 不存在：{track_id}")
        return track
