# -*- coding: utf-8 -*-
"""炸板窗口分析：炸板瞬间成交、开板后累计成交、以及分档买卖结构。

## 口径（2026-12-16 补充封板成交）

- `seal_trade_amount` / `seal_trade_ratio`：**封板成交额**——首次封板后，在涨停价上成交的累计金额
  及其占全天比例；只统计涨停价成交，不含炸板回落。它是买卖双边成交额，不是未成交封单，也不是净流入；
- `seal_buy_amount` / `seal_sell_amount`、`seal_big_buy_amount` / `seal_big_sell_amount`：封板期间主动买/卖盘
  和其中 ≥20 万的 3 秒快照成交额（近似大单方向，历史 5 分钟线无方向）；
- `moment_amount` / `moment_ratio`：**首次炸板瞬间**——首次跌破涨停价后 5 分钟内、价格低于涨停价的成交额
  及其占全天比例（2026-11-11 口径，仅作短时参考）；
- `open_amount` / `open_ratio`：开板后**至收盘**价格低于涨停价的累计成交（旧口径，仅作参考，不参与打分）；
- `super_net` / `big_net`：开板后分档买卖净额（超大单 ≥100 万、大单 20~100 万），用来判断
  「是大单在接，还是大单在卖、散户在接」。

## 取数

1. 东财 3 秒分笔（`stock_intraday_em`）——只用于**当天**（分笔接口只返回最近交易日，
   补历史日会串日期）；含买卖方向；
2. 东财不可用时退回**腾讯分笔**（`stock_zh_a_tick_tx_js`），同样只用于当天；
3. 历史交易日用 5 分钟线（`stock_zh_a_hist_min_em`）：`moment` = 首次「最高≥涨停价且收盘<涨停价」那根
   5 分钟 bar 的成交额，`open` = 之后仍低于涨停价的 bar 之和；无买卖方向。

注意：分笔是 3 秒快照聚合，单笔金额会被放大，"小单"统计不可靠；因此只信 `super_net`/`big_net` 的方向。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "break_window"
SCHEMA = 3
SUPER_THRESHOLD = 1_000_000
BIG_THRESHOLD = 200_000
MOMENT_MINUTES = 5


def _cache_path(code: str, date: str) -> Path:
    return CACHE_DIR / f"{code}_{date.replace('-', '')}.json"


def _legacy_cache_path(as_of: str, code: str, date: str) -> Path:
    return CACHE_DIR / as_of.replace("-", "") / f"{code}_{date.replace('-', '')}.json"


def _load(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if payload.get("schema") == SCHEMA else None


def _save(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _latest_trade_date() -> Optional[str]:
    try:
        from sqlalchemy import text

        from src.storage import DatabaseManager

        db = DatabaseManager.get_instance()
        with db.session_scope() as session:
            value = session.execute(text("select max(date) from stock_daily")).scalar()
        return str(value)[:10] if value else None
    except Exception:  # noqa: BLE001
        return None


def _is_today(date: str) -> bool:
    """分笔接口只给最近交易日：只有分析日=自然日当天才敢用，否则会拿错日期的成交。"""
    return date == datetime.now().date().isoformat()


def seal_time_str(value: Any) -> str:
    """东财首封时间 94025 / 131354 → HH:MM:SS；已格式化（09:40:25）时原样规范。"""
    if not value:
        return ""
    if isinstance(value, str) and ":" in value:
        parts = value.strip().split(":")
        if 2 <= len(parts) <= 3 and all(part.strip().isdigit() for part in parts):
            hour, minute = int(parts[0]), int(parts[1])
            second = int(parts[2]) if len(parts) == 3 else 0
            if 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59:
                return f"{hour:02d}:{minute:02d}:{second:02d}"
        return ""
    try:
        text = str(int(float(value))).zfill(6)
    except (TypeError, ValueError):
        return ""
    return f"{text[:2]}:{text[2:4]}:{text[4:6]}"


# ---------------------------------------------------------------- 取数


def _fetch_tick_em(code: str):
    import akshare as ak

    from src.services.em_guard import em_call

    return em_call(ak.stock_intraday_em, symbol=code)


def _fetch_tick_tx(code: str):
    import akshare as ak

    market = "sh" if code.startswith(("6", "5", "9")) else ("bj" if code.startswith(("4", "8")) else "sz")
    return ak.stock_zh_a_tick_tx_js(symbol=f"{market}{code}")


def _fetch_min5(code: str, date: str, as_of: str):
    import akshare as ak

    from src.services.em_guard import em_call

    return em_call(
        ak.stock_zh_a_hist_min_em,
        symbol=code,
        start_date=f"{date} 09:30:00",
        end_date=f"{as_of} 15:00:00",
        period="5",
        adjust="",
    )


def _tick_rows(frame: Any, source: str) -> List[Tuple[str, float, float, str]]:
    """统一成 [(time, price, amount, side)]。"""
    rows: List[Tuple[str, float, float, str]] = []
    if frame is None or len(frame) == 0:
        return rows
    if source == "em":
        for _, row in frame.iterrows():
            try:
                moment = str(row.get("时间"))
                if moment < "09:25:00":
                    continue  # 东财分笔含 09:15~09:25 集合竞价虚拟撮合快照，不是真实成交
                price = float(row.get("成交价"))
                amount = price * float(row.get("手数")) * 100
            except (TypeError, ValueError):
                continue
            if amount > 0:
                rows.append((moment, price, amount, str(row.get("买卖盘性质") or "")))
    else:
        for _, row in frame.iterrows():
            try:
                price = float(row.get("成交价格"))
                amount = float(row.get("成交金额"))
            except (TypeError, ValueError):
                continue
            if amount > 0:
                rows.append((str(row.get("成交时间")), price, amount, str(row.get("性质") or "")))
    rows.sort(key=lambda item: item[0])
    return rows


def _seal_stats(
    rows: List[Tuple[str, float, float, str]], limit_price: float, start_time: str
) -> Dict[str, Any]:
    """首次封板后在涨停价成交的金额，以及主动买/卖和大单方向。

    ``amount`` 是买卖双边成交额（不是未成交封单，也不是净流入）；``side`` 来自分笔的
    买卖盘性质，3 秒快照会放大单笔金额，大单只作方向参考。
    """
    seal_amount = 0.0
    buy_amount = 0.0
    sell_amount = 0.0
    big_buy_amount = 0.0
    big_sell_amount = 0.0
    for moment, price, amount, side in rows:
        if start_time and moment < start_time:
            continue
        if price < limit_price - 1e-6:
            continue
        seal_amount += amount
        if side == "买盘":
            buy_amount += amount
            if amount >= BIG_THRESHOLD:
                big_buy_amount += amount
        elif side == "卖盘":
            sell_amount += amount
            if amount >= BIG_THRESHOLD:
                big_sell_amount += amount
    return {
        "seal_trade_amount": seal_amount,
        "seal_buy_amount": buy_amount,
        "seal_sell_amount": sell_amount,
        "seal_big_buy_amount": big_buy_amount,
        "seal_big_sell_amount": big_sell_amount,
    }


def _analyze_ticks(rows: List[Tuple[str, float, float, str]], limit_price: float, seal_t: str) -> Dict[str, Any]:
    total = sum(amount for _, _, amount, _ in rows)
    if not rows or not total:
        return {"status": "missing", "reason": "分笔为空"}

    touched_time = next((moment for moment, price, _, _ in rows if price >= limit_price - 1e-6), "")
    seal_stats = _seal_stats(rows, limit_price, seal_t or touched_time)
    seal_ratio = round(seal_stats["seal_trade_amount"] / total, 4) if total else None
    break_time = ""
    start_index = 0
    # 只有「封上过再跌回涨停价下方」才算炸板：开盘/盘中低于涨停价但从未触板，
    # 不能记成 09:25 炸板（2026-11-26 实测：301112 首封 09:35，旧版误报 09:25:00）。
    sealed = False
    for index, (moment, price, _, _) in enumerate(rows):
        if seal_t and moment < seal_t:
            continue
        if price >= limit_price - 1e-6:
            sealed = True
            continue
        if sealed:
            break_time = moment
            start_index = index
            break
    if not break_time:
        return {
            "status": "ok",
            "total_amount": total,
            "limit_up_broken": False,
            "touched_time": touched_time,
            "break_time": "",
            "moment_amount": 0.0,
            "moment_ratio": 0.0,
            "open_amount": 0.0,
            "open_ratio": 0.0,
            "super_net": None,
            "big_net": None,
            "seal_trade_amount": seal_stats["seal_trade_amount"],
            "seal_trade_ratio": seal_ratio,
            "seal_buy_amount": seal_stats["seal_buy_amount"],
            "seal_sell_amount": seal_stats["seal_sell_amount"],
            "seal_big_buy_amount": seal_stats["seal_big_buy_amount"],
            "seal_big_sell_amount": seal_stats["seal_big_sell_amount"],
        }

    try:
        start_dt = datetime.strptime(break_time, "%H:%M:%S")
        end_moment = (start_dt + timedelta(minutes=MOMENT_MINUTES)).strftime("%H:%M:%S")
    except ValueError:
        end_moment = break_time

    moment_amount = 0.0
    open_amount = 0.0
    buckets = {
        "super": {"buy": 0.0, "sell": 0.0},
        "big": {"buy": 0.0, "sell": 0.0},
    }
    for moment, price, amount, side in rows[start_index:]:
        if price >= limit_price - 1e-6:
            continue  # 又回封了，不计入开板成交
        open_amount += amount
        if moment <= end_moment:
            moment_amount += amount
        bucket = "super" if amount >= SUPER_THRESHOLD else ("big" if amount >= BIG_THRESHOLD else None)
        if bucket and side in ("买盘", "卖盘"):
            buckets[bucket]["buy" if side == "买盘" else "sell"] += amount

    return {
        "status": "ok",
        "total_amount": total,
        "limit_up_broken": True,
        "touched_time": touched_time,
        "break_time": break_time,
        "moment_minutes": MOMENT_MINUTES,
        "moment_amount": moment_amount,
        "moment_ratio": round(moment_amount / total, 4) if total else None,
        "open_amount": open_amount,
        "open_ratio": round(open_amount / total, 4) if total else None,
        "super_net": buckets["super"]["buy"] - buckets["super"]["sell"],
        "big_net": buckets["big"]["buy"] - buckets["big"]["sell"],
        "seal_trade_amount": seal_stats["seal_trade_amount"],
        "seal_trade_ratio": seal_ratio,
        "seal_buy_amount": seal_stats["seal_buy_amount"],
        "seal_sell_amount": seal_stats["seal_sell_amount"],
        "seal_big_buy_amount": seal_stats["seal_big_buy_amount"],
        "seal_big_sell_amount": seal_stats["seal_big_sell_amount"],
    }


def _analyze_min5(frame: Any, date: str, limit_price: float, seal_t: str) -> Dict[str, Any]:
    if frame is None or len(frame) == 0:
        return {"status": "missing", "reason": "5 分钟线为空"}
    day_rows = frame[frame["时间"].astype(str).str[:10] == date]
    if len(day_rows) == 0:
        return {"status": "missing", "reason": f"5 分钟线不含 {date}"}

    total = float(day_rows["成交额"].sum() or 0)
    break_index: Optional[int] = None
    records = list(day_rows.itertuples())
    sealed = False
    for index, row in enumerate(records):
        moment = str(getattr(row, "时间"))[11:]
        if seal_t and moment < seal_t:
            continue
        high = float(getattr(row, "最高") or 0)
        close = float(getattr(row, "收盘") or 0)
        if high >= limit_price - 1e-6:
            sealed = True
        # 封上过之后，第一根收在涨停价下方的 bar 就是炸板（不要求当根最高摸到涨停价）
        if sealed and close < limit_price - 1e-6:
            break_index = index
            break
    seal_amount = 0.0
    for row in records:
        moment = str(getattr(row, "时间"))[11:]
        if seal_t and moment < seal_t:
            continue
        high = float(getattr(row, "最高") or 0)
        close = float(getattr(row, "收盘") or 0)
        if high >= limit_price - 1e-6 and close >= limit_price - 1e-6:
            seal_amount += float(getattr(row, "成交额") or 0)
    seal_ratio = round(seal_amount / total, 4) if total else None
    if break_index is None:
        return {
            "status": "ok",
            "total_amount": total,
            "limit_up_broken": False,
            "moment_amount": 0.0,
            "moment_ratio": 0.0,
            "open_amount": 0.0,
            "open_ratio": 0.0,
            "super_net": None,
            "big_net": None,
            "seal_trade_amount": seal_amount,
            "seal_trade_ratio": seal_ratio,
            "seal_buy_amount": None,
            "seal_sell_amount": None,
            "seal_big_buy_amount": None,
            "seal_big_sell_amount": None,
        }
    moment_amount = float(getattr(records[break_index], "成交额") or 0)
    open_amount = 0.0
    for row in records[break_index:]:
        close = float(getattr(row, "收盘") or 0)
        if close < limit_price - 1e-6:
            open_amount += float(getattr(row, "成交额") or 0)
    return {
        "status": "ok",
        "total_amount": total,
        "limit_up_broken": True,
        "break_time": str(getattr(records[break_index], "时间"))[11:],
        "moment_minutes": 5,
        "moment_amount": moment_amount,
        "moment_ratio": round(moment_amount / total, 4) if total else None,
        "open_amount": open_amount,
        "open_ratio": round(open_amount / total, 4) if total else None,
        "super_net": None,
        "big_net": None,
        "seal_trade_amount": seal_amount,
        "seal_trade_ratio": seal_ratio,
        "seal_buy_amount": None,
        "seal_sell_amount": None,
        "seal_big_buy_amount": None,
        "seal_big_sell_amount": None,
    }


# ---------------------------------------------------------------- 对外


def load_cached_window(code: str, date: str) -> Optional[Dict[str, Any]]:
    """只读已算好的炸板窗口（不触发取数），供首页/复盘展示用。"""
    if not code or not date:
        return None
    return _load(_cache_path(str(code).zfill(6), date))


def analyze_break_window(
    code: str,
    date: str,
    limit_price: Optional[float],
    first_seal: Any,
    *,
    as_of: Optional[str] = None,
    refresh: bool = False,
) -> Dict[str, Any]:
    """炸板瞬间成交 + 开板累计 + 分档净额。"""
    code = str(code).zfill(6)
    as_of = as_of or _latest_trade_date() or date
    if not limit_price:
        return {"status": "missing", "reason": "缺涨停价"}
    path = _cache_path(code, date)
    if not refresh:
        cached = _load(path) or _load(_legacy_cache_path(as_of, code, date))
        if cached:
            return cached

    seal_t = seal_time_str(first_seal)
    payload: Dict[str, Any]
    method = "none"

    if _is_today(date):
        rows: List[Tuple[str, float, float, str]] = []
        source = ""
        for source_name, fetcher in (("em", _fetch_tick_em), ("tx", _fetch_tick_tx)):
            try:
                rows = _tick_rows(fetcher(code), source_name)
            except Exception:  # noqa: BLE001 - 依次降级
                rows = []
            if rows:
                source = source_name
                break
        if rows:
            payload = _analyze_ticks(rows, float(limit_price), seal_t)
            method = f"tick_{source}"
        else:
            payload = {"status": "missing", "reason": "东财/腾讯分笔均不可用"}
    else:
        try:
            payload = _analyze_min5(_fetch_min5(code, date, as_of), date, float(limit_price), seal_t)
            method = "min5"
        except Exception as exc:  # noqa: BLE001
            payload = {"status": "missing", "reason": str(exc)[:200]}

    payload.update(
        {
            "schema": SCHEMA,
            "code": code,
            "date": date,
            "as_of": as_of,
            "method": method,
            "seal_time": seal_t,
            "seal_known": bool(seal_t),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    if payload.get("status") == "ok":
        payload["limitations"] = [
            "封板成交额 = 首次封板后在涨停价成交的累计金额（买卖双边，不是未成交封单/净流入）；封板大单买 = 主动买盘中 ≥20 万的 3 秒快照成交额（近似）",
            "炸板瞬间 = 首次跌破涨停价后 5 分钟内成交；开板累计 = 开板至收盘（旧口径，仅参考）"
            + ("；首封时间缺失，按首次触板时间处理" if not seal_t else ""),
            "分笔为 3 秒快照聚合，单笔金额被放大，小单统计不可靠；只用超大单/大单方向与封板大单买近似",
            "历史交易日用 5 分钟线，只有金额、没有买卖方向；封板成交额按收在涨停价的 5 分钟 bar 近似",
        ]
        _save(path, payload)
    return payload


def batch_analyze(events: List[Dict[str, Any]], as_of: str, *, max_workers: int = 3) -> Dict[str, Dict[str, Any]]:
    from concurrent.futures import ThreadPoolExecutor

    results: Dict[str, Dict[str, Any]] = {}

    def run(item: Dict[str, Any]) -> None:
        key = f"{item.get('code')}_{item.get('break_date')}"
        results[key] = analyze_break_window(
            item.get("code"),
            item.get("break_date"),
            item.get("limit_price"),
            item.get("first_seal"),
            as_of=as_of,
        )

    if events:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            list(pool.map(run, events))
    return results
