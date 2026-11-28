# -*- coding: utf-8 -*-
"""政策/产业快讯实时解读与飞书推送。

用户口径（2026-11-27）：
「实时读新闻，今天中午的国家支持政策要能及时读出来，通过飞书发给我，并评价政策
力度如何、利好什么；个股或其他政策有时也是中午、晚上发。」

流程：
1. 轮询东财 / 同花顺财经快讯（复用 ``scripts/fetch_market_news.build_news``）；
2. 标题归一化后哈希去重，只处理没见过的条目；
3. 先用 ``news_quality.classify`` 丢掉噪音，剩余条目批量交给 LLM，输出
   「是否重要 / 力度 1-5 / 利好方向 / 相关个股 / 风险」；
4. 达标（``important`` 且力度 ≥ 阈值）的按力度从高到低推送飞书，并做小时 / 每日限流；
5. 评估结果落 ``data/cache/news_flash/flash_<日期>.json``，去重与限流状态落
   ``state.json``。

设计约束：
- 只有 policy/industry/company/market 类进入 LLM，回购/减持/人事/会晤等噪音直接丢弃；
- LLM 只回答 JSON；个股代码必须在本地名称索引里查得到才会保留，避免编造；
- LLM 失败不推送（可重试 3 次），避免把未解读的原文当结论；
- 推送失败进入 ``pending``，下一轮重试，不丢消息。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from src.services import news_quality

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = PROJECT_ROOT / "data" / "cache" / "news_flash"
STATE_PATH = STATE_DIR / "state.json"
SCHEMA = 1
MAX_ATTEMPTS = 3
SEEN_RETENTION_DAYS = 7
PUSH_RETENTION_HOURS = 48
DAILY_RECORD_LIMIT = 300

CANDIDATE_CATEGORIES = ("policy", "industry", "company", "market")
CATEGORY_LABELS = {
    "policy": "政策",
    "industry": "产业",
    "company": "个股",
    "market": "资金面",
    "other": "其他",
    "noise": "噪音",
}

SYSTEM_PROMPT = """你是 A 股短线交易者的快讯解读器。任务：判断每条财经快讯是否值得立刻推送给交易者，并给出力度和利好方向。

判断标准：
- 只关心能影响 A 股定价的消息：国家级/部委级政策、行业供需与价格、重大订单/产能、监管变化、个股重大事件。
- 回购、增持减持、人事、会晤、日常公告、行情复盘、纯海外花边 = important=false。
- 力度 5=国家级重大政策（国务院/央行/财政部等，直接改变行业逻辑）；4=部委级明确支持/补贴/试点扩围；3=行业级供需或价格拐点；2=一般行业/公司消息；1=噪音。
- 个股：只写你确定的 A 股上市公司（6 位代码）；不确定就只写受益方向，不要编代码。
- 不要复述原文，不要写投资建议，不要输出买卖点。

只输出 JSON 数组，不要任何解释或代码块标记。每个元素：
{"id":"...","important":true,"category":"政策|产业|个股|资金面","strength":4,"horizon":"盘中|短期|中期","thesis":"一句话说明为什么重要(<=40字)","sectors":["方向1"],"stocks":[{"code":"000001","name":"...","reason":"<=20字"}],"risk":"反方风险(<=30字)"}
"""


# ---------------------------------------------------------------- 配置


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_sources(default: Sequence[str]) -> Tuple[str, ...]:
    raw = os.getenv("NEWS_FLASH_SOURCES")
    if not raw or not str(raw).strip():
        return tuple(default)
    parts = [part.strip() for part in str(raw).split(",") if part.strip()]
    return tuple(parts) or tuple(default)


@dataclass
class FlashConfig:
    """轮询与推送阈值；全部可用环境变量覆盖。"""

    interval_seconds: int = 300
    active_hours: str = "08:00-23:30"
    min_strength: int = 3
    max_pushes_per_hour: int = 6
    max_pushes_per_day: int = 20
    sources: Tuple[str, ...] = ("eastmoney", "ths")
    max_items: int = 30
    llm_batch_size: int = 10
    llm_max_tokens: int = 8000
    fresh_minutes: int = 90
    enabled: bool = True
    dry_run: bool = False

    @classmethod
    def from_env(cls) -> "FlashConfig":
        return cls(
            interval_seconds=_env_int("NEWS_FLASH_INTERVAL_SECONDS", 300, minimum=30),
            active_hours=str(os.getenv("NEWS_FLASH_ACTIVE_HOURS") or "08:00-23:30").strip(),
            min_strength=min(5, _env_int("NEWS_FLASH_MIN_STRENGTH", 3, minimum=1)),
            max_pushes_per_hour=_env_int("NEWS_FLASH_MAX_PUSH_PER_HOUR", 6, minimum=1),
            max_pushes_per_day=_env_int("NEWS_FLASH_MAX_PUSH_PER_DAY", 20, minimum=1),
            sources=_env_sources(("eastmoney", "ths")),
            max_items=_env_int("NEWS_FLASH_MAX_ITEMS", 30, minimum=1),
            llm_batch_size=_env_int("NEWS_FLASH_LLM_BATCH_SIZE", 10, minimum=1),
            llm_max_tokens=_env_int("NEWS_FLASH_LLM_MAX_TOKENS", 8000, minimum=1024),
            fresh_minutes=_env_int("NEWS_FLASH_FRESH_MINUTES", 90, minimum=5),
            enabled=_env_bool("NEWS_FLASH_ENABLED", True),
            dry_run=_env_bool("NEWS_FLASH_DRY_RUN", False),
        )


def parse_active_hours(value: str) -> Tuple[time, time]:
    """解析 ``08:00-23:30``；格式不对时回退到 08:00-23:30。"""
    match = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", str(value or ""))
    if not match:
        return time(8, 0), time(23, 30)
    try:
        start = time(int(match.group(1)), int(match.group(2)))
        end = time(int(match.group(3)), int(match.group(4)))
    except ValueError:
        return time(8, 0), time(23, 30)
    return start, end


def in_active_window(now: datetime, config: FlashConfig) -> bool:
    start, end = parse_active_hours(config.active_hours)
    current = now.time()
    if start <= end:
        return start <= current <= end
    return current >= start or current <= end


# ---------------------------------------------------------------- 去重与状态


def normalize_title(title: Any) -> str:
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    text = re.sub(r"[\s\u3000]+", "", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "", text)
    return text[:80]


def news_id(item: Dict[str, Any]) -> str:
    """标题归一化哈希 + 日期：跨来源同一天的同一条快讯只算一次，隔天的同名消息仍会处理。"""
    key = normalize_title(item.get("title")) or normalize_title(item.get("summary"))[:60]
    if not key:
        return ""
    day = str(item.get("published_date") or item.get("published_at") or "")[:10].replace("-", "")
    return hashlib.sha1(f"{day}|{key}".encode("utf-8")).hexdigest()[:16]


def default_state() -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "seen": {},
        "attempts": {},
        "pending": [],
        "pushes": [],
        "bootstrapped": False,
        "updated_at": "",
    }


def _parse_dt(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def parse_published(value: Any) -> Optional[datetime]:
    """解析快讯发布时间（``2026-11-27 11:30:00`` / ISO / 仅日期）。"""
    text = str(value or "").strip().replace("/", "-")
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def load_state(path: Path = STATE_PATH) -> Dict[str, Any]:
    state = default_state()
    if not path.is_file():
        return state
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return state
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return state
    for key, fallback in (("seen", {}), ("attempts", {}), ("pending", []), ("pushes", [])):
        value = payload.get(key)
        state[key] = value if isinstance(value, type(fallback)) else fallback
    state["bootstrapped"] = bool(payload.get("bootstrapped"))
    return state


def _prune_state(state: Dict[str, Any], now: datetime) -> None:
    seen_cutoff = now - timedelta(days=SEEN_RETENTION_DAYS)
    seen = {
        key: value
        for key, value in (state.get("seen") or {}).items()
        if (_parse_dt(value) or now) >= seen_cutoff
    }
    state["seen"] = seen
    state["attempts"] = {key: value for key, value in (state.get("attempts") or {}).items() if key in seen}
    push_cutoff = now - timedelta(hours=PUSH_RETENTION_HOURS)
    state["pushes"] = [
        value for value in (state.get("pushes") or []) if (_parse_dt(value) or now) >= push_cutoff
    ]
    state["pending"] = list(state.get("pending") or [])[-50:]
    state["updated_at"] = now.isoformat(timespec="seconds")


def save_state(state: Dict[str, Any], path: Path = STATE_PATH, *, now: Optional[datetime] = None) -> None:
    _prune_state(state, now or datetime.now())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def mark_seen(state: Dict[str, Any], ids: Iterable[str], now: datetime) -> None:
    seen = state.setdefault("seen", {})
    attempts = state.setdefault("attempts", {})
    stamp = now.isoformat(timespec="seconds")
    for item_id in ids:
        if not item_id:
            continue
        seen[item_id] = stamp
        attempts.pop(item_id, None)


def bump_attempt(state: Dict[str, Any], item_id: str, now: datetime) -> int:
    attempts = state.setdefault("attempts", {})
    count = int(attempts.get(item_id) or 0) + 1
    attempts[item_id] = count
    if count >= MAX_ATTEMPTS:
        mark_seen(state, [item_id], now)
    return count


# ---------------------------------------------------------------- 候选与评估


def build_candidates(
    items: Iterable[Dict[str, Any]],
    state: Dict[str, Any],
    *,
    max_items: int = 30,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """过滤没见过的快讯；返回（候选, 直接标记为已读的噪音 id）。"""
    seen = state.setdefault("seen", {})
    rows: List[Dict[str, Any]] = []
    skipped: List[str] = []
    for item in sorted(items, key=lambda row: str(row.get("published_at") or "")):
        item_id = news_id(item)
        if not item_id or item_id in seen:
            continue
        tags = news_quality.classify(item.get("title"), item.get("summary"))
        category = str(tags.get("category") or "other")
        if category not in CANDIDATE_CATEGORIES:
            skipped.append(item_id)
            continue
        if any(row["id"] == item_id for row in rows):
            continue
        rows.append({**item, "id": item_id, "category": category, "why": tags.get("why")})
    return rows[: max(0, max_items)], skipped


def build_prompt(items: Sequence[Dict[str, Any]]) -> str:
    payload = [
        {
            "id": item.get("id"),
            "time": item.get("published_at"),
            "source": item.get("source_label") or item.get("source"),
            "title": str(item.get("title") or "")[:120],
            "summary": str(item.get("summary") or "")[:220],
        }
        for item in items
    ]
    return SYSTEM_PROMPT + "\n\n快讯列表（JSON）：\n" + json.dumps(payload, ensure_ascii=False)


_STOCK_CODE_RE = re.compile(r"^\d{6}$")


def _clean_text(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def normalize_evaluation(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    try:
        strength = int(float(raw.get("strength") or 0))
    except (TypeError, ValueError):
        strength = 0
    if strength <= 0:
        return None
    strength = min(5, max(1, strength))
    sectors = [
        _clean_text(value, 12)
        for value in (raw.get("sectors") or [])
        if _clean_text(value, 12)
    ][:3]
    stocks: List[Dict[str, str]] = []
    for entry in (raw.get("stocks") or [])[:3]:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("code") or "").strip()
        name = _clean_text(entry.get("name"), 12)
        reason = _clean_text(entry.get("reason"), 24)
        if code and not _STOCK_CODE_RE.match(code):
            code = ""
        if not code and not name:
            continue
        stocks.append({"code": code, "name": name, "reason": reason})
    return {
        "important": bool(raw.get("important")),
        "category": _clean_text(raw.get("category"), 8),
        "strength": strength,
        "horizon": _clean_text(raw.get("horizon"), 6),
        "thesis": _clean_text(raw.get("thesis"), 60),
        "sectors": sectors,
        "stocks": stocks,
        "risk": _clean_text(raw.get("risk"), 40),
    }


def parse_evaluations(text: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """解析 LLM 返回的 JSON 数组；容忍 ```json 围栏和多余文字。"""
    if not text:
        return {}
    cleaned = str(text).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    payload: Any = []
    if start != -1 and end > start:
        try:
            payload = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            payload = []
    elif cleaned.startswith("{"):
        try:
            obj = json.loads(cleaned)
            payload = obj.get("items") if isinstance(obj, dict) else []
        except json.JSONDecodeError:
            payload = []
    if isinstance(payload, dict):
        payload = [payload]
    result: Dict[str, Dict[str, Any]] = {}
    for entry in payload or []:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or "").strip()
        normalized = normalize_evaluation(entry)
        if item_id and normalized:
            result[item_id] = normalized
    return result


def _verified_stocks(stocks: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """代码必须在本地名称索引里查得到，避免 LLM 编造；名字不一致时用本地名称。"""
    from src.services.stock_name_index import name_of

    verified: List[Dict[str, str]] = []
    for entry in stocks:
        code = entry.get("code") or ""
        if code:
            local_name = name_of(code)
            if not local_name:
                continue
            verified.append({**entry, "name": local_name})
        else:
            verified.append(entry)
    return verified


def select_pushes(
    evaluations: Dict[str, Dict[str, Any]],
    items_by_id: Dict[str, Dict[str, Any]],
    *,
    min_strength: int,
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for item_id, evaluation in evaluations.items():
        item = items_by_id.get(item_id)
        if not item or not evaluation.get("important"):
            continue
        if int(evaluation.get("strength") or 0) < min_strength:
            continue
        rows.append((item, evaluation))
    rows.sort(key=lambda pair: (-int(pair[1].get("strength") or 0), str(pair[0].get("published_at") or "")))
    return rows


# ---------------------------------------------------------------- 消息与落盘


def _stars(strength: int) -> str:
    strength = min(5, max(1, int(strength or 1)))
    return "★" * strength + "☆" * (5 - strength)


def format_message(item: Dict[str, Any], evaluation: Dict[str, Any]) -> str:
    category = evaluation.get("category") or CATEGORY_LABELS.get(str(item.get("category")), "快讯")
    lines = [
        f"📰 {category}快讯 · {item.get('published_at') or ''} · {item.get('source_label') or item.get('source') or ''}".strip(),
        f"**{_clean_text(item.get('title'), 120)}**",
        f"力度 {_stars(evaluation.get('strength'))} {evaluation.get('strength')}/5"
        + (f" · {evaluation.get('horizon')}" if evaluation.get("horizon") else ""),
    ]
    if evaluation.get("thesis"):
        lines.append(f"解读：{evaluation['thesis']}")
    if evaluation.get("sectors"):
        lines.append(f"利好方向：{'、'.join(evaluation['sectors'])}")
    stocks = _verified_stocks(evaluation.get("stocks") or [])
    if stocks:
        parts = []
        for stock in stocks:
            code = stock.get("code") or ""
            label = f"{stock.get('name') or ''}" + (f"({code})" if code else "")
            reason = f"（{stock['reason']}）" if stock.get("reason") else ""
            parts.append(f"{label}{reason}")
        lines.append(f"相关个股：{'；'.join(parts)}")
    if evaluation.get("risk"):
        lines.append(f"风险：{evaluation['risk']}")
    summary = _clean_text(item.get("summary"), 160)
    if summary and normalize_title(summary) not in normalize_title(item.get("title")):
        lines.append(f"原文：{summary}")
    url = str(item.get("url") or "").strip()
    if url:
        lines.append(f"[查看原文]({url})")
    lines.append("（AI 解读，仅作观察，不构成投资建议）")
    return "\n".join(lines)


def daily_path(date_str: str) -> Path:
    return STATE_DIR / f"flash_{date_str.replace('-', '')}.json"


def load_daily(date_str: str) -> Dict[str, Any]:
    path = daily_path(date_str)
    if not path.is_file():
        return {"date": date_str, "items": []}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"date": date_str, "items": []}
    return payload if isinstance(payload, dict) else {"date": date_str, "items": []}


def append_daily(date_str: str, records: Iterable[Dict[str, Any]]) -> Path:
    payload = load_daily(date_str)
    rows = list(payload.get("items") or [])
    index = {str(row.get("id")): position for position, row in enumerate(rows)}
    for record in records:
        item_id = str(record.get("id") or "")
        if not item_id:
            continue
        if item_id in index:
            rows[index[item_id]] = {**rows[index[item_id]], **record}
        else:
            rows.append(record)
            index[item_id] = len(rows) - 1
    payload["items"] = rows[-DAILY_RECORD_LIMIT:]
    payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
    path = daily_path(date_str)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path


# ---------------------------------------------------------------- 限流与主流程


def push_allowed(state: Dict[str, Any], now: datetime, config: FlashConfig) -> bool:
    pushes = [dt for dt in (_parse_dt(value) for value in state.get("pushes") or []) if dt]
    hour_count = sum(1 for dt in pushes if dt >= now - timedelta(hours=1))
    day_count = sum(1 for dt in pushes if dt.date() == now.date())
    return hour_count < config.max_pushes_per_hour and day_count < config.max_pushes_per_day


def run_once(
    *,
    config: FlashConfig,
    state: Dict[str, Any],
    fetch_items: Callable[[FlashConfig], List[Dict[str, Any]]],
    evaluate: Optional[Callable[[List[Dict[str, Any]]], Dict[str, Dict[str, Any]]]],
    send: Optional[Callable[[str], bool]],
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """跑一轮：抓取 → 去重/过滤 → LLM 评估 → 限流推送。

    ``fetch_items`` / ``evaluate`` / ``send`` 通过参数注入，测试时不联网、不发飞书。
    """
    now = now or datetime.now()
    date_str = now.date().isoformat()
    summary: Dict[str, Any] = {
        "at": now.isoformat(timespec="seconds"),
        "fetched": 0,
        "candidates": 0,
        "evaluated": 0,
        "pushed": 0,
        "would_push": 0,
        "failed": 0,
        "rate_limited": 0,
        "pending_retry": 0,
        "bootstrapped_skipped": 0,
        "error": "",
    }

    # 1) 先补发上一轮失败的推送
    pending = list(state.get("pending") or [])
    if pending and send and not config.dry_run:
        remaining = []
        retried_ids = []
        stamp = now.isoformat(timespec="seconds")
        for entry in pending:
            if send(str(entry.get("message") or "")):
                state.setdefault("pushes", []).append(stamp)
                summary["pending_retry"] += 1
                if entry.get("id"):
                    retried_ids.append(str(entry.get("id")))
            else:
                remaining.append(entry)
        state["pending"] = remaining
        if retried_ids:
            append_daily(date_str, [{"id": item_id, "pushed_at": stamp} for item_id in retried_ids])

    # 2) 抓取与候选
    try:
        items = list(fetch_items(config) or [])
    except Exception as exc:  # noqa: BLE001 - 单轮失败下一轮重试
        summary["error"] = f"fetch: {type(exc).__name__}: {exc}"[:200]
        return summary
    summary["fetched"] = len(items)

    # 首次启动只评估最近 fresh_minutes 的条目：避免一装上就把昨天的旧闻全推一遍
    if items and not state.get("bootstrapped"):
        cutoff = now - timedelta(minutes=config.fresh_minutes)
        fresh: List[Dict[str, Any]] = []
        stale_ids: List[str] = []
        for item in items:
            published = parse_published(item.get("published_at"))
            if published and published < cutoff:
                stale_ids.append(news_id(item))
            else:
                fresh.append(item)
        mark_seen(state, stale_ids, now)
        state["bootstrapped"] = True
        summary["bootstrapped_skipped"] = len(stale_ids)
        items = fresh

    candidates, skipped = build_candidates(items, state, max_items=config.max_items)
    mark_seen(state, skipped, now)
    summary["candidates"] = len(candidates)
    if not candidates:
        return summary

    # 3) LLM 评估
    if evaluate is None:
        for item in candidates:
            bump_attempt(state, item["id"], now)
        summary["error"] = "未配置 LLM 评估（--no-llm）"
        return summary
    try:
        evaluations = evaluate(candidates) or {}
    except Exception as exc:  # noqa: BLE001 - 失败重试，不推送未解读原文
        for item in candidates:
            bump_attempt(state, item["id"], now)
        summary["error"] = f"evaluate: {type(exc).__name__}: {exc}"[:200]
        return summary

    by_id = {item["id"]: item for item in candidates}
    records: List[Dict[str, Any]] = []
    for item_id, evaluation in evaluations.items():
        item = by_id.get(item_id)
        if not item:
            continue
        mark_seen(state, [item_id], now)
        records.append(
            {
                "id": item_id,
                "published_at": item.get("published_at"),
                "source": item.get("source"),
                "source_label": item.get("source_label"),
                "title": item.get("title"),
                "summary": item.get("summary"),
                "url": item.get("url"),
                "category": item.get("category"),
                "evaluation": evaluation,
                "pushed_at": None,
            }
        )
    summary["evaluated"] = len(records)
    for item in candidates:
        if item["id"] not in evaluations:
            bump_attempt(state, item["id"], now)

    # 4) 达标推送（力度优先；小时/每日限流）
    for item, evaluation in select_pushes(evaluations, by_id, min_strength=config.min_strength):
        if not push_allowed(state, now, config):
            summary["rate_limited"] += 1
            continue
        message = format_message(item, evaluation)
        if config.dry_run or send is None:
            summary["would_push"] += 1
            continue
        if send(message):
            state.setdefault("pushes", []).append(now.isoformat(timespec="seconds"))
            summary["pushed"] += 1
            for record in records:
                if record["id"] == item["id"]:
                    record["pushed_at"] = now.isoformat(timespec="seconds")
        else:
            state.setdefault("pending", []).append(
                {
                    "id": item["id"],
                    "message": message,
                    "created_at": now.isoformat(timespec="seconds"),
                }
            )
            summary["failed"] += 1

    append_daily(date_str, records)
    return summary


# ---------------------------------------------------------------- 默认取数


def fetch_latest_news(config: FlashConfig) -> List[Dict[str, Any]]:
    """抓取最新快讯（东财/同花顺）；只保留今天与昨天的条目，避免旧闻重推。"""
    import importlib.util

    script_path = PROJECT_ROOT / "scripts" / "fetch_market_news.py"
    spec = importlib.util.spec_from_file_location("fetch_market_news", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("找不到 scripts/fetch_market_news.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = module.build_news(
        datetime.now().date().isoformat(),
        sources=list(config.sources),
        per_source=80,
        total=160,
    )
    today = datetime.now().date().isoformat()
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
    return [
        item
        for item in payload.get("items") or []
        if str(item.get("published_date") or "") in (today, yesterday)
    ]
