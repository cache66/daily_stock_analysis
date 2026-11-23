# -*- coding: utf-8 -*-
"""业绩事件库读取层：从 `data/earnings_events/events.db` 生成 catalog。

用于替换 `select_earnings_surprise_candidates.py` 里对 3 个全市场接口的调用：
输出结构与 `_fetch_recent_earnings_event_catalog` 完全一致，下游（overlay、prune、
缓存）无需改动。

事件库由 `scripts/rebuild_earnings_events.py` 按报告期重建，一事件一记录。
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_EVENTS_DB = os.getenv(
    "EARNINGS_EVENTS_DB", "data/earnings_events/events.db"
)

# (kind, 原始接口名, 覆盖优先级)；优先级与 select 脚本中的 source_name 映射一致
_KIND_SPECS: Tuple[Tuple[str, str, int, str], ...] = (
    ("forecast", "stock_yjyg_em", 1, "recent_forecast_catalog"),
    ("quick_report", "stock_yjkb_em", 2, "recent_quick_catalog"),
    ("report", "stock_yjbb_em", 3, "recent_actual_report_catalog"),
)

_SOURCE_PRIORITY = {
    "recent_forecast_catalog": 1,
    "recent_quick_catalog": 2,
    "recent_actual_report_catalog": 3,
}


def resolve_events_db(path: Optional[str] = None) -> Path:
    return Path(path or DEFAULT_EVENTS_DB).expanduser()


def events_db_available(path: Optional[str] = None) -> bool:
    target = resolve_events_db(path)
    if not target.exists():
        return False
    try:
        conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='earnings_events'"
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _compact_period(value: Any) -> str:
    text = str(value or "").strip()
    return text.replace("-", "")


def _latest_overlay_announcement_date(payload: Dict[str, Any]) -> Optional[str]:
    candidates = [
        str(payload.get(key) or "").strip()
        for key in (
            "report_announcement_date",
            "forecast_announcement_date",
            "quick_report_announcement_date",
        )
    ]
    candidates = [item for item in candidates if item]
    return max(candidates) if candidates else None


def _to_overlay(kind: str, row: sqlite3.Row) -> Dict[str, Any]:
    metrics = {}
    raw_metrics = row["metrics_json"]
    if raw_metrics:
        try:
            parsed = json.loads(raw_metrics)
            metrics = parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            metrics = {}
    extra = {}
    raw_extra = row["extra_json"] if "extra_json" in row.keys() else None
    if raw_extra:
        try:
            parsed_extra = json.loads(raw_extra)
            extra = parsed_extra if isinstance(parsed_extra, dict) else {}
        except (TypeError, ValueError):
            extra = {}

    base = {"code": row["code"], "name": row["name"] or ""}
    if kind == "forecast":
        base.update(
            {
                "forecast_announcement_date": row["announce_date"],
                "forecast_summary": row["summary"] or "",
                "revenue_yoy": metrics.get("revenue_yoy"),
                "net_profit_yoy": metrics.get("net_profit_yoy"),
                "source_name": "recent_forecast_catalog",
            }
        )
    elif kind == "quick_report":
        base.update(
            {
                "quick_report_announcement_date": row["announce_date"],
                "quick_report_summary": row["summary"]
                or (
                    "quick report revenue_yoy={}, net_profit_yoy={}, roe={}".format(
                        metrics.get("revenue_yoy"),
                        metrics.get("net_profit_yoy"),
                        metrics.get("roe"),
                    )
                ),
                "revenue_yoy": metrics.get("revenue_yoy"),
                "net_profit_yoy": metrics.get("net_profit_yoy"),
                "roe": metrics.get("roe"),
                "source_name": "recent_quick_catalog",
            }
        )
    else:
        base.update(
            {
                "report_announcement_date": extra.get("latest_announce_date"),
                "report_date": row["report_period"],
                "report_summary": row["summary"]
                or (
                    "actual report revenue_yoy={}, net_profit_yoy={}, roe={}".format(
                        metrics.get("revenue_yoy"),
                        metrics.get("net_profit_yoy"),
                        metrics.get("roe"),
                    )
                ),
                "revenue": metrics.get("revenue"),
                "revenue_yoy": metrics.get("revenue_yoy"),
                "net_profit_parent": metrics.get("net_profit"),
                "net_profit_yoy": metrics.get("net_profit_yoy"),
                "roe": metrics.get("roe"),
                "source_name": "recent_actual_report_catalog",
            }
        )
    return base


def _merge_overlay(
    catalog: Dict[str, Dict[str, Any]],
    *,
    code: str,
    overlay: Dict[str, Any],
    period_compact: str,
    source_label: str,
) -> None:
    existing = catalog.get(code) or {"code": code}
    incoming_date = _latest_overlay_announcement_date(overlay)
    existing_date = _latest_overlay_announcement_date(existing)

    existing_periods = [
        str(item)
        for item in (existing.get("report_periods") or [])
        if len(str(item)) == 8 and str(item).isdigit()
    ]
    latest_existing_period = max(existing_periods) if existing_periods else ""
    is_downgrade = bool(
        len(period_compact) == 8
        and period_compact.isdigit()
        and latest_existing_period
        and period_compact < latest_existing_period
    )
    incoming_priority = _SOURCE_PRIORITY.get(str(overlay.get("source_name")), 0)
    existing_priority = _SOURCE_PRIORITY.get(str(existing.get("source_name")), 0)
    should_update = not is_downgrade and (
        existing_date is None
        or incoming_date is None
        or incoming_date > existing_date
        or (incoming_date == existing_date and incoming_priority > existing_priority)
    )
    if should_update:
        existing.update(
            {key: value for key, value in overlay.items() if value not in (None, "", [])}
        )
    existing.setdefault("sources", []).append(source_label)
    existing.setdefault("report_periods", []).append(period_compact)
    catalog[code] = existing


def fetch_catalog_from_events_db(
    *,
    snapshot_date: date,
    lookback_start: date,
    period_list: Sequence[str],
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Dict[str, Any]]]:
    """从事件库生成与 akshare 路径同构的 catalog；库不可用时返回 None。"""
    target = resolve_events_db(db_path)
    if not events_db_available(str(target)):
        return None
    compact_periods = [p for p in (_compact_period(item) for item in period_list) if p]
    if not compact_periods:
        return {}

    placeholders = ",".join("?" for _ in compact_periods)
    sql = f"""
        SELECT code, kind, report_period, announce_date, name, summary, metrics_json, extra_json
        FROM earnings_events
        WHERE report_period IN ({placeholders})
          AND (announce_date IS NULL OR (announce_date >= ? AND announce_date <= ?))
        ORDER BY code, kind, COALESCE(announce_date, ''), announce_date DESC, report_period DESC
    """
    params: List[Any] = [
        *_dash_periods(compact_periods),
        lookback_start.isoformat(),
        snapshot_date.isoformat(),
    ]

    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    catalog: Dict[str, Dict[str, Any]] = {}
    # 每个 (code, kind) 只取最新公告的一条；再按优先级/公告日合并
    best: Dict[Tuple[str, str], sqlite3.Row] = {}
    for row in rows:
        key = (row["code"], row["kind"])
        current = best.get(key)
        if current is None:
            best[key] = row
            continue
        if (row["announce_date"] or "", row["report_period"]) > (
            current["announce_date"] or "",
            current["report_period"],
        ):
            best[key] = row

    for (code, kind), row in best.items():
        spec = next((item for item in _KIND_SPECS if item[0] == kind), None)
        if spec is None:
            continue
        _, func_name, _, _ = spec
        period_compact = _compact_period(row["report_period"])
        overlay = _to_overlay(kind, row)
        payload = {
            key: value for key, value in overlay.items() if value not in (None, "", [])
        }
        if not payload:
            continue
        _merge_overlay(
            catalog,
            code=str(code),
            overlay=payload,
            period_compact=period_compact,
            source_label=f"{func_name}:{period_compact}",
        )
    return catalog


def _dash_periods(compact_periods: Iterable[str]) -> List[str]:
    result: List[str] = []
    for item in compact_periods:
        text = str(item)
        if len(text) == 8 and text.isdigit():
            result.append(f"{text[:4]}-{text[4:6]}-{text[6:]}")
        else:
            result.append(text)
    return result


def latest_event(
    code: str,
    *,
    kind: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """按代码取最近一条事件（供 fundamental_adapter 投影使用）。"""
    target = resolve_events_db(db_path)
    if not events_db_available(str(target)):
        return None
    sql = (
        "SELECT code, kind, report_period, announce_date, name, summary, metrics_json, extra_json"
        " FROM earnings_events WHERE code = ?"
    )
    params: List[Any] = [str(code).zfill(6)]
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY (announce_date IS NULL), announce_date DESC, report_period DESC LIMIT 1"
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(sql, params).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    extra: Dict[str, Any] = {}
    if row["extra_json"]:
        try:
            parsed = json.loads(row["extra_json"])
            extra = parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            extra = {}
    return {
        "code": row["code"],
        "kind": row["kind"],
        "report_period": row["report_period"],
        "announce_date": row["announce_date"],
        "name": row["name"],
        "summary": row["summary"],
        "metrics": row["metrics_json"],
        "extra": extra,
    }


def _latest_identity(code: str, kind: str, row: Dict[str, Any]) -> Dict[str, Any]:
    from src.services.event_identity import build_event_identity

    return build_event_identity(
        market="cn",
        code=code,
        kind=kind,
        report_date=row.get("report_period"),
        announcement_date=row.get("announce_date"),
        text=row.get("summary") or "",
    ).as_dict()


def resolve_event_ref(
    code: str,
    as_of: str,
    *,
    db_path: Optional[str] = None,
    lookback_days: int = 180,
) -> Optional[Dict[str, Any]]:
    """在 `as_of`（含）之前找最近一条事件，返回稳定事件身份。

    用于建案时写入 `research_tracks.event_ref`；找不到返回 None（旧逻辑不变）。
    `report` 事件没有当期公告日，用 `extra.latest_announce_date` 作为可用时点，
    但其置信度低于 forecast/quick。
    """
    normalized = str(code or "").strip().zfill(6)
    if not normalized or not as_of:
        return None
    target = resolve_events_db(db_path)
    if not events_db_available(str(target)):
        return None

    from src.services.event_identity import build_event_identity

    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT code, kind, report_period, announce_date, name, summary,
                   metrics_json, extra_json,
                   COALESCE(announce_date,
                            json_extract(extra_json, '$.latest_announce_date')) AS effective_date
            FROM earnings_events
            WHERE code = ?
            ORDER BY effective_date DESC, report_period DESC
            LIMIT 200
            """,
            (normalized,),
        ).fetchall()
    finally:
        conn.close()

    cutoff = str(as_of)[:10]
    start = (date.fromisoformat(cutoff) - timedelta(days=max(1, lookback_days))).isoformat()
    for row in rows:
        effective = row["effective_date"]
        if not effective or str(effective)[:10] > cutoff:
            continue
        if str(effective)[:10] < start:
            continue
        extra: Dict[str, Any] = {}
        if row["extra_json"]:
            try:
                parsed = json.loads(row["extra_json"])
                extra = parsed if isinstance(parsed, dict) else {}
            except (TypeError, ValueError):
                extra = {}
        identity = build_event_identity(
            market="cn",
            code=normalized,
            kind=row["kind"],
            report_date=row["report_period"],
            announcement_date=row["announce_date"],
            text=row["summary"] or "",
        )
        return {
            "event_ref": identity.key,
            "kind": row["kind"],
            "report_period": row["report_period"],
            "announce_date": row["announce_date"],
            "effective_date": effective,
            "confidence": identity.confidence,
            "source": "earnings_events_db",
        }
    return None


def build_earnings_projection(
    code: str,
    *,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """按代码取最新三类事件，投影成 `fundamental_adapter` 的 earnings 字段。

    返回 None 表示事件库不可用（调用方应回落到原联网路径）；返回空 earnings
    表示库可用但该股票没有事件。
    """
    normalized = str(code or "").strip()
    if not normalized:
        return None
    target = resolve_events_db(db_path)
    if not events_db_available(str(target)):
        return None

    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT code, kind, report_period, announce_date, name, summary,
                   metrics_json, extra_json
            FROM earnings_events
            WHERE code = ?
            ORDER BY kind, (announce_date IS NULL), announce_date DESC, report_period DESC
            """,
            (normalized,),
        ).fetchall()
    finally:
        conn.close()

    latest: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        kind = row["kind"]
        if kind in latest:
            continue
        extra: Dict[str, Any] = {}
        if row["extra_json"]:
            try:
                parsed = json.loads(row["extra_json"])
                extra = parsed if isinstance(parsed, dict) else {}
            except (TypeError, ValueError):
                extra = {}
        latest[kind] = {
            "code": row["code"],
            "kind": kind,
            "report_period": row["report_period"],
            "announce_date": row["announce_date"],
            "name": row["name"],
            "summary": row["summary"],
            "metrics": row["metrics_json"],
            "extra": extra,
        }

    earnings: Dict[str, Any] = {}
    sources: List[str] = []

    forecast = latest.get("forecast")
    if forecast:
        earnings["forecast_announcement_date"] = forecast["announce_date"]
        earnings["forecast_summary"] = forecast["summary"] or ""
        earnings["forecast_event_identity"] = _latest_identity(normalized, "forecast", forecast)
        sources.append(f"earnings_events_db:forecast:{forecast['report_period']}")

    quick = latest.get("quick_report")
    if quick:
        earnings["quick_report_announcement_date"] = quick["announce_date"]
        earnings["quick_report_summary"] = quick["summary"] or ""
        earnings["quick_report_event_identity"] = _latest_identity(
            normalized, "quick_report", quick
        )
        sources.append(f"earnings_events_db:quick:{quick['report_period']}")

    report = latest.get("report")
    report_metrics: Dict[str, Any] = {}
    if report:
        latest_announce = (report.get("extra") or {}).get("latest_announce_date")
        if latest_announce:
            earnings["report_announcement_date"] = latest_announce
        earnings["report_summary"] = report["summary"] or ""
        sources.append(f"earnings_events_db:report:{report['report_period']}")
        try:
            parsed = json.loads(report.get("metrics") or "{}")
            if isinstance(parsed, dict):
                report_metrics = parsed
        except (TypeError, ValueError):
            report_metrics = {}

    return {
        "earnings": earnings,
        "sources": sources,
        "report_date": report["report_period"] if report else None,
        "report_metrics": report_metrics,
        "events": latest,
    }
