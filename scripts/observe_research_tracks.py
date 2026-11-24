# -*- coding: utf-8 -*-
"""B1-2：持续研究案的跨日观察（只追加事件，不改状态）。

对应 `docs/个人策略文档/个人投研工作台重构方案.md` §8.5.3：

- 只处理 `status in (pending, tracking)` 且带 `event_ref` 的案；
- 从 `stock_daily` 计算事件后 T+1/3/5/10/20 收益、回撤与最新收盘；
- 追加 `research_track_events(observe)`，同一天幂等（已观察则跳过）；
- 更新 `last_checked_at`，不自动关闭研究案；
- 输出报告到 `data/strategy_review/observe/<as_of>/`。

不处理：状态推进、打分、AI 解释、页面展示。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_DB = "data/stock_analysis.db"
DEFAULT_OUT = "data/strategy_review/observe"
HORIZONS = (1, 3, 5, 10, 20)
# 事件锚点到首个可用行情的最大容忍滞后（自然日）：覆盖长假，超出视为行情缺口
ENTRY_MAX_LAG_DAYS = 10
# 回撤/多周期计算最多用事件后前 N 根；最新价另有查询（不能被窗口截断）
DRAWDOWN_MAX_BARS = 250
# 只有这些质量算「本轮观察成功」；missing_price/unusable 允许同日补数后重跑
SUCCESS_QUALITIES = ("complete", "partial")


@dataclass
class Observation:
    track_pk: int
    track_id: str
    code: str
    status: str
    event_ref: str
    event_date: Optional[str]
    entry_date: Optional[str]
    entry_close: Optional[float]
    returns_pct: Dict[str, Optional[float]]
    max_drawdown_pct: Optional[float]
    last_date: Optional[str]
    last_close: Optional[float]
    days_since_event: Optional[int]
    quality: str
    limitation: str


def _parse_event_ref(ref: str) -> Tuple[Optional[str], Optional[str], str]:
    """解析 ev2 key：返回 (announce_date, report_period, kind)。"""
    parts = str(ref or "").split(":")
    if len(parts) < 6 or parts[0] != "ev2":
        return None, None, ""
    market, code, report, kind, announce = parts[1], parts[2], parts[3], parts[4], ":".join(parts[5:])
    announce_date = announce if announce and announce != "unknown_announce" else None
    report_period = report if report and report != "unknown_report" else None
    return announce_date, report_period, kind


def _event_anchor_date(announce_date: Optional[str], report_period: Optional[str]) -> Optional[str]:
    """事件锚点：优先公告日；无公告日时用报告期末（标记为低置信度）。"""
    if announce_date:
        return announce_date
    if report_period:
        return report_period
    return None


ANNOUNCE_WINDOW_DAYS = 180


def _code_digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _resolve_announce_hint(
    events_db: Optional[Path],
    *,
    code: str,
    report_period: Optional[str],
    kind: str,
) -> Optional[str]:
    """event_ref 未带公告日时，从事件库补一个可信公告日。

    报告类事件 `announce_date` 为空，只能回退 `extra_json.latest_announce_date`；
    该字段是抓取时点的"最新公告日期"，未必属于当期报告，因此仅在
    `[report_period, report_period + 180 天]` 窗口内才采信。
    """
    if events_db is None or not report_period:
        return None
    try:
        conn = sqlite3.connect(f"file:{events_db}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute(
            """
            SELECT COALESCE(announce_date,
                            json_extract(extra_json, '$.latest_announce_date'))
            FROM earnings_events
            WHERE code = ? AND report_period = ? AND kind = ?
            ORDER BY COALESCE(announce_date,
                              json_extract(extra_json, '$.latest_announce_date')) DESC
            LIMIT 1
            """,
            (code, report_period, kind),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not row or not row[0]:
        return None
    hint = str(row[0])[:10]
    try:
        period_day = date.fromisoformat(report_period)
        hint_day = date.fromisoformat(hint)
    except ValueError:
        return None
    if period_day <= hint_day <= period_day + timedelta(days=ANNOUNCE_WINDOW_DAYS):
        return hint
    return None


def _close_expr(conn: sqlite3.Connection) -> str:
    """有复权列就用复权价，老库没有这列自动退回原始价。"""
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_daily)")}
    except sqlite3.Error:
        return "close"
    return "coalesce(close_adj, close)" if "close_adj" in columns else "close"


def _load_bars(
    conn: sqlite3.Connection,
    code: str,
    start: str,
    end: str,
    limit: int = DRAWDOWN_MAX_BARS,
) -> List[Tuple[str, float]]:
    """取 ``[start, end]`` 区间行情（升序）。

    ``end`` 必须是观察截止日：历史观察一旦读到截止日之后的行情，收益/回撤就是前视污染。
    ``limit`` 只约束 T+n 与回撤的计算窗口，最新价请用 ``_load_latest_bar``。
    """
    close_expr = _close_expr(conn)
    rows = conn.execute(
        f"""
        SELECT date, {close_expr} AS close FROM stock_daily
        WHERE code = ? AND date >= ? AND date <= ? AND {close_expr} IS NOT NULL
        ORDER BY date ASC LIMIT ?
        """,
        (code, start, end, limit),
    ).fetchall()
    bars: List[Tuple[str, float]] = []
    for row in rows:
        raw_date = str(row[0])[:10]
        try:
            bars.append((raw_date, float(row[1])))
        except (TypeError, ValueError):
            continue
    return bars


def _load_latest_bar(
    conn: sqlite3.Connection, code: str, end: str
) -> Optional[Tuple[str, float]]:
    """截止日之前最后一根行情（用于最新价/风险位置，不受计算窗口截断影响）。"""
    close_expr = _close_expr(conn)
    row = conn.execute(
        f"""
        SELECT date, {close_expr} AS close FROM stock_daily
        WHERE code = ? AND date <= ? AND {close_expr} IS NOT NULL
        ORDER BY date DESC LIMIT 1
        """,
        (code, end),
    ).fetchone()
    if not row:
        return None
    try:
        return str(row[0])[:10], float(row[1])
    except (TypeError, ValueError):
        return None


def compute_observation(
    *,
    track_pk: int,
    track_id: str,
    code: str,
    status: str,
    event_ref: str,
    bars: Sequence[Tuple[str, float]],
    as_of: date,
    announce_hint: Optional[str] = None,
    latest_bar: Optional[Tuple[str, float]] = None,
    bars_truncated: bool = False,
) -> Observation:
    announce_date, report_period, _kind = _parse_event_ref(event_ref)
    if not announce_date and announce_hint:
        announce_date = announce_hint
        limitation = f"公告日由事件库补齐（{announce_hint}）"
    else:
        limitation = "" if announce_date else "事件无当期公告日，锚点使用报告期末"
    anchor = _event_anchor_date(announce_date, report_period)
    quality = "complete" if announce_date else "partial"

    # 第二层截断：即使调用方传进来的行情含截止日之后的数据，也不进入计算
    cutoff = as_of.isoformat()
    bars = [(day, close) for day, close in bars if day <= cutoff]
    if bars_truncated and anchor:
        limitation = ((limitation + "；") if limitation else "") + (
            f"回撤与多周期只用事件后前 {DRAWDOWN_MAX_BARS} 根，最新价单独取"
        )

    if not anchor:
        return Observation(
            track_pk=track_pk,
            track_id=track_id,
            code=code,
            status=status,
            event_ref=event_ref,
            event_date=None,
            entry_date=None,
            entry_close=None,
            returns_pct={},
            max_drawdown_pct=None,
            last_date=None,
            last_close=None,
            days_since_event=None,
            quality="unusable",
            limitation="event_ref 无法解析出事件日期",
        )

    usable = [(d, c) for d, c in bars if d >= anchor]
    if not usable:
        return Observation(
            track_pk=track_pk,
            track_id=track_id,
            code=code,
            status=status,
            event_ref=event_ref,
            event_date=anchor,
            entry_date=None,
            entry_close=None,
            returns_pct={},
            max_drawdown_pct=None,
            last_date=None,
            last_close=None,
            days_since_event=None,
            quality="missing_price",
            limitation="事件后无可用行情",
        )

    entry_date, entry_close = usable[0]
    lag_days: Optional[int] = None
    try:
        lag_days = (date.fromisoformat(entry_date) - date.fromisoformat(anchor)).days
    except ValueError:
        lag_days = None
    if lag_days is not None and lag_days > ENTRY_MAX_LAG_DAYS:
        try:
            stale_days = (as_of - date.fromisoformat(anchor)).days
        except ValueError:
            stale_days = None
        stale_bar = latest_bar or usable[-1]
        return Observation(
            track_pk=track_pk,
            track_id=track_id,
            code=code,
            status=status,
            event_ref=event_ref,
            event_date=anchor,
            entry_date=None,
            entry_close=None,
            returns_pct={},
            max_drawdown_pct=None,
            last_date=stale_bar[0],
            last_close=stale_bar[1],
            days_since_event=stale_days,
            quality="missing_price",
            limitation=f"事件后首个行情滞后 {lag_days} 天，无法做事件窗统计",
        )

    returns: Dict[str, Optional[float]] = {}
    for horizon in HORIZONS:
        if len(usable) > horizon and entry_close:
            close = usable[horizon][1]
            returns[f"ret{horizon}_pct"] = round((close / entry_close - 1) * 100, 4)
        else:
            returns[f"ret{horizon}_pct"] = None

    closes = [c for _, c in usable]
    max_dd = None
    if entry_close:
        running_peak = entry_close
        worst = 0.0
        for close in closes:
            running_peak = max(running_peak, close)
            if running_peak > 0:
                worst = min(worst, close / running_peak - 1)
        max_dd = round(worst * 100, 4)

    last_date, last_close = latest_bar or usable[-1]
    try:
        days_since = (as_of - date.fromisoformat(anchor)).days
    except ValueError:
        days_since = None

    return Observation(
        track_pk=track_pk,
        track_id=track_id,
        code=code,
        status=status,
        event_ref=event_ref,
        event_date=anchor,
        entry_date=entry_date,
        entry_close=entry_close,
        returns_pct=returns,
        max_drawdown_pct=max_dd,
        last_date=last_date,
        last_close=last_close,
        days_since_event=days_since,
        quality=quality,
        limitation=limitation,
    )


def _observed_map(conn: sqlite3.Connection, as_of: str) -> Dict[int, str]:
    """当日已有**成功**观察的案：track_pk -> quality。

    ``missing_price`` / ``unusable`` 不算成功——缺数补进来之后，同一天还要能重跑，
    否则水位被失败尝试推进，只能等下一次周期。
    """
    rows = conn.execute(
        """
        SELECT track_pk, quality FROM research_track_events
        WHERE event_type = 'observe' AND json_extract(payload_json, '$.as_of') = ?
        """,
        (as_of,),
    ).fetchall()
    done: Dict[int, str] = {}
    for track_pk, quality in rows:
        if str(quality or "") in SUCCESS_QUALITIES:
            done[int(track_pk)] = str(quality)
    return done


QUIESCENT_CHECK_DAYS = 7


def select_tracks(
    conn: sqlite3.Connection,
    *,
    limit: int,
    as_of: str,
    include_pending: bool = True,
    quiescent_before: Optional[str] = None,
) -> Tuple[List[Tuple[int, str, str, str, str, Optional[str]]], int]:
    """选出本轮要观察的案，返回 ``(rows, skipped_already_observed)``。

    顺序：``tracking``/``pending`` 在前，``quiescent``（周查）在后；同一档内
    「已到期」优先，再按最久没检查轮转。**先排除当日已成功的案，再取额**——
    否则同一案会天天占满预算，其余案永远排不上。
    """
    statuses = ["tracking"]
    if include_pending:
        statuses.append("pending")
    placeholders = ",".join("?" for _ in statuses)
    clauses = [f"status IN ({placeholders})"]
    params: List[Any] = list(statuses)
    if quiescent_before:
        clauses.append(
            "(status = 'quiescent' AND (last_checked_at IS NULL OR last_checked_at <= ?))"
        )
        params.append(quiescent_before)
    # 轮转按「最近一次尝试」而不是「最近一次成功」：缺行情的样本反复尝试
    # 不应长期占满限额。事件表列可能因老库/测试库缺省，按实际列降级。
    try:
        event_columns = {row[1] for row in conn.execute("PRAGMA table_info(research_track_events)")}
    except sqlite3.Error:
        event_columns = set()
    if "observed_at" in event_columns and "created_at" in event_columns:
        attempt_expr = (
            "coalesce((SELECT MAX(coalesce(e.observed_at, e.created_at)) "
            "FROM research_track_events e WHERE e.track_pk = research_tracks.id "
            "AND e.event_type = 'observe'), last_checked_at, '')"
        )
    elif "created_at" in event_columns:
        attempt_expr = (
            "coalesce((SELECT MAX(e.created_at) FROM research_track_events e "
            "WHERE e.track_pk = research_tracks.id AND e.event_type = 'observe'), "
            "last_checked_at, '')"
        )
    else:
        attempt_expr = "coalesce(last_checked_at, '')"

    rows = conn.execute(
        f"""
        SELECT id, track_id, code, status, event_ref, next_review_at
        FROM research_tracks
        WHERE ({' OR '.join(clauses)})
          AND event_ref IS NOT NULL AND event_ref <> ''
        ORDER BY (status = 'quiescent') ASC,
                 (next_review_at IS NOT NULL AND date(next_review_at) <= ?) DESC,
                 {attempt_expr} ASC,
                 id ASC
        """,
        (*params, as_of),
    ).fetchall()
    observed = _observed_map(conn, as_of)
    picked: List[Tuple[int, str, str, str, str, Optional[str]]] = []
    skipped = 0
    for row in rows:
        if int(row[0]) in observed:
            skipped += 1
            continue
        picked.append((row[0], row[1], row[2], row[3], row[4], row[5]))
        if len(picked) >= limit:
            break
    return picked, skipped


def load_observations_from_db(db_path: Path, as_of: str) -> List[Dict[str, Any]]:
    """从 ``research_track_events(observe)`` 重建某日的观察行。

    事件是唯一真源：报告文件丢了或被空跑覆盖，都可以用这里还原。
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            """
            SELECT t.id AS track_pk, t.track_id, t.code, t.status, t.event_ref,
                   e.payload_json, e.quality, e.limitation
            FROM research_track_events e
            JOIN research_tracks t ON t.id = e.track_pk
            WHERE e.event_type = 'observe'
              AND json_extract(e.payload_json, '$.as_of') = ?
            ORDER BY e.id ASC
            """,
            (as_of,),
        ).fetchall()
    finally:
        conn.close()

    observations: List[Dict[str, Any]] = []
    for track_pk, track_id, code, status, event_ref, raw, quality, limitation in rows:
        try:
            payload = json.loads(raw or "{}")
        except (TypeError, ValueError):
            payload = {}
        item = {
            "track_pk": track_pk,
            "track_id": track_id,
            "code": code,
            "status": status,
            "event_ref": event_ref,
            "event_date": payload.get("event_date"),
            "entry_date": payload.get("entry_date"),
            "entry_close": payload.get("entry_close"),
            "returns_pct": {f"ret{h}_pct": payload.get(f"ret{h}_pct") for h in HORIZONS},
            "max_drawdown_pct": payload.get("max_drawdown_pct"),
            "last_date": payload.get("last_date"),
            "last_close": payload.get("last_close"),
            "days_since_event": payload.get("days_since_event"),
            "quality": quality,
            "limitation": limitation or "",
        }
        item.update(item["returns_pct"])
        observations.append(item)
    return observations


def run(
    *,
    db_path: Path,
    as_of: date,
    limit: int = 200,
    out_root: Path = Path(DEFAULT_OUT),
    dry_run: bool = False,
    events_db: Optional[Path] = None,
    rebuild_report: bool = False,
) -> Dict[str, Any]:
    if rebuild_report:
        rebuilt = load_observations_from_db(db_path, as_of.isoformat())
        report = {
            "as_of": as_of.isoformat(),
            "candidates": len(rebuilt),
            "observed": len(rebuilt),
            "skipped_already_observed": 0,
            "budget_limit": limit,
            "by_quality": {},
            "observations": rebuilt,
            "dry_run": dry_run,
            "rebuilt_from": "research_track_events",
        }
        for item in rebuilt:
            quality_key = item.get("quality") or "unknown"
            report["by_quality"][quality_key] = report["by_quality"].get(quality_key, 0) + 1
        _write_report(out_root, as_of, report, rebuilt)
        return report

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tracks, skipped = select_tracks(
            conn,
            limit=limit,
            as_of=as_of.isoformat(),
            quiescent_before=(as_of - timedelta(days=QUIESCENT_CHECK_DAYS)).isoformat(),
        )
        observations: List[Observation] = []
        for pk, track_id, code, status, event_ref, _next_review in tracks:
            announce, report, kind = _parse_event_ref(event_ref)
            parts = event_ref.split(":")
            ref_code = parts[2] if len(parts) > 2 and parts[0] == "ev2" else ""
            hint = None
            if not announce and report:
                hint = _resolve_announce_hint(
                    events_db, code=ref_code or code, report_period=report, kind=kind
                )
            anchor = _event_anchor_date(announce or hint, report)
            cutoff = as_of.isoformat()
            bars: List[Tuple[str, float]] = []
            latest_bar: Optional[Tuple[str, float]] = None
            truncated = False
            if anchor:
                bars = _load_bars(conn, code, anchor, cutoff)
                truncated = len(bars) >= DRAWDOWN_MAX_BARS
                latest_bar = _load_latest_bar(conn, code, cutoff)
            obs = compute_observation(
                track_pk=pk,
                track_id=track_id,
                code=code,
                status=status,
                event_ref=event_ref,
                bars=bars,
                as_of=as_of,
                announce_hint=hint,
                latest_bar=latest_bar,
                bars_truncated=truncated,
            )
            if ref_code and _code_digits(ref_code) != _code_digits(code):
                # 事件标的与跟踪标的不一致：保留观察值但降级，避免静默污染统计
                if obs.quality == "complete":
                    obs.quality = "partial"
                obs.limitation = (
                    (obs.limitation + "；") if obs.limitation else ""
                ) + "event_ref 标的与跟踪标的不一致"
            observations.append(obs)
    finally:
        conn.close()

    report = {
        "as_of": as_of.isoformat(),
        "candidates": len(tracks) + skipped,
        "observed": len(observations),
        "skipped_already_observed": skipped,
        "budget_limit": limit,
        "by_quality": {},
        # 报告里同时给扁平 ``ret*_pct``，避免读层猜嵌套结构
        "observations": [
            {
                **obs.__dict__,
                **{f"ret{h}_pct": obs.returns_pct.get(f"ret{h}_pct") for h in HORIZONS},
            }
            for obs in observations
        ],
        "dry_run": dry_run,
    }
    for obs in observations:
        report["by_quality"][obs.quality] = report["by_quality"].get(obs.quality, 0) + 1

    if not dry_run and observations:
        conn = sqlite3.connect(str(db_path))
        try:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            for obs in observations:
                payload = {
                    "as_of": as_of.isoformat(),
                    "event_ref": obs.event_ref,
                    "event_date": obs.event_date,
                    "entry_date": obs.entry_date,
                    "entry_close": obs.entry_close,
                    # 固定输出全部周期键，避免下游按字段存在性分支
                    **{
                        f"ret{h}_pct": obs.returns_pct.get(f"ret{h}_pct")
                        for h in HORIZONS
                    },
                    "max_drawdown_pct": obs.max_drawdown_pct,
                    "last_date": obs.last_date,
                    "last_close": obs.last_close,
                    "days_since_event": obs.days_since_event,
                }
                conn.execute(
                    """
                    INSERT INTO research_track_events
                        (track_pk, event_type, source_type, source_ref, source_version,
                         available_at, observed_at, quality, limitation, summary,
                         payload_json, created_at)
                    VALUES (?, 'observe', 'stock_daily', ?, 'v1', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        obs.track_pk,
                        obs.code,
                        f"{obs.last_date}T00:00:00" if obs.last_date else None,
                        now,
                        obs.quality,
                        obs.limitation or None,
                        f"跨日观察 {obs.event_date} → {obs.last_date}",
                        json.dumps(payload, ensure_ascii=False),
                        now,
                    ),
                )
                # 只有成功观察才推进水位：缺数/无锚点不算「查过了」，允许补数后重跑
                if str(obs.quality) in SUCCESS_QUALITIES:
                    conn.execute(
                        "UPDATE research_tracks SET last_checked_at = ? WHERE id = ?",
                        (now, obs.track_pk),
                    )
            conn.commit()
        finally:
            conn.close()

    _write_report(out_root, as_of, report, observations)
    return report


def _write_report(
    out_root: Path,
    as_of: date,
    report: Dict[str, Any],
    observations: List[Any],
) -> None:
    out_dir = out_root / as_of.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    existing: Optional[Dict[str, Any]] = None
    json_path = out_dir / "observe.json"
    if json_path.is_file():
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
    previous_rows = list((existing or {}).get("observations") or [])
    current_rows = list(report.get("observations") or [])
    if previous_rows:
        # 同日可能分批跑（limit 小）：按 track_pk 合并，本批同 key 覆盖旧值，其余保留，
        # 不能整份覆盖掉前一批的结果
        merged_by_track = {row.get("track_pk"): row for row in previous_rows}
        for row in current_rows:
            merged_by_track[row.get("track_pk")] = row
        merged_rows = list(merged_by_track.values())
        report["observations"] = merged_rows
        # observed 保留「本轮实际观察数」，合并后的总量单列，避免重跑看起来又观察了一遍
        report["merged_total"] = len(merged_rows)
        report["note"] = f"同日合并：本批 {len(current_rows)} 条，累计 {len(merged_rows)} 条"
    if not current_rows and previous_rows:
        # 空跑仍要保留既有产物，但把合并后的说明写回去
        report["observations"] = previous_rows
        report["merged_total"] = len(previous_rows)
        report["note"] = "本轮全部为同日重复观察，保留既有产物"
    (out_dir / "observe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        f"# 跨日观察报告 {as_of.isoformat()}",
        "",
        f"- 候选（带 event_ref 的活跃案）：{report['candidates']}",
        f"- 本次观察：{report['observed']}",
        f"- 同日已观察跳过：{report['skipped_already_observed']}",
        f"- 质量分布：{report['by_quality']}",
        "",
        "| code | status | event_date | entry | ret5 | ret20 | max_dd | last | quality |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for obs in observations[:100]:
        # 兼容两种输入：Observation 对象（本轮回填）与 dict（--rebuild-report 投影）
        row = obs if isinstance(obs, dict) else obs.__dict__
        returns = row.get("returns_pct") or {}
        lines.append(
            "| {code} | {status} | {event} | {entry} | {ret5} | {ret20} | {dd} | {last} | {q} |".format(
                code=row.get("code"),
                status=row.get("status"),
                event=row.get("event_date") or "",
                entry=row.get("entry_date") or "",
                ret5=returns.get("ret5_pct"),
                ret20=returns.get("ret20_pct"),
                dd=row.get("max_drawdown_pct"),
                last=row.get("last_date") or "",
                q=row.get("quality"),
            )
        )
    (out_dir / "observe.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="持续研究案跨日观察（只追加事件）")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--as-of", default=date.today().isoformat())
    parser.add_argument("--limit", type=int, default=200, help="每日观察预算 N_check")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--rebuild-report",
        action="store_true",
        help="不重新计算，从 research_track_events 重建该日报告（报告被覆盖时用）",
    )
    args = parser.parse_args(argv)

    events_db = Path(
        os.environ.get("EARNINGS_EVENTS_DB", "data/earnings_events/events.db")
    ).expanduser()
    if not events_db.exists():
        events_db = None

    report = run(
        db_path=Path(args.db).expanduser(),
        as_of=date.fromisoformat(args.as_of),
        limit=max(1, args.limit),
        out_root=Path(args.out).expanduser(),
        dry_run=args.dry_run,
        events_db=events_db,
        rebuild_report=args.rebuild_report,
    )
    print(
        "[observe] as_of={as_of} candidates={candidates} observed={observed} skipped={skipped}".format(
            as_of=report["as_of"],
            candidates=report["candidates"],
            observed=report["observed"],
            skipped=report["skipped_already_observed"],
        )
    )
    print(f"[observe] quality={report['by_quality']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
