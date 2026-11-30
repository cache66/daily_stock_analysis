# -*- coding: utf-8 -*-
"""长线披露指纹：判断「有没有新披露」，让长线区不必每天重刷旧季度数据。

口径：

1. 指纹 = 业绩报告期 + 业绩公告日 + 机构报告期 + 股东户数截至日。
2. 只有有效披露日期前进时才追加一条 ``evidence_fingerprint``；缺失/回退保留基线，
   所以「没有新公告」不会在页面上凭空产生一条新记录。
3. 页面读最近一条指纹事件，再和跟踪的 ``last_checked_at`` 比：
   指纹是新披露（不是首次基线）且晚于人工复核 → 标「有新披露」，否则显示
   「本地披露记录未变化」；不把本地缓存未变当作已核实没有新公告。

不做的事情：不重算判定、不改跟踪状态、不调模型。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from src.services.profile_card_service import _fmt_date

FINGERPRINT_SOURCE_TYPE = "evidence_fingerprint"
# 采集缓存最多复用7天；与策略阈值、人工复核周期无关。
SOURCE_MAX_AGE_DAYS = 7

# 指纹取数的字段顺序固定，保证同一份数据算出的 digest 稳定可比
FINGERPRINT_PARTS = (
    "earnings_report_period",
    "earnings_ann_date",
    "institution_report_period",
    "holders_asof",
)

_PART_LABELS = {
    "earnings_report_period": "业绩报告期",
    "earnings_ann_date": "公告日",
    "institution_report_period": "机构报告期",
    "holders_asof": "股东户数截至",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def evidence_fingerprint(sections: Mapping[str, Any]) -> Dict[str, Any]:
    """从固定信息卡各节取披露字段，拼成可比较的指纹。

    返回 ``{"parts": {...}, "digest": "..."}``；四类都取不到时 digest 为 ``empty``，
    表示这只票目前没有任何已披露数据，仍要写下来，等第一次有数据时才能识别为变化。
    """
    def usable(name: str) -> Mapping[str, Any]:
        section = sections.get(name) or {}
        return section if section.get("status") in ("ok", "limited") else {}

    earnings, institution, holders = (usable(name) for name in ("earnings", "institution", "holders"))
    parts = {
        "earnings_report_period": earnings.get("report_period"),
        "earnings_ann_date": earnings.get("ann_date"),
        "institution_report_period": institution.get("report_period"),
        "holders_asof": holders.get("holder_asof"),
    }
    return _fingerprint(parts)


def _fingerprint(parts: Mapping[str, Any]) -> Dict[str, Any]:
    parts = {name: _fmt_date(parts.get(name)) or "" for name in FINGERPRINT_PARTS}
    if not parts["earnings_report_period"]:
        parts["earnings_ann_date"] = ""
    digest = "|".join(f"{name}={parts[name]}" for name in FINGERPRINT_PARTS if parts[name])
    return {"parts": parts, "digest": digest or "empty"}


def _payload(event: Any) -> Dict[str, Any]:
    try:
        payload = json.loads(event.payload_json or "{}")
    except (TypeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _preserve_baseline(previous: Mapping[str, Any], current: Mapping[str, Any]) -> tuple[Dict[str, Any], list[str]]:
    """按数据源保留有效前值；某一源失败不阻止其它源的新披露。"""
    parts = dict(current)
    issues = []
    for field in ("earnings_report_period", "institution_report_period", "holders_asof"):
        old, new = previous.get(field) or "", current.get(field) or ""
        if not new or (old and new < old):
            issues.append(f"{_PART_LABELS[field]}{'回退' if new else '缺失'}，待更新")
            parts[field] = old
            if field == "earnings_report_period":
                parts["earnings_ann_date"] = previous.get("earnings_ann_date") or ""
        elif field == "earnings_report_period" and new == old:
            old_ann, new_ann = previous.get("earnings_ann_date") or "", current.get("earnings_ann_date") or ""
            if old_ann and new_ann < old_ann:
                parts["earnings_ann_date"] = old_ann
                issues.append("业绩公告日缺失或回退，待更新")
    return _fingerprint(parts), issues


def describe_fingerprint(parts: Mapping[str, Any]) -> str:
    """把指纹片段拼成一句中文，缺项直接不显示（不写「—」占位）。"""
    chunks = []
    for name in FINGERPRINT_PARTS:
        value = _text(parts.get(name))
        if value:
            chunks.append(f"{_PART_LABELS[name]} {value}")
    return " · ".join(chunks)


def note_fingerprint(
    service: Any,
    track: Any,
    sections: Mapping[str, Any],
    *,
    observed_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """有变化才追加证据事件；返回本次比对结果。

    ``service`` 是 ``ResearchTrackingService``；``track`` 是 ``ResearchTrack``。
    幂等：同一天多跑几次，指纹没变就不写第二条。
    """
    current = evidence_fingerprint(sections)
    latest = service.repo.latest_source_event(track.id, FINGERPRINT_SOURCE_TYPE)
    previous = _fingerprint(_payload(latest).get("parts") or {}) if latest else None
    previous_digest = previous["digest"] if previous else ""
    fingerprint, issues = _preserve_baseline(previous["parts"] if previous else {}, current["parts"])
    if latest is not None and previous_digest == fingerprint["digest"]:
        return {
            "changed": False,
            "fingerprint": fingerprint,
            "previous_digest": previous_digest,
            "observed_at": latest.observed_at,
            "issues": issues,
        }

    service.append_evidence(
        track.track_id,
        source_type=FINGERPRINT_SOURCE_TYPE,
        source_ref=fingerprint["digest"],
        summary=f"披露指纹：{describe_fingerprint(fingerprint['parts']) or '无已披露数据'}",
        observed_at=observed_at,
        touch=False,
        payload={"parts": fingerprint["parts"], "previous_digest": previous_digest},
    )
    return {
        "changed": True,
        "fingerprint": fingerprint,
        "previous_digest": previous_digest,
        "observed_at": observed_at,
        "issues": issues,
    }


def disclosure_state(service: Any, track: Any, *, sections: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """读最近一条指纹事件，判断新披露、数据待更新及最近人工核验日期。

    - ``status=pending``：还没有指纹记录（夜间 ``longterm_evidence`` 步骤没跑过）。
    - ``has_new_disclosure``：最近一条指纹是「真正的变化」（有前值且不同），
      并且晚于人工复核时间 ``last_checked_at``。
    """
    latest = service.repo.latest_source_event(track.id, FINGERPRINT_SOURCE_TYPE)
    last_checked = getattr(track, "last_checked_at", None)
    if latest is None:
        return {
            "status": "pending",
            "parts": {},
            "description": "",
            "fingerprint_at": None,
            "is_change": False,
            "has_new_disclosure": False,
            "last_checked_at": last_checked.isoformat() if last_checked else None,
            "reason": "还没有披露指纹记录（夜间 longterm_evidence 步骤未跑到该票）",
        }

    payload = _payload(latest)
    parts = _fingerprint(payload.get("parts") or {})["parts"]
    issues = []
    if sections is not None:
        _, issues = _preserve_baseline(parts, evidence_fingerprint(sections)["parts"])
    previous_digest = _text(payload.get("previous_digest"))
    digest = _text(latest.source_ref)
    is_change = bool(previous_digest) and previous_digest != digest

    has_new = False
    if is_change and latest.observed_at is not None:
        if last_checked is None:
            has_new = True
        else:
            try:
                has_new = latest.observed_at > last_checked
            except TypeError:  # tz-aware vs naive：不猜，按「有新披露」保守显示
                has_new = True

    return {
        "status": "limited" if issues else "ok",
        "parts": parts,
        "description": describe_fingerprint(parts),
        "fingerprint_at": latest.observed_at.isoformat() if latest.observed_at else None,
        "is_change": is_change,
        "has_new_disclosure": has_new,
        "last_checked_at": last_checked.isoformat() if last_checked else None,
        "reason": "；".join(issues),
    }
