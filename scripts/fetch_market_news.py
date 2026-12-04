# -*- coding: utf-8 -*-
"""当日快讯：东财/同花顺/新浪全球财经快讯，按日缓存。

用途：给每日复盘补"今天发生了什么"的事件层。只取公开页面接口（akshare 封装），
不做 App 私有接口、不做涨停原因伪造。

产物：``data/cache/market_news/news_<YYYYMMDD>.json``（同日重跑覆盖，幂等）。

用法：
  ``./.venv-linux/bin/python scripts/fetch_market_news.py``
  ``./.venv-linux/bin/python scripts/fetch_market_news.py --date 2026-11-19 --total 60``
  ``./.venv-linux/bin/python scripts/fetch_market_news.py --sources eastmoney,ths,sina``
                                                # sina 为全球直播，默认不启用
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.market_news_cache import CACHE_DIR  # noqa: E402

DEFAULT_TOTAL = 60
MAX_PER_SOURCE = 80
# 新浪全球直播混杂大量海外资讯，默认不启用；显式 --sources 才带（并做过关键词过滤）。
DEFAULT_SOURCES = ("eastmoney", "ths")


def _call(func: Callable[..., Any]) -> Any:
    from data_provider.akshare_fetcher import akshare_call_with_timeout_retry

    name = getattr(func, "__name__", "news")
    return akshare_call_with_timeout_retry(
        func, timeout=25.0, call_name=f"ak.{name}", attempts=2
    )


def _text(value: Any) -> str:
    text = str(value or "").strip()
    return "" if text.lower() in {"nan", "none", "nat"} else text


def _published(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    return text.replace("/", "-")


def _published_date(value: str) -> str:
    return value[:10] if len(value) >= 10 else ""


def _fetch_eastmoney(limit: int) -> List[Dict[str, Any]]:
    import akshare as ak

    frame = _call(ak.stock_info_global_em)
    rows: List[Dict[str, Any]] = []
    for _, row in frame.head(limit).iterrows():
        published = _published(row.get("发布时间"))
        rows.append(
            {
                "source": "eastmoney",
                "source_label": "东财快讯",
                "title": _text(row.get("标题")),
                "summary": _text(row.get("摘要")),
                "url": _text(row.get("链接")),
                "published_at": published,
                "published_date": _published_date(published),
            }
        )
    return rows


def _fetch_ths(limit: int) -> List[Dict[str, Any]]:
    import akshare as ak

    frame = _call(ak.stock_info_global_ths)
    rows: List[Dict[str, Any]] = []
    for _, row in frame.head(limit).iterrows():
        published = _published(row.get("发布时间"))
        rows.append(
            {
                "source": "ths",
                "source_label": "同花顺直播",
                "title": _text(row.get("标题")),
                "summary": _text(row.get("内容")),
                "url": _text(row.get("链接")),
                "published_at": published,
                "published_date": _published_date(published),
            }
        )
    return rows


def _fetch_sina_raw(limit: int) -> List[Dict[str, Any]]:
    """新浪全球直播**原始**条目（不做 A 股相关性过滤）。

    政策/外部催化（出口管制、制裁、关税这类）经常不带「A股/沪指」字样，
    用 ``_is_market_relevant`` 先筛一遍会把它们丢掉，所以单独开放原始接口。
    """
    import akshare as ak

    frame = _call(ak.stock_info_global_sina)
    rows: List[Dict[str, Any]] = []
    for _, row in frame.head(limit).iterrows():
        published = _published(row.get("时间"))
        content = _text(row.get("内容"))
        if not content:
            continue
        rows.append(
            {
                "source": "sina",
                "source_label": "新浪快讯",
                "title": content[:48],
                "summary": content,
                "url": "",
                "published_at": published,
                "published_date": _published_date(published),
            }
        )
    return rows


def _fetch_sina(limit: int) -> List[Dict[str, Any]]:
    return [row for row in _fetch_sina_raw(limit) if _is_market_relevant(row.get("summary") or "")]


def load_global_items(
    as_of: str,
    *,
    max_age_minutes: int = 90,
    limit: int = 120,
) -> List[Dict[str, Any]]:
    """近一段时间的全球直播条目（带磁盘缓存，默认 90 分钟内不重抓）。

    用户口径（2026-11-28）：「不需要那么及时，几分钟的差距、旧的新闻都可以更迟一点」，
    所以这里用文件缓存兜底：热榜刷新再频繁也不会反复打新浪接口。
    """
    path = CACHE_DIR / f"global_{str(as_of).replace('-', '')}.json"
    if path.is_file():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            age_min = (time.time() - float(cached.get("_ts") or 0)) / 60
            if age_min <= max_age_minutes and cached.get("items"):
                return list(cached["items"])
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    try:
        items = _fetch_sina_raw(limit)
    except Exception:  # noqa: BLE001 - 抓不到就用旧缓存（可能为空）
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            return list(cached.get("items") or [])
        except (OSError, json.JSONDecodeError):
            return []
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(
            json.dumps({"_ts": time.time(), "as_of": as_of, "items": items}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass
    return items


# A 股/国内财经专属词（用于相关性分层；不是"财经通用词"，避免把海外财报也误判成 A 股）
CN_MARKET_KEYWORDS = (
    "A股",
    "沪指",
    "沪市",
    "深证",
    "深市",
    "上证",
    "创业板",
    "科创板",
    "北交所",
    "新三板",
    "北向",
    "南向",
    "沪深",
    "两市",
    "恒生指数",
    "港股",
    "中概股",
    "证监会",
    "央行",
    "人民银行",
    "人民币",
    "国务院",
    "财政部",
    "发改委",
    "涨停",
    "跌停",
    "龙虎榜",
    "上市公司",
    "增持",
    "减持",
    "并购",
    "重组",
    "分红",
    "业绩预告",
    "年报",
    "中报",
    "季报",
    "招股",
    "新股申购",
    "券商",
    "公募",
    "私募",
    "社保基金",
    "汇金",
    "证金",
    "国企改革",
    "交易所",
)

# 全球宏观（与 A 股相关但不是国内事件，排在第二档）
GLOBAL_MACRO_KEYWORDS = (
    "美联储",
    "美债",
    "美股",
    "纳指",
    "道指",
    "标普",
    "美国国债",
    "美元指数",
    "非农",
    "CPI",
    "PPI",
    "GDP",
    "加息",
    "降息",
    "关税",
    "OPEC",
    "原油",
    "布伦特",
    "黄金",
    "白银",
    "LME",
    "比特币",
)

_RELEVANCE_RANK = {"cn_market": 0, "global_macro": 1, "other": 2}


def _classify_relevance(text: str) -> str:
    """把快讯分成 A 股相关 / 全球宏观 / 其他（只做排序与过滤，不猜涨跌）。"""
    if any(keyword in text for keyword in CN_MARKET_KEYWORDS):
        return "cn_market"
    if any(keyword in text for keyword in GLOBAL_MACRO_KEYWORDS):
        return "global_macro"
    return "other"


def _is_market_relevant(text: str) -> bool:
    """新浪全球直播只保留与国内/全球市场有关的条目，丢弃花边资讯。"""
    return _classify_relevance(text) != "other"


SOURCES: Dict[str, tuple[str, Callable[[int], List[Dict[str, Any]]]]] = {
    "eastmoney": ("东财快讯", _fetch_eastmoney),
    "ths": ("同花顺直播", _fetch_ths),
    "sina": ("新浪快讯", _fetch_sina),
}


def _dedupe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: List[Dict[str, Any]] = []
    for item in items:
        key = (str(item.get("title") or "")[:60], str(item.get("published_date") or ""))
        if not key[0] or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def build_news(
    as_of: str,
    *,
    sources: Optional[List[str]] = None,
    per_source: int = MAX_PER_SOURCE,
    total: int = DEFAULT_TOTAL,
    cn_only: bool = False,
) -> Dict[str, Any]:
    keys = list(SOURCES) if sources is None else list(sources)
    items: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    failures: List[str] = []
    for key in keys:
        spec = SOURCES.get(key)
        if spec is None:
            failures.append(f"{key}: 未知来源")
            continue
        label, fetcher = spec
        try:
            rows = fetcher(per_source)
        except Exception as exc:  # noqa: BLE001 - 单源失败不影响其他源
            failures.append(f"{label}: {type(exc).__name__}")
            continue
        counts[key] = len(rows)
        items.extend(rows)

    deduped = _dedupe(items)
    for item in deduped:
        text = f"{item.get('title') or ''} {item.get('summary') or ''}"
        item["relevance"] = _classify_relevance(text)
    if cn_only:
        deduped = [item for item in deduped if item["relevance"] == "cn_market"]
    # 先按时间倒序，再按相关性稳定排序：同档内保持最新在前
    deduped.sort(key=lambda item: str(item.get("published_at") or ""), reverse=True)
    deduped.sort(key=lambda item: _RELEVANCE_RANK.get(item.get("relevance"), 9))
    deduped = deduped[:total]
    return {
        "as_of": as_of,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "status": "ok" if deduped else "limited",
        "sources": counts,
        "failures": failures,
        "total": len(deduped),
        "items": deduped,
    }


def cache_path(as_of: str) -> Path:
    """使用本模块的 CACHE_DIR，保证测试 monkeypatch 后读写落到同一目录。"""
    return CACHE_DIR / f"news_{as_of.replace('-', '')}.json"


def save_news(as_of: str, payload: Dict[str, Any]) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = cache_path(as_of)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_news(as_of: str, *, fallback_latest: bool = False) -> Optional[Dict[str, Any]]:
    """读当日快讯快照。

    ``fallback_latest=True`` 时，当日没有就退到最近一份（按文件名日期倒序）。
    复盘日可能是上一个交易日（例如周末看周五的复盘），而快讯是「现在」的，
    没有回退会导致手动刷新后依然读不到刚抓到的条目。
    """
    path = cache_path(as_of)
    if not path.is_file() and fallback_latest:
        candidates = sorted(CACHE_DIR.glob("news_*.json"), reverse=True)
        path = candidates[0] if candidates else path
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抓取当日财经快讯并缓存")
    parser.add_argument("--date", default=date.today().isoformat(), help="缓存日期（默认今天）")
    parser.add_argument(
        "--sources",
        default=",".join(DEFAULT_SOURCES),
        help="来源：eastmoney,ths（默认）；sina 为全球直播，需显式启用",
    )
    parser.add_argument("--per-source", type=int, default=MAX_PER_SOURCE)
    parser.add_argument("--total", type=int, default=DEFAULT_TOTAL)
    parser.add_argument(
        "--cn-only",
        action="store_true",
        help="只保留 A 股相关条目（丢弃全球宏观与花边资讯）",
    )
    args = parser.parse_args(argv)

    sources = [item.strip() for item in str(args.sources).split(",") if item.strip()]
    payload = build_news(
        args.date,
        sources=sources,
        per_source=args.per_source,
        total=args.total,
        cn_only=args.cn_only,
    )
    path = save_news(args.date, payload)
    print(
        f"[news] as_of={args.date} status={payload['status']} total={payload['total']} "
        f"sources={payload['sources']} failures={payload['failures']} -> {path}"
    )
    return 0 if payload["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
