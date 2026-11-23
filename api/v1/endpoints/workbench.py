# -*- coding: utf-8 -*-
"""工作台只读 API（P2）：每日复盘首页、固定信息卡、方法区、K 线。

设计约束（见 `docs/个人策略文档/工作台实施规划-20261110.md`）：
- 只读；不提供写入接口，跟踪仍由 CLI/后处理脚本创建。
- 计算全部在服务层（`profile_card_service` / `shortline`），本层只装配与裁剪。
- 受限数据显式返回状态与原因，不用 0 或空数组掩盖。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parents[3]
METHODS_DIR = PROJECT_ROOT / "data" / "strategy_review" / "methods"
OBSERVE_DIR = PROJECT_ROOT / "data" / "strategy_review" / "observe"
RECEIPTS_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "receipts"
# §5.1 覆盖：这些步骤每轮都该有回执（缺了要显式说缺）
EXPECTED_STEPS = (
    "cache_sync",
    "coverage",
    "outcomes",
    "signal_regime",
    "methods",
    "observe_tracks",
    "review_sweep",
    "stats",
    "board",
    "home",
)
HOME_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "workbench"
HOME_MEMO_TTL = 300  # 进程内缓存秒数：同一 as_of 的首页在 5 分钟内不重算
HOME_DISK_TTL = 1800  # 磁盘缓存秒数：重启后仍能直接命中上次结果
_HOME_MEMO: Dict[str, Any] = {}


def _home_disk_path(review_date: str) -> Path:
    return HOME_CACHE_DIR / f"home_{review_date.replace('-', '')}.json"


def _home_cache_get(key: str, review_date: str, max_age: int) -> Optional[Dict[str, Any]]:
    memo = _HOME_MEMO.get(key)
    if memo and time.monotonic() - memo[1] <= HOME_MEMO_TTL:
        return {**memo[0], "cached": True, "cache_ttl_seconds": HOME_MEMO_TTL}
    path = _home_disk_path(review_date)
    if not path.is_file():
        return None
    if time.time() - path.stat().st_mtime > max_age:
        return None
    payload = _load_json(path)
    if not payload:
        return None
    _HOME_MEMO[key] = (payload, time.monotonic())
    return {**payload, "cached": True, "cache_ttl_seconds": max_age}


def _home_cache_put(key: str, review_date: str, payload: Dict[str, Any]) -> None:
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    _HOME_MEMO[key] = (payload, time.monotonic())
    try:
        HOME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _home_disk_path(review_date).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回
        logger.warning("工作台首页缓存写入失败: %s", exc)


def _latest_trade_date(as_of: Optional[str] = None) -> str:
    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        from sqlalchemy import text

        if as_of:
            value = session.execute(
                text("select max(date) from stock_daily where date <= :d"), {"d": as_of}
            ).scalar()
        else:
            value = session.execute(text("select max(date) from stock_daily")).scalar()
    if not value:
        raise HTTPException(status_code=404, detail="stock_daily 无数据")
    return str(value)[:10]


def _data_coverage(date_str: str) -> Dict[str, Any]:
    """某交易日的日线覆盖：当日 bar 数 / 近 30 日最大 bar 数。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select date, count(*) as n from stock_daily "
                "where date <= :d group by date order by date desc limit 30"
            ),
            {"d": date_str},
        ).fetchall()
    counts = {str(row[0])[:10]: int(row[1]) for row in rows}
    if not counts:
        return {"date": None, "bars": 0, "peak": 0, "ratio": 0.0}
    peak = max(counts.values())
    today = counts.get(date_str[:10], 0)
    min_rows = 4500
    gaps = [
        {"date": day, "rows": rows}
        for day, rows in sorted(counts.items())
        if rows < min_rows
    ]
    return {
        "date": date_str[:10],
        "bars": today,
        "peak": peak,
        "ratio": round(today / peak, 4) if peak else 0.0,
        "min_rows": min_rows,
        "gaps": gaps[-10:],
    }


def _complete_trade_date(as_of: str, *, min_ratio: float = 0.6) -> str:
    """返回最近一个日线基本齐全的交易日。

    当日盘中/同步未完成时（例如收盘后只写进来几百只），横截面指标与「今日涨幅」
    会大面积失真；此时回退到上一根齐全的日线，并把实际日期返回给前端展示。
    """
    coverage = _data_coverage(as_of)
    if not coverage["peak"] or coverage["ratio"] >= min_ratio:
        return as_of
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select date, count(*) as n from stock_daily where date < :d "
                "group by date order by date desc limit 30"
            ),
            {"d": as_of},
        ).fetchall()
    peak = max((int(r[1]) for r in rows), default=0)
    for row in rows:
        if peak and int(row[1]) >= peak * min_ratio:
            return str(row[0])[:10]
    return as_of


def _load_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _methods_index(as_of: str) -> Dict[str, Any]:
    for candidate in (METHODS_DIR / f"index_{as_of}.json", METHODS_DIR / "_index_latest.json"):
        data = _load_json(candidate)
        if data:
            return data
    return {
        "as_of": as_of,
        "methods": [],
        "intersections": [],
        "limitations": ["尚无方法产物：运行 scripts/run_shortline_methods.py"],
    }


def _overdue_counts() -> Dict[int, int]:
    """每个案已记的逾期次数（``research_track_events.event_type='overdue'``）。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select track_pk, count(*) from research_track_events "
                "where event_type = 'overdue' group by track_pk"
            )
        ).fetchall()
    return {int(row[0]): int(row[1]) for row in rows}


def _days_between(due: Optional[str], as_of: str) -> Optional[int]:
    if not due:
        return None
    try:
        return (date.fromisoformat(as_of) - date.fromisoformat(due)).days
    except ValueError:
        return None


def _todos(as_of: str, limit: int = 20, pinned_limit: int = 5) -> List[Dict[str, Any]]:
    """到期复核清单：逾期越久越靠前；已降频（quiescent）案只在其周查到期时出现，且限量置顶。"""
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    overdue_counts = _overdue_counts()
    pinned: List[Dict[str, Any]] = []
    normal: List[Dict[str, Any]] = []
    for track in service.repo.list_tracks(limit=2000):
        if track.status not in ("tracking", "pending", "quiescent"):
            continue
        due = track.next_review_at.date().isoformat() if track.next_review_at else None
        is_pinned = track.status == "quiescent"
        if due and due > as_of:
            continue
        item = {
            "type": "review_due",
            "track_id": track.track_id,
            "code": track.code,
            "hypothesis_key": track.hypothesis_key,
            "due": due,
            "status": track.status,
            "invalidation": track.invalidation,
            "overdue_days": _days_between(due, as_of),
            "overdue_count": overdue_counts.get(track.id, 0),
            "pinned": is_pinned,
        }
        (pinned if is_pinned else normal).append(item)

    pinned.sort(key=lambda item: (-(item["overdue_days"] or 0), item["code"]))
    normal.sort(key=lambda item: (-(item["overdue_days"] or 0), item["code"]))
    items = pinned[:pinned_limit] + normal
    return items[:limit]


def _receipt_summary(review_date: str) -> Dict[str, Any]:
    """§5.1 完成回执：本复盘日各步骤的状态、耗时与产物是否存在。"""
    day_dir = RECEIPTS_DIR / review_date.replace("-", "")
    rows: List[Dict[str, Any]] = []
    if day_dir.is_dir():
        for path in sorted(day_dir.glob("*.json")):
            payload = _load_json(path) or {}
            artifacts = payload.get("artifacts") or []
            rows.append(
                {
                    "step": payload.get("step") or path.stem,
                    "status": payload.get("status") or "unknown",
                    "exit_code": payload.get("exit_code"),
                    "duration_ms": payload.get("duration_ms"),
                    "finished_at": payload.get("finished_at"),
                    "artifacts_missing": [
                        ref.get("path") for ref in artifacts if not ref.get("exists", True)
                    ],
                    "artifacts_declared": payload.get("artifacts_declared"),
                    "blocked_by": payload.get("blocked_by") or [],
                }
            )
    present = {row["step"] for row in rows}
    return {
        "date": review_date,
        "steps": rows,
        "failed": [row for row in rows if row["status"] != "success"],
        "missing_steps": [step for step in EXPECTED_STEPS if step not in present],
        "has_receipts": bool(rows),
    }


def _method_reviews(as_of: str) -> Dict[str, Any]:
    """方法级复核（§6.2）：按方法注册表里预登记的 `review_due` 计到期数。

    没有 `review_due` 的方法单独列进 `unregistered`，不混进「0 个到期」。
    """
    try:
        from src.services.shortline import registry

        config = registry.load_config() or {}
    except Exception as exc:  # noqa: BLE001 - 配置不可读不应拖垮首页
        return {"total": 0, "overdue": 0, "oldest_due": None, "items": [], "unregistered": [], "reason": str(exc)[:120]}
    methods = [item for item in (config.get("methods") or []) if item.get("enabled", True)]
    due_items = []
    unregistered = []
    for item in methods:
        due = str(item.get("review_due") or "")[:10]
        if not due:
            unregistered.append(item.get("id"))
            continue
        if due <= as_of:
            due_items.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "due": due,
                    "owner": item.get("owner"),
                    "min_mature_samples": item.get("min_mature_samples"),
                }
            )
    return {
        "total": len(methods),
        "overdue": len(due_items),
        "oldest_due": min((item["due"] for item in due_items), default=None),
        "items": due_items,
        "unregistered": unregistered,
    }


def _overdue_summary(as_of: str) -> Dict[str, Any]:
    """到期未复核的聚合口径（§6.2 要求：报逾期案数与最老到期日）。

    方法级复核日目前没有登记入口，所以 `methods` 固定为 None 并在 note 里说明，
    不把「没登记」伪装成「0 个方法逾期」。
    """
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        row = session.execute(
            text(
                "select count(*), min(date(next_review_at)) from research_tracks "
                "where status in ('tracking', 'pending', 'quiescent') "
                "  and next_review_at is not null and date(next_review_at) <= :as_of"
            ),
            {"as_of": as_of},
        ).fetchone()
    cases = int(row[0] or 0) if row else 0
    oldest = str(row[1])[:10] if row and row[1] else None
    method_reviews = _method_reviews(as_of)
    return {
        "cases": cases,
        "oldest_due": oldest,
        "methods": method_reviews["overdue"],
        "method_detail": method_reviews,
        "note": (
            "方法级按 config/shortline_methods.json 的 review_due 计；未登记的方法单列 unregistered"
        )
        if method_reviews["unregistered"]
        else "方法级按 config/shortline_methods.json 的 review_due 计",
    }


def _external_comment_enabled() -> bool:
    import os

    return str(os.getenv("EXTERNAL_COMMENT_ENABLED", "false")).strip().lower() in {"1", "true", "yes", "on"}


def _external_comment(as_of: str, codes: List[str]) -> Dict[str, Any]:
    """千股千评关注度（只读缓存；开关关闭或没有快照时明确降级，不影响主流程）。"""
    if not _external_comment_enabled():
        return {
            "status": "disabled",
            "reason": "EXTERNAL_COMMENT_ENABLED=false（B3 外部能力默认关闭）",
            "by_code": {},
        }
    try:
        from data_provider.external_comment_adapter import attention_for

        return attention_for(codes, as_of)
    except Exception as exc:  # noqa: BLE001 - 外部能力失败不得影响首页
        return {
            "status": "unavailable",
            "reason": f"{type(exc).__name__}: {exc}"[:200],
            "by_code": {},
        }


def _quiescent_total() -> int:
    """已降频（周查）的案总数：不进待办，但在卡片上要能看见规模。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        value = session.execute(
            text("select count(*) from research_tracks where status = 'quiescent'")
        ).scalar()
    return int(value or 0)


def _obs_metric(obs: Dict[str, Any], key: str) -> Optional[float]:
    """取观察指标：优先扁平键，兼容早期只写 ``returns_pct`` 嵌套的产物。"""
    value = obs.get(key)
    if value is not None:
        return value
    returns = obs.get("returns_pct") or {}
    return returns.get(key)


def _is_changed(row: Dict[str, Any]) -> bool:
    """本轮相对上一轮是否真的动了（差值 0 视为没变，不算变化）。"""
    for key in ("delta_ret5_pct", "delta_ret20_pct"):
        value = row.get(key)
        if value is None:
            continue
        try:
            if abs(float(value)) > 1e-9:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _pct_delta(current: Any, previous: Any) -> Optional[float]:
    if current is None or previous is None:
        return None
    try:
        return round(float(current) - float(previous), 4)
    except (TypeError, ValueError):
        return None


def _observe_dates(upto: str) -> List[str]:
    """已产出 observe.json 的日期（升序，且不晚于当前复盘日）。"""
    if not OBSERVE_DIR.is_dir():
        return []
    dates = [
        child.name
        for child in OBSERVE_DIR.iterdir()
        if child.is_dir() and (child / "observe.json").is_file() and child.name <= upto
    ]
    return sorted(dates)


def _waiting_tracks(as_of: str, limit: int = 10) -> List[Dict[str, Any]]:
    """等待条件：还没到复核日的研究案（附失效条件，方便判断在等什么）。

    直接按 ``next_review_at`` 查询，避免 ``list_tracks(limit=...)`` 截断把最新建的案漏掉。
    """
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select track_id, code, hypothesis_key, date(next_review_at), event_ref, invalidation "
                "from research_tracks "
                "where status in ('tracking', 'pending') and next_review_at is not null "
                "  and date(next_review_at) > :as_of "
                "order by next_review_at asc limit :limit"
            ),
            {"as_of": as_of, "limit": max(1, limit)},
        ).fetchall()
    return [
        {
            "track_id": row[0],
            "code": row[1],
            "hypothesis_key": row[2],
            "due": str(row[3])[:10] if row[3] else None,
            "event_ref": row[4],
            "invalidation": row[5],
        }
        for row in rows
    ]


def _research_observe(as_of: str, limit: int = 20) -> Dict[str, Any]:
    """研究案跨日观察（``scripts/observe_research_tracks.py`` 的产物）。

    回答三件事：旧案这一轮变成什么样（ret/drawdown 及与上一轮的差）、
    哪些案已跑满 T+20（结果）、哪些案还在等条件（下次复核日 + 失效条件）。
    观察只覆盖带 ``event_ref`` 的案；行情缺口样本不出收益但保留记录。
    """
    dates = _observe_dates(as_of)
    if not dates:
        return {
            "status": "pending",
            "reason": "尚无跨日观察产物（运行 scripts/observe_research_tracks.py）",
            "as_of": None,
            "total": 0,
            "matured": 0,
            "changed": 0,
            "rows": [],
            "waiting": _waiting_tracks(as_of),
            "quiescent_total": _quiescent_total(),
            "overdue_summary": _overdue_summary(as_of),
            "external_comment": _external_comment(as_of, []),
            "limitation": "观察只覆盖带 event_ref 的研究案",
        }
    current = _load_json(OBSERVE_DIR / dates[-1] / "observe.json") or {}
    previous = (
        _load_json(OBSERVE_DIR / dates[-2] / "observe.json") if len(dates) > 1 else None
    )
    prev_index = {
        (obs.get("track_pk"), obs.get("event_ref")): obs
        for obs in ((previous or {}).get("observations") or [])
    }
    rows: List[Dict[str, Any]] = []
    for obs in current.get("observations") or []:
        prev = prev_index.get((obs.get("track_pk"), obs.get("event_ref"))) or {}
        rows.append(
            {
                "track_pk": obs.get("track_pk"),
                "code": obs.get("code"),
                "status": obs.get("status"),
                "event_date": obs.get("event_date"),
                "entry_date": obs.get("entry_date"),
                "quality": obs.get("quality"),
                "limitation": obs.get("limitation") or None,
                "pinned": obs.get("status") == "quiescent",
                "ret1_pct": _obs_metric(obs, "ret1_pct"),
                "ret5_pct": _obs_metric(obs, "ret5_pct"),
                "ret20_pct": _obs_metric(obs, "ret20_pct"),
                "max_drawdown_pct": obs.get("max_drawdown_pct"),
                "days_since_event": obs.get("days_since_event"),
                "last_date": obs.get("last_date"),
                "prev_as_of": (previous or {}).get("as_of") if prev else None,
                "prev_ret5_pct": _obs_metric(prev, "ret5_pct") if prev else None,
                "delta_ret5_pct": _pct_delta(
                    _obs_metric(obs, "ret5_pct"), _obs_metric(prev, "ret5_pct")
                ),
                "delta_ret20_pct": _pct_delta(
                    _obs_metric(obs, "ret20_pct"), _obs_metric(prev, "ret20_pct")
                ),
            }
        )
    # 先按事件日倒序，再把降频案稳定置顶（组内顺序不变）
    rows.sort(key=lambda row: (row.get("event_date") or "", row.get("code") or ""), reverse=True)
    rows.sort(key=lambda row: 0 if row.get("pinned") else 1)

    external = _external_comment(as_of, [str(row.get("code") or "") for row in rows])
    by_code = external.get("by_code") or {}
    for row in rows:
        extra = by_code.get(str(row.get("code") or "")) or {}
        # 只做参照：关注度补在行上，不参与任何判定
        row["attention"] = extra.get("attention")
        row["inst_participation"] = extra.get("inst_participation")
    return {
        "status": "ok" if rows else "limited",
        "as_of": current.get("as_of") or dates[-1],
        "previous_as_of": (previous or {}).get("as_of") if previous else None,
        "candidates": current.get("candidates"),
        "observed": current.get("observed"),
        "skipped_already_observed": current.get("skipped_already_observed"),
        "by_quality": current.get("by_quality") or {},
        "matured": sum(1 for row in rows if row.get("ret20_pct") is not None),
        "changed": sum(1 for row in rows if _is_changed(row)),
        "total": len(rows),
        "rows": rows[:limit],
        "waiting": _waiting_tracks(as_of),
        "quiescent_total": _quiescent_total(),
        "overdue_summary": _overdue_summary(as_of),
        "external_comment": external,
        "limitation": (
            "观察只覆盖带 event_ref 的研究案；event_date 优先公告日，无公告日时用报告期末"
            "（quality=partial）；缺历史行情不出收益（missing_price）"
        ),
    }


@router.get("/home")
def workbench_home(
    date_str: Optional[str] = Query(default=None, alias="date"),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """每日复盘首页：市场与板块、短线方法进度、长线变化、待办。

    结果进程内缓存 5 分钟、磁盘缓存 30 分钟；`refresh=true` 强制重算。
    """
    return _build_home(date_str, refresh=refresh)


def _build_home(date_str: Optional[str] = None, *, refresh: bool = False) -> Dict[str, Any]:
    review_date = _latest_trade_date(date_str)
    as_of = _complete_trade_date(review_date)
    key = f"{as_of}|{review_date}"
    if not refresh:
        cached = _home_cache_get(key, review_date, HOME_DISK_TTL)
        if cached:
            return cached

    index = _methods_index(as_of)
    review = _market_review(review_date)
    market = _market_snapshot(as_of, review)
    coverage = _data_coverage(review_date)
    staleness: List[str] = []
    for gap in (coverage.get("gaps") or []):
        staleness.append(
            f"{gap['date']} 日线仅 {gap['rows']} 行（完整阈值 {coverage['min_rows']}），"
            "相关回填/横截面可能失真，可运行 scripts/check_daily_coverage.py 定位"
        )
    if as_of != review_date:
        staleness.append(
            f"{review_date} 日线只同步到 {coverage['bars']}/{coverage['peak']} 只，"
            f"横截面与涨幅按 {as_of} 收盘计算；复盘（涨停/炸板）仍用 {review_date}。"
        )
    receipts = _receipt_summary(review_date)
    if not receipts["has_receipts"]:
        staleness.append(
            f"{review_date} 没有步骤回执（scripts/workbench_step_runner.py）；"
            "无法判断各步骤产物属于哪一轮，按未验证处理"
        )
    elif receipts["missing_steps"]:
        staleness.append(
            f"{review_date} 缺少步骤回执：{','.join(receipts['missing_steps'])}；"
            "这些步骤的产物无法证明属于本轮"
        )
    for row in receipts["failed"]:
        detail = f"，依赖未就绪：{','.join(row['blocked_by'])}" if row["blocked_by"] else ""
        missing = f"，缺产物 {row['artifacts_missing']}" if row["artifacts_missing"] else ""
        staleness.append(
            f"步骤 {row['step']} 状态={row['status']} exit={row['exit_code']}{detail}{missing}；"
            "对应产物可能不完整或非本轮结果"
        )
    payload = {
        "as_of": as_of,
        "review_as_of": review_date,
        "data_coverage": coverage,
        "market": market,
        "sections": {
            "market_review": review,
            "broken_followup": _broken_followup(review_date),
            "news": _market_news(review_date),
            "source_health": _source_health(review_date),
            "lhb": _lhb(review_date),
            "review_ledger": _review_ledger(review_date),
            "shortline": index.get("methods") or [],
            "longterm_changes": _longterm_changes(as_of),
            "research_observe": _research_observe(as_of),
            "receipts": receipts,
            "todos": _todos(as_of),
        },
        "intersections": index.get("intersections") or [],
        "limitations": (index.get("limitations") or []) + staleness,
    }
    _home_cache_put(key, review_date, payload)
    return {**payload, "cached": False, "cache_ttl_seconds": 0}


def _market_news(review_date: str, limit: int = 20) -> Dict[str, Any]:
    """当日财经快讯（``scripts/fetch_market_news.py`` 的产物），缺失时明确标 pending。"""
    try:
        from scripts.fetch_market_news import load_news
    except Exception as exc:  # noqa: BLE001 - 采集脚本缺失不应影响首页
        return {
            "status": "pending",
            "reason": f"快讯模块不可用：{type(exc).__name__}",
            "items": [],
        }
    payload = load_news(review_date)
    if not payload:
        return {
            "status": "pending",
            "reason": "当日快讯未抓取（运行 scripts/fetch_market_news.py）",
            "items": [],
        }
    items = list(payload.get("items") or [])[:limit]
    return {
        "status": payload.get("status") or ("ok" if items else "limited"),
        "generated_at": payload.get("generated_at"),
        "sources": payload.get("sources") or {},
        "failures": payload.get("failures") or [],
        "total": payload.get("total"),
        "items": items,
    }


def _source_health(review_date: str) -> Dict[str, Any]:
    """数据源体检结果（``scripts/probe_akshare_health.py`` 的产物）。"""
    try:
        from scripts.probe_akshare_health import load_health
    except Exception as exc:  # noqa: BLE001 - 探针缺失不影响首页
        return {"status": "pending", "reason": f"健康探针不可用：{type(exc).__name__}", "probes": []}
    payload = load_health(review_date)
    if not payload:
        return {
            "status": "pending",
            "reason": "当日未做数据源体检（运行 scripts/probe_akshare_health.py）",
            "probes": [],
        }
    summary = payload.get("summary") or {}
    return {
        "status": payload.get("status") or "ok",
        "generated_at": payload.get("generated_at"),
        "ok": summary.get("ok"),
        "total": summary.get("total"),
        "degraded": summary.get("degraded") or [],
        "core_down": summary.get("core_down") or [],
        "core_groups": summary.get("core_groups") or [],
        "probes": payload.get("probes") or [],
    }


def _lhb(review_date: str) -> Dict[str, Any]:
    """龙虎榜席位质量（观察层，读 ``lhb_seat_stats.py`` 产物）。"""
    try:
        from src.services.shortline.adapters.lhb_seat import load_stats
    except Exception as exc:  # noqa: BLE001 - 模块缺失不影响首页
        return {"status": "pending", "reason": f"LHB 模块不可用：{type(exc).__name__}", "today": []}
    payload = load_stats(review_date)
    if not payload:
        return {
            "status": "pending",
            "reason": "当日未做龙虎榜席位统计（运行 scripts/lhb_seat_stats.py）",
            "today": [],
        }
    return {
        "status": "ok",
        "generated_at": payload.get("generated_at"),
        "window": payload.get("window"),
        "coverage": payload.get("coverage") or {},
        "leaderboard": (payload.get("leaderboard") or [])[:10],
        "today": (payload.get("today") or [])[:20],
        "limitations": payload.get("limitations") or [],
    }


def _review_ledger(review_date: str, limit: int = 12) -> Dict[str, Any]:
    """复盘验证账本（观察档命中率 + 情绪分层），读 ``build_review_ledger.py`` 产物。"""
    ledger_dir = PROJECT_ROOT / "data" / "strategy_review" / "ledger"
    stamp = review_date.replace("-", "")
    path = ledger_dir / f"review_ledger_{stamp}.json"
    if not path.is_file():
        candidates = sorted(ledger_dir.glob("review_ledger_*.json"))
        if not candidates:
            return {
                "status": "pending",
                "reason": "还没有账本（运行 scripts/build_review_ledger.py）",
                "rows": [],
            }
        path = candidates[-1]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "pending", "reason": "账本读取失败", "rows": []}

    def _compact(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "label": row.get("label"),
            "bucket": row.get("bucket"),
            "n": row.get("n"),
            "matured": row.get("matured"),
            "ret1": (row.get("ret1") or {}).get("mean"),
            "ret3": (row.get("ret3") or {}).get("mean"),
            "ret3_win": (row.get("ret3") or {}).get("win"),
            "cold_ret3": (row.get("cold_ret3") or {}).get("mean"),
            "warm_ret3": (row.get("warm_ret3") or {}).get("mean"),
        }

    rows = payload.get("rows") or []
    replay = payload.get("replay_rows") or []
    return {
        "status": "ok",
        "as_of": payload.get("as_of"),
        "window": payload.get("window"),
        "coverage": payload.get("coverage") or {},
        "forward": [_compact(row) for row in rows[:limit]],
        "replay": [_compact(row) for row in replay[:limit]],
        "generated_from": path.name,
    }


def _market_snapshot(as_of: str, review: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """市场环境 + 全市场中位数 + 转折确认信号，供首页顶栏使用。

    turn_signal 用宽度与涨跌停结构投票，不把「指数站上 MA20」当触发条件
    （2026-11-19 曾出现指数涨、跌停 68 家的背离）。
    """
    from src.services.market_turn_signal import evaluate as evaluate_turn
    from src.services.shortline import base

    table = base.metrics(as_of)
    summary = (review or {}).get("summary") if isinstance(review, dict) else None
    prev_summary = _previous_review_summary(as_of) if summary else None
    if table.empty:
        turn = evaluate_turn(summary, {}, prev_summary)
        return {"status": "pending", "reason": "无行情", "as_of": as_of, "turn_signal": turn}
    median_ret20 = float(table["market_median_ret20"].iloc[0])
    above_ma20 = float((table["close"] >= table["ma20"]).mean())
    turn = evaluate_turn(
        summary,
        {"above_ma20_ratio": round(above_ma20, 4), "universe": int(len(table))},
        prev_summary,
    )
    return {
        "status": "ok",
        "as_of": as_of,
        "universe": int(len(table)),
        "median_ret20": round(median_ret20, 4),
        "above_ma20_ratio": round(above_ma20, 4),
        "evidence": f"全市场 20 日收益中位 {median_ret20 * 100:+.1f}%，站上 MA20 占比 {above_ma20 * 100:.0f}%",
        "turn_signal": turn,
    }


def _previous_review_summary(as_of: str) -> Optional[Dict[str, Any]]:
    """上一交易日的复盘 summary（取缓存目录里早于 as_of 的最近一份）。"""
    cache_dir = PROJECT_ROOT / "data" / "cache" / "market_review"
    if not cache_dir.is_dir():
        return None
    today_tag = as_of.replace("-", "")
    candidates = sorted(
        (path for path in cache_dir.glob("review_*.json") if path.stem.split("_")[-1] < today_tag),
        key=lambda path: path.stem.split("_")[-1],
        reverse=True,
    )
    for path in candidates:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        summary = payload.get("summary")
        if isinstance(summary, dict) and summary.get("limit_down") is not None:
            return summary
    return None


def _longterm_watchlist() -> List[str]:
    """长线关注池：config/workbench_longterm.json 的 watch_codes（可空）。"""
    path = PROJECT_ROOT / "config" / "workbench_longterm.json"
    if not path.is_file():
        return []
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [str(code).strip() for code in (config.get("watch_codes") or []) if str(code).strip()]


def _longterm_changes(as_of: str, limit: int = 20) -> Dict[str, Any]:
    """长线区：跟踪中的长线假设 + 关注池，逐票补业绩/机构/户数证据（只取已披露期）。"""
    from src.services.profile_card_service import build_profile_card
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    track_map: Dict[str, Dict[str, Any]] = {}
    for track in service.repo.list_tracks(limit=300):
        if track.status not in ("tracking", "pending") or track.horizon != "long":
            continue
        track_map[track.code] = {
            "code": track.code,
            "hypothesis_key": track.hypothesis_key,
            "hypothesis": track.hypothesis or "",
            "last_checked_at": track.last_checked_at.isoformat() if track.last_checked_at else None,
            "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
        }

    codes: List[str] = list(track_map)
    for code in _longterm_watchlist():
        if code not in codes:
            codes.append(code)
    if not codes:
        return {
            "status": "limited",
            "reason": "尚无长线跟踪记录；可在 config/workbench_longterm.json 配置 watch_codes 先看证据",
            "rows": [],
        }

    rows = []
    for code in codes[:limit]:
        base_row = track_map.get(code, {"code": code, "hypothesis_key": "", "hypothesis": ""})
        try:
            card = build_profile_card(code, as_of=as_of)
            sections = card.get("sections") or {}
        except Exception as exc:  # noqa: BLE001 - 单票失败不阻断长线区
            rows.append({**base_row, "evidence_status": "error", "evidence_reason": str(exc)[:120]})
            continue
        earnings = sections.get("earnings") or {}
        institution = sections.get("institution") or {}
        holders = sections.get("holders") or {}
        basis = sections.get("basic") or {}
        rows.append(
            {
                **base_row,
                "name": (basis.get("data") or {}).get("name"),
                "industry": (basis.get("data") or {}).get("industry"),
                "evidence_status": "ok",
                "earnings": {
                    "status": earnings.get("status"),
                    "report_period": earnings.get("report_period"),
                    "ann_date": earnings.get("ann_date"),
                    "revenue_yoy": (earnings.get("data") or {}).get("revenue_yoy"),
                    "profit_yoy": (earnings.get("data") or {}).get("profit_yoy"),
                    "roe": (earnings.get("data") or {}).get("roe"),
                    "reason": earnings.get("reason"),
                },
                "institution": {
                    "status": institution.get("status"),
                    "report_period": institution.get("report_period"),
                    "fund_count": (institution.get("data") or {}).get("fund_count"),
                    "inst_ratio": (institution.get("data") or {}).get("inst_ratio"),
                    "inst_chg_pct": (institution.get("data") or {}).get("inst_chg_pct"),
                    "reason": institution.get("reason"),
                },
                "holders": {
                    "status": holders.get("status"),
                    "holder_asof": holders.get("holder_asof"),
                    "drop_periods": (holders.get("data") or {}).get("drop_periods"),
                    "reason": holders.get("reason"),
                },
            }
        )
    return {
        "status": "ok",
        "count": len(rows),
        "rows": rows,
        "limitation": "业绩按已公告报告期、机构按已披露十大流通股东；权重变化不等于主动加减仓",
    }


def _broken_followup(
    as_of: str,
    *,
    days: int = 5,
    per_day: int = 8,
    refresh: bool = False,
) -> Dict[str, Any]:
    from src.services.broken_followup_service import build_broken_followup

    try:
        return build_broken_followup(as_of, days=days, per_day=per_day, refresh=refresh)
    except Exception as exc:  # noqa: BLE001 - 炸板跟踪失败不影响复盘
        logger.warning("炸板后跟踪生成失败 as_of=%s: %s", as_of, exc)
        return {
            "as_of": as_of,
            "days": days,
            "status": "missing",
            "reason": str(exc)[:200],
            "summary": {},
            "groups": [],
            "limitations": [],
        }


@router.get("/review")
def workbench_review(
    date_str: Optional[str] = Query(default=None, alias="date"),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """每日复盘：涨停/炸板/跌停池、连板梯队、板块涨停分布、情绪指标。"""
    as_of = _latest_trade_date(date_str)
    return _market_review(as_of, refresh=refresh)


@router.get("/broken-followup")
def workbench_broken_followup(
    date_str: Optional[str] = Query(default=None, alias="date"),
    days: int = Query(default=5, ge=2, le=20),
    per_day: int = Query(default=8, ge=3, le=30),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """炸板后跟踪：按炸板日分组，看炸板当天资金分档与之后 T+1/T+2/至今走势。"""
    as_of = _latest_trade_date(date_str)
    return _broken_followup(as_of, days=days, per_day=per_day, refresh=refresh)


def _market_review(as_of: str, *, refresh: bool = False) -> Dict[str, Any]:
    from src.services.market_review_service import build_market_review

    try:
        return build_market_review(as_of, refresh=refresh)
    except Exception as exc:  # noqa: BLE001 - 复盘失败不拖垮首页
        logger.warning("市场复盘生成失败 as_of=%s: %s", as_of, exc)
        return {"as_of": as_of, "status": "missing", "reason": str(exc)[:200], "summary": {}, "ladder": [],
                "limit_up": [], "broken": [], "industry_limit_up": [], "industry_broken": [], "sectors": [],
                "limitations": []}


@router.get("/methods")
def workbench_methods(date_str: Optional[str] = Query(default=None, alias="date")) -> Dict[str, Any]:
    as_of = _complete_trade_date(_latest_trade_date(date_str))
    return _methods_index(as_of)


@router.get("/method/{method_id}")
def workbench_method_detail(
    method_id: str,
    date_str: Optional[str] = Query(default=None, alias="date"),
) -> Dict[str, Any]:
    as_of = _complete_trade_date(_latest_trade_date(date_str))
    for candidate in (METHODS_DIR / method_id / f"{as_of}.json", METHODS_DIR / method_id / "_latest.json"):
        data = _load_json(candidate)
        if data:
            return data
    raise HTTPException(status_code=404, detail=f"方法 {method_id} 暂无 {as_of} 产物")


@router.get("/profile/{code}")
def workbench_profile(
    code: str,
    as_of: Optional[str] = Query(default=None, alias="as_of"),
) -> Dict[str, Any]:
    """固定信息卡 + 该股全部跟踪假设（长短线并列，不合并）。"""
    from src.services.profile_card_service import build_profile_card

    try:
        card = build_profile_card(code, as_of=as_of)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    tracks = []
    for track in service.repo.list_tracks(limit=1000):
        if track.code != str(code):
            continue
        events = service.repo.list_events(track.id)
        tracks.append(
            {
                "track_id": track.track_id,
                "hypothesis_key": track.hypothesis_key,
                "title": track.title,
                "status": track.status,
                "horizon": track.horizon,
                "business_layer": track.business_layer,
                "hypothesis": track.hypothesis or "",
                "invalidation": track.invalidation or "",
                "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
                "events": [
                    {
                        "event_type": event.event_type,
                        "source_type": event.source_type,
                        "summary": event.summary,
                        "observed_at": event.observed_at.isoformat() if event.observed_at else None,
                    }
                    for event in events[-10:]
                ],
            }
        )
    card["tracks"] = tracks
    return card


@router.get("/kline/{code}")
def workbench_kline(
    code: str,
    period: str = Query(default="daily", pattern="^(daily|weekly|monthly)$"),
    limit: int = Query(default=120, ge=10, le=600),
    as_of: Optional[str] = Query(default=None, alias="as_of"),
) -> Dict[str, Any]:
    """日/周/月 OHLC + 成交量。返回真实 OHLC，不接受“收盘折线冒充 K 线”。"""
    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    sql = "select date, open, high, low, close, volume from stock_daily where code = :code"
    params: Dict[str, Any] = {"code": str(code), "limit": limit}
    if as_of:
        sql += " and date <= :as_of"
        params["as_of"] = as_of
    sql += " order by date desc limit :limit"
    with db.session_scope() as session:
        from sqlalchemy import text

        rows = session.execute(text(sql), params).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail=f"无 {code} 行情")

    bars = [
        {
            "date": str(r[0])[:10],
            "open": float(r[1]) if r[1] is not None else None,
            "high": float(r[2]) if r[2] is not None else None,
            "low": float(r[3]) if r[3] is not None else None,
            "close": float(r[4]) if r[4] is not None else None,
            "volume": float(r[5]) if r[5] is not None else None,
        }
        for r in rows
    ][::-1]

    if period != "daily":
        bars = _resample(bars, period)
    return {
        "code": str(code),
        "period": period,
        "as_of": bars[-1]["date"] if bars else None,
        "adjusted": "qfq",
        "bars": bars,
        "limitation": "前复权口径；周/月线由日线聚合（开=首日开，收=末日收，高低为区间极值）",
    }


def _resample(bars: List[Dict[str, Any]], period: str) -> List[Dict[str, Any]]:
    def bucket(day: str) -> str:
        parsed = date.fromisoformat(day)
        if period == "monthly":
            return f"{parsed.year}-{parsed.month:02d}"
        iso_week = parsed.isocalendar()
        return f"{iso_week.year}-W{iso_week.week:02d}"

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for bar in bars:
        grouped.setdefault(bucket(bar["date"]), []).append(bar)
    out = []
    for key in sorted(grouped):
        chunk = grouped[key]
        out.append(
            {
                "date": key,
                "open": chunk[0]["open"],
                "high": max(b["high"] for b in chunk if b["high"] is not None),
                "low": min(b["low"] for b in chunk if b["low"] is not None),
                "close": chunk[-1]["close"],
                "volume": sum(b["volume"] or 0 for b in chunk),
            }
        )
    return out
