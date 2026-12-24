# -*- coding: utf-8 -*-
"""工作台 API：每日复盘首页、固定信息卡、方法区、K 线。

设计约束（见 `docs/个人策略文档/实现/个人投研工作台重构方案.md`）：
- 读取聚合与显式写操作分离；案动作/撤销和快照刷新通过 POST，读请求不隐式建案。
- 计算全部在服务层（`profile_card_service` / `shortline`），本层只装配与裁剪。
- 受限数据显式返回状态与原因，不用 0 或空数组掩盖。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field

from src.services.broken_followup_service import (
    DEFAULT_LOOKBACK_DAYS as BROKEN_FOLLOWUP_DEFAULT_DAYS,
    DEFAULT_PER_DAY as BROKEN_FOLLOWUP_DEFAULT_PER_DAY,
)
from src.services.hot_board_service import DEFAULT_TOP as HOT_BOARD_DEFAULT_TOP

logger = logging.getLogger(__name__)

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parents[3]
METHODS_DIR = PROJECT_ROOT / "data" / "strategy_review" / "methods"
OBSERVE_DIR = PROJECT_ROOT / "data" / "strategy_review" / "observe"
TRIGGERS_DIR = PROJECT_ROOT / "data" / "cache" / "triggers"
RECEIPTS_DIR = PROJECT_ROOT / "data" / "cache" / "workbench" / "receipts"
# 策略矩阵（业绩强势 / 百日新高 / 趋势龙头）的每日产物：只读，不跑扫描
MATRIX_RUNS_DIR = PROJECT_ROOT / "data" / "manual_runs" / "personal_strategy_matrix"
# 长线假设分类（hypothesis_key 枚举）：建长线跟踪时按它校验与展示
LONGTERM_HYPOTHESES_FILE = PROJECT_ROOT / "config" / "longterm_hypotheses.json"
# §5.1 覆盖：这些步骤每轮都该有回执（缺了要显式说缺）
EXPECTED_STEPS = (
    "cache_sync",
    "coverage",
    "outcomes",
    "signal_regime",
    "methods",
    "observe_tracks",
    "review_sweep",
    "scan_triggers",
    "confirm_breakout",
    "stats",
    "board",
    # 不列 home：home 的回执在它生成首页载荷之后才写（自引用），
    # 会在夜间缓存里误报「缺少步骤回执：home」；home 失败仍会经 failed 上报。
)
HOME_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "workbench"
HOME_MEMO_TTL = 300  # 进程内缓存秒数：同一 as_of 的首页在 5 分钟内不重算
HOME_DISK_TTL = 1800  # 磁盘缓存秒数：在这个时间内直接当新鲜结果返回
# 过期后不阻塞请求：先把旧结果顶上去，后台重建。实测冷算 24s、热算 5.6s，
# 每 30 分钟让用户等一次是不合理的。
HOME_DISK_STALE_TTL = 24 * 3600
HOME_REBUILD_MIN_INTERVAL = 60  # 同一 key 60s 内只排一次后台重建，避免请求风暴
# 首页载荷结构或内嵌文案变了就 bump：老缓存结构不同（例如炸板跟踪从 sections 里拆走）
# 或内嵌说明文字已改写（例如转折灯 baseline），必须重算，不能直接返回旧文本
# 7：新增 sections.strategy_picks（策略矩阵精选）
# 8：⑦ 长线区补 disclosure / tracked / hypothesis_options（披露指纹判定「有没有新变化」）
# 9：⑦ 长线行补 status / branch（区分系统筛出的待确认与已确认跟踪）
# 10：单条跟踪复核身份 / revision，以及全量变化明细的独立裁剪
# 11：⑦披露缺数 / 回退显式待更新，区分本地未变与无新公告
# 12：⑦ 行级 track_id / revision 真正写入（同代码多条长线假设取主跟踪）
# 13：新增 sections.recent_breaks（近 N 日炸过板、今天涨停的交叉名单）
# 14：热榜与涨停共用主营/业绩/客户订单线索及本地重复出现记录
# 15：热榜读写共享自然日锚点，首页缓存区分最新回退与历史视图
# 16：最新视图按今天已采集的业务/业绩/个股新闻补线索，历史视图仍按复盘日截止
# 17：客户线索补正文同句、过滤异动公告模板否认，并保留原句
# 18：⑦ 长线区补启动痕迹，没有启动的业绩改善票隐藏（2026-12-02）
# 19：同日重要事件，复用实时快讯与晚间快照，不随最新新闻锚点漂移
# 20：重要事件补事实状态、盘前/交易/盘后时段、精确行业行情与首次留档
# 21：集团/上市关系分开、午休时段、严格行业匹配、坏数据隔离
# 22：重要事件只留重大门槛、补方向字段、当天归档兜底
# 23：重要事件补题材热点（个股快讯同题材聚合）
# 24：复盘短名单（仅夜间终版生成，页面重算只读同日同输入快照）
# 25：全量涨停/炸板、热榜解释覆盖率和可核对的催化时间线
# 26：弱市防守 · 逆势慢牛（业绩资格 + 防守指标 + 画像标签 + 历史状态）
# 27：⑦ 长线观察改为月度长线池（业绩+筹码+慢牛，老成员不因单日排名换股）
# 28：复盘账本改为当日百日新高快照（不再展示历史验证样本）
# 29：小涨连绵与弱市防守合并为一个列表（统一业绩分级，支持业绩优先排序）
# 30：个股快讯补采集股票事件（立案/被抓/订单/大单）、风险码表与 AI 解释
# 31：新增持续强板块跟踪（行业/概念 3/5/10/20 日窗口，多日持续性不按单日重排）
# 32：持续强板块代表股增强（近 3 日走弱过滤、热度/业绩标签、点击板块详情接口）
HOME_CACHE_SCHEMA = 32
_HOME_MEMO: Dict[str, Any] = {}
_HOME_REBUILD_LOCK = threading.Lock()
_HOME_REBUILD_AT: Dict[str, float] = {}


def _home_disk_path(review_date: str) -> Path:
    return HOME_CACHE_DIR / f"home_{review_date.replace('-', '')}.json"


def _is_bse_code(value: Any) -> bool:
    """北交所（4/8/920 开头）。用户口径：复盘页不显示、也不统计北交所。"""
    text = str(value or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    text = text.zfill(6)
    return text.startswith(("4", "8")) or text.startswith("920")


def _is_star_code(value: Any) -> bool:
    """科创板（688/689）。用户口径（2026-12-13）：每日复盘各模块都不展示。"""
    text = str(value or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    return text.zfill(6).startswith(("688", "689"))


def _is_hidden_board_code(value: Any) -> bool:
    return _is_bse_code(value) or _is_star_code(value)


def _drop_hidden_board_stocks(value: Any) -> Any:
    """递归剔除载荷里的北交所/科创板个股（列表元素带 code 就直接丢）。

    热的/强势票/聚焦池/策略矩阵观察/触发扫描这些分区的行都由各自的产物文件来，
    在这里统一过一遍，比逐个脚本改源头简单且不容易漏。
    """
    if isinstance(value, dict):
        return {key: _drop_hidden_board_stocks(item) for key, item in value.items()}
    if isinstance(value, list):
        kept = []
        for item in value:
            if isinstance(item, dict) and item.get("code") and _is_hidden_board_code(item["code"]):
                continue
            kept.append(_drop_hidden_board_stocks(item))
        return kept
    return value


LOW_PRICE_HIDE_YUAN = 2.0  # 2026-12-23 用户口径：展示时隐藏收盘价低于 2 元的股票


def _code_key(value: Any) -> str:
    text = str(value or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    return text.zfill(6) if text.isdigit() else text


def _low_price_codes(as_of: Any) -> set:
    """as_of 收盘价低于 2 元的代码集合；查询失败时返回空集（宁可不滤也不阻断首页）。"""
    day = str(as_of or "")[:10]
    if not day:
        return set()
    try:
        from src.storage import DatabaseManager
        from sqlalchemy import text

        db = DatabaseManager.get_instance()
        with db.session_scope() as session:
            rows = session.execute(
                text(
                    "select code from stock_daily "
                    "where date = :d and close is not null and close < :limit"
                ),
                {"d": day, "limit": LOW_PRICE_HIDE_YUAN},
            ).fetchall()
    except Exception:  # noqa: BLE001 - 低价过滤失败不拖垮工作台首页
        logger.warning("低价股查询失败 as_of=%s，本轮跳过过滤", day, exc_info=True)
        return set()
    return {_code_key(row[0]) for row in rows if str(row[0] or "").strip()}


def _drop_low_price_stocks(
    value: Any,
    low_codes: set,
    stats: Optional[Dict[str, int]] = None,
) -> Any:
    """递归隐藏展示载荷里的低价股行（不改原对象；热榜由调用方跳过）。

    匹配 ``code`` 单值的行，以及 ``codes`` 全部为低价股的市场快讯条目；
    只在浏览器展示层生效，后台快照、导出与统计不变。
    """
    if not low_codes:
        return value
    if isinstance(value, dict):
        return {key: _drop_low_price_stocks(item, low_codes, stats) for key, item in value.items()}
    if isinstance(value, list):
        kept: List[Any] = []
        for item in value:
            drop = False
            if isinstance(item, dict):
                code = _code_key(item.get("code")) if item.get("code") else ""
                if code and code in low_codes:
                    drop = True
                else:
                    codes = item.get("codes")
                    if isinstance(codes, list) and codes:
                        normalized = {_code_key(code) for code in codes if str(code or "").strip()}
                        drop = bool(normalized) and normalized <= low_codes
            if drop:
                if stats is not None:
                    stats["dropped"] = int(stats.get("dropped") or 0) + 1
                continue
            kept.append(_drop_low_price_stocks(item, low_codes, stats))
        return kept
    return value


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
    if (
        not payload
        or payload.get("schema") != HOME_CACHE_SCHEMA
        or payload.get("_cache_key") != key
    ):
        return None
    _HOME_MEMO[key] = (payload, time.monotonic())
    return {**payload, "cached": True, "cache_ttl_seconds": max_age}


def _home_cache_put(key: str, review_date: str, payload: Dict[str, Any]) -> None:
    payload["schema"] = HOME_CACHE_SCHEMA
    payload["_cache_key"] = key
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    _HOME_MEMO[key] = (payload, time.monotonic())
    try:
        HOME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _home_disk_path(review_date).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回
        logger.warning("工作台首页缓存写入失败: %s", exc)


CLIENT_HIDDEN_SECTIONS = frozenset({
    "defensive_moat",  # 2026-12-18 已并入 slow_climb；导出脚本直接读磁盘缓存
    "strategy_picks",  # 每日复盘隐藏；优先核查生成端仍使用
    "lhb",  # 龙虎榜只作证据，不单独出卡片
    "news",  # 首页改用 stock_news；市场快讯缓存仍保留在磁盘
})
CLIENT_TRIGGER_GROUPS = frozenset({
    "sharp_drop", "quick_pullback", "crash_stall", "flow_dip",
    "slide_stall", "stall", "breakout", "breakout_pending",
})


def _client_home_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """裁剪浏览器首页载荷：去掉前端不展示的整块，保留磁盘缓存/导出所需完整数据。

    展示口径（2026-12-23）：除热榜外，收盘价低于 2 元的股票从各名单隐藏；
    只在浏览器载荷生效，不写回磁盘缓存/导出，也不改扫描或策略快照。
    """
    sections = payload.get("sections")
    if not isinstance(sections, dict):
        return payload
    low_codes = _low_price_codes(payload.get("as_of") or payload.get("review_as_of"))
    stats: Dict[str, int] = {"dropped": 0}
    slim: Dict[str, Any] = {}
    for key, value in sections.items():
        if key in CLIENT_HIDDEN_SECTIONS:
            continue
        slim[key] = value if key == "hot_board" else _drop_low_price_stocks(value, low_codes, stats)
    trigger = sections.get("trigger_scan")
    if isinstance(trigger, dict) and isinstance(trigger.get("items"), dict):
        slim_trigger = dict(slim.get("trigger_scan") or {})
        old_items = trigger["items"]
        new_items = slim_trigger.get("items") if isinstance(slim_trigger.get("items"), dict) else {}
        counts = dict(slim_trigger.get("counts") or {})
        for name, old_rows in old_items.items():
            new_rows = new_items.get(name)
            if not isinstance(old_rows, list) or not isinstance(new_rows, list):
                continue
            removed = len(old_rows) - len(new_rows)
            if removed > 0 and isinstance(counts.get(name), (int, float)):
                counts[name] = max(0, counts[name] - removed)
        slim_trigger["counts"] = counts
        slim_trigger["items"] = {
            key: value for key, value in new_items.items() if key in CLIENT_TRIGGER_GROUPS
        }
        slim["trigger_scan"] = slim_trigger
    if stats["dropped"]:
        slow = sections.get("slow_climb")
        filtered_slow = slim.get("slow_climb")
        if isinstance(slow, dict) and isinstance(filtered_slow, dict):
            old_rows = slow.get("rows") or []
            rows = filtered_slow.get("rows") or []
            if isinstance(old_rows, list) and isinstance(rows, list) and len(rows) < len(old_rows):
                counts = dict(filtered_slow.get("counts") or slow.get("counts") or {})
                counts.update({
                    "total": len(rows),
                    "slow_climb": sum(1 for row in rows if row.get("is_slow_climb")),
                    "moat": sum(1 for row in rows if row.get("is_moat")),
                    "both": sum(1 for row in rows if row.get("is_slow_climb") and row.get("is_moat")),
                    "qualified": sum(1 for row in rows if (row.get("business") or {}).get("qualified")),
                    "grade_a": sum(1 for row in rows if row.get("grade") == "A"),
                    "grade_b": sum(1 for row in rows if row.get("grade") in ("B", "B?")),
                    "grade_c": sum(1 for row in rows if row.get("grade") == "C"),
                    "grade_d": sum(1 for row in rows if row.get("grade") == "D"),
                })
                slim["slow_climb"] = {**filtered_slow, "counts": counts}
        limitations = list(payload.get("limitations") or [])
        limitations.append(
            f"展示名单已隐藏收盘价低于 {LOW_PRICE_HIDE_YUAN:.0f} 元的股票"
            f"（{stats['dropped']} 条，热榜与市场统计保持原样）"
        )
        return {**payload, "sections": slim, "limitations": limitations}
    return {**payload, "sections": slim}


def _home_disk_fallback(review_date: str) -> Optional[Dict[str, Any]]:
    """自然日/热榜锚点变化导致缓存 key 不匹配时，先用同日旧载荷顶住首屏。"""
    path = _home_disk_path(review_date)
    if not path.is_file() or time.time() - path.stat().st_mtime > HOME_DISK_STALE_TTL:
        return None
    payload = _load_json(path)
    if not payload or payload.get("schema") != HOME_CACHE_SCHEMA:
        return None
    if payload.get("review_as_of") != review_date and payload.get("as_of") != review_date:
        return None
    return payload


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


def _has_review_artifacts(day: str) -> bool:
    """当天是否有复盘产物（回执或快讯）：判断「值不值得当默认视图」。"""
    compact = day.replace("-", "")
    if (RECEIPTS_DIR / compact).is_dir():
        return True
    return (PROJECT_ROOT / "data" / "cache" / "market_news" / f"news_{compact}.json").is_file()


def _fallback_review_date(day: str, max_back: int = 5) -> str:
    """默认视图用最近一个有产物的交易日。

    当天行情已经同步、但复盘步骤还没跑（新闻/龙虎榜/账本都是空的）时，
    停在「只有行情没有产物」的日期等于给一屏空卡片，所以往前找几天。
    """
    current = day
    for _ in range(max(1, max_back)):
        if _has_review_artifacts(current):
            return current
        moment = date.fromisoformat(current) - timedelta(days=1)
        previous = _latest_trade_date(moment.isoformat())
        if not previous or previous == current:
            break
        current = previous
    return day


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
    """每个样本**本轮**已记的逾期次数（复核之后重新计数，与 ``mark_overdue`` 同口径）。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select e.track_pk, count(*) from research_track_events e "
                "where e.event_type = 'overdue' and e.created_at is not null "
                "  and e.created_at > coalesce(("
                "        select max(r.created_at) from research_track_events r "
                "        where r.track_pk = e.track_pk and r.event_type = 'review' and r.created_at is not null"
                "      ), '1970-01-01')"
                "group by e.track_pk"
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


# 案的状态取名下最活跃样本：越靠前越活跃
_CASE_STATUS_PRIORITY = ("tracking", "pending", "quiescent", "closed", "invalid")


def _as_datetime(value: Any) -> Optional[datetime]:
    """原始 SQL 取回的时间列可能是字符串，统一成 datetime（解析不了按无时间处理）。"""
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _aggregate_cases(
    as_of: str, rows: List[Any], overdue_counts: Dict[int, int]
) -> List[Dict[str, Any]]:
    """把样本按「一只股票一案」聚合（§8.6：跟踪对象就是股票）。

    状态取名下最活跃样本，复核日取最早未到期（全部过期则取最晚一个），
    逾期次数按名下样本的 overdue 事件求和。`research_cases` 只作身份，缺失也不影响。
    """
    groups: Dict[tuple, List[Any]] = {}
    for row in rows:
        groups.setdefault((row[2] or "cn", row[3]), []).append(row)

    cases: List[Dict[str, Any]] = []
    for (market, code), items in groups.items():
        statuses = [item[5] for item in items]
        status = next((name for name in _CASE_STATUS_PRIORITY if name in statuses), "closed")
        # 复核日只取名下**仍在跟踪**的样本：已关闭/失效样本的旧日期不能把案拖成逾期
        active_dues = [
            _as_datetime(item[6])
            for item in items
            if item[5] in ("tracking", "pending", "quiescent") and item[6]
        ]
        active_dues = [moment for moment in active_dues if moment]
        due_at = min(active_dues) if active_dues else None
        due = due_at.date().isoformat() if due_at else None

        def _checked_at(item: Any) -> float:
            moment = _as_datetime(item[7])
            return moment.timestamp() if moment else 0.0

        active = [item for item in items if item[5] in ("pending", "tracking", "quiescent")]
        latest = max(active or items, key=lambda item: (_checked_at(item), item[0]))
        try:
            from src.services.stock_name_index import name_of

            stock_name = name_of(code)
        except Exception:  # noqa: BLE001 - 名称缺失不影响统计
            stock_name = ""
        cases.append(
            {
                "case_id": next((item[9] for item in items if item[9]), None),
                "market": market,
                "code": code,
                "name": stock_name,
                "samples": len(items),
                # 保留一股一行；没有 case 的每个假设仍有独立、可操作的身份。
                "review_tracks": [
                    {
                        "track_id": item[1], "hypothesis_key": item[8],
                        "status": item[5], "revision": item[10],
                    }
                    for item in active if item[9] is None
                ],
                "track_id": latest[1],
                "hypothesis_key": latest[8],
                "invalidation": latest[4],
                "status": status,
                "due": due,
                "overdue_days": _days_between(due, as_of),
                "overdue_count": sum(overdue_counts.get(item[0], 0) for item in items),
            }
        )
    return cases


def _case_snapshot(as_of: str) -> List[Dict[str, Any]]:
    """一次取全量样本再聚合，避免 ``list_tracks(limit=...)`` 把最新建的案截断。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select id, track_id, market, code, invalidation, status, next_review_at, "
                "       last_checked_at, hypothesis_key, case_id, revision from research_tracks"
            )
        ).fetchall()
    return _aggregate_cases(as_of, rows, _overdue_counts())


def _todos(
    as_of: str, limit: int = 20, pinned_limit: int = 5, cases: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    """到期复核清单（按案）：逾期越久越靠前；已降频案只在其周查到期时出现，且限量置顶。"""
    pinned: List[Dict[str, Any]] = []
    normal: List[Dict[str, Any]] = []
    for case in cases if cases is not None else _case_snapshot(as_of):
        if case["status"] not in ("tracking", "pending", "quiescent"):
            continue
        due = case["due"]
        if due and due > as_of:
            continue
        is_pinned = case["status"] == "quiescent"
        item = dict(case)
        item.update(
            {
                "type": "review_due",
                "pinned": is_pinned,
                # pending = 发现后还没确认要不要跟，列表里要说清楚，不能标成逾期
                "pending_decision": case["status"] == "pending",
            }
        )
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


def _overdue_summary(
    as_of: str, cases: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """到期未复核的聚合口径（§6.2 要求：报逾期案数与最老到期日）。

    按案统计（一只股票一案），不把同股多日样本重复计数；方法级按注册表 ``review_due``，
    未登记的方法单列 ``unregistered``，不把「没登记」伪装成「0 个方法逾期」。
    """
    snapshot = cases if cases is not None else _case_snapshot(as_of)
    # 逾期只算「已承诺在跟」的案：pending 是发现后还没确认要不要跟的存量，单列不混进逾期
    overdue = [
        case
        for case in snapshot
        if case["status"] in ("tracking", "quiescent")
        and case["due"]
        and case["due"] <= as_of
    ]
    pending_due = [
        case
        for case in snapshot
        if case["status"] == "pending" and case["due"] and case["due"] <= as_of
    ]
    case_count = len(overdue)
    oldest = min((case["due"] for case in overdue), default=None)
    method_reviews = _method_reviews(as_of)
    return {
        "cases": case_count,
        "oldest_due": oldest,
        "pending_due": len(pending_due),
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


def _quiescent_total(cases: Optional[List[Dict[str, Any]]] = None) -> int:
    """已降频（周查）的案总数：不进待办，但在卡片上要能看见规模。

    按案统计：一只股票一案，同股多条降到 quiescent 的样本只算一次。
    """
    snapshot = cases if cases is not None else _case_snapshot(date.today().isoformat())
    return sum(1 for case in snapshot if case["status"] == "quiescent")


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


def _waiting_tracks(
    as_of: str, limit: int = 10, cases: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    """等待条件：还没到复核日的研究案（附失效条件，方便判断在等什么）。

    按案聚合（一只股票一案），避免同股多条样本在列表里重复占位。
    """
    snapshot = cases if cases is not None else _case_snapshot(as_of)
    waiting = [
        case
        for case in snapshot
        if case["status"] in ("tracking", "pending") and case["due"] and case["due"] > as_of
    ]
    waiting.sort(key=lambda case: (case["due"], case["code"]))
    return waiting[: max(1, limit)]


def _research_observe(as_of: str, limit: int = 20) -> Dict[str, Any]:
    """研究案跨日观察（``scripts/observe_research_tracks.py`` 的产物）。

    回答三件事：旧案这一轮变成什么样（ret/drawdown 及与上一轮的差）、
    哪些案已跑满 T+20（结果）、哪些案还在等条件（下次复核日 + 失效条件）。
    观察只覆盖带 ``event_ref`` 的案；行情缺口样本不出收益但保留记录。
    """
    dates = _observe_dates(as_of)
    cases = _case_snapshot(as_of)
    if not dates:
        return {
            "status": "pending",
            "reason": "尚无跨日观察产物（运行 scripts/observe_research_tracks.py）",
            "as_of": None,
            "total": 0,
            "matured": 0,
            "changed": 0,
            "changed_rows": [],
            "rows": [],
            "waiting": _waiting_tracks(as_of, cases=cases),
            "quiescent_total": _quiescent_total(cases),
            "overdue_summary": _overdue_summary(as_of, cases=cases),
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

    try:
        from src.services.stock_name_index import attach_names

        attach_names(rows)
    except Exception:  # noqa: BLE001 - 名称缺失不影响观察卡
        pass

    external = _external_comment(as_of, [str(row.get("code") or "") for row in rows])
    by_code = external.get("by_code") or {}
    for row in rows:
        extra = by_code.get(str(row.get("code") or "")) or {}
        # 只做参照：关注度补在行上，不参与任何判定
        row["attention"] = extra.get("attention")
        row["inst_participation"] = extra.get("inst_participation")
    changed_rows = [row for row in rows if _is_changed(row)]
    return {
        "status": "ok" if rows else "limited",
        "as_of": current.get("as_of") or dates[-1],
        "previous_as_of": (previous or {}).get("as_of") if previous else None,
        "candidates": current.get("candidates"),
        "observed": current.get("observed"),
        "skipped_already_observed": current.get("skipped_already_observed"),
        "by_quality": current.get("by_quality") or {},
        "matured": sum(1 for row in rows if row.get("ret20_pct") is not None),
        "changed": len(changed_rows),
        "changed_rows": changed_rows[:limit],
        "total": len(rows),
        "rows": rows[:limit],
        "waiting": _waiting_tracks(as_of, cases=cases),
        "quiescent_total": _quiescent_total(cases),
        "overdue_summary": _overdue_summary(as_of, cases=cases),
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


@router.get("/sector-persistence/detail")
def workbench_sector_persistence_detail(
    kind: str = Query(..., pattern="^(industry|concept)$"),
    name: str = Query(..., min_length=1, max_length=80),
    as_of: Optional[str] = Query(default=None, alias="as_of"),
) -> Dict[str, Any]:
    """持续强板块详情：点击板块查看更多代表股、30 日前复权日 K 与业绩/热度标签。"""
    from src.services.sector_persistence_service import build_sector_detail

    try:
        return build_sector_detail(kind, name, as_of)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _invalidate_home_cache() -> None:
    """动作改动了案状态：清掉进程内与磁盘缓存，下次请求重新计算。"""
    _HOME_MEMO.clear()
    try:
        for path in HOME_CACHE_DIR.glob("home_*.json"):
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _case_tracks(case_id: int, *, include_inactive: bool = False) -> List[Any]:
    """默认只取活跃样本；撤销时包含已结束记录，以便恢复关闭动作。"""
    from src.storage import DatabaseManager
    from sqlalchemy import text

    db = DatabaseManager.get_instance()
    with db.session_scope() as session:
        rows = session.execute(
            text(
                "select track_id from research_tracks "
                "where case_id = :case_id "
                + ("" if include_inactive else "and status in ('pending', 'tracking', 'quiescent') ")
                + "order by id"
            ),
            {"case_id": int(case_id)},
        ).fetchall()
    return [str(row[0]) for row in rows]


CASE_ACTIONS = {"track": "continue", "close": "close", "snooze": "extend", "quiescent": "quiescent"}


@router.post("/cases/{case_id}/action")
def case_action(case_id: int, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """对「案」执行人工动作：确认跟 / 关闭 / 延后 / 降频。

    一次动作对名下所有仍在跟踪的样本生效，返回 ``action_id`` 供撤销使用。
    """
    import uuid

    from src.services.research_tracking_service import ResearchTrackingService

    action = str(payload.get("action") or "").strip()
    if action not in CASE_ACTIONS:
        raise HTTPException(status_code=400, detail=f"action 必须是 {sorted(CASE_ACTIONS)}")
    days = int(payload.get("days") or 7)
    note = str(payload.get("note") or "").strip()
    if action == "close" and not note:
        note = "首页人工关闭"
    track_ids = _case_tracks(case_id)
    if not track_ids:
        raise HTTPException(status_code=404, detail="该案没有可处置的跟踪样本")

    action_id = uuid.uuid4().hex[:12]
    next_review = datetime.combine(date.today() + timedelta(days=max(1, days)), datetime.min.time())
    service = ResearchTrackingService()
    applied: List[str] = []
    failures: List[str] = []
    for track_id in track_ids:
        try:
            service.record_review(
                track_id,
                decision=CASE_ACTIONS[action],
                note=note,
                next_review_at=next_review,
                action_id=action_id,
            )
            applied.append(track_id)
        except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批
            failures.append(f"{track_id}: {type(exc).__name__}")
    _invalidate_home_cache()
    return {
        "ok": bool(applied),
        "case_id": case_id,
        "action": action,
        "action_id": action_id,
        "applied": len(applied),
        "failures": failures,
        "next_review_at": next_review.date().isoformat(),
    }


@router.post("/cases/{case_id}/undo")
def case_undo(case_id: int, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """撤销一次人工动作（按 action_id 找回改动前状态）。"""
    from src.services.research_tracking_service import ResearchTrackingService

    action_id = str(payload.get("action_id") or "").strip()
    if not action_id:
        raise HTTPException(status_code=400, detail="缺 action_id")
    track_ids = _case_tracks(case_id, include_inactive=True)
    service = ResearchTrackingService()
    reverted: List[str] = []
    for track_id in track_ids:
        try:
            if service.revert_action(track_id, action_id) is not None:
                reverted.append(track_id)
        except Exception:  # noqa: BLE001 - 撤销失败保留原状，不抛给前端
            continue
    _invalidate_home_cache()
    return {"ok": bool(reverted), "case_id": case_id, "action_id": action_id, "reverted": len(reverted)}


DEFAULT_REVIEW_DAYS = 7


class TrackReviewRequest(BaseModel):
    decision: Literal["continue", "extend", "close", "quiescent"]
    expected_revision: int = Field(ge=1)
    days: Optional[int] = Field(default=None, ge=1, le=365)
    note: str = Field(default="", max_length=1000)


class TrackUndoRequest(BaseModel):
    action_id: str = Field(min_length=1, max_length=64)
    expected_revision: int = Field(ge=1)


class DefensiveMoatAiRequest(BaseModel):
    date: Optional[str] = None
    codes: Optional[List[str]] = Field(default=None, max_length=20)
    force: bool = False


@router.post("/tracks/{track_id}/review")
def review_track(track_id: str, payload: TrackReviewRequest) -> Dict[str, Any]:
    """只复核指定假设，不依赖 case，也不影响同股的其它跟踪。"""
    import uuid

    from src.services.research_tracking_service import ResearchTrackingService, TrackRevisionConflict

    service = ResearchTrackingService()
    track = service.repo.get_by_track_id(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="找不到这条跟踪")
    if track.status not in {"pending", "tracking", "quiescent"}:
        raise HTTPException(status_code=409, detail="这条跟踪已结束，请刷新后查看")
    note = payload.note.strip()
    if payload.decision == "close" and not note:
        raise HTTPException(status_code=400, detail="停止跟踪需要填写原因")
    days = payload.days or (
        _longterm_review_days() if track.horizon == "long" else DEFAULT_REVIEW_DAYS
    )
    base = date.today()
    if payload.decision == "extend" and track.next_review_at:
        base = max(base, track.next_review_at.date())
    next_review = datetime.combine(base + timedelta(days=days), datetime.min.time())
    action_id = uuid.uuid4().hex[:12]
    try:
        updated = service.record_review(
            track_id, decision=payload.decision, note=note,
            next_review_at=next_review, expected_revision=payload.expected_revision,
            action_id=action_id,
        )
    except TrackRevisionConflict as exc:
        raise HTTPException(status_code=409, detail="跟踪已更新，请刷新后再操作") from exc
    _invalidate_home_cache()
    return {
        "ok": True, "track_id": track_id, "action_id": action_id,
        "status": updated.status, "revision": updated.revision,
        "next_review_at": updated.next_review_at.isoformat() if updated.next_review_at else None,
    }


@router.post("/tracks/{track_id}/undo")
def undo_track_review(track_id: str, payload: TrackUndoRequest) -> Dict[str, Any]:
    """撤销刚才的单条复核；版本变化后不能覆盖更新的决定或证据。"""
    from src.services.research_tracking_service import ResearchTrackingService, TrackRevisionConflict

    service = ResearchTrackingService()
    if service.repo.get_by_track_id(track_id) is None:
        raise HTTPException(status_code=404, detail="找不到这条跟踪")
    try:
        restored = service.revert_action(
            track_id, payload.action_id, expected_revision=payload.expected_revision
        )
    except TrackRevisionConflict as exc:
        raise HTTPException(status_code=409, detail="跟踪已更新，不能撤销旧动作，请刷新后查看") from exc
    if restored is None:
        raise HTTPException(status_code=404, detail="找不到可撤销的动作")
    _invalidate_home_cache()
    return {"ok": True, "track_id": track_id, "revision": restored.revision}


def _schedule_home_rebuild(date_str: Optional[str]) -> bool:
    """后台重算首页缓存（stale-while-revalidate）；同一 key 每分钟最多排一次。

    冷算实测约 24s（全市场横截面 + 5 张单票卡），热算约 5.6s。缓存过期时先把旧结果
    返回，再在后台刷新，用户就不会每 30 分钟等一次。
    """
    cache_key = date_str or "__latest__"
    now = time.monotonic()
    with _HOME_REBUILD_LOCK:
        if now - _HOME_REBUILD_AT.get(cache_key, 0.0) < HOME_REBUILD_MIN_INTERVAL:
            return False
        _HOME_REBUILD_AT[cache_key] = now

    def worker() -> None:
        try:
            started = time.monotonic()
            _build_home_payload(date_str)
            logger.info("首页后台重算完成 date=%s（%.1fs）", date_str or "latest", time.monotonic() - started)
        except Exception as exc:  # noqa: BLE001 - 后台失败只记日志，旧缓存继续服务
            logger.warning("首页后台重算失败 date=%s: %s", date_str or "latest", exc)

    threading.Thread(target=worker, daemon=True, name="workbench-home-rebuild").start()
    return True


def _home_review_date(date_str: Optional[str]) -> tuple[str, Optional[str]]:
    """缓存查找与后台组合共用复盘回退规则；不改变热榜的请求日期语义。"""
    review_date = _latest_trade_date(date_str)
    fallback_note = None
    if date_str is None:
        resolved = _fallback_review_date(review_date)
        if resolved != review_date:
            fallback_note = (
                f"{review_date} 行情已同步但复盘产物还没生成，默认按最近一个有产物的交易日 {resolved} 展示；"
                f"要看 {review_date} 可在日期框里手动选"
            )
            review_date = resolved
    return review_date, fallback_note


def _build_home(date_str: Optional[str] = None, *, refresh: bool = False) -> Dict[str, Any]:
    """首页入口：**只读缓存，永不在请求里冷算**。

    四种情况：
    1. 缓存新鲜 → 直接返回（实测 0.02s）；
    2. 缓存过期但存在 → 先返回上一轮，后台重算；
    3. 缓存 key 因自然日/热榜锚点变化不匹配但同日磁盘缓存还在 → 先返回旧载荷
       （stale + rebuilding），后台重算，前端继续轮询；
    4. 压根没有缓存（新日期第一次打开）→ 排一个后台重算，立刻返回 ``pending``，
       前端每 3 秒自动重试一次。

    为什么不自算：冷算实测 15s（全市场日线 + 横截面），夜间链路又在抢 CPU，
    一旦同时在算就会顶穿前端超时，看起来像「页面挂了」。页面只负责看，不负责算。
    """
    review_date, _ = _home_review_date(date_str)
    hot_anchor = _hot_board_anchor(date_str)
    key = f"{_complete_trade_date(review_date)}|{review_date}|{hot_anchor}"
    if not refresh:
        cached = _home_cache_get(key, review_date, HOME_DISK_TTL)
        if cached:
            return _client_home_payload(cached)
        stale = _home_cache_get(key, review_date, HOME_DISK_STALE_TTL)
        if stale:
            scheduled = _schedule_home_rebuild(date_str)
            return _client_home_payload({
                **stale,
                "cached": True,
                "stale": True,
                "rebuilding": scheduled,
                "stale_reason": "首页缓存已过期，正在后台重算；下面先显示上一轮结果，几秒后刷新即为最新",
            })
        fallback = _home_disk_fallback(review_date)
        if fallback:
            _schedule_home_rebuild(date_str)
            return _client_home_payload({
                **fallback,
                "cached": True,
                "stale": True,
                "rebuilding": True,
                "stale_reason": "已先显示上一份首页缓存（自然日或热榜口径可能不是今天），后台正在重算，完成后会自动刷新",
            })

    scheduled = _schedule_home_rebuild(date_str)
    return {
        "pending": True,
        "rebuilding": scheduled,
        "review_as_of": review_date,
        "as_of": review_date,
        "generated_at": None,
        "stale_reason": (
            f"{review_date} 的复盘正在生成（约 20 秒），生成好页面会自动刷新，不用手动点"
            if scheduled
            else f"{review_date} 的复盘正在生成中，稍等几秒会自动刷新"
        ),
        "market": {},
        "sections": {},
        "intersections": [],
        "limitations": [],
    }


def _is_latest_view(date_str: Optional[str]) -> bool:
    """最新视图（含显式选最新交易日）允许使用今天已采集的资料；更早日期按截止日。"""
    return _latest_trade_date(date_str) >= _latest_trade_date()


def _defensive_moat(as_of: str, *, persist: bool) -> Dict[str, Any]:
    """弱市防守分区：只读本地行情/财报/分红缓存，不在页面请求里联网。"""
    from src.services.defensive_moat_service import build_section

    try:
        return build_section(as_of, persist=persist)
    except Exception as exc:  # noqa: BLE001 - 单个分区失败不阻断首页
        logger.warning("弱市防守分区计算失败 as_of=%s: %s", as_of, exc, exc_info=True)
        return {
            "status": "error",
            "as_of": as_of,
            "reason": f"弱市防守计算失败：{str(exc)[:160]}",
            "stale": False,
            "first_run": False,
            "prev_as_of": None,
            "market": {},
            "counts": {},
            "funnel": [],
            "rows": [],
            "watch_rows": [],
            "pending_rows": [],
            "limitations": [],
            "ai": {"status": "idle", "eligible": 0, "covered": 0},
        }


def _build_home_payload(
    date_str: Optional[str] = None, *, refresh_companies: bool = False, ai_shortlist: bool = False,
) -> Dict[str, Any]:
    review_date, fallback_note = _home_review_date(date_str)
    as_of = _complete_trade_date(review_date)
    hot_anchor = _hot_board_anchor(date_str)
    key = f"{as_of}|{review_date}|{hot_anchor}"

    index = _methods_index(as_of)
    review = _market_review(review_date)
    market = _market_snapshot(as_of, review)
    coverage = _data_coverage(review_date)
    staleness: List[str] = []
    if fallback_note:
        staleness.append(fallback_note)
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
    payload_todos = _todos(as_of)
    payload_observe = _research_observe(as_of)
    payload_scan = _trigger_scan(as_of)
    # 热榜 / 涨停名单：个股快讯拿它们判断「这条新闻的票有没有热度、今天是不是涨停」
    # 用户口径（2026-11-28）：「行情要交易日，热板等新闻啥的，可以显示当天的」。
    # 热榜快照允许按自然日（周六也有热度排名），行情证据才回落到上一交易日。
    today = date.today().isoformat()
    latest_trade = _latest_trade_date()
    news_anchor = today if review_date >= latest_trade else review_date
    hot_board_payload = _hot_board(hot_anchor, latest_trade=latest_trade)
    hot_codes = _hot_codes(review, hot_board_payload)
    from src.services.market_event_service import build_market_events

    stock_news_section = _stock_news(
        news_anchor,
        _watch_codes(payload_todos, payload_observe, payload_scan),
        hot_codes=hot_codes,
    )
    _attach_stock_events(stock_news_section, review_date)
    _merge_market_items_into_events(stock_news_section, review_date)
    if ai_shortlist:
        _preheat_stock_event_ai(stock_news_section, review_date)
    defensive_moat_section = _defensive_moat(as_of, persist=_is_latest_view(date_str))
    payload = {
        "schema": HOME_CACHE_SCHEMA,
        "as_of": as_of,
        "review_as_of": review_date,
        "today": today,
        "today_is_trading": latest_trade == today,
        "data_coverage": coverage,
        "market": market,
        "sections": {
            "market_review": review,
            "important_events": build_market_events(
                review_date, review=review,
                watch_codes=_watch_codes(payload_todos, payload_observe, payload_scan),
                persist=_is_latest_view(date_str),
            ),
            "hot_board": hot_board_payload,
            "strategy_picks": _strategy_picks(review_date),
            "defensive_moat": defensive_moat_section,
            "slow_climb": _slow_climb_merged(as_of, payload_scan, defensive_moat_section),
            "strong_watch": _strong_watch(review_date),
            "sector_persistence": _sector_persistence(review_date),
            "focus_pool": _focus_pool(review_date),
            "broken_followup_brief": _broken_followup_brief(review_date),
            "news": _market_news(news_anchor),
            "stock_news": stock_news_section,
            "source_health": _source_health(review_date),
            "lhb": _lhb(review_date),
            "hundred_day_high": _hundred_day_high(review_date),
            # 炸板→再涨停的交叉：今天涨停里有哪些票近 N 日炸过板
            "recent_breaks": _recent_breaks(as_of),
            "shortline": index.get("methods") or [],
            "longterm_pool": _longterm_pool(as_of),
            "research_observe": payload_observe,
            "trigger_scan": payload_scan,
            "receipts": receipts,
            "todos": payload_todos,
        },
        "intersections": index.get("intersections") or [],
        "limitations": (index.get("limitations") or []) + staleness,
    }
    # 统一口径：复盘页不显示北交所和科创板（涨停/炸板/跌停家数已由 market_review_service
    # 在建池时剔除，这里负责热榜/聚焦池/强势票/策略矩阵观察/触发扫描等由各自产物文件来的行）。
    payload["sections"] = _drop_hidden_board_stocks(payload["sections"])
    from src.services.hot_board_service import reason_coverage
    from src.services.review_shortlist_service import build_review_shortlist
    from src.services.stock_discovery_service import attach_company_clues, refresh_company_sources
    from src.services.stock_catalyst_service import build_stock_catalysts

    # 按过滤后的两榜统计，不能把北交所行算进页面的 AI 覆盖率。
    board = payload["sections"]["hot_board"]
    board.update(reason_coverage(board))
    # 首页新增批量补资料仅夜间 CLI 显式开启；API 后台组合仍只读本地缓存。
    if refresh_companies and review_date == today:
        payload["limitations"].extend(refresh_company_sources(payload["sections"]))
    elif refresh_companies:
        payload["limitations"].append("公司资料：复盘日非今天，仅使用本地缓存，未联网回填")
    # 最新视图允许用到今天已采集的资料（并在行内标注采集日）；历史视图仍按复盘日截止。
    attach_company_clues(
        payload["sections"],
        business_as_of=today if _is_latest_view(date_str) else None,
    )
    payload["sections"]["stock_catalysts"] = build_stock_catalysts(
        review_date, payload["sections"], HOME_CACHE_DIR, refresh=refresh_companies, generate=ai_shortlist,
    )
    _attach_positive_catalysts(payload["sections"]["stock_catalysts"], stock_news_section)
    from src.services.stock_event_service import annotate_risk_flags

    annotate_risk_flags(payload["sections"], stock_news_section.get("risk_codes") or {})
    payload["sections"]["review_shortlist"] = build_review_shortlist(
        review_date, payload["sections"], HOME_CACHE_DIR, generate=ai_shortlist,
    )

    _home_cache_put(key, review_date, payload)
    return {**payload, "cached": False, "cache_ttl_seconds": 0}


def _trigger_scan(as_of: str, limit: int = 100) -> Dict[str, Any]:
    """每日全量触发扫描（``scripts/scan_triggers.py`` 的产物）。

    只读快照：没有当日快照时退到最近一份并标 ``stale``，不把旧信号当今日信号。
    这里只展示「今天有哪几只值得看」，建案与否由人决定。
    """
    path = TRIGGERS_DIR / f"scan_{as_of.replace('-', '')}.json"
    stale = False
    if not path.is_file():
        # 只回退到「不晚于请求日」的最近快照：历史页面绝不能读到未来结果
        compact = as_of.replace("-", "")
        candidates = sorted(
            item
            for item in TRIGGERS_DIR.glob("scan_*.json")
            if item.stem.replace("scan_", "") <= compact
        )
        if not candidates:
            return {
                "status": "pending",
                "reason": "尚无触发扫描快照（运行 scripts/scan_triggers.py --write）",
                "counts": {},
                "items": {},
            }
        path = candidates[-1]
        stale = True
    payload = _load_json(path) or {}
    if not payload:
        return {
            "status": "pending",
            "reason": f"扫描快照不可读：{path.name}",
            "counts": {},
            "items": {},
        }
    items = {name: (rows or [])[:limit] for name, rows in (payload.get("items") or {}).items()}
    limitations = list(payload.get("limitations") or [])
    if "crash_stall" not in (payload.get("counts") or {}):
        # 旧快照（2026-11-23 前的 60 日回撤口径）没有两类新超跌，明确说明而不是显示 0
        limitations.append("这份快照是旧口径（近 60 日回撤）生成的，没有「急涨急跌止跌 / 深跌跌不动」两类")
    return {
        "status": "ok",
        "as_of": payload.get("as_of"),
        "origin": payload.get("origin") or "live",
        "stale": stale,
        "scanned": payload.get("scanned"),
        "stale_skipped": payload.get("stale"),
        "severe_line_pct": payload.get("severe_line_pct"),
        "counts": payload.get("counts") or {},
        "extreme_counts": payload.get("extreme_counts") or {},
        "market_cap_as_of": payload.get("market_cap_as_of"),
        "items": items,
        "confirm": _breakout_confirm(as_of),
        "limitations": limitations,
    }


def _slow_climb_merged(
    as_of: str,
    trigger_scan: Dict[str, Any],
    defensive_moat: Dict[str, Any],
) -> Dict[str, Any]:
    """小涨连绵 + 弱市防守合并视图：统一业绩分级，有业绩的排前面。"""
    empty = {
        "status": "pending",
        "as_of": as_of,
        "reason": "尚无小涨连绵或弱市防守数据",
        "stale": False,
        "market": {},
        "counts": {},
        "rows": [],
        "limitations": [],
    }
    if not isinstance(trigger_scan, dict) or not isinstance(defensive_moat, dict):
        return empty
    scan_as_of = str(trigger_scan.get("as_of") or as_of)[:10]
    slow_items = [
        item
        for item in ((trigger_scan.get("items") or {}).get("slow_climb") or [])
        if isinstance(item, dict) and item.get("code") and not _is_hidden_board_code(item.get("code"))
    ]
    moat_rows = [
        row
        for row in (defensive_moat.get("rows") or [])
        if isinstance(row, dict) and row.get("code") and not _is_hidden_board_code(row.get("code"))
    ]
    if not slow_items and not moat_rows:
        reason = trigger_scan.get("reason") or empty["reason"]
        return {**empty, "reason": reason, "status": trigger_scan.get("status") or "pending"}

    moat_by_code = {str(row["code"]).zfill(6): row for row in moat_rows}
    slow_codes = [str(item["code"]).zfill(6) for item in slow_items]
    missing_codes = [code for code in dict.fromkeys(slow_codes) if code not in moat_by_code]
    evaluated: Dict[str, Dict[str, Any]] = {}
    limitations: List[str] = []
    if missing_codes:
        try:
            from src.services.defensive_moat_service import evaluate_codes

            evaluated = evaluate_codes(scan_as_of, missing_codes)
        except Exception as exc:  # noqa: BLE001 - 单只业绩补算失败不阻断合并列表
            logger.warning("小涨连绵业绩补算失败 as_of=%s: %s", scan_as_of, exc, exc_info=True)
            limitations.append("小涨连绵的业绩/防守指标补算失败，业绩未通过按数据不足展示")
        if not evaluated and missing_codes:
            limitations.append("部分小涨连绵股票缺少本地日线或财报，业绩未通过按数据不足展示")

    rows_by_code: Dict[str, Dict[str, Any]] = {}
    for item in slow_items:
        code = str(item["code"]).zfill(6)
        if code in rows_by_code:
            continue
        moat_row = moat_by_code.get(code)
        base = moat_row or evaluated.get(code) or {}
        name = base.get("name") or item.get("name") or code
        industry = base.get("industry") or ""
        business = base.get("business") or {
            "qualified": False,
            "hard_ok": False,
            "growth_ok": False,
            "growth_reasons": [],
            "reasons": ["本地业绩数据不足"],
        }
        financial = base.get("financial") or {}
        price = base.get("price") or {}
        slow_payload = {
            key: item.get(key)
            for key in (
                "chg20_pct", "up_day_ratio", "median_abs_ret", "max_pullback_pct",
                "recovery_days", "ma10", "ma20", "from_high_pct", "phase", "stage",
                "nmc_yi", "vol_ratio20_60", "lhb_days", "lhb_net_wan", "lhb_inst_wan",
                "lhb_north_wan", "lhb_seat", "lhb_seat_short", "lhb_seat_days",
                "lhb_seat_net_wan", "lhb_retail_days", "market_ret20_pct",
                "market_weak", "why", "move", "spark", "spark_bars",
            )
            if item.get(key) is not None
        }
        slow_payload["slow_grade"] = item.get("grade")
        rows_by_code[code] = {
            "code": code,
            "name": name,
            "industry": industry,
            "close": base.get("close") if base.get("close") is not None else item.get("close"),
            "sources": ["slow_climb"] + (["moat"] if moat_row else []),
            "is_slow_climb": True,
            "is_moat": bool(moat_row),
            "moat_main": bool(moat_row.get("is_main")) if moat_row else False,
            "moat_status": moat_row.get("status") if moat_row else None,
            "moat_streak": moat_row.get("streak") if moat_row else None,
            "grade": base.get("grade") or "D",
            "grade_label": base.get("grade_label") or "数据不足",
            "grade_tone": base.get("grade_tone") or "muted",
            "business": business,
            "financial": financial,
            "price": price,
            "structure": base.get("structure") or {},
            "labels": base.get("labels") or [],
            "dimensions": base.get("dimensions") or [],
            "multi_dimension": bool(base.get("multi_dimension")),
            "ai_text": moat_row.get("ai_text") if moat_row else None,
            "ai_generated_at": moat_row.get("ai_generated_at") if moat_row else None,
            "reason": base.get("reason") or "",
            "slow": slow_payload,
        }

    for moat_row in moat_rows:
        code = str(moat_row["code"]).zfill(6)
        if code in rows_by_code:
            continue
        copied = dict(moat_row)
        copied.update(
            {
                "code": code,
                "sources": ["moat"],
                "is_slow_climb": False,
                "is_moat": True,
                "moat_main": bool(moat_row.get("is_main")),
                "moat_status": moat_row.get("status") or "",
                "moat_streak": moat_row.get("streak") or 0,
                "slow": None,
            }
        )
        rows_by_code[code] = copied

    rows = list(rows_by_code.values())

    def sort_key(row: Dict[str, Any]) -> tuple:
        business = row.get("business") or {}
        financial = row.get("financial") or {}
        slow = row.get("slow") or {}
        profit_yoy = financial.get("net_profit_yoy_pct")
        return (
            0 if business.get("qualified") else 1,
            {"A": 0, "B": 1, "B?": 1.5, "C": 2}.get(row.get("grade"), 3),
            1 if row.get("moat_status") in ("趋势转弱", "资格失效") else 0,
            -(profit_yoy if isinstance(profit_yoy, (int, float)) else -9999.0),
            -(slow.get("chg20_pct") if isinstance(slow.get("chg20_pct"), (int, float)) else -9999.0),
            str(row.get("code") or ""),
        )

    rows.sort(key=sort_key)
    slow_code_set = {str(item["code"]).zfill(6) for item in slow_items}
    moat_code_set = {str(row["code"]).zfill(6) for row in moat_rows}
    counts = {
        "total": len(rows),
        "slow_climb": len(slow_code_set),
        "moat": len(moat_code_set),
        "both": len(slow_code_set & moat_code_set),
        "qualified": sum(1 for row in rows if (row.get("business") or {}).get("qualified")),
        "grade_a": sum(1 for row in rows if row.get("grade") == "A"),
        "grade_b": sum(1 for row in rows if row.get("grade") in ("B", "B?")),
        "grade_c": sum(1 for row in rows if row.get("grade") == "C"),
        "grade_d": sum(1 for row in rows if row.get("grade") == "D"),
    }
    if not any(r.get("is_slow_climb") for r in rows):
        limitations.append("当日触发扫描没有小涨连绵结果，当前仅展示弱市防守名单")
    return {
        "status": "ok",
        "as_of": scan_as_of,
        "stale": bool(trigger_scan.get("stale")),
        "market": defensive_moat.get("market") or {},
        "counts": counts,
        "rows": rows,
        "limitations": limitations,
    }


def _breakout_confirm(as_of: str, limit: int = 5) -> Dict[str, Any]:
    """走强待确认的次日复核（``scripts/confirm_breakout.py --write`` 的产物）。

    没有当日快照就明确说没有，不把前一天的结论当今天。
    """
    path = TRIGGERS_DIR / f"confirm_{as_of.replace('-', '')}.json"
    payload = _load_json(path) or {}
    if not payload:
        return {"status": "pending", "reason": "当日未做走强确认（运行 scripts/confirm_breakout.py --write）"}
    confirmed = [dict(item) for item in payload.get("items") or [] if item.get("status") == "confirmed"]
    from src.services.stock_name_index import attach_names

    attach_names(confirmed)
    return {
        "status": payload.get("status") or "ok",
        "as_of": payload.get("as_of"),
        "prev_scan_date": payload.get("prev_scan_date"),
        "candidates": payload.get("candidates"),
        "counts": payload.get("counts") or {},
        "confirmed": confirmed[:limit],
        "limitations": payload.get("limitations") or [],
    }


def _market_news(news_date: str, limit: int = 60) -> Dict[str, Any]:
    """当日财经快讯（``scripts/fetch_market_news.py`` 的产物），读层打标 + 过滤噪音。

    采集器存全量；这里按政策/行业/资金面/公司经营排序，回购增持、人事、会晤等默认不展示，
    并把「过滤掉多少」明确说出来，避免看起来像少抓了。

    快讯是「当天」数据（周六也可能有新消息），所以按自然日读；当日尚未抓取时
    回退到最近一份，并把实际日期写在 ``as_of``，不把旧快讯当今天。
    """
    try:
        from scripts.fetch_market_news import load_news
    except Exception as exc:  # noqa: BLE001 - 采集脚本缺失不应影响首页
        return {
            "status": "pending",
            "reason": f"快讯模块不可用：{type(exc).__name__}",
            "items": [],
        }
    payload = load_news(news_date, fallback_latest=True)
    if not payload:
        return {
            "status": "pending",
            "reason": "当日快讯未抓取（运行 scripts/fetch_market_news.py）",
            "items": [],
        }
    raw_items = list(payload.get("items") or [])
    try:
        from src.services.news_quality import rank, summarize

        by_category = summarize(raw_items)
        items = rank(raw_items)[:limit]
    except Exception as exc:  # noqa: BLE001 - 打标失败退回原始顺序
        by_category = {}
        items = raw_items[:limit]
        payload = {**payload, "quality_error": f"{type(exc).__name__}: {exc}"[:120]}
    return {
        "status": payload.get("status") or ("ok" if items else "limited"),
        "as_of": payload.get("as_of") or news_date,
        "generated_at": payload.get("generated_at"),
        "sources": payload.get("sources") or {},
        "failures": payload.get("failures") or [],
        "total": payload.get("total"),
        "raw_total": len(raw_items),
        "shown": len(items),
        "by_category": by_category,
        "noise_dropped": by_category.get("noise", 0),
        "quality_error": payload.get("quality_error"),
        "items": items,
    }


_BULLISH_WORDS = (
    "中标", "签约", "签署", "订单", "获批", "批准", "预增", "扭亏", "增持", "回购",
    "涨价", "提价", "量产", "投产", "专利", "突破", "合作", "授权", "中标金额", "净利润增长",
)
_BEARISH_WORDS = (
    "立案", "处罚", "警示函", "预亏", "亏损", "停产", "减持", "违规", "诉讼", "冻结",
    "终止", "下修", "商誉减值", "退市", "被调查", "失效", "解除一致行动",
    # 2026-12-21 与个股事件判定对齐：行政处罚/风险警示/虚假记载等；
    # 「停牌」本身不算（停牌筹划重组常见），用「停牌核查」这类风险语境
    "风险警示", "行政处罚", "停牌核查", "虚假记载", "财务造假", "留置", "被抓",
    "逮捕", "刑拘", "监管函", "问询函", "关注函", "重大违法", "强制退市",
)
# 否认/清零语义：标题里的「订单」「技术」等利好词可能是「无在手订单」「不涉及」
# 「未开展」的宾语，必须先判利空，不能把辟谣读成利好。
_DENIAL_WORDS = (
    "澄清", "不实", "否认", "辟谣",
    "无在手订单", "无订单", "暂无订单", "未中标",
    "无技术储备", "无相关技术", "不涉及", "未涉及", "未开展", "未参与",
    "无相关业务", "无实质", "无相关", "暂无相关", "没有相关",
)
# 标题里的否认常被拆开写：「没有“抗量子密码”等领域的在手订单」。
# 用正则覆盖「否定词 + 0~30 字 + 利好宾语」，避免只匹配连续短语漏掉。
_DENIAL_RE = re.compile(
    r"(澄清|不实|否认|辟谣|不涉及|未涉及|未开展|未参与)"
    r"|(没有|并无|无|暂无|尚无|未|并未)[^。；，]{0,30}"
    r"(在手订单|订单|技术储备|相关技术|相关业务|营业收入|利润|相关收入|相关产品|业务)"
)

# 个股事件词：命中说明这条消息「挂在公司身上」，有交易价值（业绩/订单/股东/监管）
# 风险解除类标题（与 stock_event_service.RISK_RESOLVED_RE 同义）：撤销其他风险
# 警示、摘帽、解除处罚/留置/冻结等属于利好，不能被「风险警示」词误判成利空。
_NEWS_RESOLVED_RE = re.compile(
    r"解除.{0,8}(?:冻结|保全|留置|调查|立案|处罚|罚款|监管|警示函|问询函|关注函|诉讼|仲裁|纠纷|失信|风险警示|执行|限制|裁决)|"
    r"(?:冻结|保全|留置|调查|立案|处罚|罚款|监管|警示函|问询函|关注函|诉讼|仲裁|纠纷|失信|风险警示|执行|限制|裁决).{0,12}"
    r"(?:已?解除|解冻|撤销|结案|撤诉|履行完毕|达成(?:和解|调解))|"
    r"(?:纠纷|诉讼|仲裁|案件).{0,16}(?:结案|调解|和解|撤诉|终结)|"
    r"撤销(?:其他)?风险警示|撤销ST|摘帽"
)

_STOCK_EVENT_WORDS = (
    "中标", "签约", "签署", "合同", "订单", "获批", "批准", "预增", "预减", "扭亏",
    "增持", "减持", "回购", "定增", "增发", "配股", "并购", "收购", "重组", "股权激励",
    "解禁", "分红", "派息", "业绩", "净利", "营收", "营业收入", "毛利率", "扭亏为盈",
    "立案", "处罚", "警示函", "问询", "监管函", "停牌", "复牌", "诉讼", "冻结", "质押",
    "商誉", "计提", "投产", "量产", "专利", "注册证", "获批上市", "临床试验",
    "涨价", "提价", "扩产", "战略合作", "独家", "拟出售", "拟收购", "实控人", "控股股东",
    "终止", "合并", "股权转让", "要约收购", "分拆", "引入战投", "承诺", "问询函",
    # 2026-12-21：行政处罚事先告知书/其他风险警示（ST 风险）也属于公司事件
    "风险警示", "行政处罚", "虚假记载", "财务造假",
)

# 行业/盘面泛新闻词：这些只是行情播报或行业稿，被提到一次不等于我的票有事发生
_NOISE_NEWS_WORDS = (
    "ETF", "指数调整", "样本", "净流入", "净流出", "克价", "油价", "汇率", "金价",
    "两市", "沪指", "深成指", "创业板指", "科创板", "板块", "收盘", "开盘", "盘中",
    "午后", "盘前", "早盘", "午盘", "成交额", "涨停潮", "港股", "美股", "期货",
    "主力资金", "北向", "公募", "私募", "券商观点", "机构调研",
    "金饰", "金店", "饰品", "零售价", "集体上涨", "集体下跌", "概念股",
    "大宗商品", "铜价", "概念板块", "港股通", "融资余额",
)

# 媒体/平台名称：这些公司的名字经常出现在快讯里只是因为它们是发布方或数据
# 提供方（例如同花顺、东方财富），不能当成「我的票有事发生」。
_MEDIA_NAME_CODES = {
    "300033": "同花顺",  # 同花顺：快讯来源常写「同花顺数据显示」
}


def _hot_codes(review: Any, board: Any) -> List[str]:
    """热榜两榜和涨停池的代码：用于个股快讯判断「这条提到的是不是热票」。"""
    review = review or {}
    board = board or {}
    codes = [
        str(row.get("code"))
        for row in (board.get("rows") or []) + (board.get("up_rows") or [])
        if row.get("code")
    ]
    codes += [str(row.get("code")) for row in (review.get("limit_up") or []) if row.get("code")]
    codes += [
        str(code) for code, row in (review.get("pool_index") or {}).items()
        if isinstance(row, dict) and row.get("kind") == "limit_up"
    ]
    return list(dict.fromkeys(codes))


def _watch_codes(todos: Any, observe: Any, scan: Any, limit: int = 400) -> List[str]:
    """首页当前「我在跟的票」：待办 + 观察/在等 + 触发清单（用来筛个股快讯）。"""
    codes: List[str] = []

    def push(code: Any) -> None:
        text = str(code or "").strip()
        if text and text not in codes:
            codes.append(text)

    for row in (todos or []):
        push(row.get("code"))
    for key in ("rows", "waiting"):
        for row in ((observe or {}).get(key) or []):
            push(row.get("code"))
    for items in ((scan or {}).get("items") or {}).values():
        for item in items or []:
            push(item.get("code"))
    return codes[:limit]


def _news_polarity(title: str) -> str:
    """利好 / 利空 / 中性（只看标题，给个股快讯分类，不做买卖结论）。

    2026-12-21：与个股事件判定对齐，先识别「撤销其他风险警示/摘帽/风险解除」
    这类利好，避免被词表里的「风险警示」误判成利空。
    """
    if _NEWS_RESOLVED_RE.search(title):
        # 与个股事件一致：否认/辟谣/澄清里的「解除」是风险澄清（中性），不是利好
        if any(word in title for word in ("澄清", "不实", "否认", "辟谣")):
            return "中性"
        return "利好"
    denial = next((word for word in _DENIAL_WORDS if word in title), None)
    if denial or _DENIAL_RE.search(title):
        return "利空"
    bull = next((word for word in _BULLISH_WORDS if word in title), None)
    bear = next((word for word in _BEARISH_WORDS if word in title), None)
    if bull and not bear:
        return "利好"
    if bear and not bull:
        return "利空"
    if bear and bull:
        return "多空混杂"
    return "中性"


def _stock_news(
    review_date: str,
    codes: Sequence[str],
    hot_codes: Optional[Sequence[str]] = None,
    limit: int = 40,
) -> Dict[str, Any]:
    """个股快讯：只留「挂在公司身上」或「有热度」的条目，边角行业新闻直接隐藏。

    用户口径（2026-11-28）：「金饰克价涨到 1092 元」「昨日 ETF 资金整体净流入」
    这种边角新闻不要看；快讯价值来自**个股事件**（业绩/订单/股东/监管/回购）
    或**有热度**（东财人气榜/飙升榜、当日涨停），否则随便哪条行业稿提到我的票
    都会混进来，展示就失去了意义。

    分级规则（顺序很重要）：

    1. ``个股事件``：标题命中事件词（中标/回购/业绩/减持/立案…）→ 展示；
    2. ``热度票``：标题里的票在今日热榜或涨停名单里 → 展示（讨论有热度）；
    3. ``行业盘面``：只命中 ETF/指数调整/净流入/克价/收盘 这类盘面词 → 隐藏；
    4. ``泛提及``：其余只是被行业稿提到一次的 → 隐藏。

    隐藏条目不直接丢掉，放进 ``hidden`` 供页面折叠查看，避免「悄悄没数据」。
    """
    if not codes:
        return {"status": "no_watchlist", "reason": "当前没有在跟的票，个股快讯为空", "items": []}
    try:
        from scripts.fetch_market_news import load_news

        from src.services.stock_name_index import name_of
    except Exception as exc:  # noqa: BLE001 - 模块缺失不影响首页
        return {"status": "pending", "reason": f"快讯模块不可用：{type(exc).__name__}", "items": []}

    hot_set = {str(code) for code in (hot_codes or [])}
    # 快讯是「现在」的消息，复盘日可能是上一个交易日：当日文件没有就退到最近一份
    payload = load_news(review_date, fallback_latest=True) or {}
    raw_items = list(payload.get("items") or [])
    news_as_of = payload.get("as_of") or review_date
    name_by_code = {code: (name_of(code) or "") for code in codes}
    shown: List[Dict[str, Any]] = []
    hidden: List[Dict[str, Any]] = []
    for item in raw_items:
        title = str(item.get("title") or "")
        summary = str(item.get("summary") or "")
        text = f"{title} {summary}"
        hits = [
            code
            for code, name in name_by_code.items()
            if (name and len(name) >= 2 and name in text) or (code and code in text)
        ]
        if not hits:
            continue
        polarity = _news_polarity(title)
        event_word = next((word for word in _STOCK_EVENT_WORDS if word in title), None)
        noise_word = next((word for word in _NOISE_NEWS_WORDS if word in title), None)
        hot_hits = [code for code in hits if code in hot_set]
        # 同花顺这类「票本身也是媒体」的，标题里出现往往只是发布方；没有事件词就降级
        media_only = (
            all(code in _MEDIA_NAME_CODES for code in hits)
            and not event_word
            and str(item.get("source") or "") in ("ths", "eastmoney", "sina")
        )
        if event_word:
            tier, reason = "个股事件", event_word
        elif noise_word:
            # 先判盘面/行业词：像「昨日 ETF 资金净流入」这种稿子里出现的票
            # 往往只是被顺带提到（甚至是媒体名），不能因为它在热榜就算有热度。
            tier, reason = "行业盘面", noise_word
        elif media_only:
            tier, reason = "泛提及", "媒体自述"
        elif hot_hits:
            tier, reason = "热度票", "热榜/涨停"
        else:
            tier, reason = "泛提及", ""

        row = {
            "title": title,
            "summary": summary[:120],
            "url": item.get("url"),
            "source": item.get("source"),
            "source_label": item.get("source_label"),
            "published_at": item.get("published_at"),
            "codes": hits[:3],
            "names": [name_by_code.get(code) or code for code in hits[:3]],
            "polarity": polarity,
            "tier": tier,
            "tier_reason": reason,
            "hot": bool(hot_hits),
        }
        if tier in ("个股事件", "热度票"):
            shown.append(row)
        else:
            hidden.append(row)

    order = {"利好": 0, "利空": 1, "多空混杂": 2, "中性": 3}
    shown.sort(
        key=lambda row: (
            0 if row["tier"] == "个股事件" else 1,
            order.get(row["polarity"], 9),
            str(row.get("published_at") or ""),
        )
    )
    hidden.sort(key=lambda row: str(row.get("published_at") or ""), reverse=True)
    return {
        "status": "ok" if shown else "empty",
        "review_date": review_date,
        "news_as_of": news_as_of,
        "watched": len(codes),
        "market_total": len(raw_items),
        "matched": len(shown) + len(hidden),
        "event_matched": sum(1 for row in shown if row["tier"] == "个股事件"),
        "hot_matched": sum(1 for row in shown if row["tier"] == "热度票"),
        "hidden_count": len(hidden),
        "hidden": hidden[:20],
        "items": shown[:limit],
    }


def _merge_market_items_into_events(
    section: Dict[str, Any], review_date: str
) -> Dict[str, Any]:
    """同股同日的市场快讯若已有采集事件，则并入该事件并从市场快讯列表移除。

    2026-12-21 用户口径：一张票同一天同一条消息不应在两处重复展示且判定不一致。
    这里按「股票代码 + 自然日」去重：采集事件（collected_events）保留主条，
    命中的市场快讯 items 移到该事件的 ``market_refs``（页面折叠显示来源），
    并在事件上带出来源与更可靠的极性。只按 same-code + same-day 匹配，避免
    把同票不同消息误合并。
    """
    events = section.get("collected_events") or []
    items = section.get("items") or []
    if not events or not items:
        return section
    by_code_day: Dict[tuple, Dict[str, Any]] = {}
    for event in events:
        code = str(event.get("code") or "").zfill(6)
        day = str(event.get("date") or "")[:10]
        if code and day:
            by_code_day[(code, day)] = event
    kept: List[Dict[str, Any]] = []
    removed = 0
    for item in items:
        day = str(item.get("published_at") or "")[:10]
        codes = [str(code).zfill(6) for code in (item.get("codes") or []) if code]
        hit = next((by_code_day[(c, day)] for c in codes if (c, day) in by_code_day), None)
        if hit is None:
            kept.append(item)
            continue
        refs = hit.setdefault("market_refs", [])
        refs.append({
            "title": item.get("title"),
            "summary": item.get("summary"),
            "source_label": item.get("source_label"),
            "published_at": item.get("published_at"),
            "url": item.get("url"),
            "polarity": item.get("polarity"),
            "tier": item.get("tier"),
        })
        # 合并来源标记，便于页面显示「含市场快讯 N 条」
        hit["merged_market_count"] = len(refs)
        tier = str(item.get("tier") or "")
        if tier == "个股事件" and int(section.get("event_matched") or 0) > 0:
            section["event_matched"] = int(section.get("event_matched") or 0) - 1
        elif tier == "热度票" and int(section.get("hot_matched") or 0) > 0:
            section["hot_matched"] = int(section.get("hot_matched") or 0) - 1
        removed += 1
    if removed:
        section["items"] = kept
        section["matched"] = max(0, int(section.get("matched") or 0) - removed)
        section["merged_into_events"] = removed
        section["merged_note"] = (
            f"{removed} 条市场快讯与同股同日采集事件重复，已并入事件条目"
        )
    return section


EVENT_REFRESH_MAX_CODES = 120
EVENT_REFRESH_BUDGET_SECONDS = 75.0


def _event_refresh_codes(
    sections: Dict[str, Any], limit: int = EVENT_REFRESH_MAX_CODES
) -> List[str]:
    """手动刷新个股快讯时要重抓的股票：先关注对象，再今日热榜/涨停。

    个股新闻是单票接口（约 1~2 秒/只），所以只刷新用户最关心的范围并设上限；
    科创板/北交所等不进个股快讯的代码不浪费请求。
    """
    codes: List[str] = []

    def push(value: Any) -> None:
        text = str(value or "").strip()
        if not (text.isdigit() and len(text) <= 6):
            return
        code = text.zfill(6)
        if code.startswith(("688", "689", "4", "8", "920", "200", "900")):
            return
        if code not in codes:
            codes.append(code)

    for row in sections.get("todos") or []:
        if isinstance(row, dict):
            push(row.get("code"))
    observe = sections.get("research_observe") or {}
    if isinstance(observe, dict):
        for key in ("rows", "waiting"):
            for row in observe.get(key) or []:
                if isinstance(row, dict):
                    push(row.get("code"))
    board = sections.get("hot_board") or {}
    if isinstance(board, dict):
        for key in ("rows", "up_rows"):
            for row in board.get(key) or []:
                if isinstance(row, dict):
                    push(row.get("code"))
    review = sections.get("market_review") or {}
    if isinstance(review, dict):
        for row in review.get("limit_up") or []:
            if isinstance(row, dict):
                push(row.get("code"))
    return codes[:limit]


def _stock_news_section(review_date: str, sections: Dict[str, Any]) -> Dict[str, Any]:
    """按已缓存首页的同一批关注对象和热票重算个股快讯，不重算整页。"""
    latest_trade = _latest_trade_date()
    news_anchor = date.today().isoformat() if review_date >= latest_trade else review_date
    section = _stock_news(
        news_anchor,
        _watch_codes(
            sections.get("todos"),
            sections.get("research_observe"),
            sections.get("trigger_scan"),
        ),
        hot_codes=_hot_codes(sections.get("market_review") or {}, sections.get("hot_board") or {}),
    )
    section = _attach_stock_events(section, review_date)
    return _merge_market_items_into_events(section, review_date)


def _apply_stock_event_feed(section: Dict[str, Any], feed: Dict[str, Any], review_date: str) -> Dict[str, Any]:
    section["collected_events"] = feed.get("items") or []
    section["collected_as_of"] = feed.get("as_of") or review_date
    section["collected_counts"] = feed.get("counts") or {}
    section["collected_scanned"] = feed.get("scanned_stocks") or 0
    section["collected_status"] = feed.get("status") or "empty"
    section["collected_reason"] = feed.get("reason") or ""
    section["collected_limitations"] = feed.get("limitations") or []
    section["risk_codes"] = feed.get("risk_codes") or {}
    section["event_ai"] = feed.get("ai") or {"status": "idle", "eligible": 0, "covered": 0}
    return section


def _attach_stock_events(section: Dict[str, Any], review_date: str) -> Dict[str, Any]:
    """把采集股票快讯事件（立案/被抓/订单/大单）挂到个股快讯分区；不改原有市场快讯 items。"""
    try:
        from src.services.stock_event_service import build_events

        feed = build_events(review_date)
    except Exception as exc:  # noqa: BLE001 - 事件快讯失败不阻断个股快讯
        logger.warning("个股事件快讯生成失败 date=%s: %s", review_date, exc, exc_info=True)
        feed = {
            "status": "error", "as_of": review_date, "reason": f"事件快讯生成失败：{type(exc).__name__}",
            "items": [], "risk_codes": {}, "counts": {}, "scanned_stocks": 0,
            "limitations": [], "ai": {"status": "idle", "eligible": 0, "covered": 0},
        }
    return _apply_stock_event_feed(section, feed, review_date)


def _preheat_stock_event_ai(section: Dict[str, Any], review_date: str) -> None:
    """夜间最终首页预热 critical + 近期利好催化的 AI 解释；失败保留规则分析。"""
    if not section.get("collected_events"):
        return
    try:
        feed = _stock_event_ai(review_date)
    except Exception as exc:  # noqa: BLE001 - 预热失败不阻断首页
        logger.warning("个股事件 AI 预热失败 date=%s: %s", review_date, exc, exc_info=True)
        return
    if isinstance(feed, dict) and feed.get("items") is not None:
        _apply_stock_event_feed(section, feed, review_date)

def _stock_event_ai(review_date: str, *, force: bool = False) -> Dict[str, Any]:
    from src.services.stock_event_service import generate_ai_analyses

    return generate_ai_analyses(review_date, force=force)


def _attach_positive_catalysts(catalysts: Dict[str, Any], stock_news: Dict[str, Any]) -> None:
    """把采集事件里的增资/战投/并购等利好催化补到上涨线索行，避免把进行中利好写成「未找到催化」。"""
    events = stock_news.get("collected_events") or []
    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        if not isinstance(event, dict) or event.get("event_type") != "catalyst":
            continue
        code = str(event.get("code") or "").zfill(6)
        by_code.setdefault(code, []).append(
            {
                "event_id": event.get("event_id"),
                "event_label": event.get("event_label"),
                "catalyst_stage": event.get("catalyst_stage"),
                "title": event.get("title"),
                "analysis": event.get("analysis"),
                "date": event.get("date"),
            }
        )
    if not by_code or not isinstance(catalysts, dict):
        return
    for row in catalysts.get("rows") or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").zfill(6)
        matches = by_code.get(code)
        if matches:
            row["positive_catalysts"] = sorted(matches, key=lambda item: str(item.get("date") or ""), reverse=True)[:2]


def _patch_cached_stock_events(review_date: str, feed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """AI 解释生成后写回首页缓存，并同步风险标红；不触发整页重算。"""
    path = _home_disk_path(review_date)
    payload = _load_json(path)
    if not payload or payload.get("schema") != HOME_CACHE_SCHEMA:
        return None
    sections = payload.get("sections")
    if not isinstance(sections, dict):
        return None
    news = sections.get("stock_news")
    if not isinstance(news, dict):
        news = {}
        sections["stock_news"] = news
    _apply_stock_event_feed(news, feed, review_date)
    from src.services.stock_event_service import annotate_risk_flags

    annotate_risk_flags(sections, news["risk_codes"])
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # noqa: BLE001
        logger.warning("个股事件快讯缓存写入失败: %s", exc)
    _HOME_MEMO.clear()
    return news


def _patch_cached_stock_news(review_date: str) -> Optional[Dict[str, Any]]:
    """只替换首页缓存里的个股快讯，避免刷新快讯触发整页重算和 pending。"""
    path = _home_disk_path(review_date)
    payload = _load_json(path)
    if not payload or payload.get("schema") != HOME_CACHE_SCHEMA:
        return None
    sections = payload.get("sections")
    if not isinstance(sections, dict):
        return None
    section = _stock_news_section(review_date, sections)
    sections["stock_news"] = section
    from src.services.stock_event_service import annotate_risk_flags

    annotate_risk_flags(sections, section.get("risk_codes") or {})
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # 写缓存失败不影响本次返回，只是下次打开看不到新条目
        logger.warning("个股快讯缓存写入失败: %s", exc)
    _HOME_MEMO.clear()
    return section


def _patch_cached_defensive_moat(review_date: str, section: Dict[str, Any]) -> None:
    """AI 解释生成后只替换首页缓存里的弱市防守分区，避免下次刷新丢解释。"""
    path = _home_disk_path(review_date)
    payload = _load_json(path)
    if payload and payload.get("schema") == HOME_CACHE_SCHEMA:
        sections = payload.get("sections")
        if isinstance(sections, dict):
            sections["defensive_moat"] = section
            try:
                path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as exc:  # 写缓存失败不影响本次返回
                logger.warning("弱市防守缓存写入失败: %s", exc)
    for memo_payload, _timestamp in list(_HOME_MEMO.values()):
        if memo_payload.get("review_as_of") != review_date:
            continue
        memo_sections = memo_payload.get("sections")
        if isinstance(memo_sections, dict):
            memo_sections["defensive_moat"] = section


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
    today_rows = list(payload.get("today") or [])
    # 席位视角：今天这个席位买了哪几只、净买入合计多少（比纯胜率表好用）
    seats: Dict[str, Dict[str, Any]] = {}
    # 个股视角：同一只票可能被多个席位买，行情/原因是同一件事，合并成一个条目
    stocks: Dict[str, Dict[str, Any]] = {}
    for row in today_rows:
        code = str(row.get("code") or "")
        seat = str(row.get("seat") or "")
        net_buy = float(row.get("net_buy") or 0.0)
        if seat:
            item = seats.setdefault(
                seat,
                {
                    "seat": seat,
                    "samples": row.get("samples"),
                    "win_rate": row.get("win_rate"),
                    "mean_premium": row.get("mean_premium"),
                    "score": row.get("score"),
                    "institution": row.get("institution"),
                    "net_buy_total": 0.0,
                    "stocks": [],
                },
            )
            item["net_buy_total"] += net_buy
            item["stocks"].append(
                {
                    "code": code,
                    "name": row.get("name"),
                    "net_buy": row.get("net_buy"),
                    "change_pct": row.get("change_pct"),
                    "reason": row.get("reason"),
                }
            )
        if code:
            stock = stocks.setdefault(
                code,
                {
                    "code": code,
                    "name": row.get("name"),
                    "reason": row.get("reason"),
                    "change_pct": row.get("change_pct"),
                    "net_buy": 0.0,
                    "seats": [],
                },
            )
            stock["net_buy"] += net_buy
            stock["seats"].append(
                {
                    "seat": seat,
                    "net_buy": row.get("net_buy"),
                    "samples": row.get("samples"),
                    "win_rate": row.get("win_rate"),
                }
            )
    for stock in stocks.values():
        seats_of_stock = sorted(stock["seats"], key=lambda item: -(float(item.get("net_buy") or 0.0)))
        main = seats_of_stock[0] if seats_of_stock else {}
        stock["seat_count"] = len(seats_of_stock)
        stock["main_seat"] = main.get("seat")
        stock["main_seat_samples"] = main.get("samples")
        stock["main_seat_win_rate"] = main.get("win_rate")
        stock["seats"] = seats_of_stock[:3]

    seat_view = sorted(seats.values(), key=lambda item: -(item.get("net_buy_total") or 0.0))[:8]
    for seat in seat_view:
        seat["stock_count"] = len(seat["stocks"])
        seat["stocks"] = sorted(seat["stocks"], key=lambda item: -(float(item.get("net_buy") or 0.0)))[:6]
    stock_view = sorted(stocks.values(), key=lambda item: -float(item.get("net_buy") or 0.0))[:15]
    return {
        "status": "ok",
        "generated_at": payload.get("generated_at"),
        "window": payload.get("window"),
        "coverage": payload.get("coverage") or {},
        "leaderboard": (payload.get("leaderboard") or [])[:10],
        "seat_view": seat_view,
        "today": stock_view,
        "limitations": payload.get("limitations") or [],
    }


def _hundred_day_high(review_date: str) -> Dict[str, Any]:
    """当日百日新高：读 ``kline_signal_snapshot`` 的当日命中，不是历史验证账本。

    2026-12-18 用户反馈：复盘账本里的「百日新高」实际是 11-30~12-02 的前向验证样本
    （等 T+1/T+3 结果的历史名单），不是今天的百日新高。这里直接读当日收盘后生成的
    百日新高快照，展示当天真正创近 N 日新高的股票；历史页只读同一复盘日的快照。
    """
    import sqlite3

    db_path = PROJECT_ROOT / "data" / "stock_analysis.db"
    if not db_path.is_file():
        return {"status": "pending", "as_of": review_date, "rows": [], "reason": "数据库不存在"}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return {"status": "pending", "as_of": review_date, "rows": [], "reason": f"数据库读取失败：{exc}"}
    try:
        raw_rows = conn.execute(
            "select code, name, metrics_payload, cause_payload, history_payload, updated_at "
            "from kline_signal_snapshot where signal_type = 'hundred_day_high' and signal_date = ? "
            "order by code",
            (review_date,),
        ).fetchall()
        rows: List[Dict[str, Any]] = []
        for code, name, metrics_raw, cause_raw, history_raw, updated_at in raw_rows:
            code_text = str(code or "")
            if not code_text or _is_hidden_board_code(code_text):
                continue
            try:
                metrics = json.loads(metrics_raw or "{}")
            except (TypeError, ValueError):
                metrics = {}
            try:
                cause = json.loads(cause_raw or "{}")
            except (TypeError, ValueError):
                cause = {}
            try:
                history = json.loads(history_raw or "{}")
            except (TypeError, ValueError):
                history = {}
            quote = conn.execute(
                "select date, close, pct_chg from stock_daily where code = ? and date <= ? "
                "order by date desc limit 1",
                (code_text, review_date),
            ).fetchone()
            day_pct = quote[2] if quote else None
            market_cap = metrics.get("total_market_cap")
            rows.append(
                {
                    "code": code_text,
                    "name": str(name or ""),
                    "industry": cause.get("industry") or metrics.get("industry") or "",
                    "theme": cause.get("theme_label") or "",
                    "close": metrics.get("close") if metrics.get("close") is not None else (quote[1] if quote else None),
                    "day_pct": day_pct,
                    "latest_high": metrics.get("latest_high"),
                    "window_high": metrics.get("window_high"),
                    "new_high_window": metrics.get("new_high_window"),
                    "market_cap_yi": round(market_cap / 1e8, 1) if isinstance(market_cap, (int, float)) else None,
                    "breakout_quality_score": metrics.get("breakout_quality_score"),
                    "chart_pattern_label": metrics.get("chart_pattern_label"),
                    "chart_pattern_summary": metrics.get("chart_pattern_summary"),
                    "breakout_volume_ratio": metrics.get("breakout_volume_ratio"),
                    "distance_to_new_high_pct": metrics.get("distance_to_new_high_pct"),
                    "minervini_template_passed": metrics.get("minervini_template_passed"),
                    "previous_hit_count": history.get("previous_hit_count"),
                    "latest_previous_hit_date": history.get("latest_previous_hit_date"),
                    "recent_hit_dates": history.get("recent_hit_dates") or [],
                    "reason": cause.get("reason_summary") or "",
                    "cause_tags": cause.get("cause_tags") or [],
                    "updated_at": str(updated_at)[:19] if updated_at else None,
                }
            )
    except sqlite3.Error as exc:
        return {"status": "pending", "as_of": review_date, "rows": [], "reason": f"百日新高快照读取失败：{exc}"}
    finally:
        conn.close()
    if not rows:
        return {
            "status": "pending",
            "as_of": review_date,
            "rows": [],
            "reason": f"{review_date} 没有百日新高快照（当日收盘后运行百日新高筛选，或该日非交易日）",
        }
    rows.sort(
        key=lambda item: (
            -(float(item.get("breakout_quality_score") or 0)),
            str(item.get("code") or ""),
        )
    )
    window = rows[0].get("new_high_window") or 80
    return {
        "status": "ok",
        "as_of": review_date,
        "signal_type": "hundred_day_high",
        "window": window,
        "rows": rows,
        "count": len(rows),
        "limitation": "百日新高只看价格位置，不等于业绩或买点；突破质量分与图形标签来自当日信号快照，按质量分排序；历史日只读当日快照。",
    }


def _review_ledger(review_date: str, limit: int = 12) -> Dict[str, Any]:
    """复盘验证账本（观察档命中率 + 情绪分层），读 ``build_review_ledger.py`` 产物。

    只读快照：没有当日文件时退到「不晚于复盘日」的最近一份并标 ``stale``，
    历史页面绝不能读到之后才生成的账本（否则会把后来的结果当成当天依据）。
    """
    ledger_dir = PROJECT_ROOT / "data" / "strategy_review" / "ledger"
    stamp = review_date.replace("-", "")
    path = ledger_dir / f"review_ledger_{stamp}.json"
    stale = False
    if not path.is_file():
        # 只回退到「不晚于复盘日」的最近账本（与 _trigger_scan 同一规则）
        candidates = sorted(
            item
            for item in ledger_dir.glob("review_ledger_*.json")
            if item.stem.replace("review_ledger_", "") <= stamp
        )
        if not candidates:
            return {
                "status": "pending",
                "as_of": None,
                "stale": False,
                "reason": (
                    f"截至 {review_date} 还没有账本（不会读取之后的账本；"
                    "运行 scripts/build_review_ledger.py）"
                ),
                "rows": [],
            }
        path = candidates[-1]
        stale = True
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "pending", "reason": "账本读取失败", "rows": []}

    def _compact(row: Dict[str, Any]) -> Dict[str, Any]:
        details = row.get("details") or []
        try:
            from src.services.stock_name_index import attach_names

            attach_names(details)
        except Exception:  # noqa: BLE001 - 名称缺失不影响账本
            pass
        return {
            "source": row.get("source"),
            "label": row.get("label"),
            "bucket": row.get("bucket"),
            "n": row.get("n"),
            "matured": row.get("matured"),
            "ret1": (row.get("ret1") or {}).get("mean"),
            "ret3": (row.get("ret3") or {}).get("mean"),
            "ret3_win": (row.get("ret3") or {}).get("win"),
            "cold_ret3": (row.get("cold_ret3") or {}).get("mean"),
            "warm_ret3": (row.get("warm_ret3") or {}).get("mean"),
            # 明细：具体是哪几只、什么时候进的、后来 T+1/T+3 多少（全量，不再截断）
            "details": details,
            "details_total": len(details),
        }

    rows = payload.get("rows") or []
    replay_rows = payload.get("replay_rows") or []
    # 2026-12-18 用户口径：复盘账本只看百日新高前向验证；龙虎榜分档回溯样本多、基本不看，
    # 不再下发（生成端账本保留，周总结等仍直接读服务层）。
    replay = [
        row
        for row in replay_rows
        if not (
            str(row.get("source") or "").startswith("lhb")
            or str(row.get("label") or "").startswith("龙虎榜")
        )
    ]
    # 「筛选·趋势质量 / 双低 / 缩量回踩」是 screening 引擎的价值/质量口径策略：
    # 双低要求 PE 0~15 + PB ≤2，天然全是银行（仓库自己的 preview 也这么提示）。
    # 它们不是短线口径，不能和龙虎榜分档混在一张「后来赚没赚」的账本里，单独分组折叠。

    def _is_screening(row: Dict[str, Any]) -> bool:
        source = str(row.get("source") or "")
        label = str(row.get("label") or "")
        return source.startswith("screening__") or label.startswith("筛选·")

    short_rows = [row for row in rows if not _is_screening(row)]
    other_rows = [row for row in rows if _is_screening(row)]
    return {
        "status": "ok",
        "as_of": payload.get("as_of"),
        "stale": stale,
        "window": payload.get("window"),
        "coverage": payload.get("coverage") or {},
        "forward": [_compact(row) for row in short_rows[:limit]],
        "other": [_compact(row) for row in other_rows[:limit]],
        "other_note": (
            "筛选类（趋势质量 / 双低 / 缩量回踩）是价值与质量口径，不是短线口径："
            "双低要求 PE 0~15 且 PB ≤2，天然全是银行；趋势质量也偏大盘蓝筹。"
            "它们放在这里只作对照，不代表你每天在看的短线方法。"
        ),
        "replay": [_compact(row) for row in replay[:limit]],
        "generated_from": path.name,
    }


def _market_deltas(
    as_of: str,
    summary: Optional[Dict[str, Any]],
    prev_summary: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """对比上一交易日的关键市场宽度（只做展示，不参与任何判定阈值）。

    MA20 占比两侧都用 ``turn_signal_context`` 同一算法（本地日线直算），
    避免拿 ``base.metrics`` 的当日值和另一口径的昨日值相减。
    """
    if not summary or not prev_summary:
        return None
    from src.services.turn_signal_context import above_ma20_ratio, prev_trade_date

    prev_date = prev_trade_date(as_of)
    items: Dict[str, Dict[str, Any]] = {}
    for key in ("limit_down", "limit_up", "broken", "seal_rate"):
        now, prev = summary.get(key), prev_summary.get(key)
        if now is not None and prev is not None:
            items[key] = {"now": now, "prev": prev}
    now_ratio = above_ma20_ratio(as_of)
    prev_ratio = above_ma20_ratio(prev_date) if prev_date else None
    if now_ratio is not None and prev_ratio is not None:
        items["above_ma20_ratio"] = {"now": round(now_ratio, 4), "prev": round(prev_ratio, 4)}
    if not items:
        return None
    return {"prev_date": prev_date, "items": items}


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
    deltas = _market_deltas(as_of, summary, prev_summary)
    if table.empty:
        turn = evaluate_turn(summary, {}, prev_summary)
        return {
            "status": "pending",
            "reason": "无行情",
            "as_of": as_of,
            "turn_signal": turn,
            "deltas": deltas,
        }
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
        "deltas": deltas,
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


def _longterm_hypothesis_options() -> List[Dict[str, str]]:
    """长线假设分类：config/longterm_hypotheses.json 的 items（读不到就返回空）。"""
    config = _load_json(LONGTERM_HYPOTHESES_FILE) or {}
    options: List[Dict[str, str]] = []
    for item in config.get("items") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        options.append(
            {
                "key": key,
                "label": str(item.get("label") or key),
                "hint": str(item.get("hint") or ""),
            }
        )
    return options


def _longterm_review_days() -> int:
    """默认复核间隔：长线按季度，配置缺省 90 天。"""
    config = _load_json(LONGTERM_HYPOTHESES_FILE) or {}
    try:
        return max(1, min(365, int(config.get("default_review_days") or 90)))
    except (TypeError, ValueError):
        return 90


def _stock_name(code: str) -> Optional[str]:
    """stock_basic 快照里的股票名；查不到返回 None（建案前用它挡住代码笔误）。"""
    from src.services.profile_card_service import basic_info

    row = basic_info(code)
    return str(row.get("name") or "") or None if row else None


@router.get("/longterm/hypotheses")
def workbench_longterm_hypotheses() -> Dict[str, Any]:
    """建长线跟踪可选的假设分类（前端下拉用，配置驱动，不写死在页面里）。"""
    options = _longterm_hypothesis_options()
    return {
        "status": "ok" if options else "missing",
        "items": options,
        "default_review_days": _longterm_review_days(),
        "reason": "" if options else "config/longterm_hypotheses.json 没有可用的假设分类",
    }


@router.post("/tracks/longterm")
def workbench_create_longterm_track(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """人工建一条长线跟踪（horizon=long，business_layer=longterm）。

    这是长线区唯一的建案入口：身份 = market + code + hypothesis_key，重复提交
    返回既有记录而不是再建一条。建完直接置为 tracking（人工建案即已确认跟）。
    """
    from src.services.research_tracking_service import ResearchTrackingService

    code = str(payload.get("code") or "").strip()
    hypothesis_key = str(payload.get("hypothesis_key") or "").strip()
    if not code or not hypothesis_key:
        raise HTTPException(status_code=400, detail="code 与 hypothesis_key 必填")

    options = {item["key"]: item for item in _longterm_hypothesis_options()}
    if options and hypothesis_key not in options:
        raise HTTPException(status_code=400, detail=f"hypothesis_key 必须是 {sorted(options)}")

    name = _stock_name(code)
    if not name:
        raise HTTPException(status_code=404, detail=f"stock_basic 无 {code}，确认代码后再建")

    review_days = _longterm_review_days()
    if payload.get("review_days") is not None:
        try:
            review_days = max(1, min(365, int(payload["review_days"])))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="review_days 必须是 1~365 的整数") from exc
    next_review_at = datetime.combine(date.today() + timedelta(days=review_days), datetime.min.time())

    option = options.get(hypothesis_key) or {}
    hypothesis = str(payload.get("hypothesis") or "").strip() or str(option.get("hint") or "")
    invalidation = str(payload.get("invalidation") or "").strip()

    service = ResearchTrackingService()
    track, created = service.create_or_get(
        market="cn",
        code=code,
        hypothesis_key=hypothesis_key,
        title=f"{code} {name} · 长线 · {option.get('label') or hypothesis_key}",
        business_layer="longterm",
        horizon="long",
        branch="manual",
        capital_role="guard",
        hypothesis=hypothesis,
        invalidation=invalidation,
        next_review_at=next_review_at,
        source_type="manual",
        source_ref="workbench_longterm_create",
    )
    if created:
        track = service.record_review(
            track.track_id,
            decision="continue",
            note="工作台人工建长线跟踪",
            next_review_at=next_review_at,
        )
    _invalidate_home_cache()
    return {
        "status": "created" if created else "existing",
        "reason": "" if created else "该假设已存在同一条长线跟踪，返回既有记录，没有重复建案",
        "track": {
            "track_id": track.track_id,
            "code": track.code,
            "name": name,
            "title": track.title,
            "hypothesis_key": track.hypothesis_key,
            "horizon": track.horizon,
            "business_layer": track.business_layer,
            "status": track.status,
            "hypothesis": track.hypothesis or "",
            "invalidation": track.invalidation or "",
            "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
        },
        "default_review_days": review_days,
    }


@router.post("/stock-news/refresh")
def workbench_stock_news_refresh(
    date_str: Optional[str] = Query(default=None, alias="date"),
) -> Dict[str, Any]:
    """按需重抓当日快讯（收盘后仍在更新，夜间快照不会自己变）。

    只重抓快讯本身（东财 + 同花顺，约 5~10 秒），不做 LLM 评估，成本低；
    重抓后只替换已缓存首页的个股快讯，不触发整页重算（否则页面会回到 pending）。
    """
    from scripts.fetch_market_news import build_news, save_news

    as_of = _latest_trade_date(date_str)
    # 快讯是实时抓的，按「自然日」归档（复盘日可能是上一交易日，写进去会串日期）
    news_date = date.today().isoformat()
    try:
        payload = build_news(news_date)
    except Exception as exc:  # noqa: BLE001 - 抓取失败不影响已有快照
        logger.warning("个股快讯重抓失败 as_of=%s: %s", as_of, exc)
        return {"ok": False, "as_of": as_of, "reason": f"抓取失败：{exc}"[:200]}
    path = save_news(news_date, payload)
    section = _patch_cached_stock_news(as_of)
    result = {
        "ok": bool(payload.get("total")),
        "as_of": news_date,
        "review_as_of": as_of,
        "total": payload.get("total"),
        "sources": payload.get("sources"),
        "failures": payload.get("failures") or [],
        "path": str(path.relative_to(PROJECT_ROOT)),
    }
    if section is not None:
        result["stock_news"] = _drop_low_price_stocks(section, _low_price_codes(as_of))
    return result


@router.post("/stock-events/refresh")
def workbench_stock_events_refresh(
    date_str: Optional[str] = Query(default=None, alias="date"),
) -> Dict[str, Any]:
    """按需重抓关注对象与今日热榜/涨停的个股新闻并重建采集事件（不调用 LLM）。

    个股新闻是单票接口，这里并发抓取并把范围限制在关注 + 今日热门内（约 30~60 秒）；
    单票失败保留旧缓存；完成后只替换已缓存首页的个股快讯，不触发整页重算。
    """
    review_date, _fallback = _home_review_date(date_str)
    cached = _load_json(_home_disk_path(review_date))
    sections = cached.get("sections") if isinstance(cached, dict) else None
    sections = sections if isinstance(sections, dict) else {}
    codes = _event_refresh_codes(sections)
    if not codes:
        return {"ok": False, "as_of": review_date, "reason": "当前没有可刷新的关注或热门股票"}
    from src.services.stock_discovery_service import refresh_stock_news_parallel

    try:
        batch = refresh_stock_news_parallel(
            codes,
            review_date,
            force=True,
            max_workers=4,
            budget_seconds=EVENT_REFRESH_BUDGET_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - 抓取失败不影响已有事件
        logger.warning("个股快讯刷新失败 as_of=%s: %s", review_date, exc)
        return {"ok": False, "as_of": review_date, "reason": f"刷新失败：{exc}"[:200]}
    section = _patch_cached_stock_news(review_date)
    if section is None:
        section = _stock_news_section(review_date, sections)
    result = {
        "ok": True,
        "as_of": review_date,
        "requested": len(codes),
        "refreshed": int(batch.get("refreshed") or 0),
        "errors": (batch.get("errors") or [])[:5],
        "remaining": int(batch.get("remaining") or 0),
    }
    if section is not None:
        result["stock_news"] = _drop_low_price_stocks(
            section, _low_price_codes(_complete_trade_date(review_date))
        )
    return result


class StockNewsAiRequest(BaseModel):
    date: Optional[str] = None
    force: bool = False


@router.post("/stock-news/ai")
def workbench_stock_news_ai(payload: StockNewsAiRequest = Body(default_factory=StockNewsAiRequest)) -> Dict[str, Any]:
    """按需对采集股票事件做 AI 分析；hard rule 仍优先，模型不可用时保留规则分析。"""
    review_date, _fallback = _home_review_date(payload.date)
    try:
        feed = _stock_event_ai(review_date, force=payload.force)
    except Exception as exc:  # noqa: BLE001
        logger.warning("个股事件 AI 分析失败 date=%s: %s", review_date, exc, exc_info=True)
        return {"ok": False, "reason": f"AI 分析失败：{type(exc).__name__}", "review_date": review_date}
    updated = _patch_cached_stock_events(review_date, feed)
    if isinstance(updated, dict):
        updated = _drop_low_price_stocks(
            updated, _low_price_codes(_complete_trade_date(review_date))
        )
    return {
        "ok": True,
        "review_date": review_date,
        "ai": feed.get("ai") or {},
        "stock_news": updated,
    }


@router.post("/defensive-moat/ai")
def workbench_defensive_moat_ai(payload: DefensiveMoatAiRequest = Body(...)) -> Dict[str, Any]:
    """按需生成弱市防守的 AI 解释；只覆盖主榜前 8、今日新增、趋势转弱和业绩承压票。"""
    review_date, _fallback = _home_review_date(payload.date)
    as_of = _complete_trade_date(review_date)
    from src.services.defensive_moat_service import build_section, generate_ai_reviews

    section = build_section(as_of, persist=True)
    if section.get("status") != "ok":
        return section
    updated = generate_ai_reviews(as_of, section, codes=payload.codes, force=payload.force)
    _patch_cached_defensive_moat(review_date, updated)
    return updated


def _hot_board_anchor(date_str: Optional[str]) -> str:
    """最新视图看自然日今天；历史视图看所选交易日，不受复盘产物回退影响。"""
    today = date.today().isoformat()
    if date_str is None:
        return today
    review_date = _latest_trade_date(date_str)
    return today if review_date >= _latest_trade_date() else review_date


@router.post("/hot-board/refresh")
def workbench_hot_board_refresh(
    date_str: Optional[str] = Query(default=None, alias="date"),
    top: int = Query(default=HOT_BOARD_DEFAULT_TOP, ge=3, le=50),
    with_ai: bool = Query(default=True, alias="with_ai"),
) -> Dict[str, Any]:
    """按需重建今日热榜（盘中看热度变化时用）。

    热榜数据本身一直在变（人气榜实时刷新、飙升榜按当日排名跃迁），夜间步骤只生成一次快照，
    所以这里提供手动重建入口：抓取 + 概念集中度 + LLM 归纳，结果覆盖当日快照并清首页缓存。

    写入的日期永远是页面上正在展示的那个锚点（见 ``_hot_board_anchor``），
    且只允许刷「今天」：热榜是实时排名，事后的历史快照无法重建，拿今天的数据
    去覆盖昨天的文件只会让历史页变成假的。
    """
    from src.services.hot_board_service import (
        attach_macro,
        attach_reasons,
        attach_summary,
        build_hot_board,
        generate_macro,
        reason_coverage,
        save_hot_board,
    )

    as_of = _hot_board_anchor(date_str)
    today = date.today().isoformat()
    if as_of != today:
        return {
            "ok": False,
            "as_of": as_of,
            "today": today,
            "picked": 0,
            "up_picked": 0,
            "failures": [],
            "reason": f"只能刷新今天（{today}）的热榜：{as_of} 是历史快照，事后的热度排名无法重建",
        }
    payload = build_hot_board(as_of, top=top)
    ok = bool(payload.get("rows") or payload.get("up_rows"))
    if with_ai and ok:
        payload = attach_summary(payload, _hot_board_summary(payload))
        payload = attach_reasons(payload, _hot_board_reasons(payload))
        macro_note, catalysts, macro_src = generate_macro(payload)
        payload = attach_macro(payload, macro_note, catalysts, src=macro_src)
    path = save_hot_board(as_of, payload)
    _invalidate_home_cache()
    failure = {} if ok else {
        "reason": "；".join(payload.get("failures") or []) or "上游未返回热榜数据，请稍后重试",
    }
    return {
        "ok": ok,
        **failure,
        "as_of": as_of,
        "quote_date": payload.get("quote_date"),
        "picked": len(payload.get("rows") or []),
        "up_picked": len(payload.get("up_rows") or []),
        "summary_status": payload.get("summary_status"),
        **reason_coverage(payload),
        "macro_status": payload.get("macro_status"),
        "failures": payload.get("failures") or [],
        "path": str(path.relative_to(PROJECT_ROOT)),
    }


def _hot_board_reasons(payload: Dict[str, Any]) -> Dict[str, str]:
    """逐只「为什么热」：先攒本地证据，再让 LLM 压成一句话（失败退回证据原文）。"""
    from src.services.hot_board_service import collect_evidence, generate_reasons

    rows = list(payload.get("rows") or []) + list(payload.get("up_rows") or [])
    if not rows:
        return {}
    try:
        collect_evidence(
            rows,
            as_of=str(payload.get("as_of") or ""),
            quote_date=str(payload.get("quote_date") or payload.get("as_of") or ""),
        )
        return generate_reasons(rows)
    except Exception as exc:  # noqa: BLE001 - 逐只原因失败不影响数据快照
        logger.warning("热榜逐只原因生成失败（退回证据原文）: %s", exc)
        return {}


def _hot_board_summary(payload: Dict[str, Any]) -> str:
    """热榜 LLM 归纳（与 scripts/build_hot_board.py 同一提示词，失败返回空串）。"""
    from src.analyzer import GeminiAnalyzer
    from src.services.hot_board_service import build_ai_prompt

    try:
        analyzer = GeminiAnalyzer()
        return str(analyzer.generate_text(build_ai_prompt(payload), max_tokens=2000, temperature=0.3) or "").strip()
    except Exception as exc:  # noqa: BLE001 - AI 失败保留数据快照
        logger.warning("热榜 AI 归纳失败: %s", exc)
        return ""


def _matrix_snapshot(as_of: str) -> Optional[str]:
    """策略矩阵产物日期：取不晚于 as_of 的最近一份（历史页面绝不读未来）。"""
    if not MATRIX_RUNS_DIR.is_dir():
        return None
    as_of_key = as_of.replace("-", "")
    candidates: List[str] = []
    for path in MATRIX_RUNS_DIR.glob("*/review/fast_review_stock_overview.csv"):
        day = path.parent.parent.name
        date_key = day.replace("-", "")
        if len(date_key) == 8 and date_key.isdigit() and date_key <= as_of_key:
            candidates.append(day)
    return max(candidates) if candidates else None


def _strategy_picks(as_of: str, limit: int = 8) -> Dict[str, Any]:
    """策略矩阵观察：只读策略矩阵产物（业绩强势 / 百日新高 / 趋势龙头），不跑扫描。

    矩阵每晚由 ``scripts/run_personal_strategy_matrix.py`` 生成。这里只摘「今天算出来哪些票 + 命中哪几条策略」，
    详细卡片（业绩分、图形证据、风险项、lane 分组）仍在 ``/personal-strategies`` 页，避免两处各算一套。
    默认折叠；质检全部偏弱时前端只保留摘要，不展开明细表。
    """
    snapshot = _matrix_snapshot(as_of)
    if not snapshot:
        return {
            "status": "pending",
            "reason": (
                "还没有策略矩阵产物（每晚 19:05 的 matrix_daily 会生成；"
                "也可手动跑 scripts/run_personal_strategy_matrix.py）"
            ),
            "as_of": None,
            "stale": False,
            "total": 0,
            "by_strategy": [],
            "rows": [],
        }
    try:
        from src.services.personal_strategy_matrix_service import PersonalStrategyMatrixService

        data = PersonalStrategyMatrixService().get_matrix(snapshot_date=snapshot)
    except Exception as exc:  # noqa: BLE001 - 矩阵产物损坏不阻断首页
        return {
            "status": "error",
            "reason": f"矩阵产物读取失败：{str(exc)[:120]}",
            "as_of": snapshot,
            "stale": False,
            "total": 0,
            "by_strategy": [],
            "rows": [],
        }

    catalog = {str(item.get("id")): item for item in data.get("strategies") or []}

    def _label(strategy_id: str) -> str:
        entry = catalog.get(str(strategy_id)) or {}
        return str(entry.get("short_name") or entry.get("name") or strategy_id)

    by_strategy = [
        {"id": strategy_id, "label": _label(strategy_id), "count": int(count or 0)}
        for strategy_id, count in (data.get("strategy_summary") or {}).items()
        # 0 命中的策略不占版面，但业绩要留着——「业绩 0」本身是「今天没有新公告」的信息
        if int(count or 0) > 0 or strategy_id == "earnings_surprise"
    ]
    by_strategy.sort(key=lambda item: -item["count"])

    flags: Dict[str, int] = {}
    bands: Dict[str, int] = {}
    rows = []
    for index, item in enumerate(data.get("items") or []):
        quality_flags = [str(flag) for flag in (item.get("quality_flags") or [])]
        # 质检档与风险按命中的全部票统计：只统计前 N 只会让「全部偏弱」这类整体结论失真
        for flag in quality_flags:
            flags[flag] = flags.get(flag, 0) + 1
        band_label = str(item.get("quality_label") or "").strip()
        if band_label:
            bands[band_label] = bands.get(band_label, 0) + 1
        if index >= limit:
            continue
        lane = item.get("view_lane_label") or item.get("stock_review_lane_label")
        summary = str(item.get("display_reason_summary") or item.get("chart_evidence_summary") or "")
        rows.append(
            {
                "code": item.get("code"),
                "name": item.get("name"),
                "priority_score": item.get("priority_score"),
                "quality_label": band_label or None,
                "lane": lane,
                "strategies": [_label(code) for code in (item.get("matched_strategy_ids") or [])],
                "summary": summary[:120],
                "risks": quality_flags[:2],
            }
        )

    return {
        "status": "ok",
        "as_of": str(data.get("snapshot_date") or snapshot),
        "stale": str(data.get("snapshot_date") or snapshot) != as_of,
        "total": int(data.get("total") or 0),
        "market_regime": data.get("market_regime"),
        "lane_summary": data.get("lane_summary") or {},
        "by_strategy": by_strategy,
        "quality_summary": {
            "bands": bands,
            "top_flags": [
                {"flag": flag, "count": count}
                for flag, count in sorted(flags.items(), key=lambda item: -item[1])[:3]
            ],
        },
        "rows": rows,
        "note": "策略矩阵观察：质检档与高频风险见上；全部偏弱时不展开明细，完整卡片在个人策略页。业绩 0 只表示今天没有新公告。",
    }


def _recent_breaks(as_of: str, *, days: int = 10, limit: int = 60) -> Dict[str, Any]:
    """「以前炸过板、今天涨停了」的交叉名单（炸板跟踪最常被问到的问题）。

    用户口径（2026-11-30）：「今天有些涨停的，就是以前炸板的」——炸板后能不能低吸，
    先要看得见这条链路。这里从 ``limit_touch_event`` 直接取事实：
    `as_of` 当天 ``kind='seal'``（收盘涨停）× 最近 ``days`` 个交易日 ``kind='break'``。
    只描述发生过什么，不给买卖结论。
    """
    from sqlalchemy import text

    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    try:
        with db.session_scope() as session:
            dates = [
                str(row[0])[:10]
                for row in session.execute(
                    text(
                        "select distinct trade_date from limit_touch_event "
                        "where trade_date <= :as_of order by trade_date desc limit :n"
                    ),
                    {"as_of": as_of, "n": days + 1},
                ).fetchall()
            ]
            if not dates or dates[0] != as_of:
                return {
                    "status": "pending",
                    "reason": f"{as_of} 还没有触板事件记录（跑 scripts/sync_limit_touch.py）",
                    "rows": [],
                    "counts": {},
                }
            prev = dates[1:]
            if not prev:
                return {"status": "limited", "reason": "只有当天事件，没有可比的历史窗口", "rows": [], "counts": {}}
            params: Dict[str, Any] = {"as_of": as_of}
            placeholders = []
            for index, day in enumerate(prev):
                key = f"d{index}"
                params[key] = day
                placeholders.append(f":{key}")
            sql = text(
                "select s.code, s.name, b.trade_date, max(b.break_count) as break_count, "
                "       min(b.close_price) as break_close, max(s.close_price) as seal_close, "
                "       max(s.first_seal) as first_seal, max(s.amount) as amount "
                "from limit_touch_event s "
                "join limit_touch_event b on b.code = s.code and b.kind = 'break' "
                f"    and b.trade_date in ({', '.join(placeholders)}) "
                "where s.trade_date = :as_of and s.kind = 'seal' "
                "group by s.code, s.name, b.trade_date "
                "order by b.trade_date desc, s.code"
            )
            rows = session.execute(sql, params).fetchall()
            total = session.execute(
                text("select count(*) from limit_touch_event where trade_date = :as_of and kind = 'seal'"),
                {"as_of": as_of},
            ).scalar() or 0
    except Exception as exc:  # noqa: BLE001 - 交叉名单失败不影响复盘主体
        logger.warning("近期炸板交叉盘点失败 as_of=%s: %s", as_of, exc)
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:160], "rows": [], "counts": {}}

    items = []
    for row in rows:
        break_close = row[4]
        seal_close = row[5]
        ret = None
        if break_close and seal_close:
            try:
                ret = round((float(seal_close) / float(break_close) - 1) * 100, 1)
            except (TypeError, ValueError, ZeroDivisionError):
                ret = None
        items.append(
            {
                "code": str(row[0]),
                "name": str(row[1] or ""),
                "break_date": str(row[2])[:10],
                "break_count": int(row[3] or 0),
                "break_close": float(break_close) if break_close is not None else None,
                "seal_close": float(seal_close) if seal_close is not None else None,
                "first_seal": str(row[6] or ""),
                "amount_yi": round(float(row[7]) / 1e8, 2) if row[7] else None,
                "ret_from_break_pct": ret,
                # 1 = 上一个交易日炸的
                "days_since_break": (
                    prev.index(str(row[2])[:10]) + 1 if str(row[2])[:10] in prev else None
                ),
            }
        )
    matched = len(items)
    return {
        "status": "ok",
        "as_of": as_of,
        "window_days": len(prev),
        "limit_up_total": int(total),
        "matched": matched,
        "ratio_pct": round(matched / total * 100, 1) if total else None,
        "rows": items[:limit],
        "limitation": (
            "只统计「收盘涨停 × 近 N 日曾炸板」，不含盘中回封；"
            "炸板日收盘→今日收盘的涨幅只说明事后结果，不代表当时能买到这个价"
        ),
    }


def _longterm_primary_key(track: Any) -> tuple:
    """同一代码多条长线假设时，决定哪条做「主跟踪」。

    已确认（tracking）优先于待确认（pending），同状态下复核日早的优先，最后按创建时间。
    """
    status_rank = {"tracking": 0, "pending": 1, "quiescent": 2}.get(getattr(track, "status", ""), 3)
    next_review = getattr(track, "next_review_at", None)
    created = getattr(track, "created_at", None)
    return (
        status_rank,
        next_review.isoformat() if next_review else "9999",
        created.isoformat() if created else "9999",
    )


def _longterm_fingerprint(as_of: str, codes: Sequence[str], revisions: Sequence[str]) -> str:
    """长线区的「输入指纹」：as_of + 跟踪身份/版本 + 证据源文件的时间戳。

    机构（十大流通股东）和股东户数是低频披露，同一份输入没必要每次打开页面重算：
    夜间 ``build_workbench_home.py`` 会把它算好落盘，白天的请求只要指纹没变就直接读。
    """
    stamps: List[str] = []
    for pattern in (
        "data/cache/gdfx/free_analyse_*.csv",
        "data/cache/profile/fina_indicator_*.csv",
        "data/cache/earnings_divergence/yjbb_*.csv",
        "data/cache/profile/gdhs_detail_*.csv",
        "data/cache/reference/tushare_stock_basic_list.csv",
        "config/workbench_longterm.json",
    ):
        for path in sorted(PROJECT_ROOT.glob(pattern)):
            try:
                stat = path.stat()
            except OSError:
                continue
            stamps.append(f"{path.name}:{int(stat.st_mtime)}:{stat.st_size}")
    from src.services.longterm_launch import price_stamp

    return "|".join(
        [as_of, ",".join(codes), ",".join(revisions), price_stamp(codes, as_of), *stamps]
    )


def _longterm_pool(as_of: str) -> Dict[str, Any]:
    """⑦ 长线观察：读月度长线池快照（月度复核，不是每日轮动；历史日不读未来）。

    规则与生成见 ``src/services/longterm_pool_service.py`` 和
    ``scripts/build_longterm_pool.py``；这里只读快照并补上选区日之后的最新收盘/涨跌。
    """
    import sqlite3

    from src.services.longterm_pool_service import latest_snapshot, load_spark_bars

    snapshot_dir = PROJECT_ROOT / "data" / "cache" / "workbench" / "longterm_pool"
    snapshot = latest_snapshot(as_of, directory=snapshot_dir)
    if not snapshot:
        return {
            "status": "pending",
            "as_of": None,
            "rows": [],
            "exits": [],
            "reason": (
                "还没有长线池快照：运行 scripts/build_longterm_pool.py --as-of "
                f"{as_of} --force（月度复核；池内未破硬门槛不换股）"
            ),
        }
    rows = [dict(row) for row in snapshot.get("rows") or []]
    quotes: Dict[str, Dict[str, Any]] = {}
    db_path = PROJECT_ROOT / "data" / "stock_analysis.db"
    if db_path.is_file():
        try:
            with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
                for row in rows:
                    hit = conn.execute(
                        "select date, close, pct_chg from stock_daily "
                        "where code = ? and date <= ? order by date desc limit 1",
                        (row.get("code"), as_of),
                    ).fetchone()
                    if hit:
                        quotes[str(row.get("code"))] = {
                            "date": str(hit[0]),
                            "close": hit[1],
                            "day_pct": hit[2],
                        }
        except sqlite3.Error:
            quotes = {}
    spark = load_spark_bars(
        [str(row.get("code") or "") for row in rows], as_of, db_path=db_path
    )
    for row in rows:
        code = str(row.get("code") or "")
        row["live"] = quotes.get(code) or {}
        row["spark_bars"] = spark.get(code.zfill(6)) or spark.get(code) or []
    out = dict(snapshot)
    out.update(
        {
            "status": "ok",
            "rows": rows,
            "snapshot_as_of": snapshot.get("as_of"),
            "needs_review": bool(
                snapshot.get("as_of") and str(as_of)[:7] > str(snapshot.get("as_of"))[:7]
            ),
        }
    )
    return out


def _longterm_changes(as_of: str, limit: int = 20) -> Dict[str, Any]:
    """长线区：跟踪中的长线假设 + 关注池，逐票补业绩/机构/户数证据（只取已披露期）。

    「有没有新变化」按披露指纹判定（``src/services/longterm_evidence.py``）：
    有效披露日期前进才标「有新披露」；缺失/回退保留基线，不把缓存未变当没有新公告。

    性能：机构/户数是低频数据，逐票建卡在冷路径上要 8~10 秒。这里把整个分区结果按
    「as_of + 跟踪身份/版本 + 源文件时间戳」缓存到磁盘，夜间预热一次，白天直接命中。
    """
    from src.services.research_tracking_service import ResearchTrackingService

    service = ResearchTrackingService()
    tracks = service.repo.list_tracks(horizon="long", statuses=("tracking", "pending"), limit=300)
    fingerprint = _longterm_fingerprint(
        as_of,
        [track.code for track in tracks],
        [f"{track.track_id}:{track.revision}" for track in tracks],
    )
    cache_path = HOME_CACHE_DIR / f"longterm_{as_of.replace('-', '')}.json"
    cached = _load_json(cache_path)
    if cached and cached.get("fingerprint") == fingerprint and cached.get("section"):
        return {**cached["section"], "from_cache": True, "computed_at": cached.get("computed_at")}

    section = _build_longterm_changes(as_of, limit=limit, service=service, tracks=tracks)
    if section.get("status") == "ok":
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "fingerprint": fingerprint,
                        "computed_at": datetime.now().isoformat(timespec="seconds"),
                        "section": section,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            tmp.replace(cache_path)  # 原子替换：后台线程与请求线程可能同时写
        except OSError as exc:  # noqa: BLE001 - 写缓存失败不影响返回
            logger.warning("长线区缓存写入失败: %s", exc)
    return {**section, "from_cache": False}


def _build_longterm_changes(
    as_of: str,
    *,
    limit: int,
    service: Any,
    tracks: Sequence[Any],
) -> Dict[str, Any]:
    """真正建卡（冷路径）：只在缓存未命中或指纹变化时执行。"""
    from src.services.longterm_evidence import disclosure_state
    from src.services.longterm_launch import launch_metrics
    from src.services.profile_card_service import build_profile_card

    track_map: Dict[str, Dict[str, Any]] = {}
    track_objects: Dict[str, Any] = {}
    for track in tracks:
        entry = track_map.setdefault(track.code, {"code": track.code, "review_tracks": []})
        entry["review_tracks"].append(
            {
                "track_id": track.track_id,
                "hypothesis_key": track.hypothesis_key,
                "status": track.status,
                "revision": track.revision,
                "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
            }
        )
        # 同一代码可能有多条长线假设：行级字段取「主跟踪」（已确认优先、再按复核日早）
        primary = track_objects.get(track.code)
        if primary is None or _longterm_primary_key(track) < _longterm_primary_key(primary):
            track_objects[track.code] = track
            entry.update(
                {
                    "track_id": track.track_id,
                    "revision": track.revision,
                    "hypothesis_key": track.hypothesis_key,
                    "hypothesis": track.hypothesis or "",
                    "status": track.status,
                    "branch": track.branch,
                    "last_checked_at": track.last_checked_at.isoformat() if track.last_checked_at else None,
                    "next_review_at": track.next_review_at.isoformat() if track.next_review_at else None,
                }
            )

    codes: List[str] = list(track_map)
    for code in _longterm_watchlist():
        if code not in codes:
            codes.append(code)
    if not codes:
        return {
            "status": "limited",
            "reason": "当前没有长线关注对象：config/workbench_longterm.json 的 "
                      "watch_codes 为空，research_tracks 里也没有 horizon=long 的跟踪记录。"
                      "把代码加进 watch_codes 只会补该票的业绩／机构／户数证据，不会建跟踪；"
                      "研究页的「确认跟」只更新已有研究案的复核状态，也不会创建长线跟踪。",
            "tracking_count": 0,
            "hypothesis_options": _longterm_hypothesis_options(),
            "default_review_days": _longterm_review_days(),
            "rows": [],
        }

    rows = []
    for code in codes[:limit]:
        base_row = track_map.get(code, {"code": code, "hypothesis_key": "", "hypothesis": ""})
        track = track_objects.get(code)
        # 没有启动痕迹的业绩改善票不展示：保留跟踪记录，等它走出独立小阳线再出现。
        launch = launch_metrics(code, as_of)
        try:
            card = build_profile_card(code, as_of=as_of)
            sections = card.get("sections") or {}
        except Exception as exc:  # noqa: BLE001 - 单票失败不阻断长线区
            rows.append({
                **base_row, "evidence_status": "error", "evidence_reason": str(exc)[:120],
                "launch": launch,
                "disclosure": {"status": "error", "reason": "证据读取失败，待更新；请稍后重试"},
            })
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
                "launch": launch,
                "tracked": track is not None,
                "disclosure": disclosure_state(service, track, sections=sections) if track is not None else {
                    "status": "not_tracked",
                    "parts": {},
                    "description": "",
                    "fingerprint_at": None,
                    "is_change": False,
                    "has_new_disclosure": False,
                    "last_checked_at": None,
                    "reason": "来自 watch_codes 关注池，没有跟踪记录，因此不做披露差异判定",
                },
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
    visible_rows = [
        row
        for row in rows
        if not (
            row.get("evidence_status") == "ok"
            and (row.get("launch") or {}).get("state") == "none"
        )
    ]
    visible_ids = {id(row) for row in visible_rows}
    hidden_rows = [
        {
            "code": row.get("code"),
            "name": row.get("name"),
            "reason": (row.get("launch") or {}).get("reason"),
        }
        for row in rows
        if id(row) not in visible_ids
    ]
    return {
        "status": "ok",
        "count": len(visible_rows),
        "visible_count": len(visible_rows),
        "hidden_no_launch": len(hidden_rows),
        "hidden_rows": hidden_rows[:8],
        "tracking_count": sum(len(item["review_tracks"]) for item in track_map.values()),
        "hypothesis_options": _longterm_hypothesis_options(),
        "default_review_days": _longterm_review_days(),
        "rows": visible_rows,
        "limitation": "业绩按已公告报告期、机构按已披露十大流通股东；权重变化不等于主动加减仓；"
                      "「有新披露」= 有效披露日期前进且晚于人工复核时间；仅比较本地已缓存记录，"
                      "缺失或日期回退不覆盖有效基线，缓存未变不代表已核实没有新公告；"
                      "长线区只展示有启动痕迹的票（站上 MA20 且近 10 日走强/连续小阳线/涨停脉冲），"
                      "长期横盘、没有启动的业绩改善票隐藏但保留跟踪，等启动后再观察",
    }


def _broken_followup(
    as_of: str,
    *,
    days: int = BROKEN_FOLLOWUP_DEFAULT_DAYS,
    per_day: int = BROKEN_FOLLOWUP_DEFAULT_PER_DAY,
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


def _broken_followup_brief(as_of: str) -> Dict[str, Any]:
    """首页只读炸板跟踪的磁盘缓存摘要（不触发取数，页面本身在独立入口）。"""
    from src.services.broken_followup_service import (
        DEFAULT_LOOKBACK_DAYS,
        DEFAULT_PER_DAY,
        OBSERVE_WINDOW_DAYS,
        cached_followup,
    )

    payload = cached_followup(as_of, days=DEFAULT_LOOKBACK_DAYS, per_day=DEFAULT_PER_DAY)
    if not payload:
        return {
            "status": "pending",
            "days": DEFAULT_LOOKBACK_DAYS,
            "per_day": DEFAULT_PER_DAY,
            "window_days": OBSERVE_WINDOW_DAYS,
            "reason": "炸板后跟踪还没生成，进独立页面会现算（较慢）",
            "summary": {},
        }
    summary = payload.get("summary") or {}
    return {
        "status": payload.get("status") or "ok",
        "as_of": payload.get("as_of"),
        "days": payload.get("days"),
        "per_day": payload.get("per_day"),
        "window_days": OBSERVE_WINDOW_DAYS,
        "generated_at": payload.get("generated_at"),
        "summary": {
            "events": summary.get("events"),
            "watching": summary.get("watching"),
            "triggered": summary.get("triggered"),
            "expired": summary.get("expired"),
            "pending": summary.get("pending"),
            "supported": summary.get("supported"),
            "dumped": summary.get("dumped"),
        },
    }


@router.get("/review")
def workbench_review(
    date_str: Optional[str] = Query(default=None, alias="date"),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """每日复盘：涨停/炸板/跌停池、连板梯队、板块涨停分布、情绪指标。"""
    as_of = _latest_trade_date(date_str)
    return _market_review(as_of, refresh=refresh, cache_only=False)


@router.get("/broken-followup")
def workbench_broken_followup(
    date_str: Optional[str] = Query(default=None, alias="date"),
    days: int = Query(default=BROKEN_FOLLOWUP_DEFAULT_DAYS, ge=2, le=20),
    per_day: int = Query(default=BROKEN_FOLLOWUP_DEFAULT_PER_DAY, ge=0, le=200),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """炸板后跟踪：按炸板日分组，看炸板当天资金分档与之后逐日走势 / 是否还值得观察。"""
    as_of = _latest_trade_date(date_str)
    return _broken_followup(as_of, days=days, per_day=per_day, refresh=refresh)


def _focus_pool(review_date: str) -> Dict[str, Any]:
    """今日聚焦池（10~15 只）：注意力 × 资金 × 结构三线交集。

    只读 ``scripts/build_focus_pool.py`` 的产物，不在请求里现算。
    """
    from src.services.focus_pool_service import latest_focus_pool

    payload = latest_focus_pool(review_date)
    if not payload:
        return {
            "status": "pending",
            "reason": "还没有聚焦池快照（运行 scripts/build_focus_pool.py --as-of <日期>）",
            "rows": [],
        }
    return {
        "status": payload.get("status") or "ok",
        "stale": str(payload.get("as_of") or "") != review_date,
        "as_of": payload.get("as_of"),
        "generated_at": payload.get("generated_at"),
        "rows": payload.get("rows") or [],
        "truncated": payload.get("truncated") or 0,
        "coverage": payload.get("coverage") or {},
        "degraded": payload.get("degraded") or [],
        "main_concepts": payload.get("main_concepts") or [],
        "limitations": payload.get("limitations") or [],
    }


def _hot_board(anchor: str, *, latest_trade: Optional[str] = None) -> Dict[str, Any]:
    """今日热榜（东财人气榜 + 飙升榜 + 热度关键词 + AI 归纳）。

    只读 ``scripts/build_hot_board.py`` 的产物：没有当日快照时退到最近一份并标 ``stale``，
    不在请求里联网抓取（否则首页会卡十几秒）。

    ``anchor`` 是热度快照的自然日（周六也看当天热度）；行情类字段（涨幅、涨停/炸板、
    连板、换手）只能按交易日解释，用 ``quote_date`` 单独返回。
    """
    from src.services.hot_board_service import (
        is_empty_payload, latest_hot_board, load_hot_board, resolve_quote_date,
    )

    payload = latest_hot_board(anchor)
    today = date.today().isoformat()
    trade_day = latest_trade or _latest_trade_date(today)
    # 当天这轮抓取失败（两榜都没返回）时，latest 会跳过它退回上一份：
    # 这里把失败原因带出去，别让「抓取失败」看起来像「今天没热点」。
    attempt = load_hot_board(anchor)
    grab_failed_note = ""
    if attempt is not None and is_empty_payload(attempt):
        failures = "；".join(str(item)[:80] for item in (attempt.get("failures") or [])[:2])
        grab_failed_note = f"{anchor} 这轮热榜没抓到（{failures or '接口无返回'}）"
    if not payload:
        if grab_failed_note:
            return {
                "status": "pending",
                "reason": f"{grab_failed_note}；点「刷新热榜」重试，或稍后再跑 scripts/build_hot_board.py",
                "grab_failed": True,
                "rows": [],
                "up_rows": [],
                "hot_concepts": [],
                "today": today,
                "today_is_trading": trade_day == today,
            }
        return {
            "status": "pending",
            "reason": "还没有热榜快照（运行 scripts/build_hot_board.py --as-of <日期>）",
            "grab_failed": False,
            "rows": [],
            "up_rows": [],
            "hot_concepts": [],
            "today": today,
            "today_is_trading": trade_day == today,
        }
    as_of = str(payload.get("as_of") or "")
    quote_date = str(payload.get("quote_date") or resolve_quote_date(as_of) or as_of)
    stale = as_of != anchor
    calendar_note = ""
    # 只有「行情口径确实不是今天」才提示休市；交易日历对未知日期容易误判，
    # 用快照自己的 quote_date 判断，避免出现「非交易日…按上一交易日（同一天）」。
    if quote_date != today:
        calendar_note = (
            f"{today} 非交易日：热榜/快讯是当天数据，"
            f"涨幅、涨停/炸板、连板、换手按上一交易日 {quote_date} 解释"
        )
    return {
        "status": payload.get("status") or "ok",
        "stale": stale,
        "as_of": as_of,
        "quote_date": quote_date,
        "today": today,
        # 与 calendar_note 同源：以快照的行情口径判断，不用可能缺数据的交易日历
        "today_is_trading": quote_date == today,
        "calendar_note": calendar_note,
        "grab_failed_note": (
            f"{grab_failed_note}，下面是 {as_of} 的快照" if grab_failed_note and stale else ""
        ),
        "generated_at": payload.get("generated_at"),
        "source": payload.get("source"),
        "rows": payload.get("rows") or [],
        "up_rows": payload.get("up_rows") or [],
        "hot_concepts": payload.get("hot_concepts") or [],
        "coverage": payload.get("coverage") or {},
        "ai_summary": payload.get("ai_summary"),
        "summary_status": payload.get("summary_status") or "missing",
        "macro_note": payload.get("macro_note"),
        "macro_status": payload.get("macro_status") or "missing",
        "macro_src": payload.get("macro_src") or "missing",
        "macro_evidence": payload.get("macro_evidence") or [],
        "macro_evidence_total": payload.get("macro_evidence_total") or 0,
        "failures": payload.get("failures") or [],
        # 降级提示：榜单拿到了，但报价接口失败、名称/涨跌幅改用本地数据
        "warnings": payload.get("warnings") or [],
        "limitations": payload.get("limitations") or [],
    }


def _strong_watch(as_of: str) -> Dict[str, Any]:
    """⑧ 强势票：近 5 日涨得最好的票（价格事实），替代原来的「今天待处理什么」。

    只读 ``scripts/build_strong_watch.py`` 的产物（本地行情库，约 1 秒），
    不在请求里跑 SQL；当日没有快照就退到最近一份并标 ``stale``。
    """
    from src.services.strong_watch_service import latest_strong_watch

    payload = latest_strong_watch(as_of)
    if not payload:
        return {
            "status": "pending",
            "reason": "还没有强势票快照（运行 scripts/build_strong_watch.py --as-of <日期>）",
            "rows": [],
            "leader_rows": [],
        }
    return {
        "status": payload.get("status") or "ok",
        "as_of": payload.get("as_of"),
        "stale": str(payload.get("as_of") or "") != as_of,
        "generated_at": payload.get("generated_at"),
        "rows": payload.get("rows") or [],
        "leader_rows": payload.get("leader_rows") or [],
        "coverage": payload.get("coverage") or {},
        "limitations": payload.get("limitations") or [],
    }


def _sector_persistence(as_of: str) -> Dict[str, Any]:
    """持续强板块跟踪：只读 ``scripts/build_sector_persistence.py`` 的产物。

    不是每天重排：按 3/5/10/20 个交易日窗口统计强日、涨停、资金、新高、抗跌与热榜概念活跃。
    当日没有快照就退到最近一份并标 ``stale``。
    """
    from src.services.sector_persistence_service import latest_sector_persistence

    payload = latest_sector_persistence(as_of)
    if not payload:
        return {
            "status": "pending",
            "reason": "还没有持续强板块快照（运行 scripts/build_sector_persistence.py --as-of <日期>）",
            "window_days": [3, 5, 10, 20],
            "watch_sectors": [],
            "industries": [],
            "concepts": [],
            "limitations": [],
        }
    payload = dict(payload)
    payload["stale"] = str(payload.get("as_of") or "") != as_of
    return payload


def _market_review(as_of: str, *, refresh: bool = False, cache_only: bool = True) -> Dict[str, Any]:
    from src.services.market_review_service import build_market_review

    try:
        return _attach_break_windows(build_market_review(as_of, refresh=refresh, cache_only=cache_only), as_of)
    except Exception as exc:  # noqa: BLE001 - 复盘失败不拖垮首页
        logger.warning("市场复盘生成失败 as_of=%s: %s", as_of, exc)
        return {"as_of": as_of, "status": "missing", "reason": str(exc)[:200], "summary": {}, "ladder": [],
                "limit_up": [], "broken": [], "industry_limit_up": [], "industry_broken": [], "sectors": [],
                "limitations": []}


def _attach_break_windows(review: Dict[str, Any], review_date: str) -> Dict[str, Any]:
    """给炸板池补「炸板时间 / 炸板瞬间成交额」：只读本地窗口缓存，不触发取数。"""
    rows = review.get("broken") or []
    if not rows:
        return review
    from src.services.break_window_service import load_cached_window

    enriched: List[Dict[str, Any]] = []
    for row in rows:
        window = load_cached_window(str(row.get("code") or ""), review_date) or {}
        enriched.append(
            {
                **row,
                "break_window": {
                    "status": window.get("status"),
                    "method": window.get("method"),
                    "break_time": window.get("break_time"),
                    "moment_amount": window.get("moment_amount"),
                    "moment_ratio": window.get("moment_ratio"),
                    "open_amount": window.get("open_amount"),
                    "open_ratio": window.get("open_ratio"),
                    "seal_trade_amount": window.get("seal_trade_amount"),
                    "seal_trade_ratio": window.get("seal_trade_ratio"),
                    "seal_buy_amount": window.get("seal_buy_amount"),
                    "seal_sell_amount": window.get("seal_sell_amount"),
                    "seal_big_buy_amount": window.get("seal_big_buy_amount"),
                    "seal_big_sell_amount": window.get("seal_big_sell_amount"),
                    "super_net": window.get("super_net"),
                    "big_net": window.get("big_net"),
                    "seal_time": window.get("seal_time"),
                },
            }
        )
    return {**review, "broken": enriched}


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
                "revision": track.revision,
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

    from src.services.adjusted_ohlc import adjusted_ohlc_exprs

    db = DatabaseManager.get_instance()
    params: Dict[str, Any] = {"code": str(code), "limit": limit}
    with db.session_scope() as session:
        from sqlalchemy import text

        columns = {
            str(row[1])
            for row in session.execute(text("PRAGMA table_info(stock_daily)")).fetchall()
        }
        exprs = adjusted_ohlc_exprs(columns)
        sql = (
            "select date, {open_expr} as open, {high_expr} as high, "
            "{low_expr} as low, {close_expr} as close, volume from stock_daily where code = :code"
        ).format(**exprs)
        if as_of:
            sql += " and date <= :as_of"
            params["as_of"] = as_of
        sql += " order by date desc limit :limit"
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
    for _, chunk in sorted(grouped.items()):
        out.append(
            {
                "date": chunk[-1]["date"],
                "open": chunk[0]["open"],
                "high": max(b["high"] for b in chunk if b["high"] is not None),
                "low": min(b["low"] for b in chunk if b["low"] is not None),
                "close": chunk[-1]["close"],
                "volume": sum(b["volume"] or 0 for b in chunk),
            }
        )
    return out
