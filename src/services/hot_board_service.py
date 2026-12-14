# -*- coding: utf-8 -*-
"""今日热榜：东财人气榜 + 飙升榜 + 个股热度关键词 + AI 归纳「为什么热」。

用户口径（2026-11-27）：
「东方财富有热板，就是最热的股票……你添加一下关于几个热板的显示到每日复盘，
同时要知道为啥热，也就是 ai 分析」。

三层数据：

1. **人气榜**（`stock_hot_rank_em`）：东财 App 上被看得最多的 100 只，代表散户注意力；
2. **飙升榜**（`stock_hot_up_em`）：排名较昨日提升最多的 100 只，代表**新进注意力**
   ——比人气榜更早，往往是当天/次日盘面的先行指标；
3. **热度关键词**（`stock_hot_keyword_em`，逐只）：东财给每只票绑定的概念标签与热度值，
   直接回答「为什么这只票被搜」——例如华胜天成 → 算力 4272 / 信创 1633。

热度关键词贵在**客观**（是平台给的标签+热度，不是模型编的）；AI 只做归纳与排序，
不臆造原因。重复上榜、排名跃迁、热度关键词集中度三类信号一起看。

产物：``data/cache/hot_board/hot_<YYYYMMDD>.json``（同日重跑覆盖，幂等）。
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "hot_board"
COMPANY_NEWS_DIR = PROJECT_ROOT / "data" / "cache" / "company_news"
SCHEMA = 2
DEFAULT_TOP = 15
KEYWORD_TOP = 2
EM_F10_CONCEPT_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CoreConception/PageAjax"
# 热度关键词只给「最热」的几个（常是算力/东数西算），会漏掉华为、DeepSeek 这类
# 东财核心题材里的标签；再读一次 F10 的所属板块，只保留题材词，去掉行业/地域/状态。
EM_THEME_HINTS = (
    "概念", "华为", "昇腾", "鲲鹏", "鸿蒙", "算力", "AI", "人工智能", "智能",
    "DeepSeek", "ChatGPT", "信创", "数据", "网络安全", "软件", "云", "大数据",
    "物联网", "区块链", "支付", "机器人", "芯片", "半导体", "存储", "光通信",
    "卫星", "军工", "军民融合", "新能源", "燃料电池", "氢能", "电池", "光伏",
    "储能", "电力", "虚拟电厂", "电网", "国企改革", "央企改革", "创投",
    "工业互联网", "元宇宙", "空间计算", "字节", "快手", "拼多多", "小红书",
    "百度", "阿里", "腾讯", "英伟达", "5G", "6G", "通信", "CPO", "PCB",
    "光模块", "液冷", "数据中心", "IDC", "智算", "AIGC", "智能体", "数字经济",
    "国产软件", "智慧城市", "移动支付", "AIDC",
)
EM_GENERIC_BOARD_WORDS = (
    "板块", "昨日", "今日", "近期", "百日新高", "破增发价", "连续亏损",
    "股权分散", "题材股", "融资融券", "沪股通", "深股通", "标准普尔", "富时罗素",
    "预增", "预减", "减持", "高送转", "小盘股", "大盘股", "微盘股", "高市盈率",
    "低市盈率", "破净", "次新股", "创业板综", "深成500", "中证", "上证", "沪深",
    "证金", "汇金", "社保", "QFII", "基金重仓", "机构重仓", "龙虎榜", "高换手",
    "振幅", "涨停", "连板", "首板", "st", "退市",
)

# 东财热榜分两步取数，两步的稳定性完全不同：
# - 榜单：App 接口 emappdata（只回代码 + 排名），实测稳定；
# - 报价：push2 接口（名称/最新价/涨跌幅），是我们请求最密的域名，
#   盘中最容易 `RemoteDisconnected`——一旦它挂了，akshare 会让整组榜单消失。
# 所以报价只当**展示增强**：失败就退回本地（参考列表给名称、stock_daily 给涨跌幅），
# 榜单本身照常出。
EM_APP_BASE = "https://emappdata.eastmoney.com/stockrank"
EM_RANK_ENDPOINT = "getAllCurrentList"
EM_UP_ENDPOINT = "getAllHisRcList"
EM_QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
EM_UT = "f057cbcbce2a86e2866ab8877db1d059"
EM_RANK_PAYLOAD: Dict[str, Any] = {
    "appId": "appId01",
    "globalId": "786e4c21-70dc-435a-93bb-38",
    "marketType": "",
    "pageNo": 1,
    "pageSize": 100,
}
# 裸 requests 的默认 UA 是东财最先掐的对象；带上 App/网页口径的头更像正常客户端
EM_HEADERS: Dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    ),
    "Referer": "https://guba.eastmoney.com/rank/",
    "Accept": "*/*",
}
FETCH_TIMEOUT = 10.0
FETCH_ATTEMPTS = 3
# 1s / 4s 两段退避（第三次就是最后一次），加抖动避免与其他任务同拍
FETCH_BACKOFF = (1.0, 4.0)
REFERENCE_CSV = PROJECT_ROOT / "data" / "cache" / "reference" / "tushare_stock_basic_list.csv"
DB_PATH = PROJECT_ROOT / "data" / "stock_analysis.db"


class HotBoardFetchError(RuntimeError):
    """热榜取数失败（已按退避重试过）。message 已是能直接展示的人话原因。"""


def _cache_path(as_of: str) -> Path:
    return CACHE_DIR / f"hot_{as_of.replace('-', '')}.json"


def failed_cache_path(as_of: str) -> Path:
    """整组抓取失败时的留证文件；正常快照存在时它不该覆盖数据。"""
    return _cache_path(as_of).with_suffix(".failed.json")


def resolve_quote_date(day: str, *, max_back: int = 10) -> str:
    """把「热度快照日」对齐到它对应的行情交易日。

    用户口径（2026-11-28，周六）：「行情要交易日，热板等新闻啥的，可以显示当天的」。
    热榜本身（被看次数排名、热度关键词、快讯）周六也在变，所以快照允许按自然日存；
    但涨幅、涨停/炸板、连板、换手、近 5 日涨幅这些是行情，周末没有交易，
    必须回到上一交易日（例如 11-28 周六 → 11-27 周五）。

    优先用离线交易日历（``src.core.trading_calendar``），拿不到时按工作日粗判，
    两种都失败则原样返回（宁可不标也不伪造日期）。
    """
    text = str(day or "").strip()[:10]
    if not text:
        return ""
    try:
        from datetime import date as _date
        from datetime import timedelta

        from src.core.trading_calendar import get_trading_sessions

        current = _date.fromisoformat(text)
        for _ in range(max(1, max_back)):
            if get_trading_sessions("cn", current, current):
                return current.isoformat()
            current -= timedelta(days=1)
        return text
    except Exception:  # noqa: BLE001 - 日历不可用只退化到「跳过周末」
        try:
            from datetime import date as _date
            from datetime import timedelta

            current = _date.fromisoformat(text)
            for _ in range(max(1, max_back)):
                if current.weekday() < 5:
                    return current.isoformat()
                current -= timedelta(days=1)
        except ValueError:
            return text
        return text


def _env_int(name: str, default: int, *, minimum: int = 1, maximum: int = 100) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, value))


def normalize_code(value: Any) -> str:
    """``SZ002242`` / ``002242`` / ``sz002242`` / ``600410.SH`` → ``002242``/``600410``。

    后面两种是 LLM 偶尔会吐出来的写法，不归一化就会导致逐只原因对不上代码，
    整批退回证据原文（reason_status=ok 但 why_src 全是 evidence）。
    """
    text = str(value or "").strip().upper()
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) > 6 and text[:2] in ("SZ", "SH", "BJ"):
        text = text[2:]
    return text.zfill(6) if text.isdigit() else text


def _num(value: Any) -> Optional[float]:
    try:
        import math

        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# ---------------------------------------------------------------- 取数


def describe_fetch_error(exc: BaseException) -> str:
    """把底层网络异常翻成一句能直接放到页面上的原因。"""
    if isinstance(exc, HotBoardFetchError):
        return str(exc)
    text = f"{type(exc).__name__}: {exc}"
    if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
        return "东财主动断开连接（盘中限流或代理拦截）"
    if "ReadTimeout" in text or "ConnectTimeout" in text or "timed out" in text:
        return "请求东财超时"
    if "SSL" in text or "ProxyError" in text:
        return "TLS/代理异常"
    return text[:80]


def _http_request(method: str, url: str, **kwargs: Any) -> Any:
    """单次 HTTP 请求（独立成函数，测试可替换；统一带 App 口径头与超时）。"""
    import requests

    return requests.request(method, url, headers=EM_HEADERS, timeout=FETCH_TIMEOUT, **kwargs)


def _request_with_retry(method: str, url: str, *, call_name: str, **kwargs: Any) -> Any:
    """带退避重试的请求。

    原来 akshare 是裸 ``requests`` + 无超时，外面套 ``attempts=2 / backoff 1s``，
    两次都落在同一个限流窗口里，于是整组榜单直接归零。这里改成 3 次、
    1s→4s 退避并加抖动，同时给每次请求 10s 硬超时。
    """
    last_exc: Optional[BaseException] = None
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            response = _http_request(method, url, **kwargs)
            status = int(getattr(response, "status_code", 200) or 200)
            if status >= 500:
                raise RuntimeError(f"HTTP {status}")
            return response
        except Exception as exc:  # noqa: BLE001 - 网络异常统一按重试处理
            last_exc = exc
            if attempt >= FETCH_ATTEMPTS:
                break
            delay = FETCH_BACKOFF[min(attempt - 1, len(FETCH_BACKOFF) - 1)] + random.uniform(0, 0.4)
            logger.warning(
                "[热榜] %s 第 %d/%d 次失败，%.1fs 后重试：%s",
                call_name,
                attempt,
                FETCH_ATTEMPTS,
                delay,
                describe_fetch_error(exc),
            )
            time.sleep(delay)
    reason = describe_fetch_error(last_exc or RuntimeError("未知错误"))
    raise HotBoardFetchError(f"{call_name} 连试 {FETCH_ATTEMPTS} 次仍失败：{reason}") from last_exc


def _rank_entries(endpoint: str, *, call_name: str) -> List[Dict[str, Any]]:
    """东财 App 榜单接口 → ``[{code, rank, rank_jump}]``（只回代码和排名，没有名称）。"""
    response = _request_with_retry(
        "POST", f"{EM_APP_BASE}/{endpoint}", call_name=call_name, json=EM_RANK_PAYLOAD
    )
    try:
        body = response.json()
    except ValueError as exc:
        raise HotBoardFetchError(f"{call_name} 返回的不是 JSON") from exc
    items = (body or {}).get("data") or []
    if not items:
        raise HotBoardFetchError(f"{call_name} 返回空榜单")
    entries: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = normalize_code(item.get("sc"))
        if not code:
            continue
        jump = item.get("hrc")
        entries.append(
            {
                "code": code,
                "rank": int(_num(item.get("rk")) or 0),
                "rank_jump": int(_num(jump)) if jump is not None else None,
            }
        )
    if not entries:
        raise HotBoardFetchError(f"{call_name} 榜单里没有可识别的代码")
    return entries


def _code_secid(code: str) -> str:
    """6 位代码 → 东财 secid（``0.``=深/北，``1.``=沪）。"""
    if code.startswith(("0", "2", "4", "8", "9")):
        return f"0.{code}"
    return f"1.{code}"


def _push2_quotes(codes: Sequence[str]) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """push2 报价（名称/最新价/涨跌幅）。

    报价只是展示增强：**任何失败都只回 warning，不抛异常**，否则又变成
    「push2 挂了 → 整组热榜消失」。
    """
    quotes: Dict[str, Dict[str, Any]] = {}
    if not codes:
        return quotes, ""
    warning = ""
    for start in range(0, len(codes), 50):
        chunk = list(codes[start : start + 50])
        params = {
            "ut": EM_UT,
            "fltt": "2",
            "invt": "2",
            "fields": "f14,f3,f12,f2",
            "secids": ",".join(_code_secid(code) for code in chunk),
        }
        try:
            response = _request_with_retry(
                "GET", EM_QUOTE_URL, call_name="push2", params=params
            )
            body = response.json() or {}
        except Exception as exc:  # noqa: BLE001 - 报价失败不影响榜单
            warning = describe_fetch_error(exc)
            break
        diff = (body.get("data") or {}).get("diff") or []
        for item in diff:
            if not isinstance(item, dict):
                continue
            code = normalize_code(item.get("f12"))
            if not code:
                continue
            quotes[code] = {
                "name": str(item.get("f14") or "").strip(),
                "price": _num(item.get("f2")),
                "change_pct": _num(item.get("f3")),
            }
    return quotes, warning


_LOCAL_NAME_CACHE: Dict[str, Tuple[float, Dict[str, str]]] = {}


def _local_names() -> Dict[str, str]:
    """本地参考列表（代码 → 名称）；按 mtime 缓存，push2 拿不到名称时兜底。"""
    try:
        mtime = REFERENCE_CSV.stat().st_mtime
    except OSError:
        return {}
    cached = _LOCAL_NAME_CACHE.get("cn")
    if cached and cached[0] == mtime:
        return cached[1]
    names: Dict[str, str] = {}
    try:
        import csv

        with REFERENCE_CSV.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                code = normalize_code(row.get("code") or row.get("ts_code"))
                name = str(row.get("name") or "").strip()
                if code and name:
                    names[code] = name
    except OSError:
        return {}
    _LOCAL_NAME_CACHE["cn"] = (mtime, names)
    return names


def _local_changes(quote_date: str, codes: Sequence[str]) -> Dict[str, Optional[float]]:
    """本地日线涨跌幅兜底（push2 报价挂了也能显示当日涨跌幅）。"""
    if not quote_date or not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        import sqlite3

        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                f"SELECT code, pct_chg FROM stock_daily WHERE date = ? AND code IN ({placeholders})",
                [quote_date, *codes],
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 读库失败同样只是少一列
        return {}
    return {str(code): _num(pct) for code, pct in rows}


def _build_rows(
    entries: Sequence[Dict[str, Any]],
    *,
    label: str,
    quote_date: str,
    warnings: List[str],
) -> List[Dict[str, Any]]:
    """榜单条目 → 展示行：名称/涨跌幅先取 push2，缺了用本地数据补。"""
    codes = [entry["code"] for entry in entries]
    quotes, warning = _push2_quotes(codes)
    if warning:
        warnings.append(f"{label}: 报价接口没取到，名称/涨跌幅改用本地数据 — {warning}")
    names = _local_names()
    changes = _local_changes(quote_date, codes)
    rows: List[Dict[str, Any]] = []
    for entry in entries:
        quote = quotes.get(entry["code"]) or {}
        change_pct = quote.get("change_pct")
        if change_pct is None:
            change_pct = changes.get(entry["code"])
        rows.append(
            {
                "code": entry["code"],
                "name": quote.get("name") or names.get(entry["code"], ""),
                "rank": entry["rank"],
                "price": quote.get("price"),
                "change_pct": change_pct,
            }
        )
    return rows


def _merge_warnings(items: Sequence[str]) -> List[str]:
    """同一个原因只报一次：两榜都挂了报价接口时合成「人气榜、飙升榜: …」。"""
    grouped: Dict[Tuple[str, str], List[str]] = {}
    order: List[Tuple[str, str]] = []
    for item in items:
        label, _, reason = str(item).partition(": ")
        head, _, detail = reason.partition(" — ")
        key = (head, detail)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(label)
    merged: List[str] = []
    for key in order:
        head, detail = key
        labels = "、".join(grouped[key])
        merged.append(f"{labels}: {head}" + (f" — {detail}" if detail else ""))
    return merged


def load_hot_rank(
    *,
    quote_date: str = "",
    warnings: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """东财人气榜（被看得最多的 100 只）。"""
    entries = _rank_entries(EM_RANK_ENDPOINT, call_name="人气榜")
    return _build_rows(
        entries,
        label="人气榜",
        quote_date=quote_date or datetime.now().date().isoformat(),
        warnings=warnings if warnings is not None else [],
    )


def load_hot_up(
    *,
    quote_date: str = "",
    warnings: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """东财飙升榜（排名较昨日提升最多）：比人气榜更早的新进注意力。"""
    entries = _rank_entries(EM_UP_ENDPOINT, call_name="飙升榜")
    rows = _build_rows(
        entries,
        label="飙升榜",
        quote_date=quote_date or datetime.now().date().isoformat(),
        warnings=warnings if warnings is not None else [],
    )
    for row, entry in zip(rows, entries):
        row["rank_jump"] = int(entry.get("rank_jump") or 0)
    return rows


def load_hot_keywords(code: str, *, top: int = KEYWORD_TOP) -> List[Dict[str, Any]]:
    """某只票的热度关键词（概念名 + 热度值）：直接回答「为什么它在热榜」。"""
    import akshare as ak

    market = "SH" if code.startswith(("6", "9")) else ("BJ" if code.startswith(("4", "8")) else "SZ")
    try:
        frame = ak.stock_hot_keyword_em(symbol=f"{market}{code}")
    except Exception:  # noqa: BLE001 - 单只失败不影响整张榜
        return []
    if frame is None or len(frame) == 0:
        return []
    if "热度" in frame.columns:
        frame = frame.sort_values("热度", ascending=False)
    rows: List[Dict[str, Any]] = []
    for _, row in frame.head(max(1, top)).iterrows():
        concept = str(row.get("概念名称") or "").strip()
        if not concept:
            continue
        rows.append({"concept": concept, "heat": int(_num(row.get("热度")) or 0)})
    return rows


# ---------------------------------------------------------------- 组装


def load_em_concept_boards(code: str, *, top: int = 10) -> List[str]:
    """东财 F10「所属板块」里的题材标签（含热度关键词漏掉的 DeepSeek/华为等）。

    只保留 EM_THEME_HINTS 命中的题材词，去掉行业、地域、昨日涨停、融资融券
    这类状态标签；失败返回空，不影响热榜主流程。
    """
    market = "SH" if code.startswith(("6", "9")) else ("BJ" if code.startswith(("4", "8")) else "SZ")
    try:
        # 题材标签是增强项：单次请求即可，失败就少几个标签，不拖慢整张榜。
        response = _http_request(
            "GET", EM_F10_CONCEPT_URL,
            params={"code": f"{market}{code}"},
        )
        payload = response.json()
    except Exception:  # noqa: BLE001 - 单只失败不影响整张榜
        return []
    if not isinstance(payload, dict):
        return []
    result: List[str] = []
    for row in payload.get("ssbk") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("BOARD_NAME") or "").strip()
        if not name or name in result:
            continue
        lowered = name.lower()
        if any(word.lower() in lowered for word in EM_GENERIC_BOARD_WORDS):
            continue
        if not any(word.lower() in lowered for word in EM_THEME_HINTS):
            continue
        result.append(name)
        if len(result) >= max(1, top):
            break
    return result


BASE_PULLBACK_KEY = "base_pullback"
BASE_PULLBACK_LABEL = "底部回踩再涨"


def _load_recent_bars(as_of: str, codes: Sequence[str], *, days: int = 70) -> Dict[str, List[dict]]:
    """热榜形态用：只查这几只票的近 N 根日线，读不到返回空。"""
    if not codes:
        return {}
    import sqlite3

    db_path = PROJECT_ROOT / "data" / "stock_analysis.db"
    if not db_path.is_file():
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            f"""
            with ranked as (
              select code, date, high, low, close, volume,
                     row_number() over (partition by code order by date desc) as rn
              from stock_daily
              where date <= ? and code in ({placeholders})
            )
            select code, date, high, low, close, volume
            from ranked where rn <= ? order by code, date
            """,
            (as_of, *codes, max(25, days)),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    result: Dict[str, List[dict]] = {}
    for code, date, high, low, close, volume in rows:
        result.setdefault(str(code), []).append({
            "date": date, "high": high, "low": low, "close": close, "volume": volume,
        })
    return result


def _base_pullback_pattern(bars: Sequence[dict], change_pct: Optional[float]) -> Optional[dict]:
    """底部涨起来 → 小幅回调 → 今天继续涨（用户 2026-12-13 口径）。

    只描述图形，不判断后续；概念支撑由调用方按东财标签另行要求。
    """
    if len(bars) < 25:
        return None
    if any(
        row.get("close") is None or row.get("high") is None or row.get("low") is None
        for row in bars
    ):
        return None
    closes = [float(row["close"]) for row in bars]
    highs = [float(row["high"]) for row in bars]
    lows = [float(row["low"]) for row in bars]
    ma20 = sum(closes[-20:]) / 20
    base_window = bars[-60:-10] if len(bars) >= 60 else bars[:-10]
    if len(base_window) < 15:
        return None
    base_low = min(float(row["low"]) for row in base_window if row.get("low") is not None)
    swing_slice = bars[-15:-2]
    if len(swing_slice) < 5:
        return None
    swing_high = max(float(row["high"]) for row in swing_slice if row.get("high") is not None)
    swing_offset = max(
        range(len(swing_slice)),
        key=lambda index: float(swing_slice[index].get("high") or 0.0),
    )
    swing_index = len(bars) - 15 + swing_offset
    pull_slice = bars[swing_index + 1:-1]
    if len(pull_slice) < 2:
        return None
    pull_low = min(float(row["low"]) for row in pull_slice if row.get("low") is not None)
    pull_offset = min(
        range(len(pull_slice)),
        key=lambda index: float(pull_slice[index].get("low") or 0.0),
    )
    pull_days = (swing_index + 1 + pull_offset) - swing_index
    if base_low <= 0 or swing_high <= 0 or pull_low <= 0:
        return None
    base_gain_pct = (swing_high / base_low - 1.0) * 100.0
    pullback_pct = (pull_low / swing_high - 1.0) * 100.0
    close = closes[-1]
    change = float(change_pct) if change_pct is not None else (close / closes[-2] - 1.0) * 100.0
    resume = close > swing_high or (change >= 3.0 and close > ma20)
    if not (20.0 <= base_gain_pct <= 80.0):
        return None
    if not (-15.0 <= pullback_pct <= -3.0):
        return None
    if not (2 <= pull_days <= 8):
        return None
    if pull_low < base_low * 1.05:
        return None
    if close < ma20 or not resume:
        return None
    return {
        "key": BASE_PULLBACK_KEY,
        "label": BASE_PULLBACK_LABEL,
        "base_low": round(base_low, 2),
        "swing_high": round(swing_high, 2),
        "pullback_low": round(pull_low, 2),
        "base_gain_pct": round(base_gain_pct, 1),
        "pullback_pct": round(pullback_pct, 1),
        "pullback_days": int(pull_days),
        "close": round(close, 2),
        "ma20": round(ma20, 2),
        "resume": True,
    }


def annotate_hot_patterns(rows: Sequence[Dict[str, Any]], *, quote_date: str) -> None:
    """给热榜行打形态标签；概念数为 0 的不算「有概念支撑」。"""
    codes = [str(row.get("code")) for row in rows if row.get("code")]
    bars_by_code = _load_recent_bars(quote_date, codes)
    for row in rows:
        pattern = _base_pullback_pattern(
            bars_by_code.get(str(row.get("code"))) or [],
            _num(row.get("change_pct")),
        )
        if not pattern:
            continue
        concepts = {
            str(item.get("concept") or "").strip()
            for item in row.get("keywords") or [] if isinstance(item, dict)
        }
        concepts |= {str(item).strip() for item in row.get("concept_boards") or []}
        concepts.discard("")
        if len(concepts) < 2:
            continue
        pattern["concept_count"] = len(concepts)
        pattern["score"] = round(
            pattern["base_gain_pct"] + abs(pattern["pullback_pct"]) * 2
            + len(concepts) * 2 + (10 if pattern["close"] > pattern["swing_high"] else 0),
            1,
        )
        row["pattern"] = pattern


def build_hot_board(
    as_of: str,
    *,
    top: int = DEFAULT_TOP,
    keyword_top: int = KEYWORD_TOP,
    fetch_keywords: bool = True,
    fetch_business: bool = True,
) -> Dict[str, Any]:
    """合并人气榜 + 飙升榜，补热度关键词与「做什么 / 内外销」，给出交叉信号。

    纯数据层：不调 LLM。AI 归纳由 ``enrich_with_ai`` 单独完成，便于测试与降级。
    """
    business_cache: Dict[str, Dict[str, Any]] = {}

    def business_of(code: str) -> Dict[str, Any]:
        """个股业务画像：成功缓存 30 天；离线模式只读，不触发刷新。"""
        if code in business_cache:
            return business_cache[code]
        from src.services.stock_business_service import cached_business, load_business

        payload = cached_business(code)
        if fetch_business:
            try:
                payload = load_business(code)
            except Exception as exc:  # noqa: BLE001 - 业务画像失败不影响热榜
                logger.warning("[热榜] %s 业务画像失败: %s", code, exc)
                # 保留只读缓存，单票采集失败不能擦掉旧资料。
        brief = {
            key: payload.get(key)
            for key in (
                "main_business",
                "products",
                "top_products",
                "product_report_date",
                "source",
                "updated_at",
                "main_updated_at",
                "segments_updated_at",
                "reason",
                "domestic_ratio",
                "overseas_ratio",
                "report_date",
                "status",
            )
        } if payload else {}
        business_cache[code] = brief
        return brief
    failures: List[str] = []
    warnings: List[str] = []
    rank_rows: List[Dict[str, Any]] = []
    up_rows: List[Dict[str, Any]] = []
    quote_date = resolve_quote_date(as_of)
    try:
        rank_rows = load_hot_rank(quote_date=quote_date, warnings=warnings)
    except Exception as exc:  # noqa: BLE001 - 单源失败仍可出飙升榜
        failures.append(f"人气榜: {describe_fetch_error(exc)}")
    try:
        up_rows = load_hot_up(quote_date=quote_date, warnings=warnings)
    except Exception as exc:  # noqa: BLE001
        failures.append(f"飙升榜: {describe_fetch_error(exc)}")

    merged: Dict[str, Dict[str, Any]] = {}
    for row in rank_rows:
        merged[row["code"]] = {**row, "up_rank": None, "rank_jump": None}
    for row in up_rows:
        existing = merged.get(row["code"])
        if existing:
            existing["up_rank"] = row["rank"]
            existing["rank_jump"] = row["rank_jump"]
        else:
            merged[row["code"]] = {**row, "rank": None}

    for row in merged.values():
        row["in_rank"] = bool(row.get("rank"))
        row["in_up"] = bool(row.get("up_rank"))
        # 两个榜都在 = 存量注意力 + 新进注意力同时命中，信号最强
        row["both"] = row["in_rank"] and row["in_up"]

    # 两个榜几乎不重叠（实测重叠仅 1 只）：各取各的前 N，并列展示，
    # 不能用「人气榜前 N + 飙升榜补位」否则会把飙升榜的新票全部丢掉
    rank_pool = sorted(
        (row for row in merged.values() if row.get("rank")), key=lambda row: row["rank"]
    )[: max(1, top)]
    # 人气榜：主榜（rows），逐只补热度关键词
    picked: List[Dict[str, Any]] = []
    for row in rank_pool:
        picked.append(
            {
                **row,
                "board": "rank",
                "keywords": load_hot_keywords(row["code"], top=keyword_top) if fetch_keywords else [],
                "concept_boards": load_em_concept_boards(row["code"]) if fetch_keywords else [],
                "business": business_of(row["code"]),
            }
        )
    # 飙升榜：单独一组，直接用原始飙升榜按“排名提升”排序。
    # 不能走 merged 去重——飙升榜前 100 里约 99 只同时也在人气榜前 100 内，
    # 一旦按 code 去重就只剩 1 只（2026-11-27 实测）。
    rank_by_code = {row["code"]: row for row in rank_rows}
    up_list: List[Dict[str, Any]] = []
    for row in sorted(up_rows, key=lambda item: -int(item.get("rank_jump") or 0))[: max(1, top)]:
        base = rank_by_code.get(row["code"]) or {}
        up_list.append(
            {
                **row,
                "rank": base.get("rank"),
                "both": bool(base),
                "board": "up",
                "keywords": load_hot_keywords(row["code"], top=keyword_top) if fetch_keywords else [],
                "concept_boards": load_em_concept_boards(row["code"]) if fetch_keywords else [],
                "business": business_of(row["code"]),
            }
        )

    annotate_hot_patterns(picked + up_list, quote_date=resolve_quote_date(as_of))

    # 概念集中度：两榜合计指向同一概念的次数越多 → 越是今天的真主线
    concept_counts: Dict[str, int] = {}
    for row in picked + up_list:
        for keyword in row.get("keywords") or []:
            concept = keyword["concept"]
            concept_counts[concept] = concept_counts.get(concept, 0) + 3
        for concept in row.get("concept_boards") or []:
            concept_counts[concept] = concept_counts.get(concept, 0) + 1
    hot_concepts = sorted(concept_counts.items(), key=lambda kv: -kv[1])[:8]

    return {
        "schema": SCHEMA,
        "as_of": as_of,
        "quote_date": resolve_quote_date(as_of),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": "ok" if (picked or up_list) else "limited",
        "failures": failures,
        "warnings": _merge_warnings(warnings),
        "source": "eastmoney_hot_rank",
        "rows": picked,
        "up_rows": up_list,
        "hot_concepts": [{"concept": name, "count": count} for name, count in hot_concepts],
        "coverage": {
            "rank_rows": len(rank_rows),
            "up_rows": len(up_rows),
            "picked": len(picked),
            "up_picked": len(up_list),
            "both": sum(1 for row in picked if row.get("both")),
        },
        "limitations": [
            "东财人气榜是 App 内「被看次数」排名，不是持仓，也不是资金流；"
            "顽主杯（淘股吧实盘赛）的持仓明细需登录，本仓库不抓取",
            "飙升榜是「较昨日排名提升」，可能受单条新闻或大 V 一句话放大，需人工确认",
            "热度关键词是东财给个股绑定的概念标签 + 热度值，不是官方涨因说明",
            "两榜分开读：人气榜=存量注意力（多为已在连板/大市值热度股），"
            "飙升榜=当天突然被搜（小票/新题材，常见北交所、科创板）",
        ],
    }


def is_empty_payload(payload: Optional[Dict[str, Any]]) -> bool:
    """快照里两榜都没有实际名单（抓取失败或用例空跑）。

    东财人气榜/飙升榜偶发 ``RemoteDisconnected``，此时脚本仍会写出一个
    ``status=limited``、``rows=[]`` 的快照。这种快照不能当成「今天没有热榜」，
    更不能覆盖掉当天已经成功的快照。
    """
    if not isinstance(payload, dict):
        return True
    return not (payload.get("rows") or []) and not (payload.get("up_rows") or [])


def save_hot_board(as_of: str, payload: Dict[str, Any]) -> Path:
    path = _cache_path(as_of)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 抓取失败不许把当天已有快照清空：失败留 *.failed.json 供排查，好的保留
    if is_empty_payload(payload) and not is_empty_payload(load_hot_board(as_of)):
        failed = failed_cache_path(as_of)
        failed.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        logger.warning(
            "热榜本轮抓取为空，保留 %s 的已有快照；失败记录见 %s（failures=%s）",
            as_of,
            failed.name,
            payload.get("failures"),
        )
        return path
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    # 抓到正常数据了，旧的失败留证就该清掉，否则盘中重试闸门会误判「上轮失败」
    try:
        failed_cache_path(as_of).unlink()
    except FileNotFoundError:
        pass
    return path


def last_failed_attempt(as_of: str) -> Optional[datetime]:
    """最近一次「整组抓空」的尝试时间；没失败过返回 None。

    盘中重试用：快照还没到 50 分钟的常规刷新间隔，但上一轮整体失败了，
    就允许 10 分钟后再补一次，而不是干等下一个整点。
    """
    path = failed_cache_path(as_of)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    try:
        return datetime.fromisoformat(str(payload.get("generated_at") or ""))
    except (TypeError, ValueError):
        return None


def load_hot_board(as_of: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(as_of)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    # v1 快照没有 concept_boards，字段可缺省；保留历史快照可读，不因新字段整份丢弃。
    if not isinstance(payload, dict) or payload.get("schema") not in (1, SCHEMA):
        return None
    return payload


def latest_hot_board(as_of: str) -> Optional[Dict[str, Any]]:
    """不晚于 as_of 的最近一份（历史页面绝不读未来数据）。

    空快照（两榜都没有名单）会被跳过：宁可回退到上一份有数据的快照并标 stale，
    也不让卡片直接变空——「抓取失败」和「今天没热点」是两件事。
    """
    if not CACHE_DIR.is_dir():
        return None
    compact = as_of.replace("-", "")
    candidates = sorted(
        path for path in CACHE_DIR.glob("hot_*.json") if path.stem.replace("hot_", "") <= compact
    )
    for path in reversed(candidates):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("schema") == SCHEMA:
            if is_empty_payload(payload):
                continue
            return payload
    return None


# ---------------------------------------------------------------- AI 归纳


AI_PROMPT = """你在帮 A 股短线交易者读今天的东方财富热榜。数据是客观的：人气榜排名（被看次数）、飙升榜排名（较昨日提升）、以及东财给每只票绑定的概念标签与热度值。

数据分两组，必须分开读：
- 人气榜 = 存量注意力（被看次数排名，多为已在连板/大市值的票）；
- 飙升榜 = 当天排名跃迁（突然被搜，多为小票/新题材，常见北交所、科创板）。
两榜几乎不重叠，这是正常现象，不要说「某榜数据缺失」。

任务：
1. 用一句话说清今天的主线（哪个概念在两榜合计里出现最多），并说明注意力是集中在人气榜（延续）还是飙升榜（新启动）；
2. 从两组里挑 3~5 只最值得盯的票，写明它属于哪组、榜内位置，以及概念标签说明什么；优先用能解释今天热度的题材标签（如华为、DeepSeek、算力），不要只复述热度最高的两个；
3. 指出 1 个反方风险（热度已高、涨幅已大、概念拥挤）。

硬规则：
- 不许编造概念、公告、业绩、事件，只能用我给的概念标签和涨跌幅；
- 不许把「没有飙升榜数据」当成数据缺失，只能说该组为空；
- 不许给买卖点、目标价、仓位建议；
- 中文，总长 300 字以内，用 3 段：主线 / 值得盯 / 风险。

只输出正文，不要 JSON，不要标题外的寒暄。"""


def _row_concept_tags(row: Dict[str, Any]) -> List[str]:
    """F10 题材标签在前，热度关键词在后；让总述也能看到 DeepSeek/华为。"""
    tags = [str(name) for name in row.get("concept_boards") or [] if str(name).strip()]
    for keyword in row.get("keywords") or []:
        if not isinstance(keyword, dict):
            continue
        name = str(keyword.get("concept") or "").strip()
        if not name:
            continue
        label = f"{name}({keyword.get('heat')})"
        if name not in tags and label not in tags:
            tags.append(label)
    return tags


def build_ai_prompt(payload: Dict[str, Any], *, limit: int = 12) -> str:
    def pack(row: Dict[str, Any], board: str) -> Dict[str, Any]:
        return {
            "榜单": board,
            "code": row.get("code"),
            "name": row.get("name"),
            "涨跌幅": row.get("change_pct"),
            "榜内排名": row.get("rank") if board == "人气榜" else row.get("up_rank"),
            "较昨日排名提升": row.get("rank_jump"),
            "概念标签": _row_concept_tags(row),
        }

    rank_rows = [pack(row, "人气榜") for row in (payload.get("rows") or [])[:limit]]
    up_rows = [pack(row, "飙升榜") for row in (payload.get("up_rows") or [])[:limit]]
    concepts = payload.get("hot_concepts") or []
    return (
        AI_PROMPT
        + f"\n\n交易日：{payload.get('as_of')}\n概念集中度（两榜合计）："
        + json.dumps(concepts, ensure_ascii=False)
        + "\n人气榜（存量注意力）：\n"
        + json.dumps(rank_rows, ensure_ascii=False)
        + "\n飙升榜（当天排名跃迁，新进注意力）：\n"
        + json.dumps(up_rows, ensure_ascii=False)
    )


def attach_summary(payload: Dict[str, Any], summary: Optional[str]) -> Dict[str, Any]:
    """把 AI 归纳写进快照；为空时保留数据、标注 ``summary_status``，不编内容。"""
    text = str(summary or "").strip()
    return {
        **payload,
        "ai_summary": text or None,
        "summary_status": "ok" if text else "missing",
        "summary_generated_at": datetime.now().isoformat(timespec="seconds") if text else None,
    }


# ---------------------------------------------------------------- 逐只「为什么热」
#
# 用户口径（2026-11-28）：「AI 说为什么热好像不是很详细……四川长虹我就是不知道为啥，
# 常山北明热我知道，是国产替代、华为概念」。
#
# 结论：光给个总述没用，要**逐只**说清「今天发生了什么」。所以这里先从本地已有产物
# 里攒客观证据（概念标签 / 涨停炸板与首封时间 / 近 5 日涨幅 / 相关快讯标题 /
# 龙虎榜净买），再用一次 LLM 把证据压成一句话；LLM 失败就退回证据原文，绝不编。

REASON_PROMPT = """你在给 A 股短线交易者逐只解释「这只票今天为什么被搜」。

每句话必须同时包含两块信息：
1. 【今天的事实】今天可观察的事实：涨停/涨幅、龙虎榜净买、快讯标题、近 5 日涨幅（有哪个写哪个）；
2. 【概念标签】东财给它绑定的主要 2~3 个概念，例如「DeepSeek」「华为昇腾」「算力」。
   用户就是靠这个概念标签理解「为什么热」的（例：浙大网新 = 华为/DeepSeek/算力）。
   优先用「概念标签」里区分度高的题材，不要只挑热度最高的两个。

硬规则：
- 只能用我给的事实，禁止编造公告、业绩、订单、政策、机构观点；
- 热度不等于上涨原因。报道、龙虎榜、概念只作关联，不得写成引发上涨的原因；
- 没有消息就直接写「暂无消息」，不要用「市场关注」「资金青睐」这类空话；
- 每只 ≤ 40 个汉字，中文标点；
- 只输出 JSON 数组，不要解释文字：
[{"code": "600839", "why": "…"}, …]"""


def _load_review_snapshot(as_of: str) -> Dict[str, Any]:
    """当日复盘快照（涨停/炸板，含首封时间与连板数）；读不到返回空。"""
    try:
        from src.services.market_review_service import _load_cache

        return _load_cache(as_of) or {}
    except Exception:  # noqa: BLE001 - 证据缺失不影响热榜
        return {}


def _load_news_items(as_of: str) -> List[Dict[str, Any]]:
    try:
        from scripts.fetch_market_news import load_news

        return list((load_news(as_of, fallback_latest=True) or {}).get("items") or [])
    except Exception:  # noqa: BLE001
        return []


def _load_lhb_events(as_of: str) -> Dict[str, Dict[str, Any]]:
    """当日龙虎榜**个股级**净买与上榜原因（``data/cache/lhb/events_<date>.json``）。

    不用席位表累加：同一笔成交会同时出现在买方席与卖方席，累加会重复计算。
    """
    path = PROJECT_ROOT / "data" / "cache" / "lhb" / f"events_{as_of.replace('-', '')}.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    for row in payload.get("events") or []:
        code = str(row.get("code") or "")
        if code:
            result[code] = {
                "net_buy": float(row.get("net_buy") or 0.0),
                "reason": str(row.get("reason") or ""),
            }
    return result


def _load_ret5(as_of: str, codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """近 5 / 20 日涨幅（本地行情库，只查这几只，很快）。"""
    if not codes:
        return {}
    import sqlite3

    db_path = PROJECT_ROOT / "data" / "stock_analysis.db"
    if not db_path.is_file():
        return {}
    placeholders = ",".join("?" for _ in codes)
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute(
            f"""
            with w as (
              select code, date, coalesce(close_adj, close) as close,
                     row_number() over (partition by code order by date desc) as rn
              from stock_daily
              where date <= ? and code in ({placeholders})
            )
            select code,
                   max(case when rn=1 then close end),
                   max(case when rn=6 then close end),
                   max(case when rn=21 then close end)
            from w group by code
            """,
            (as_of, *codes),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    result: Dict[str, Dict[str, Any]] = {}
    for code, last, five, twenty in rows:
        if not last or not five:
            continue
        result[str(code)] = {
            "ret5": round((last / five - 1) * 100, 2) if five else None,
            "ret20": round((last / twenty - 1) * 100, 2) if twenty else None,
        }
    return result


def _fmt_seal(row: Dict[str, Any]) -> str:
    """涨停/炸板行 → 「首封 09:35 · 3 连板」这种可核对的描述。"""
    parts: List[str] = []
    seal = row.get("first_seal") or row.get("seal_time")
    if seal:
        parts.append(f"首封 {str(seal)[:5]}")
    boards = row.get("boards") or row.get("consecutive_boards")
    if boards:
        parts.append(f"{int(boards)} 连板")
    if row.get("break_time"):
        parts.append(f"炸于 {str(row['break_time'])[:5]}")
    return " · ".join(parts)


def _copy_pool_facts(evidence: Dict[str, Any], row: Dict[str, Any]) -> None:
    """把复盘快照里已有、但之前没进热榜的字段补进 evidence。

    全部是可核对事实（连板数 / 涨停统计 / 换手 / 成交额 / 流通市值 / 行业 /
    主动性打分），不包含「涨停原因」：东财涨停池不返回该字段，
    「入选理由」只是「60日新高 / 近期多次涨停」的枚举，不能当涨因。
    """
    boards = _num(row.get("boards") or row.get("consecutive_boards"))
    if boards:
        evidence["boards"] = int(boards)
    stat = str(row.get("limit_stat") or "").strip()
    if stat:
        evidence["limit_stat"] = stat
    industry = str(row.get("industry") or "").strip()
    if industry:
        evidence["industry"] = industry
    turnover = _num(row.get("turnover"))
    if turnover is not None:
        evidence["turnover"] = round(turnover, 2)
    amount = _num(row.get("amount"))
    if amount:
        evidence["amount_yi"] = round(amount / 1e8, 2)
    float_mv = _num(row.get("float_mv"))
    if float_mv:
        evidence["float_mv_yi"] = round(float_mv / 1e8, 2)
    # 复盘快照里 initiative 是 {score, reasons…}，全量索引里已拍平成数字
    raw_score = row.get("initiative")
    score = _num(raw_score.get("score")) if isinstance(raw_score, dict) else _num(raw_score)
    if score is not None:
        evidence["initiative"] = round(score, 1)


def _load_company_news_titles(code: str, as_of: str, *, limit: int = 2) -> List[str]:
    """当日个股快讯标题；东财热点关键词漏掉 DeepSeek 时，用新闻标题补题材。"""
    path = COMPANY_NEWS_DIR / f"{code}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(payload, dict):
        return []
    recap_words = ("龙虎榜", "资金流向", "涨幅偏离", "复盘", "涨停股", "收盘", "净流入", "净流出")
    themed: List[str] = []
    others: List[str] = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("date") or "")[:10] != as_of:
            continue
        title = str(item.get("title") or "").strip()
        if not title or title in themed or title in others:
            continue
        if any(word in title for word in recap_words):
            continue
        if any(word.lower() in title.lower() for word in EM_THEME_HINTS):
            themed.append(title)
        else:
            others.append(title)
    titles = themed[:max(1, limit)] or others[:max(1, limit)]
    return titles


def _ordered_concepts(
    boards: Sequence[str], keywords: Sequence[dict], news_text: str,
) -> List[str]:
    """新闻命中的题材 > 华为标签 > 热度关键词 > 其余 F10 题材。"""
    names = [str(name).strip() for name in boards if str(name).strip()]
    hot = [str(item.get("concept") or "").strip() for item in keywords if isinstance(item, dict)]
    hot = [name for name in hot if name]

    def rank(pair: tuple[int, str]) -> tuple[int, int, int, int]:
        index, name = pair
        core = name.replace("概念", "").strip()
        news_hit = bool(core and core in news_text)
        hot_hit = name in hot or any(core and core in item for item in hot)
        # 用户点名「华为/DeepSeek」这类题材；不能让热度最高的算力把它们挤掉。
        huawei = "华为" in name
        return (0 if news_hit else 1, 0 if huawei else 1, 0 if hot_hit else 1, index)

    ordered = [name for _, name in sorted(enumerate(names), key=rank)]
    for name in hot:
        if name not in ordered:
            ordered.append(name)
    return ordered


def collect_evidence(
    rows: List[Dict[str, Any]], *, as_of: str, quote_date: Optional[str] = None
) -> None:
    """给每只票补客观证据（就地写 row['evidence'] 与 row['why_fallback']）。

    证据只来自本地已有产物：复盘快照（涨停/炸板）、快讯、龙虎榜、行情库。
    任何一项缺失都只是少一条证据，不影响其它。

    日期口径（用户 2026-11-28）：``as_of`` 是热度/快讯的自然日（周六也有），
    ``quote_date`` 是行情交易日（周六回落到周五）。涨停/炸板、近 5 日涨幅、
    龙虎榜这些行情类证据必须用 ``quote_date``，否则会把周四的连板数贴到周六。
    """
    quote = str(quote_date or as_of or "")
    review = _load_review_snapshot(quote)
    news_items = _load_news_items(as_of)
    lhb_events = _load_lhb_events(quote)
    codes = [str(row.get("code")) for row in rows if row.get("code")]
    rets = _load_ret5(quote, codes)

    limit_up = {str(row.get("code")): row for row in (review.get("limit_up") or []) if row.get("code")}
    broken = {str(row.get("code")): row for row in (review.get("broken") or []) if row.get("code")}
    # 复盘快照只存前 40 只涨停（2026-11-27 实际涨停 417 只），热榜的票多数不在里面；
    # pool_index 是同日全量的轻量索引，用它补连板/换手/行业，不足就维持原样。
    pool_index = review.get("pool_index") or {}

    for row in rows:
        code = str(row.get("code") or "")
        name = str(row.get("name") or "")
        evidence: Dict[str, Any] = {}
        why: List[str] = []

        if code in limit_up:
            detail = _fmt_seal(limit_up[code])
            evidence["limit_up"] = detail or "涨停"
            why.append(f"今天涨停（{detail}）" if detail else "今天涨停")
            _copy_pool_facts(evidence, limit_up[code])
        elif code in broken:
            detail = _fmt_seal(broken[code])
            evidence["broken"] = detail or "炸板"
            why.append(f"今天炸板（{detail}）" if detail else "今天炸板")
            _copy_pool_facts(evidence, broken[code])
        elif str((pool_index.get(code) or {}).get("kind") or "") in ("limit_up", "broken"):
            facts = pool_index[code]
            detail = _fmt_seal(facts)
            is_up = facts.get("kind") == "limit_up"
            key = "limit_up" if is_up else "broken"
            label = "涨停" if is_up else "炸板"
            evidence[key] = detail or label
            why.append(f"今天{label}（{detail}）" if detail else f"今天{label}")
            _copy_pool_facts(evidence, facts)
        else:
            # 盘中复盘快照还没生成时，用榜单自带的涨幅反推「是不是涨停」，
            # 这是热榜最直接的「为什么被搜」——四川长虹那种就是涨停带起来的。
            change = _num(row.get("change_pct"))
            limit = 19.8 if code.startswith(("300", "301", "688")) else 9.8
            if change is not None and change >= limit:
                evidence["limit_up"] = f"涨停 {change:+.2f}%"
                why.append(f"今日涨停 {change:+.2f}%")
            elif change is not None and abs(change) >= 5:
                evidence["surge"] = change
                why.append(f"今日 {change:+.2f}%")

        ret = rets.get(code) or {}
        if ret:
            evidence["ret5"] = ret.get("ret5")
            evidence["ret20"] = ret.get("ret20")
            if (ret.get("ret5") or 0) >= 8:
                why.append(f"近 5 日 {ret['ret5']:+.1f}%")

        if code in lhb_events:
            event = lhb_events[code]
            net = event.get("net_buy") or 0.0
            evidence["lhb_net_wan"] = round(net / 1e4, 0)
            if event.get("reason"):
                evidence["lhb_reason"] = event["reason"]
            why.append(f"龙虎榜净买 {net / 1e4:+.0f} 万")

        titles = _load_company_news_titles(code, quote, limit=2)
        if name and len(name) >= 2:
            for item in news_items:
                text = f"{item.get('title') or ''} {item.get('summary') or ''}"
                if name in text or (code and code in text):
                    title = str(item.get("title") or "").strip()
                    if title and title not in titles:
                        titles.append(title)
                if len(titles) >= 3:
                    break
        if titles:
            evidence["news"] = titles[:3]
            why.append(f"消息：{titles[0][:24]}")

        keywords = row.get("keywords") or []
        boards = row.get("concept_boards") or []
        ordered = _ordered_concepts(boards, keywords, " ".join(titles))
        if ordered:
            heat_by_name = {
                str(k.get("concept") or ""): k.get("heat")
                for k in keywords if isinstance(k, dict)
            }
            evidence["concepts"] = [
                f"{name}({heat_by_name[name]})" if heat_by_name.get(name) is not None else name
                for name in ordered[:8]
            ]
            # 概念标签就是「为什么热」的主体证据：常山北明 → 信创/国产软件，
            # 浙大网新 → 华为/DeepSeek/算力。始终挂在原因里，不要因为已经有涨幅就省掉。
            # 概念放最前：LLM 失败时兜底文案也能先看到「华为/DeepSeek/算力」。
            why.insert(0, "概念 " + "、".join(ordered[:4]))
        if not why:
            why.append("东财未给概念标签，也没有消息，只说明今天被搜得多")

        row["evidence"] = evidence
        row["why_fallback"] = "；".join(why)[:90]


def build_reason_prompt(rows: List[Dict[str, Any]], *, limit: int = 12) -> str:
    packed = [
        {
            "code": row.get("code"),
            "name": row.get("name"),
            "涨幅": row.get("change_pct"),
            "概念标签": (row.get("evidence") or {}).get("concepts") or [],
            "涨停/炸板": (row.get("evidence") or {}).get("limit_up")
            or (row.get("evidence") or {}).get("broken"),
            "连板数": (row.get("evidence") or {}).get("boards"),
            "涨停统计": (row.get("evidence") or {}).get("limit_stat"),
            "行业": (row.get("evidence") or {}).get("industry"),
            "换手率": (row.get("evidence") or {}).get("turnover"),
            "成交额亿": (row.get("evidence") or {}).get("amount_yi"),
            "流通市值亿": (row.get("evidence") or {}).get("float_mv_yi"),
            "封板主动性": (row.get("evidence") or {}).get("initiative"),
            "近5日涨幅": (row.get("evidence") or {}).get("ret5"),
            "龙虎榜净买万元": (row.get("evidence") or {}).get("lhb_net_wan"),
            "龙虎榜上榜原因": (row.get("evidence") or {}).get("lhb_reason"),
            "相关快讯": (row.get("evidence") or {}).get("news") or [],
        }
        for row in rows[:limit]
    ]
    return REASON_PROMPT + "\n\n证据：\n" + json.dumps(packed, ensure_ascii=False)


def parse_reasons(text: str, candidates: Optional[List[Dict[str, Any]]] = None) -> Dict[str, str]:
    """从 LLM 输出里抠出 {code: why}；解析失败返回空（调用方退回证据原文）。"""
    raw = str(text or "").strip()
    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return {}
    names: Dict[str, set] = {}
    codes = set()
    for row in candidates or []:
        code = normalize_code(row.get("code"))
        codes.add(code)
        name = str(row.get("name") or "").strip()
        if name:
            names.setdefault(name, set()).add(code)
    result: Dict[str, str] = {}
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("code") or item.get("name") or "").strip()
        code = normalize_code(key)
        if candidates is not None and (code not in codes or not re.fullmatch(
                r"(?:SH|SZ|BJ)?[0-9]{1,6}(?:\.(?:SH|SZ|BJ))?", key, re.I)):
            matches = names.get(key, set())
            if len(matches) != 1:
                continue
            code = next(iter(matches))
        why = item["why"].strip() if isinstance(item.get("why"), str) else ""
        if code and why:
            result[code] = why[:60]
    return result


def reason_coverage(payload: Dict[str, Any]) -> Dict[str, Any]:
    """按实际展示行计算，兼容旧快照错误的 ok 标记。"""
    rows = [row for key in ("rows", "up_rows") for row in payload.get(key) or []]
    sources = [row.get("why_src") for row in rows if isinstance(row.get("why"), str) and row["why"].strip()]
    matched = sources.count("ai")
    return {
        "reason_status": "missing" if not matched else "ok" if matched == len(rows) else "partial",
        "reason_total": len(rows), "reason_matched": matched,
        "reason_fallback": sources.count("evidence"),
    }


def attach_reasons(payload: Dict[str, Any], reasons: Optional[Dict[str, str]]) -> Dict[str, Any]:
    """把逐只「为什么热」写回 rows / up_rows；LLM 缺失时用证据原文兜底。"""
    reasons = {normalize_code(k): v.strip() for k, v in (reasons or {}).items() if isinstance(v, str) and v.strip()}
    for key in ("rows", "up_rows"):
        for row in payload.get(key) or []:
            code = normalize_code(row.get("code"))
            row["why"] = reasons.get(code) or row.get("why_fallback")
            row["why_src"] = "ai" if code in reasons else ("evidence" if row.get("why") else None)
    coverage = reason_coverage(payload)
    return {
        **payload, **coverage,
        "reason_generated_at": datetime.now().isoformat(timespec="seconds") if coverage["reason_matched"] else None,
    }


def generate_reasons(
    rows: List[Dict[str, Any]],
    *,
    batch: int = 8,
    generate: Optional[Any] = None,
) -> Dict[str, str]:
    """分批让 LLM 写「为什么热」，返回 {code: 一句话}。

    一次性喂 24 只时模型会返回空（实测 deepseek-v4-flash），所以按 ``batch`` 切块；
    任何一块失败都只是那几只退回证据原文，不影响其它块。
    """
    if not rows:
        return {}
    writer = generate
    if writer is None:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer()
        writer = lambda prompt: analyzer.generate_text(prompt, max_tokens=2000, temperature=0.2)  # noqa: E731

    reasons: Dict[str, str] = {}
    for start in range(0, len(rows), max(1, batch)):
        chunk = rows[start : start + max(1, batch)]
        for attempt in (1, 2):  # 只补一次未匹配的行，不覆盖已匹配结果
            try:
                text = writer(build_reason_prompt(chunk, limit=len(chunk)))
                reasons.update(parse_reasons(text, chunk))
                error = "未匹配" if text else "空响应"
            except Exception as exc:  # 单批失败不影响其它批
                error = type(exc).__name__
            chunk = [row for row in chunk if normalize_code(row.get("code")) not in reasons]
            if not chunk:
                break
            logger.warning("热榜解释 offset=%d attempt=%d missing=%d error=%s", start, attempt, len(chunk), error)
    return reasons


# ---------------------------------------------------------------- 政策 / 外部催化
#
# 用户口径（2026-11-28）：「你还少了一点，为啥国产最近热……要从最近国家政策上来看，
# 是不是最近国家或者地区要大力发展国产替代，同时是不是外网限制算力卡。这样涨的逻辑
# 就很通了，有时候上涨都是外界信息催化的」。
#
# 所以热榜除了「逐只为什么热」，还要一段**板块级的催化说明**：为什么这一整条线在热。
# 证据来自本地已有的两类快讯（政策/产业快讯 + 市场快讯）近 N 天窗口，按政策/外部限制
# 关键词筛出来后交给 LLM 归纳；没有证据就直说没有，不许编政策。

CATALYST_WORDS = (
    # 国内政策
    "国常会", "国务院", "政治局", "中央经济", "发改委", "工信部", "科技部", "财政部",
    "央行", "证监会", "国资委", "十五五", "规划", "专项", "试点", "指导意见", "行动方案",
    "补贴", "税收优惠", "国产替代", "自主可控", "信创", "首台套", "国产化", "支持",
    # 外部限制
    "出口管制", "限制出口", "制裁", "实体清单", "关税", "断供", "禁售", "禁令",
    "美国", "荷兰", "日本", "欧盟", "台积电", "英伟达", "GPU", "算力卡", "HBM",
    "光刻", "先进制程", "供应链",
    # 产业景气
    "订单", "招标", "中标", "涨价", "提价", "供不应求", "缺口", "扩产", "量产",
)

# 政策 / 外部限制类：热榜解释最需要的「催化」，排在前面
POLICY_WORDS = (
    "国常会", "国务院", "政治局", "中央经济", "发改委", "工信部", "科技部", "财政部",
    "央行", "证监会", "国资委", "十五五", "规划", "指导意见", "行动方案", "补贴",
    "税收优惠", "国产替代", "自主可控", "信创", "首台套", "国产化", "替代",
    "出口管制", "限制出口", "制裁", "实体清单", "关税", "断供", "禁售", "禁令",
    "反制", "管制清单", "芯片法案", "AI芯片", "算力卡", "HBM", "光刻机",
)

# 产业景气类：算力订单、扩产这类，属于「需求/供给」证据
INDUSTRY_WORDS = ("订单", "招标", "中标", "涨价", "提价", "供不应求", "缺口", "扩产", "量产")

# 外部限制类：措辞很活（「出口管制」「限制对华AI芯片出口」「禁令」都算），
# 所以除了固定词，还要看「出口 + 限制/管制/禁止」这种组合。
EXTERNAL_WORDS = (
    "出口管制", "限制出口", "出口限制", "制裁", "实体清单", "关税", "断供",
    "禁售", "禁令", "反倾销", "对华限制", "长臂管辖",
)


# 科技/成长主线词：用来判断一条政策/外部新闻是不是真与今天的主线沾边
TECH_WORDS = (
    "芯片", "半导体", "算力", "AI", "人工智能", "光刻", "GPU", "HBM", "存储",
    "通信", "5G", "6G", "软件", "信创", "国产", "自主可控", "数据中心", "服务器",
    "机器人", "军工", "创新药", "新能源", "锂电", "光伏", "储能",
)

# 强政策词：这类宏观新闻默认保留（即使不直接提主线），弱宏观（央行/财政数据等）不强留
STRONG_POLICY_WORDS = (
    "国常会", "国务院", "政治局", "中央经济", "十五五", "发改委", "工信部",
    "科技部", "证监会", "国资委", "规划", "指导意见", "行动方案", "自主可控",
)


def _catalyst_kind(text: str) -> str:
    """给政策/产业新闻打标签：外部限制 > 政策 > 产业 > 其它。"""
    if any(word in text for word in EXTERNAL_WORDS):
        return "外部"
    if "出口" in text and any(word in text for word in ("限制", "管制", "禁止")):
        return "外部"
    if any(word in text for word in POLICY_WORDS):
        return "政策"
    if any(word in text for word in INDUSTRY_WORDS):
        return "产业"
    return "其它"


MACRO_PROMPT = """你是 A 股宏观—产业映射的分析师。任务：解释**今天热榜主线为什么热**，
要从政策与外部事件讲，而不是只重复概念标签。

输入有两块：
1. 今天热榜的概念集中度（哪些概念出现最多）；
2. 近几天的政策 / 产业 / 外部限制类新闻标题（带日期）。

请输出 3~5 条要点（每条一句话，尽量短）：
- 第一条说清「主线是什么」（引用概念集中度）；
- 中间几条说清「催化来自哪」：国内政策（部委/会议/规划/补贴）、外部限制（出口管制/制裁/
  断供/关税）、产业景气（订单/涨价/供不应求），每条必须引用我给到的新闻标题里的事实；
- 最后一条说风险或「催化剂是否已被price in」。

硬规则：
- 只能引用我给到的新闻标题里出现的事实，禁止补充你不知道的政策名称、文号、金额；
- 如果新闻里没有对应证据，直接写「近 N 天没有找到明确政策催化」，不许编；
- 不给个股买卖点、目标价、仓位建议；
- 中文，150 字以内，分条输出，用「- 」开头。"""


def _flash_items(date_str: str) -> List[Dict[str, Any]]:
    """政策/产业快讯（`news_flash_service` 的当日产物，带 evaluation）。"""
    try:
        from src.services.news_flash_service import load_daily

        return list((load_daily(date_str) or {}).get("items") or [])
    except Exception:  # noqa: BLE001
        return []


def _recent_dates(as_of: str, days: int) -> List[str]:
    """as_of 往前数 days 个自然日（含当日），倒序。"""
    from datetime import date as _date
    from datetime import timedelta

    try:
        anchor = _date.fromisoformat(as_of)
    except (TypeError, ValueError):
        anchor = _date.today()
    return [(anchor - timedelta(days=offset)).isoformat() for offset in range(0, max(1, days))]


def collect_catalysts(
    as_of: str,
    *,
    days: int = 10,
    limit: int = 40,
    concepts: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """近 N 天政策/产业/外部限制类新闻（政策类排前，去重后按类别+时间排序）。

    三类来源：
    - 政策快讯（``news_flash``，有 evaluation，可带力度）；
    - 市场快讯（东财 + 同花顺，覆盖面广）；
    - **新浪全球直播**（``fetch_market_news.load_global_items``）：出口管制、制裁、
      关税这类外部消息常常不带「A股」字样，只有这个源能捞到。

    只保留命中 ``CATALYST_WORDS`` 的条目，并标 ``kind``：
    ``政策``/``外部``（优先级最高）、``产业``（订单/涨价/扩产）。
    """
    seen: set = set()
    out: List[Dict[str, Any]] = []

    def push_item(item: Dict[str, Any], fallback_date: str) -> None:
        title = str(item.get("title") or "").strip()
        if not title or title in seen:
            return
        text = f"{title} {item.get('summary') or ''}"
        if not any(word in text for word in CATALYST_WORDS):
            return
        seen.add(title)
        kind = _catalyst_kind(text)
        # 与主线无关的稿子不值得占证据位：外部/产业类必须沾科技词或命中概念；
        # 政策类只保留强政策（国常会/部委/规划），央行数据、大额存单这类过滤掉。
        topic_relevant = any(str(word) in text for word in (concepts or []) if str(word).strip()) or any(
            word in text for word in TECH_WORDS
        )
        if kind != "政策" and not topic_relevant:
            return
        if kind == "政策" and not topic_relevant and not any(word in text for word in STRONG_POLICY_WORDS):
            return
        evaluation = item.get("evaluation") or {}
        out.append(
            {
                "date": str(item.get("published_at") or fallback_date)[:10],
                "title": title,
                "kind": kind,
                "source": item.get("source") or "",
                "relevant": topic_relevant,
                "sectors": evaluation.get("sectors") or [],
                "strength": evaluation.get("strength"),
            }
        )

    # 全球直播只有最近一小段（带 90 分钟文件缓存），放在最前面判断，避免被日循环截断
    try:
        from scripts.fetch_market_news import load_global_items

        for item in load_global_items(as_of) or []:
            push_item(item, as_of)
    except Exception:  # noqa: BLE001 - 全球源失败不影响其它来源
        pass

    for date_str in _recent_dates(as_of, days):
        items = _flash_items(date_str)
        try:
            from scripts.fetch_market_news import load_news

            items += list((load_news(date_str) or {}).get("items") or [])
        except Exception:  # noqa: BLE001
            pass
        for item in items:
            push_item(item, date_str)
        if len(out) >= limit:
            break

    order = {"政策": 0, "外部": 0, "产业": 1, "其它": 2}
    # 先按时间倒序，再「沾主线概念 → 政策/外部 → 其它」分组（稳定排序）
    out.sort(key=lambda row: row["date"], reverse=True)
    out.sort(key=lambda row: order.get(row["kind"], 9))
    out.sort(key=lambda row: 0 if row.get("relevant") else 1)
    return out[:limit]


def build_macro_prompt(payload: Dict[str, Any], catalysts: List[Dict[str, Any]]) -> str:
    concepts = payload.get("hot_concepts") or []
    concept_text = "、".join(f"{item['concept']}×{item['count']}" for item in concepts[:6]) or "无"
    lines = "\n".join(f"- [{row.get('kind') or '其它'}] {row['date']} {row['title']}" for row in catalysts[:30])
    return (
        MACRO_PROMPT
        + f"\n\n交易日：{payload.get('as_of')}"
        + f"\n概念集中度（热榜两榜合计）：{concept_text}"
        + f"\n\n近几天政策/产业/外部限制新闻（共 {len(catalysts)} 条，政策与外部排在前，其次是产业）：\n"
        + (lines or "（没有抓到相关政策/产业新闻）")
    )


def attach_macro(
    payload: Dict[str, Any],
    note: Optional[str],
    catalysts: Optional[List[Dict[str, Any]]] = None,
    *,
    src: Optional[str] = None,
) -> Dict[str, Any]:
    """写入板块级催化说明；没有就标 missing，并保留证据供页面折叠查看。"""
    text = str(note or "").strip()
    # 只展示前 12 条（已按「沾主线概念 → 政策/外部 → 产业」排好），总数单独给，
    # 避免把央行利率、大额存单这类无关政策稿一次性铺满卡片。
    evidence = (catalysts or [])[:12]
    return {
        **payload,
        "macro_note": text or None,
        "macro_status": "ok" if text else "missing",
        "macro_src": (src or "ai") if text else "missing",
        "macro_evidence": evidence,
        "macro_evidence_total": len(catalysts or []),
    }


def _fallback_macro(payload: Dict[str, Any], catalysts: List[Dict[str, Any]]) -> str:
    """LLM 失败时的确定性兜底：直接按 政策 / 产业 / 外部 罗列抓到的标题事实。

    这样即使模型返回空，卡片也不会只剩「没生成」——用户仍能看到这周到底有什么消息。
    """
    concepts = payload.get("hot_concepts") or []
    concept_text = "、".join(f"{item['concept']}×{item['count']}" for item in concepts[:5]) or "无"
    lines = [f"- 主线：{concept_text}"]

    def pick(kind: str, n: int = 2) -> List[Dict[str, Any]]:
        return [row for row in catalysts if row.get("kind") == kind][:n]

    for kind, label in (("政策", "政策"), ("产业", "产业"), ("外部", "外部")):
        rows = pick(kind)
        if rows:
            lines.append(f"- {label}：" + "；".join(f"{row['date']} {row['title'][:28]}" for row in rows))
        elif kind == "外部":
            lines.append("- 外部：近几天没有找到明确的出口管制/制裁/断供新闻")
    lines.append("- 提示：以上只是抓到的标题事实，不含涨跌判断；催化剂是否已被 price in 要看个股位置")
    return "\n".join(lines)


def generate_macro(payload: Dict[str, Any], *, generate: Optional[Any] = None) -> tuple:
    """生成「为什么这条线在热」的催化说明，返回 (说明文本, 证据列表, 来源)。

    来源取值：``ai``（LLM 归纳）/ ``evidence``（LLM 失败，用抓到的标题事实兜底）/
    ``missing``（连证据都没有）。LLM 空返回很常见（deepseek 偶发），所以重试一次再兜底。
    """
    concepts = [str(item.get("concept") or "") for item in (payload.get("hot_concepts") or [])[:6]]
    catalysts = collect_catalysts(str(payload.get("as_of") or ""), concepts=concepts)
    if not catalysts:
        return "", [], "missing"
    writer = generate
    if writer is None:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer()
        writer = lambda prompt: analyzer.generate_text(prompt, max_tokens=1200, temperature=0.3)  # noqa: E731
    prompt = build_macro_prompt(payload, catalysts)
    for _attempt in range(2):
        try:
            text = str(writer(prompt) or "").strip()
        except Exception:  # noqa: BLE001 - 催化说明失败不影响热榜数据
            text = ""
        if text:
            return text, catalysts, "ai"
    return _fallback_macro(payload, catalysts), catalysts, "evidence"
