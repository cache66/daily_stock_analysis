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


def _load_bars(conn: sqlite3.Connection, code: str, start: str, limit: int = 40) -> List[Tuple[str, float]]:
    rows = conn.execute(
        """
        SELECT date, close FROM stock_daily
        WHERE code = ? AND date >= ? AND close IS NOT NULL
        ORDER BY date ASC LIMIT ?
        """,
        (code, start, limit),
    ).fetchall()
    bars: List[Tuple[str, float]] = []
    for row in rows:
        raw_date = str(row[0])[:10]
        try:
            bars.append((raw_date, float(row[1])))
        except (TypeError, ValueError):
            continue
    return bars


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
) -> Observation:
    announce_date, report_period, _kind = _parse_event_ref(event_ref)
    if not announce_date and announce_hint:
        announce_date = announce_hint
        limitation = f"公告日由事件库补齐（{announce_hint}）"
    else:
        limitation = "" if announce_date else "事件无当期公告日，锚点使用报告期末"
    anchor = _event_anchor_date(announce_date, report_period)
    quality = "complete" if announce_date else "partial"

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
            last_date=usable[-1][0],
            last_close=usable[-1][1],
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

    last_date, last_close = usable[-1]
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


def _already_observed(conn: sqlite3.Connection, track_pk: int, as_of: str) -> bool:
    rows = conn.execute(
        """
        SELECT payload_json FROM research_track_events
        WHERE track_pk = ? AND event_type = 'observe'
        ORDER BY id DESC LIMIT 20
        """,
        (track_pk,),
    ).fetchall()
    for (raw,) in rows:
        try:
            payload = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        if str(payload.get("as_of") or "") == as_of:
            return True
    return False


QUIESCENT_CHECK_DAYS = 7


def select_tracks(
    conn: sqlite3.Connection,
    *,
    limit: int,
    include_pending: bool = True,
    quiescent_before: Optional[str] = None,
) -> List[Tuple[int, str, str, str, str, Optional[str]]]:
    """选出要观察的案。

    ``tracking`` / ``pending`` 每轮都看；``quiescent``（逾期降频）只在
    ``last_checked_at`` 早于 ``quiescent_before`` 时才看，即周查。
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
    rows = conn.execute(
        f"""
        SELECT id, track_id, code, status, event_ref, next_review_at
        FROM research_tracks
        WHERE ({' OR '.join(clauses)})
          AND event_ref IS NOT NULL AND event_ref <> ''
        ORDER BY (status = 'quiescent'), (next_review_at IS NULL), next_review_at ASC,
                 (last_checked_at IS NULL), last_checked_at ASC, id ASC
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]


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
        tracks = select_tracks(
            conn,
            limit=limit,
            quiescent_before=(as_of - timedelta(days=QUIESCENT_CHECK_DAYS)).isoformat(),
        )
        observations: List[Observation] = []
        skipped = 0
        for pk, track_id, code, status, event_ref, _next_review in tracks:
            as_of_text = as_of.isoformat()
            if _already_observed(conn, pk, as_of_text):
                skipped += 1
                continue
            announce, report, kind = _parse_event_ref(event_ref)
            parts = event_ref.split(":")
            ref_code = parts[2] if len(parts) > 2 and parts[0] == "ev2" else ""
            hint = None
            if not announce and report:
                hint = _resolve_announce_hint(
                    events_db, code=ref_code or code, report_period=report, kind=kind
                )
            anchor = _event_anchor_date(announce or hint, report)
            bars = _load_bars(conn, code, anchor) if anchor else []
            obs = compute_observation(
                track_pk=pk,
                track_id=track_id,
                code=code,
                status=status,
                event_ref=event_ref,
                bars=bars,
                as_of=as_of,
                announce_hint=hint,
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
        "candidates": len(tracks),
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
    if not observations and existing and (existing.get("observations") or []):
        # 同日重跑/空跑不得把已有结果覆盖成空报告（事件仍在库里，可 --rebuild-report 还原）
        merged = dict(existing)
        merged["skipped_already_observed"] = report.get("skipped_already_observed", 0)
        merged["note"] = "本轮全部为同日重复观察，保留既有产物不覆盖"
        json_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        return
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
