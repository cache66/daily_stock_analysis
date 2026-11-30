# -*- coding: utf-8 -*-
"""研究跟踪服务（A2-a）。

职责：按稳定身份创建/复用 track、追加证据事件、状态流转、乐观并发冲突处理。
不做的事情：不重算资格、不写 DecisionSignal、不调模型、不建第二套建议池。

合同（见 docs/个人策略文档/实现/个人投研工作台重构方案.md §3 / §7）：
1. 身份 = ``market + code + hypothesis_key``；重复创建返回既有记录，不产生重复样本。
2. 事件只追加；错误通过新增事件纠正，不覆盖历史。
3. **默认不做 CAS**：并发写都落事件，投影后写覆盖（用户口径「多记一条也没事」）；
   调用方显式传 ``expected_revision`` 时才严格校验并抛 ``TrackRevisionConflict``。
4. 同股可以并存长期/短期/反弹多条 track，互不覆盖、不合成总分。
5. 业绩事件按「报告期」成线：预告/快报/正式报告不另建样本，归到同一条线（§3.1）。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.repositories.research_tracking_repo import ResearchTrackingRepository
from src.services.event_identity import (
    event_group_ref,
    event_stage,
    parse_event_ref,
    text_digest,
)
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
        event_text: str = "",
    ) -> Tuple[ResearchTrack, bool]:
        """按稳定身份幂等创建；返回 (track, created)。

        ``event_ref`` 为业绩事件时，同一报告期的预告/快报/正式报告会归到同一条线：
        已有同一报告期的样本则追加证据，不再新建样本；内容指纹（``event_text``）相同
        视为转载/重复公告，直接复用已有记录。
        """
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
            # 同一样本身份下内容修正（同日改公告文字）：不能静默丢，追加一条证据
            digest = text_digest(event_text)
            if digest and digest != self._event_text_digest(existing.id):
                self.append_evidence(
                    existing.track_id,
                    source_type=source_type or "content_update",
                    source_ref=event_ref or source_ref,
                    source_version=source_version,
                    summary=event_text,
                    observed_at=observed_at,
                    quality=quality,
                    limitation=limitation,
                    payload={**(payload or {}), "text_digest": digest, "content_update": True},
                    touch=False,
                )
                return self._require(existing.track_id), False
            return existing, False

        merged = self._merge_into_event_line(
            market=market,
            code=code,
            hypothesis_key=hypothesis_key,
            event_ref=event_ref,
            event_text=event_text,
            source_type=source_type,
            source_ref=source_ref,
            source_version=source_version,
            observed_at=observed_at,
            quality=quality,
            limitation=limitation,
            payload=payload,
        )
        if merged is not None:
            return merged, False

        digest = text_digest(event_text)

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
                 **(({"event_ref": event_ref}) if event_ref else {}),
                 **(({"text_digest": digest}) if digest else {})}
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
    def _event_text_digest(self, track_pk: int) -> Optional[str]:
        """该样本最近一次记下的文本指纹（用于判定同一内容是否重复）。"""
        for event in reversed(self.repo.list_events(track_pk, limit=200)):
            try:
                payload = json.loads(event.payload_json or "{}")
            except (TypeError, ValueError):
                continue
            digest = payload.get("text_digest")
            if digest:
                return str(digest)
        return None

    @staticmethod
    def _hypothesis_family(hypothesis_key: str) -> str:
        """样本族：``signal:{方法}:{日期}`` 去掉日期部分，用于区分不同方法的样本。"""
        parts = str(hypothesis_key or "").split(":")
        if "signal" in parts:
            index = parts.index("signal")
            if len(parts) > index + 2:
                return ":".join(parts[: index + 2])
        return str(hypothesis_key or "")

    def _merge_into_event_line(
        self,
        *,
        market: str,
        code: str,
        hypothesis_key: str,
        event_ref: str,
        event_text: str,
        source_type: str,
        source_ref: str,
        source_version: str,
        observed_at: Optional[datetime],
        quality: str,
        limitation: str,
        payload: Optional[Dict[str, Any]],
    ) -> Optional[ResearchTrack]:
        """业绩阶段归并：同报告期的预告/快报/正式报告归到同一条线。

        - 内容指纹相同（转载/重复公告）→ 直接复用已有样本，不重复记证据；
        - 阶段不同或内容更新 → 追加一条证据事件（``stage_update``），仍不新建样本；
        - **只并同一方法族**：method_a 与 method_b 各自要有独立样本，不能被吞掉。
        非业绩事件（如龙虎榜）没有阶段线，返回 None 走正常建案。
        """
        group = event_group_ref(event_ref)
        if not group:
            return None
        siblings = self.repo.find_by_event_group(market, code, group)
        if not siblings:
            return None
        # 只并同一方法族的样本：不同方法各自要有独立的可测量样本（§8.6.1）
        family = self._hypothesis_family(hypothesis_key)
        same_family = [item for item in siblings if self._hypothesis_family(item.hypothesis_key) == family]
        if not same_family:
            return None
        siblings = same_family

        digest = text_digest(event_text)
        target = siblings[0]
        if digest and digest == self._event_text_digest(target.id):
            return target

        parsed = parse_event_ref(event_ref) or {}
        stage = event_stage(parsed.get("kind"))
        self.append_evidence(
            target.track_id,
            source_type=source_type or "earnings_stage",
            source_ref=event_ref or source_ref,
            source_version=source_version,
            summary=event_text or f"阶段更新：{stage or 'unknown'}",
            observed_at=observed_at,
            quality=quality,
            limitation=limitation,
            payload={
                **(payload or {}),
                "event_ref": event_ref,
                "stage": stage,
                "text_digest": digest,
                "merged_stage": True,
            },
            touch=False,
        )
        return self._require(target.track_id)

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
            expected_revision=expected_revision,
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
            expected_revision=expected_revision,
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
        action_id: str = "",
    ) -> ResearchTrack:
        """人工复核：只记录决定与下次复核时间，不重算判定。

        ``decision``：``continue``（确认／继续跟）/ ``extend``（仅延后，保留原状态）/
        ``close``（人工结束，必须给原因）/ ``quiescent``（主动降频）。
        """
        if decision not in REVIEW_DECISIONS:
            raise ValueError(f"decision 必须是 {REVIEW_DECISIONS}")
        if decision == "close" and not note:
            raise ValueError("关闭研究案必须给出原因")

        track = self._require(track_id)
        # 延后仅改计划，不代表已读过新证据，也不能清掉披露提醒。
        fields: Dict[str, Any] = {} if decision == "extend" else {"last_checked_at": utc_naive_now()}
        if decision == "close":
            fields.update(status="closed", closed_reason=note[:200], next_review_at=None)
        elif decision == "quiescent":
            fields["status"] = "quiescent"
            if next_review_at is not None:
                fields["next_review_at"] = next_review_at
        else:
            # 只有明确确认才进入跟踪；延后既不确认 pending，也不唤醒已降频的跟踪。
            if decision == "continue" and track.status in {"pending", "quiescent"}:
                fields["status"] = "tracking"
            if next_review_at is not None:
                fields["next_review_at"] = next_review_at

        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision,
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
                        # 撤销用：本次改动前的投影 + 批次号
                        "action_id": action_id or None,
                        "previous": {
                            "status": track.status,
                            "last_checked_at": track.last_checked_at.isoformat() if track.last_checked_at else None,
                            "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
                            "closed_reason": track.closed_reason,
                        },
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
        """记一次逾期；**按本轮复核重新计数**，达到阈值自动降 quiescent。

        口径（§6.2）：
        - 复核（``review`` 事件）之后重新从 1 开始数，不让历史逾期一直压着；
        - 同一天重复调用（重跑/并发巡检）不再计数，直接返回当前次数；
        返回 ``(track, 本轮逾期次数, 是否本次降级)``。
        """
        track = self._require(track_id)
        events = self.repo.list_events(track.id, limit=500)
        today = as_of.date().isoformat()
        already_today = [e for e in events if e.event_type == "overdue" and (e.source_ref or "") == today]
        if already_today:
            return track, self.cycle_overdue_count(events), False

        count = self.cycle_overdue_count(events) + 1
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
            expected_revision=expected_revision,
            event={
                "event_type": "overdue",
                "source_type": "review_sweep",
                "source_ref": today,
                "observed_at": utc_naive_now(),
                "summary": (
                    f"第 {count} 次逾期（逾期 {overdue_days} 天）"
                    + ("，已降为 quiescent" if demoted else "")
                ),
                "payload_json": self.repo.event_payload(
                    {
                        "as_of": today,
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

    @staticmethod
    def cycle_overdue_count(events: List[Any]) -> int:
        """本轮复核之后的逾期次数（复核过就清零）；没有复核记录时按全部历史算。"""
        last_review = max(
            (event.created_at for event in events if event.event_type == "review" and event.created_at),
            default=None,
        )
        return sum(
            1
            for event in events
            if event.event_type == "overdue"
            and (last_review is None or (event.created_at and event.created_at > last_review))
        )

    def revert_action(
        self, track_id: str, action_id: str, *, expected_revision: Optional[int] = None
    ) -> Optional[ResearchTrack]:
        """撤销一次人工动作（按 ``action_id`` 找回该批次改前的状态并写回）。

        撤销本身也写一条 ``revert`` 事件，历史仍可追溯；找不到批次时返回 None。
        """
        track = self._require(track_id)
        previous: Optional[Dict[str, Any]] = None
        for event in reversed(self.repo.list_events(track.id, limit=200)):
            try:
                payload = json.loads(event.payload_json or "{}")
            except (TypeError, ValueError):
                continue
            if payload.get("action_id") == action_id and payload.get("previous"):
                previous = payload["previous"]
                break
        if not previous:
            return None

        due = previous.get("next_review_at")
        fields: Dict[str, Any] = {
            "status": previous.get("status") or "tracking",
            "closed_reason": previous.get("closed_reason"),
            "next_review_at": datetime.fromisoformat(due) if due else None,
        }
        if "last_checked_at" in previous:
            checked = previous["last_checked_at"]
            fields["last_checked_at"] = datetime.fromisoformat(checked) if checked else None
        ok = self.repo.update_track(
            track.id,
            fields,
            expected_revision=expected_revision,
            event={
                "event_type": "revert",
                "source_type": "manual",
                "source_ref": action_id,
                "observed_at": utc_naive_now(),
                "summary": f"撤销动作 {action_id[:8]}",
                "payload_json": self.repo.event_payload({"action_id": action_id, "restored": fields["status"]}),
            },
        )
        if not ok:
            raise TrackRevisionConflict(f"track {track_id} 已被更新，请重新读取后再撤销")
        return self._require(track_id)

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
